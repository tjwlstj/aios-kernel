"""Replay one bounded synthetic cadence trial without running a guest, model or training."""
from __future__ import annotations

import argparse
from contextlib import closing
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import struct
from uuid import UUID

import observe_chesi_cycles as obs
from aios_room import weight_model as wm
from verify_chesi_autonomy import recall_score, require, validate_wire

KINDS = obs.ACTION_KINDS
COUNT = 6
ARMS = ("fixed-1", "fixed-3", "adaptive-3", "adaptive-1")


def load(path):
    return json.loads(path.read_bytes())


def ro(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def project(dbfile):
    with ro(dbfile) as db:
        row, = db.execute("SELECT room_id,persona_id,revision,name,reason,identity_source,next_task,task_source FROM room").fetchall()
    return {"schema_version": 1, "room_id": row[0], "persona_id": row[1], "revision": row[2],
            "identity": {"name": row[3], "reason": row[4], "source": row[5]},
            "next_task": {"text": row[6], "source": row[7]}}


def initial_adapter_file(directory, digest):
    require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest), "malformed checkpoint digest")
    path = directory / (digest + ".safetensors")
    require(path.is_file() and not path.is_symlink() and obs.file_digest(path) == digest, "checkpoint hash mismatch")
    return path


def tensor_signatures(path):
    """Read safetensors' data ranges, not pickle or model code. Metadata changes do not count."""
    raw = path.read_bytes()
    require(len(raw) >= 8, "truncated safetensors")
    header_size, = struct.unpack_from("<Q", raw)
    require(0 < header_size <= 65536 and 8 + header_size < len(raw), "invalid safetensors header")
    header = json.loads(raw[8:8 + header_size])
    data = memoryview(raw)[8 + header_size:]
    rows = {}
    spans = []
    for name, row in header.items():
        if name == "__metadata__":
            continue
        start, end = row["data_offsets"]
        shape = row["shape"]
        require(row["dtype"] == "F32" and shape and all(type(x) is int and x > 0 for x in shape) and
                type(start) is int and type(end) is int and 0 <= start < end <= len(data) and
                end - start == math.prod(shape) * 4, "invalid LoRA tensor range")
        rows[name] = (tuple(shape), hashlib.sha256(data[start:end]).hexdigest())
        spans.append((start, end))
    ordered = sorted(spans)
    require(ordered and ordered[0][0] == 0 and ordered[-1][1] == len(data) and
            all(a[1] == b[0] for a, b in zip(ordered, ordered[1:])), "incomplete or overlapping tensor data")
    return rows


def changed_tensors(parent, candidate):
    before, after = tensor_signatures(parent), tensor_signatures(candidate)
    require(before.keys() == after.keys() and all(before[k][0] == after[k][0] for k in before), "candidate layout changed")
    changed = sum(before[k][1] != after[k][1] for k in before)
    require(changed > 0, "candidate has unchanged tensor payloads")
    return changed, len(before)


@lru_cache(maxsize=1)
def reserved():
    gate = wm.examples("gate", wm.GATE_SEED, 96)
    keys = [wm.key(row) for row in gate]
    return obs.sha("".join(keys).encode()), set(keys) | {wm.key(row) for row in wm.final_test()}


def gate_scores(row):
    require(type(row["count"]) is int and row["count"] == 96 and set(row["by_kind"]) == set(KINDS) and
            all(type(x) is int and 0 <= x <= 32 for x in row["by_kind"].values()) and
            type(row["correct"]) is int and row["correct"] == sum(row["by_kind"].values()) and
            type(row["raw_ineligible"]) is int and 0 <= row["raw_ineligible"] <= 96, "invalid gate counts")


def update_lineage(event, active, previous_gate, feedback, post_features, directory):
    fit, published = event["fit"], event["published"]
    gate_hash, blocked = reserved()
    used = [reward for features, reward in feedback if wm.key(wm.checked(features)) not in blocked]
    before, after = fit["gate"]["parent"], fit["gate"]["candidate"]
    for row in (before, after):
        gate_scores(row)
    require(fit["parent"] == active and fit["base_sha256"] == wm.BASE_SHA and fit["gate"]["set_sha256"] == gate_hash and
            before == previous_gate and fit["seed"] == 7331 + event["round"], "candidate trained against another parent/gate")
    candidate = fit["candidate"]
    count, total = changed_tensors(initial_adapter_file(directory, active), initial_adapter_file(directory, candidate))
    require(count == fit["changed_tensors"] and total == fit["trainable_tensors"] and
            math.isfinite(fit["tensor_delta_l2"]) and fit["tensor_delta_l2"] > 0, "unconfirmed tensor delta")
    norm = fit["feedback_gradient_norm"]
    require(fit["feedback_rows"] == len(used) and fit["reserved_feedback"] == len(feedback) - len(used)
            and fit["positive_feedback_rows"] == used.count(1) and fit["negative_feedback_rows"] == used.count(-1)
            and fit["reserved_observations"] == int(wm.key(wm.checked(post_features)) in blocked)
            and fit["observation_rows"] + fit["reserved_observations"] == 1 and
            event["feedback_rows"] == len(feedback) and math.isfinite(norm) and norm >= 0 and (bool(used) or norm == 0),
            "feedback does not match the executed decisions and the reserved examples")
    accepted = wm.gate_accept(before, after)
    promoted = accepted and bool(used) and norm > 0
    next_adapter = candidate if promoted else active
    require(fit["qualified"] is accepted and published == {"run_id": event["run_id"], "round": event["round"],
            "adapter": next_adapter, "promoted": promoted, "parent": active, "candidate": candidate}, "false candidate publication")
    result = {"round": event["round"], "parent": active, "candidate": candidate, "active_after": next_adapter,
              "gate_before": before["correct"], "gate_after": after["correct"], "gate_total": 96,
              "gate_qualified": accepted, "promoted": promoted, "changed_tensors": count, "tensor_delta_l2": fit["tensor_delta_l2"],
              "feedback_used": len(used), "feedback_withheld": len(feedback) - len(used),
              "positive_feedback": used.count(1), "negative_feedback": used.count(-1), "feedback_gradient_norm": norm}
    return next_adapter, after if promoted else before, result


def zero():
    return {k: {"attempts": 0, "successes": 0, "earned": 0, "possible": 0} for k in KINDS}


def features(history, eligible):
    return {"eligible": list(eligible), "history": {k: {f: history[k][f] for f in ("attempts", "successes")} for k in KINDS}}


def replay_windows(*, events, actions, arm, run_id, revision, initial, initial_gate, policy, eligible, quiet_ms):
    mode, interval = arm.split("-")
    cadence = int(interval)
    require(arm in ARMS and len(actions) == COUNT, "unexpected trial arm/actions")
    rounds = COUNT // cadence
    pattern = ["decision", "action"] * cadence + ["rest", "consolidated"] + (["update"] if mode == "adaptive" else [])
    require([e["event"] for e in events] == ["start", *pattern * rounds, "finish"], "unexpected cadence, events or lifecycle")
    require(all(e["run_id"] == run_id and e["revision"] == revision and type(e["monotonic_ns"]) is int and
                type(e["time_ns"]) is int and e["time_ns"] > 0 for e in events) and
            all(a["monotonic_ns"] <= b["monotonic_ns"] for a,b in zip(events, events[1:])), "crossed run or invalid clocks")
    start, finish = events[0], events[-1]
    require(start["phase"] == "active" and start["round"] == 1 and start["weights"] == mode and start["memory"] == "on",
            "arm treatment differs from start")
    history, windows, decisions, updates = zero(), [], [], []
    seen = set()
    cursor = 1
    active, scores = initial, initial_gate
    previous_time = start["monotonic_ns"]
    for r in range(1, rounds + 1):
        prior_signal = features(history, eligible)
        delta = zero()
        feedback = []
        for slot in range(1, cadence + 1):
            decision, event = events[cursor:cursor + 2]
            actual = actions[len(decisions)]
            cursor += 2
            require(decision["round"] == event["round"] == r and decision["slot"] == event["slot"] == slot and
                    decision["base_sha256"] == wm.BASE_SHA and decision["adapter"] == active,
                    "policy lineage or action order mismatch")
            obs.check_decision(decision["features"], decision["logits"], decision["raw_action"],
                               decision["action"], eligible, prior_signal["history"])
            # No owner-directed jobs are seeded here. The real claim binds the full pre-action
            # aggregate, round, adapter generation and exact slot, even when logits repeat.
            claim_basis = [run_id,revision,r,slot,"active",r - 1 if mode == "adaptive" else 0,active,list(eligible),{},history]
            require(decision["decision_token"] == obs.sha(obs.canonical(claim_basis)), "decision token differs from the claimed room state")
            kind, job = actual["kind"], actual["job_id"]
            require(job not in seen and decision["job_id"] == event["job_id"] == job and
                    decision["action"] == event["kind"] == kind and event["state"] == actual["state"] and
                    event["quality"] == actual["quality"] and event["result_sha256"] == actual["result_sha256"],
                    "decision differs from physical workload receipt")
            seen.add(job)
            earned, possible = actual["quality"]
            ok = earned == possible and actual["state"] == "completed"
            for field, value in (("attempts",1), ("successes",int(ok)), ("earned",earned), ("possible",possible)):
                delta[kind][field] += value
            reward = 1 if ok and history[kind]["attempts"] == min(history[k]["attempts"] for k in eligible) else -1
            feedback.append((prior_signal, reward))
            decisions.append({"round": r, "slot": slot, "job_id": job, "kind": kind, "raw_action": decision["raw_action"],
                              "features_sha256": obs.sha(obs.canonical(prior_signal)), "adapter": active, "quality": [earned, possible]})
        rest, compact = events[cursor:cursor + 2]
        cursor += 2
        summary = compact["last_compaction"]
        for kind in KINDS:
            for field in history[kind]:
                history[kind][field] += delta[kind][field]
        require(rest["round"] == compact["round"] == summary["round"] == r and rest["raw_count"] == summary["before"] == cadence and
                compact["raw_count"] == summary["after"] == 0 and compact["compacted_count"] == r * cadence and
                rest["quiet_until_ns"] - rest["quiet_started_ns"] == quiet_ms * 1_000_000 and
                rest["quiet_started_ns"] <= rest["time_ns"] and compact["time_ns"] >= rest["quiet_until_ns"] and
                quiet_ms <= summary["elapsed_ms"] <= (compact["time_ns"] - rest["quiet_started_ns"]) // 1_000_000 + 1 and
                summary["history"] == delta and compact["history"] == history, "incorrect source episodes, timing or aggregate")
        windows.append({"round": r, "source_actions": cadence, "remaining_episodes": compact["raw_count"],
                        "quiet_ms": summary["elapsed_ms"], "since_previous_window_or_start_ms":
                        round((compact["monotonic_ns"] - previous_time) / 1_000_000, 3)})
        previous_time = compact["monotonic_ns"]
        if mode == "adaptive":
            update = events[cursor]
            cursor += 1
            require(update["round"] == r, "out-of-order candidate")
            active, scores, row = update_lineage(update, active, scores, feedback, features(history, eligible), policy)
            updates.append(row)
    imperfect = sum(v["attempts"] - v["successes"] for v in history.values())
    require(finish["phase"] == "done" and finish["round"] == rounds and finish["adapter"] == active and
            finish["weight_mode"] == mode and finish["actions_this_invocation"] == COUNT and
            finish["recovered_actions"] == 0 and finish["imperfect_actions"] == finish["imperfect_this_invocation"] == imperfect and
            finish["raw_count"] == 0 and finish["history"] == history and finish["compacted_count"] == COUNT, "unfinished or inconsistent cycle")
    return {"decisions": decisions, "windows": windows, "updates": updates, "history": history, "final_adapter": active,
            "first_adapter": initial, "imperfect_actions": imperfect}


def read_wire(directory, plan):
    wire = load(directory / "wire.json")
    chats = []
    for n, item in enumerate(wire, 1):
        path = item["path"]
        require(path in ("/api/chat", "/api/show", "/api/tags") and item["method"] ==
                ("GET" if path == "/api/tags" else "POST"), "invalid model wire event")
        base = f"wire-{n:02d}-" + path.rsplit("/", 1)[1]
        require(item["request"] == base + ".request" and item["response"] == base + ".response.json", "unsafe or crossed wire file")
        if path == "/api/chat":
            chats.append(((directory / item["request"]).read_bytes(), (directory / item["response"]).read_bytes()))
    validate_wire(directory, wire, plan["model"], plan["model_digest"], obs.PRIVATE_CANARY)
    return chats


def recall_attempts(actions, chats, room, dbfile, chat_digest):
    from aios_room import learning
    recalls = []
    with ro(dbfile) as db:
        grades = {row[0]: row[1:] for row in db.execute("SELECT job_id,model_digest,context,strategy,matched,possible,paired FROM room_job_scores")}
        pairs = {row[0]: row[1:] for row in db.execute("SELECT sample_id,model_digest,context,revision,direct,labeled FROM room_paired_scores WHERE origin='job'")}
    for action in actions:
        if action["kind"] != "recall":
            continue
        attempts = []
        for turn in action["turns"]:
            req, resp = chats[turn["turn"] - 1]
            request, response = json.loads(req), json.loads(resp)
            packet = json.loads(request["messages"][1]["content"])
            content = response["message"]["content"].strip()
            require(packet["question"] == learning.QUESTION and packet["room"] == room, "recall differs from the approved-context question")
            grade = learning.grade_answer(room, content, turn["strategy"])
            require(grade["matched"] == recall_score(content, room), "recall field graders disagree")
            attempts.append({"strategy": turn["strategy"], "matched": grade["matched"], "total": grade["total"],
                             "fields": grade["fields"], "request_sha256": obs.sha(req), "response_sha256": obs.sha(resp)})
        require(1 <= len(attempts) <= 2 and len({a["strategy"] for a in attempts}) == len(attempts), "invalid recall action attempts")
        best = max(a["matched"] for a in attempts)
        digest, context, chosen, matched, possible, paired = grades.pop(action["job_id"])
        require(digest == chat_digest and context == learning.RECALL_CONTEXT and matched == best == action["matched"] and
                possible == 5 and paired == int(len(attempts) == 2) and
                any(a["strategy"] == chosen and a["matched"] == best for a in attempts), "database recall score differs from raw answers")
        if paired:
            p = pairs.pop(action["job_id"])
            by = {a["strategy"]: a["matched"] for a in attempts}
            require(p == (chat_digest, context, room["revision"], by["direct"], by["labeled"]), "stored comparison differs from both turns")
        recalls.append({"job_id": action["job_id"], "first": attempts[0]["matched"], "best": best, "total": 5, "attempts": attempts})
    require(not grades and not pairs, "extra graded recalls without native actions")
    return recalls


def check_db(dbfile, run_id, mode, cadence, room, replay):
    with ro(dbfile) as db:
        db.row_factory = sqlite3.Row
        cycle, = [dict(row) for row in db.execute("SELECT * FROM room_cycles")]
        require(all(cycle[k] == v for k,v in {
            "run_id": run_id, "revision": room["revision"], "rounds": COUNT // cadence, "active_limit": cadence,
            "quiet_ms": cadence * 1000, "rest": 1, "phase": "done", "round": COUNT // cadence,
            "initial_adapter": replay["first_adapter"], "adapter": replay["final_adapter"], "weight_mode": mode,
            "weight_pending": None, "settled": 0, "feedback": None}.items()), "room cycle database differs from replay")
        summaries = {row["kind"]: {k: row[k] for k in ("attempts","successes","earned","possible")}
                     for row in db.execute("SELECT * FROM room_cycle_history WHERE run_id=?", (run_id,))}
        require(summaries == {k:v for k,v in replay["history"].items() if v["attempts"]}
                and db.execute("SELECT count(*) FROM room_cycle_episodes").fetchone()[0] == 0
                and db.execute("SELECT count(*) FROM room_cycle_lease").fetchone()[0] == 0,
                "room retained raw episodes or durable aggregate differs")
        stored = [tuple(row) for row in db.execute("SELECT run_id,round,parent,candidate,qualified FROM room_cycle_weights ORDER BY round")]
        require(stored == [(run_id, u["round"], u["parent"], u["candidate"], int(u["promoted"])) for u in replay["updates"]],
                "database weight lineage differs from training receipts")
        jobs = [tuple(row) for row in db.execute("SELECT job_id,kind,cycle_run FROM room_jobs ORDER BY rowid")]
        require(jobs == [(d["job_id"],d["kind"],run_id) for d in replay["decisions"]], "unexpected jobs or trial attribution")


def verify_arm(root, label, plan, seed, initial_gate, section):
    from chesi_cadence_probe import verify_probe
    tag = root / label
    metadata = load(tag / "arm.json")
    mode, count_str = label.split("-")
    cadence, initial = int(count_str), plan["initial_adapter"]
    run_id = metadata["run_id"]
    require(str(UUID(run_id)) == run_id, "bad run UUID")
    require(metadata["seed_sha256"] == seed["seed_sha256"] and metadata["initial_adapter"] == initial and
            metadata["weight_mode"] == mode and metadata["cadence"] == cadence and metadata["rounds"] == COUNT // cadence,
            "arm label/input/cadence crossed")
    initial_adapter_file(tag / "policy", initial)
    dbfile = tag / "room/room.sqlite3"
    room = project(dbfile)
    require(room == seed["room"], "final room is not the cloned approved room")
    eligible = [k for k in KINDS if k == "health" or k == "recall" and (room["identity"] or room["next_task"])
                or k == "brief" and room["next_task"]]
    require(metadata["eligible"] == eligible, "wrong eligibility in arm")
    process = load(tag / "process/process.json")
    argv = process["argv"]
    for flag, value in (("--run-id",run_id), ("--rounds",str(COUNT // cadence)), ("--active-steps",str(cadence)),
                        ("--rest-seconds",str(cadence)), ("--weights",mode), ("--memory","on"),
                        ("--adapter",initial), ("--model",plan["model"])):
        require(argv.count(flag) == 1 and argv[argv.index(flag) + 1] == value, f"process does not apply registered {flag}")
    for log in ("stdout", "stderr"):
        require(process[log] == obs.receipt(tag / "process", tag / "process" / (log + ".log")), "process stream hash differs")
    require(process["timeout"] is False and type(process["pid"]) is int and process["pid"] > 0 and process["elapsed_ns"] > 0,
            "controller did not finish")
    encoded_events = (tag / "events.jsonl").read_bytes()
    serial = tag / "kernel.serial.log"
    require(obs.PRIVATE_CANARY.encode() not in encoded_events + serial.read_bytes(), "private marker in public transcript")
    events = [json.loads(line) for line in encoded_events.splitlines()]
    chats = read_wire(tag / "model-wire", plan)
    jobs = [obs.read_job(dbfile, e["job_id"], room) for e in events if e["event"] == "action"]
    actions = obs.audit_actions(serial, jobs, chats, room, plan["model"], section)
    require(metadata["actions"] == actions, "preliminary action summary differs from physical actions")
    recalls = recall_attempts(actions, chats, room, dbfile, plan["model_digest"])
    replay = replay_windows(events=events,actions=actions,arm=label,run_id=run_id,revision=room["revision"],initial=initial,
                            initial_gate=initial_gate,policy=tag / "policy",eligible=eligible,quiet_ms=cadence*1000)
    check_db(dbfile, run_id, mode, cadence, room, replay)
    require(metadata["durable"] == obs.durable_snapshot(dbfile, run_id), "archived final snapshot differs from SQLite")
    require(process["exit_code"] == (2 if replay["imperfect_actions"] else 0), "controller exit differs from episode quality")
    probe = verify_probe(tag / "probe",room,model=plan["model"],model_digest=plan["model_digest"],private_canary=obs.PRIVATE_CANARY)
    require(probe["db_before_sha256"] == obs.file_digest(dbfile), "detached probe does not match final database")
    sequence = [r["kind"] for r in replay["decisions"]]
    switches = sum(a != b for a,b in zip(sequence,sequence[1:]))
    first = sum(a["first"] for a in recalls)
    best = sum(a["best"] for a in recalls)
    return {**replay, "run_id":run_id,"pid":process["pid"],"sequence":sequence,"distinct_kinds":len(set(sequence)),
            "consecutive_repeats": COUNT - 1 - switches,"recall_opportunities":COUNT if "recall" in eligible else 0,
            "recall_actions":len(recalls),"recall_turns":sum(len(a["attempts"]) for a in recalls),
            "selected_first_fields":first,"selected_best_fields":best,"selected_possible_fields":5*len(recalls),
            "selected_recall_attempts":recalls, "probe":probe,"native_turns":len(chats),
            "native_serial_sha256":obs.file_digest(serial),"room_db_sha256":obs.file_digest(dbfile),
            "events_sha256":obs.sha(encoded_events),"controller_seconds":round(process["elapsed_ns"]/1e9,3)}


def comparison(left, right):
    return {"left": left["sequence"], "right": right["sequence"], "different_slots":
            [i for i,(a,b) in enumerate(zip(left["sequence"],right["sequence"]), 1) if a != b],
            "left_probe": left["probe"]["matched"], "right_probe": right["probe"]["matched"],
            "right_minus_left_probe_fields": right["probe"]["matched"] - left["probe"]["matched"]}


def check_matched_probes(arms):
    require(len(arms) == len(ARMS) and len({a["probe"]["request_sha256"] for a in arms.values()}) == 1
            and all(a["probe"]["generations"] == 1 and a["probe"]["strategy"] == "direct" for a in arms.values()),
            "detached probes were not matched one-shot requests")


def verify_trial(root):
    import observe_chesi_cadence as protocol
    from datetime import datetime
    root = Path(root)
    plan = load(root / "plan.json")
    require(obs.sha(obs.canonical(plan)) == protocol.FREEZE_SHA256 and plan == protocol.plan(),
            "trial differs from the predeclared design")
    assets = load(root / "assets.json")
    section = (root / "kernel-text.bin").read_bytes()
    require(section and len(section) == assets["kernel_text_bytes"] and obs.sha(section) == assets["kernel_text_sha256"]
            and all(re.fullmatch(r"[0-9a-f]{64}", assets[k]) for k in ("iso_sha256", "elf_sha256", "observer_sha256")),
            "unbound native kernel section or assets")
    elf = obs.ROOT / "kernel/build/aios-kernel.bin"
    iso = obs.ROOT / "kernel/build/aios-kernel.iso"
    current_elf = elf.is_file() and obs.file_digest(elf) == assets["elf_sha256"]
    current_iso = iso.is_file() and obs.file_digest(iso) == assets["iso_sha256"]
    if current_elf:
        require(obs.text_section(elf.read_bytes()) == section, "archived code region differs from original ELF")
    qualification_file = root / "training-receipt.json"
    qualification = obs.qualified_training(qualification_file, plan["initial_adapter"], wm.BASE_SHA)
    require(qualification["manifest_sha256"] == assets["qualification_sha256"], "initial qualification receipt differs from assets")
    seed = load(root / "seed.json")
    seeded = root / "seed/room.sqlite3"
    require(seed["seed_sha256"] == obs.file_digest(seeded) and project(seeded) == seed["room"], "initial owner seed changed")
    scenario = plan["scenario"]
    room = seed["room"]
    require(room["identity"] == {"name":scenario["name"],"reason":scenario["reason"],"source":scenario["identity_source"]}
            and room["next_task"] == {"text":scenario["task"],"source":scenario["task_source"]} and room["revision"] == 1,
            "seed projection differs from registered synthetic room")
    with ro(seeded) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        require(not {"room_jobs","room_cycles","room_job_scores","room_cycle_history"} & tables and
                db.execute("SELECT private_memo FROM room").fetchone() == (obs.PRIVATE_CANARY,), "seed was already exercised")
    inventory = load(root / "models.json")["models"]
    require([(m["name"],m["digest"]) for m in inventory] == [(plan["model"],plan["model_digest"])],
            "answer model was not the single isolated registered model")
    previous_end = None
    arms = {}
    seen_runs = set()
    for arm_plan in plan["arms"]:
        label = arm_plan["label"]
        tag = root / label
        initial = load(tag / "initial.json")
        require(initial == {**arm_plan, "run_id": initial["run_id"], "seed_sha256": seed["seed_sha256"],
                "initial_adapter": plan["initial_adapter"], "eligible": plan["eligibility"],
                "initial_policy_files": [plan["initial_adapter"] + ".safetensors"]} and
                obs.file_digest(tag / "initial-room.sqlite3") == seed["seed_sha256"] and initial["run_id"] not in seen_runs,
                "missing identical cold room/policy or reused controller run")
        seen_runs.add(initial["run_id"])
        arm = verify_arm(root,label,plan,seed,qualification["gate"]["candidate"],section)
        m = load(tag / "arm.json")
        require(all(m[key] == v for key,v in initial.items()) and arm["run_id"] == initial["run_id"] and
                m["process_pid"] == arm["pid"] and m["selected_sequence"] == arm["sequence"] and
                m["probe"] == arm["probe"] and m["model_calls"] == arm["native_turns"], "crossed trial controller receipts")
        expected_files = {plan["initial_adapter"]} | {u["candidate"] for u in arm["updates"]}
        require({p.stem for p in (tag / "policy").glob("*.safetensors")} == expected_files, "unexplained policy checkpoints")
        proc = load(tag / "process/process.json")
        started, finished = datetime.fromisoformat(proc["started_utc"]), datetime.fromisoformat(proc["finished_utc"])
        require(started <= finished and (previous_end is None or previous_end <= started), "arms were reordered or overlap")
        previous_end = finished
        arms[label] = arm
    check_matched_probes(arms)
    pairs = [("fixed-1","fixed-3"),("adaptive-1","adaptive-3"),("fixed-1","adaptive-1"),("fixed-3","adaptive-3")]
    return {"integrity":"PASS","schema":"chesi-cadence-replay-v1","plan_sha256":protocol.FREEZE_SHA256,
            "actions":sum(len(a["decisions"]) for a in arms.values()),"detached_probes":len(arms),
            "initial_adapter":plan["initial_adapter"],"selector_base_sha256":wm.BASE_SHA,
            "answer_model_digest":plan["model_digest"],"room_seed_sha256":seed["seed_sha256"],
            "native_assets":{"archived_code_sha256":assets["kernel_text_sha256"],"current_elf_matches":current_elf,
                             "current_iso_matches":current_iso},
            "arms":arms,"comparisons":{a+"_vs_"+b:comparison(arms[a],arms[b]) for a,b in pairs},
            "limits":plan["limitations"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--output", type=Path, help="optional new JSON replay; never overwrites an existing receipt")
    args = parser.parse_args()
    try:
        report = verify_trial(args.trial)
        if args.output:
            with args.output.open("x",encoding="utf-8") as stream:
                json.dump(report,stream,ensure_ascii=False,indent=2,allow_nan=False)
                stream.write("\n")
    except (OSError, ValueError, KeyError, IndexError, TypeError, sqlite3.Error) as exc:
        print(json.dumps({"integrity":"FAIL","error":str(exc)},ensure_ascii=False))
        return 1
    print(f"PASS | 실제 행동 {report['actions']}건 | 종료 후 분리한 복원 질문 {report['detached_probes']}건")
    for label, arm in report["arms"].items():
        print(f"{label}: {' → '.join(arm['sequence'])} | 정리 {len(arm['windows'])}회 | "
              f"채택 {sum(u['promoted'] for u in arm['updates'])}/{len(arm['updates'])} | "
              f"선택된 복원의 첫 답 {arm['selected_first_fields']}/{arm['selected_possible_fields']} | "
              f"종료 후 공통 질문 {arm['probe']['matched']}/{arm['probe']['total']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
