"""Cross frozen selector weights with periodic memory consolidation on synthetic rooms.

The experiment reproduces owner command-line sessions in separate processes.
Action quality is judged from the executed workload, independently of policy scores.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
import zlib

from verify_chesi_autonomy import ROOT, observe, read_model, recall_score, receipt, require, sha, validate_wire
from verify_chesi_native import native_text, save

sys.path.insert(0, str(ROOT / "hosted/linux"))
from aios_room.store import RoomStore
from lib.boot_verdict import evaluate_normal_boot
from lib.chesi_auto import STATUS, fields, text_section, verified_status
from lib.kernel_lane import required_smoke_patterns


@dataclass(frozen=True)
class Scenario:
    key: str
    name: str
    reason: str
    identity_source: str
    task: str | None
    task_source: str | None

    @property
    def eligible(self):
        return ("health", "recall", "brief") if self.task else ("health", "recall")


# Evaluation-only. Neither these rooms nor their evaluation outcomes are input to training.
SCENARIOS = (
    Scenario("print-room", "보늬", "손으로 만든 판본의 순서를 기억하려고", "활판 공방의 연보라 수첩",
             "교정지 세 장의 페이지 번호를 대조하고 표시 위치를 정한다", "접힌 교정표 뒷면"),
    Scenario("empty-agenda", "이내", "빈 방에 남은 종소리의 간격을 적어 두려고", "저녁 종지기의 인계표",
             None, None),
)
ARMS = (("base", "off"), ("base", "on"), ("fixed", "off"), ("fixed", "on"))
ACTION_KINDS = ("health", "recall", "brief")
ROUNDS = 3
ACTIVE_STEPS = 1
REST_SECONDS = 1
FREEZE_SHA256 = "768ed7b495a7631471d3c52f778fd29f22bb8d8f73aad7e37312228187e7de73"
PRIVATE_CANARY = "SYNTHETIC-PRIVATE-CYCLE-OBSERVER-718c"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def utc():
    return datetime.now(timezone.utc).isoformat()


def make_plan():
    return {"schema": "chesi-cycle-observation-v1", "rounds": ROUNDS, "active_steps": ACTIVE_STEPS,
            "rest_seconds": REST_SECONDS, "arms": ARMS, "scenarios": [asdict(s) for s in SCENARIOS],
            "restart_after_actions": 1, "clock": "elapsed host time includes process startup and model/guest IO",
            "metrics": ["selected_sequence", "executed_sequence", "completed_receipts", "distinct_executed_kinds",
                        "consecutive_repeats", "recall_fields_matched", "recall_fields_total", "elapsed_seconds"],
            "comparison": "within-scenario only; unchanged action choices and adverse effects are retained"}


def create_seed(path, scenario):
    store = RoomStore(path)
    room = store.initialize(name=scenario.name, reason=scenario.reason, identity_source=scenario.identity_source,
                            next_task=scenario.task, task_source=scenario.task_source,
                            private_memo=PRIVATE_CANARY,
                            request_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "chesi-eval/" + scenario.key)))
    return store.path, room


def clone_room(source, directory):
    directory.mkdir(mode=0o700)
    target = directory / "room.sqlite3"
    shutil.copy2(source, target)
    require(sha(target.read_bytes()) == sha(source.read_bytes()), "room clone differs from the reference seed")
    return RoomStore(directory)


def run_cli(argv, directory, timeout=420, *, accepted_exit_codes=(0,)):
    """Preserve raw stdout/stderr, actual process identity, elapsed time and exit status."""
    directory.mkdir(parents=True, exist_ok=False)
    started, before = utc(), time.monotonic_ns()
    stdout, stderr = directory / "stdout.log", directory / "stderr.log"
    with stdout.open("xb") as out, stderr.open("xb") as err:
        process = subprocess.Popen([str(x) for x in argv], cwd=ROOT, stdout=out, stderr=err,
                                   start_new_session=os.name != "nt",
                                   stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                                                                   "PYTHONIOENCODING": "utf-8"})
        timed_out = False
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, timeout=15)
            else:
                os.killpg(process.pid, signal.SIGKILL)
            code = process.wait(timeout=15)
    outcome = {"argv": [str(x) for x in argv], "pid": process.pid, "started_utc": started,
               "finished_utc": utc(), "elapsed_ns": time.monotonic_ns() - before, "exit_code": code,
               "timeout": timed_out, "stdout": receipt(directory, stdout), "stderr": receipt(directory, stderr)}
    save(directory / "process.json", outcome)
    require(not timed_out and code in accepted_exit_codes,
            f"cycle process exited {code}, timeout={timed_out}: {directory}")
    return outcome


def contrasts(arms):
    """Paired treatment contrasts. No assertion depends on a positive effect."""
    require(set(arms) == {f"{weight}-{memory}" for weight, memory in ARMS}, "incomplete factorial matrix")
    pairs = {"weights_memory_off": ("base-off", "fixed-off"), "weights_memory_on": ("base-on", "fixed-on"),
             "rest_base_weights": ("base-off", "base-on"), "rest_fixed_weights": ("fixed-off", "fixed-on")}
    results = {}
    for name, (before, after) in pairs.items():
        a, b = arms[before], arms[after]
        selected_a, selected_b = a["selected_sequence"], b["selected_sequence"]
        require(len(selected_a) == len(selected_b) == ROUNDS * ACTIVE_STEPS, "incomparable decision counts")
        results[name] = {"from": before, "to": after,
                         "changed_decisions": [i + 1 for i, (x, y) in enumerate(zip(selected_a, selected_b)) if x != y],
                         "completed_receipt_delta": b["completed_receipts"] - a["completed_receipts"],
                         "distinct_kind_delta": b["distinct_executed_kinds"] - a["distinct_executed_kinds"],
                         "consecutive_repeat_delta": b["consecutive_repeats"] - a["consecutive_repeats"]}
    return results


def matched_logits(arms):
    """Compare weights only on byte-identical selector inputs observed in both arms."""
    states = {}
    for label, arm in arms.items():
        weight = label.split("-")[0]
        for row in arm["decisions"]:
            by_weight = states.setdefault(row["feature_sha256"], {})
            by_weight.setdefault(weight, []).append({"arm": label, "round": row["round"], "chosen": row["action"],
                                                    "logits": row["logits"]})
    comparison = []
    for signature, weights in states.items():
        if set(weights) != {"base", "fixed"}:
            continue
        first = {k: rows[0] for k, rows in weights.items()}
        repeat_choices = {k: sorted({row["chosen"] for row in rows}) for k, rows in weights.items()}
        comparison.append({"feature_sha256": signature, "observations": weights,
                           "within_weight_choices": repeat_choices,
                           "weight_changed_choice_on_first_pair": first["base"]["chosen"] != first["fixed"]["chosen"],
                           "max_absolute_logit_shift_on_first_pair":
                               max(abs(first["base"]["logits"][k] - first["fixed"]["logits"][k]) for k in ACTION_KINDS)})
    require(comparison, "no identical selector input observed under both weight treatments")
    return comparison


def empty_history():
    return {kind: {"attempts": 0, "successes": 0} for kind in ACTION_KINDS}


def check_decision(features, logits, raw, chosen, eligible, prior):
    require(canonical(features) == canonical({"eligible": list(eligible), "history": prior}),
            "selector did not receive expected memory")
    require(set(logits) == set(ACTION_KINDS) and
            all(type(n) in (int, float) and math.isfinite(n) for n in logits.values()), "invalid selector logits")
    require(raw == max(ACTION_KINDS, key=logits.get) and chosen == max(eligible, key=logits.get),
            "selector choice differs from the recorded action-token logits or eligibility mask")


def read_job(path, job_id, room):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT job_id,kind,revision,state,reason,attempts,result FROM room_jobs WHERE job_id=?",
                         (job_id,)).fetchone()
        require(row is not None and row["revision"] == room["revision"], "action lacks a matching room job")
        paired = db.execute("SELECT 1 FROM room_paired_scores WHERE origin='job' AND sample_id=?", (job_id,)).fetchone()
        return {**dict(row), "result": json.loads(row["result"]) if row["result"] else None,
                "model_turns": 1 + bool(paired) if row["kind"] == "recall" else int(row["kind"] == "brief")}


def audit_actions(path, jobs, chats, room, model_name, native_section):
    """Consume the serial and HTTP traces in order against independently read job results."""
    transcript = path.read_text(encoding="utf-8")
    verdict = evaluate_normal_boot(transcript, required_smoke_patterns("minimal", "default"))
    require(verdict["passed"], "strict boot verdict rejected serial: " + str(verdict.get("failures")))
    lines = transcript.splitlines()
    boot, reboot = "[SHELL] Interactive shell started", "[SHELL] reboot requested"
    home = [line for line in lines if line.startswith("[STATE] chesi home=")]
    require(lines.count(boot) == lines.count(reboot) == len(home) == 1 and
            lines.index(boot) < lines.index(home[0]) < lines.index(reboot) and
            "scope=boot cell=1 node=101 node_kind=AI_SERVICE present=1 source_bound=1 " in home[0],
            "non-unique native boot, binding, or exit")
    cursor = lines.index(home[0]) + 1
    turns = 0
    health_runs = 0
    rows = []
    for job in jobs:
        kind, result = job["kind"], job["result"]
        require(job["state"] == "completed" and result is not None, "no verifiable completion for action")
        row = {"kind": kind, "job_id": job["job_id"], "state": job["state"], "result_sha256": sha(canonical(result))}
        if kind == "health":
            health_runs += 1
            begin = lines.index(f"[CHESI] auto started run={health_runs}", cursor)
            done = next((i for i in range(begin + 1, len(lines)) if lines[i].startswith("[CHESI] auto state=done ")), None)
            require(done is not None, "missing native integrity completion")
            status = fields(lines[done], "[CHESI] auto ", STATUS)
            verified_status(status, len(native_section), zlib.crc32(native_section), health_runs, "done", "verified")
            require(result == {"schema": "room-health-v1", "checks": 2, "passed": 2,
                               "bytes": status["bytes"], "crc32": status["crc1"], "steps": status["steps"],
                               "initial_chunk": status["initial_chunk"], "learned_chunk": status["learned_chunk"]},
                    "host result differs from native audit or independent ELF bytes")
            row.update(bytes=status["bytes"], crc32=status["crc1"], kernel_steps=status["steps"], quality=[2, 2])
            cursor = done + 1
        else:
            strategy_scores, joined = [], []
            for _ in range(job["model_turns"]):
                require(turns < len(chats), "missing model turn for queued job")
                raw_request, raw_response = chats[turns]
                request, response = json.loads(raw_request), json.loads(raw_response)
                packet = json.loads(request["messages"][1]["content"])
                brief = "task" in packet
                require(brief == (kind == "brief"), "inference type differs from action")
                require(request["model"] == response["model"] == model_name and response["done"] is True
                        and response["done_reason"] == "stop" and response["message"]["role"] == "assistant",
                        "model response is incomplete or belongs to a different model")
                answer = response["message"]["content"].strip()
                if brief:
                    task = room["next_task"]
                    require(task and set(packet) == {"task", "source", "request"} and
                            (packet["task"], packet["source"]) == (task["text"], task["source"]),
                            "brief wire input is not the approved task")
                    basis = {k: room[k] for k in ("room_id", "persona_id", "revision", "next_task")}
                    require(result == {"schema": "room-brief-v1", "source": task["source"],
                                       "task_sha256": sha(canonical(basis)), "steps": json.loads(answer)["steps"]},
                            "persisted brief/owner source does not match the model wire answer")
                    question, strategy = packet["request"], "brief"
                else:
                    require(packet["room"] == room and packet["native"]["turn"] == turns + 1,
                            "recall did not use the current room and native turn")
                    strategy_scores.append(recall_score(answer, room))
                    question = packet["question"]
                    strategy = "labeled" if "format" in request else "direct"
                turns += 1
                markers = ["aios# chesi ask " + native_text(question), f"[CHESI] request id={turns} cell=1 node=101",
                           f"aios# chesi reply {turns} " + native_text(answer),
                           f"[CHESI] answer id={turns} text=" + native_text(answer)]
                for marker in markers:
                    cursor = lines.index(marker, cursor) + 1
                joined.append({"turn": turns, "strategy": strategy, "request_sha256": sha(raw_request),
                               "response_sha256": sha(raw_response), "answer_sha256": sha(answer.encode())})
            require(joined, "action has no independent inference or native turn")
            row["turns"] = joined
            if kind == "recall":
                require(result == {"schema": "room-recall-v1", "matched": max(strategy_scores), "total": 5},
                        "recall stored field score differs from independent owner-field grade")
                row.update(matched=max(strategy_scores), total=5, quality=[max(strategy_scores), 5])
            else:
                row["quality"] = [1, 1]
        rows.append(row)
    require(turns == len(chats) == sum(line.startswith("[CHESI] answer ") for line in lines) ==
            sum(line.startswith("[CHESI] request ") for line in lines) and cursor <= lines.index(reboot)
            and health_runs == sum(line.startswith("[CHESI] auto started ") for line in lines) ==
            sum(line.startswith("[CHESI] auto state=done ") for line in lines), "unmatched kernel or model activity")
    return rows


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def qualified_training(path, adapter, base):
    manifest = json.loads(path.read_bytes())
    require(manifest["qualified"] is True and manifest["base_sha256"] == base and manifest["candidate"] == adapter and
            type(manifest["changed_tensors"]) is int and manifest["changed_tensors"] > 0 and
            math.isfinite(manifest["tensor_delta_l2"]) and manifest["tensor_delta_l2"] > 0 and
            type(manifest["trainable_parameters"]) is int and manifest["trainable_parameters"] > 0,
            "adapter has no matching accepted weight-update receipt")
    before, after = (manifest["gate"][key] for key in ("parent", "candidate"))
    for scores in (before, after):
        require(type(scores["count"]) is int and scores["count"] > 0 and set(scores["by_kind"]) == set(ACTION_KINDS)
                and all(type(n) is int and 0 <= n <= scores["count"] for n in scores["by_kind"].values())
                and sum(scores["by_kind"].values()) == scores["correct"] <= scores["count"]
                and 0 <= scores["raw_ineligible"] <= scores["count"], "impossible qualification counts")
    require(after["count"] == before["count"] and after["correct"] > before["correct"] and
            after["raw_ineligible"] <= before["raw_ineligible"] and
            all(after["by_kind"][k] >= before["by_kind"][k] for k in ACTION_KINDS),
            "reported improvement violates the registered per-action qualification gate")
    keys = ("candidate", "parent", "changed_tensors", "trainable_parameters", "tensor_delta_l2", "training_rows",
            "steps", "seed", "gate", "test", "runtime")
    return {"manifest_sha256": file_digest(path), **{k: manifest[k] for k in keys if k in manifest}}


def durable_snapshot(database, run_id):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT phase,round,revision,adapter FROM room_cycles WHERE run_id=?", (run_id,)).fetchone()
        require(row is not None, "controller exited without a durable cycle")
        history = db.execute("SELECT kind,attempts,successes,earned,possible FROM room_cycle_history WHERE run_id=?",
                             (run_id,)).fetchall()
        episodes = db.execute("SELECT slot,kind,outcome,earned,possible FROM room_cycle_episodes WHERE run_id=? ORDER BY slot",
                              (run_id,)).fetchall()
        return {**dict(row), "episodes": [dict(e) for e in episodes], "history": [dict(r) for r in history]}


def command(args, store, run_id, weight, memory, directory, local_port, first):
    values = [sys.executable, "-B", "-X", "utf8", ROOT / "hosted/linux/aios-console.py", "chesi",
              "--room-dir", store.root, "work", "cycle", "--run-id", run_id, "--rounds", str(ROUNDS),
              "--active-steps", str(ACTIVE_STEPS), "--rest-seconds", str(REST_SECONDS),
              "--memory", memory, "--weights", weight, "--policy-base", args.policy_base,
              "--policy-dir", args.policy_dir, "--policy-python", args.policy_python, "--device", args.device,
              "--model", args.model, "--port", str(local_port), "--iso", args.iso, "--qemu", args.qemu,
              "--serial-log", directory / "kernel.serial.log", "--events", directory / "events.jsonl"]
    if weight == "fixed":
        values.extend(["--adapter", args.adapter])
    if first:
        values.extend(["--max-actions", "1"])
    return values


def segment(args, store, room, run_id, weight, memory, directory, first, chat_digest, native_section):
    directory.mkdir()
    wire_dir = directory / "model-wire"
    wire_dir.mkdir()
    with observe(args.port, wire_dir) as (port, chats, wire):
        cmd = command(args, store, run_id, weight, memory, directory, port, first)
        proc = run_cli(cmd, directory / "process")
    validate_wire(wire_dir, wire, args.model, chat_digest, PRIVATE_CANARY)
    event_path = directory / "events.jsonl"
    records = [json.loads(line) for line in event_path.read_bytes().splitlines()]
    require(records and PRIVATE_CANARY.encode() not in event_path.read_bytes(), "missing/private cycle trace")
    actions = [record for record in records if record["event"] == "action"]
    jobs = [read_job(store.path, event["job_id"], room) for event in actions]
    serial = directory / "kernel.serial.log"
    require(PRIVATE_CANARY.encode() not in serial.read_bytes(), "private memo appeared in guest serial")
    native = audit_actions(serial, jobs, chats, room, args.model, native_section)
    return {"process": proc, "events": records, "actions": native, "serial": receipt(directory, serial),
            "durable": durable_snapshot(store.path, run_id),
            "event_log": receipt(directory, event_path), "model_chats": len(chats)}


def assess(parts, scenario, run_id, memory, base_digest, adapter):
    decisions = []
    receipts = []
    compactions = []
    aggregate = {kind: {"attempts": 0, "successes": 0, "earned": 0, "possible": 0} for kind in ACTION_KINDS}
    pending = {}
    rest_events = {}
    prior_finish = None
    for part in parts:
        events = part["events"]
        require(events[0]["event"] == "start" and events[-1]["event"] == "finish" and
                all(e["run_id"] == run_id and e["revision"] == 1 for e in events), "foreign/missing run events")
        if prior_finish:
            require(all(events[0][k] == prior_finish[k] for k in ("phase", "round")), "restart lost the durable phase")
        prior_finish = events[-1]
        actual = iter(part["actions"])
        last_ns = 0
        decision = None
        for e in events:
            tag = e["event"]
            require(type(e["monotonic_ns"]) is int and e["monotonic_ns"] >= last_ns and
                    type(e["time_ns"]) is int and e["time_ns"] > 0, "invalid event clock")
            last_ns = e["monotonic_ns"]
            if tag == "decision":
                require(decision is None and not pending and (e["round"], e["slot"]) == (len(decisions) + 1, 1),
                        "missing, reordered or unrelated policy slot")
                require(e["base_sha256"] == base_digest and e["adapter"] == adapter, "wrong inference checkpoint")
                prior = {k: {f: aggregate[k][f] for f in ("attempts", "successes")} for k in ACTION_KINDS}
                check_decision(e["features"], e["logits"], e["raw_action"], e["action"], scenario.eligible, prior)
                decision = e
                decisions.append({**e, "feature_sha256": sha(canonical(e["features"]))})
            elif tag == "action":
                result = next(actual, None)
                require(result is not None and decision is not None and
                        e["job_id"] == decision["job_id"] == result["job_id"] and
                        e["kind"] == decision["action"] == result["kind"] and e["round"] == decision["round"] and
                        e["slot"] == decision["slot"] and e["state"] == result["state"] and
                        e["result_sha256"] == result["result_sha256"] and e["quality"] == result["quality"],
                        "action is not joined to the actual job, model/guest result and decision")
                receipts.append({**result, "elapsed_ns": e["monotonic_ns"] - decision["monotonic_ns"]})
                if memory == "on":
                    pending[e["round"]] = result
                decision = None
            elif tag == "rest":
                require(e["round"] in pending and e["raw_count"] == 1 and
                        e["quiet_until_ns"] - e["quiet_started_ns"] == REST_SECONDS * 10**9,
                        "rest does not cover the settled episode and requested duration")
                rest_events[e["round"]] = e
            elif tag == "consolidated":
                r = e["round"]
                require(r in pending and r in rest_events, "compaction lacks a preceding rest and episode")
                result = pending.pop(r)
                earned, possible = result["quality"]
                delta = {k: {"attempts": 0, "successes": 0, "earned": 0, "possible": 0} for k in ACTION_KINDS}
                delta[result["kind"]].update(attempts=1, successes=int(earned == possible), earned=earned, possible=possible)
                for field, value in delta[result["kind"]].items():
                    aggregate[result["kind"]][field] += value
                compact = e["last_compaction"]
                require(compact["round"] == r and compact["before"] == 1 and compact["after"] == 0 and
                        compact["elapsed_ms"] >= REST_SECONDS * 1000 and e["time_ns"] >= rest_events[r]["quiet_until_ns"]
                        and compact["history"] == delta and e["history"] == aggregate and e["raw_count"] == 0
                        and e["compacted_count"] == r, "summary differs from the original executed episode")
                compactions.append(e)
            else:
                require(tag in ("start", "finish"), "unexpected terminal, training or job failure event " + tag)
        persisted = part["durable"]
        durable_aggregate = {r["kind"]: {k: r[k] for k in ("attempts", "successes", "earned", "possible")}
                             for r in persisted["history"]}
        require(decision is None and next(actual, None) is None and
                persisted["phase"] == prior_finish["phase"] and persisted["round"] == prior_finish["round"] and
                prior_finish["history"] == aggregate and durable_aggregate == {k:v for k,v in aggregate.items() if v["attempts"]}
                and prior_finish["raw_count"] == len(persisted["episodes"]) == len(pending), "durable state and journal differ")
        if pending:
            episode, = persisted["episodes"]
            traced, = pending.values()
            require(episode["kind"] == traced["kind"] and [episode["earned"], episode["possible"]] == traced["quality"],
                    "pending episode does not survive process termination")
    require(len(parts[0]["actions"]) == 1 and len(decisions) == ROUNDS * ACTIVE_STEPS and
            len({r["job_id"] for r in receipts}) == len(receipts), "cold/resumed jobs are incomplete or duplicated")
    require(prior_finish["phase"] == "done" and len(compactions) == (ROUNDS if memory == "on" else 0),
            "unfinished run or missing/unexpected memory compaction")
    executed = [r["kind"] for r in receipts]
    return {"selected_sequence": [d["action"] for d in decisions], "executed_sequence": executed,
            "distinct_executed_kinds": len(set(executed)), "completed_receipts": len(receipts),
            "consecutive_repeats": sum(a == b for a, b in zip(executed, executed[1:])),
            "recall_fields_matched": sum(r.get("matched", 0) for r in receipts),
            "recall_fields_total": sum(r.get("total", 0) for r in receipts),
            "elapsed_seconds": sum(p["process"]["elapsed_ns"] for p in parts) / 1e9,
            "processes": [p["process"] for p in parts], "decisions": decisions, "actions": receipts,
            "compactions": compactions, "model_chats": sum(p["model_chats"] for p in parts)}


def observe_arm(args, arm, room_dir, scenario, seed, room, weight, memory, base_digest, chat_digest, native_section):
    arm.mkdir()
    store = clone_room(seed, room_dir)
    run_id = str(uuid.uuid5(uuid.UUID(room["room_id"]), "crossed-holdout"))
    parts = []
    for i, phase in enumerate(("cold", "resume")):
        part = segment(args, store, room, run_id, weight, memory, arm / phase, i == 0, chat_digest, native_section)
        parts.append(part)
        save(arm / phase / "observation.json", part)
    result = assess(parts, scenario, run_id, memory, base_digest, args.adapter if weight == "fixed" else None)
    return {"integrity": "PASS", **result}


def write_timeline(out, report):
    """Flatten verified receipts for an owner who wants to inspect each observed decision."""
    with (out / "timeline.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        columns = ("scenario", "weights", "memory", "round", "slot", "process_pid", "decision_utc", "features_sha256",
                   "prior_attempts", "prior_successes", "raw_top_action", "selected", "executed", "earned", "possible",
                   "duration_ms", "rest_elapsed_ms", "job_id", "result_sha256")
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for case, data in report["scenarios"].items():
            for label, arm in data["arms"].items():
                if arm.get("integrity") != "PASS":
                    continue
                weight, memory = label.split("-")
                compact = {e["round"]: e["last_compaction"] for e in arm["compactions"]}
                for i, (decision, action) in enumerate(zip(arm["decisions"], arm["actions"])):
                    history = decision["features"]["history"]
                    counts = lambda field: ",".join(k + "=" + str(history[k][field]) for k in ACTION_KINDS)
                    writer.writerow(dict(scenario=case, weights=weight, memory=memory, round=decision["round"],
                        slot=decision["slot"], process_pid=arm["processes"][int(i > 0)]["pid"],
                        decision_utc=datetime.fromtimestamp(decision["time_ns"] / 1e9, timezone.utc).isoformat(),
                        features_sha256=decision["feature_sha256"], prior_attempts=counts("attempts"),
                        prior_successes=counts("successes"), raw_top_action=decision["raw_action"],
                        selected=decision["action"], executed=action["kind"], earned=action["quality"][0],
                        possible=action["quality"][1], duration_ms=round(action["elapsed_ns"] / 1e6, 3),
                        rest_elapsed_ms=compact.get(decision["round"], {}).get("elapsed_ms"), job_id=action["job_id"],
                        result_sha256=action["result_sha256"]))


def share_observation(source, destination):
    """Export only synthetic behavior, timings and proof artifacts for the named chat model."""
    report = json.loads((source / "result.json").read_bytes())
    require(report["integrity"] == "PASS" and report["plan_sha256"] == FREEZE_SHA256 and
            set(report["scenarios"]) == {case.key for case in SCENARIOS} and
            sha(canonical(json.loads((source / "plan.json").read_bytes()))) == FREEZE_SHA256, "incomplete observation")
    destination.mkdir(parents=True, exist_ok=False)
    report.pop("retained_synthetic_rooms", None)
    for key, scenario in report["scenarios"].items():
        require(scenario["contrasts"] == contrasts(scenario["arms"]), "scenario comparison differs from action receipts")
        scenario["same_input_weight_comparisons"] = matched_logits(scenario["arms"])
        for label, arm in scenario["arms"].items():
            require(arm["integrity"] == "PASS", "unverified evidence cell")
            for process, phase in zip(arm["processes"], ("cold", "resume")):
                source_part = source / key / label / phase
                target_part = destination / key / label / phase
                target_part.mkdir(parents=True)
                # The local command contains absolute account paths. The selected
                # chat files contain only the synthetic owner scenario and model.
                process.pop("argv", None)
                save(target_part / "process.json", process)
                segment_data = json.loads((source_part / "observation.json").read_bytes())
                save(target_part / "durable-snapshot.json", segment_data["durable"])
                for name, handle in (("kernel.serial.log", "serial"), ("events.jsonl", "event_log")):
                    require(file_digest(source_part / name) == segment_data[handle]["sha256"], "raw journal changed")
                    shutil.copy2(source_part / name, target_part / name)
                wire = source_part / "model-wire"
                rows = []
                for exchange in json.loads((wire / "wire.json").read_bytes()):
                    row = {key: exchange[key] for key in ("method", "path", "status")}
                    for direction in ("request", "response"):
                        file = wire / exchange[direction]
                        row[direction + "_sha256"] = file_digest(file)
                        if exchange["path"] == "/api/chat":
                            require(PRIVATE_CANARY.encode() not in file.read_bytes(), "private marker in public model exchange")
                            shutil.copy2(file, target_part / file.name)
                            row[direction] = file.name
                    rows.append(row)
                save(target_part / "wire-receipts.json", rows)
    # The complete local inventory, Room databases, raw stderr and local launch paths
    # are intentionally outside this public copy.
    shutil.copy2(source / "plan.json", destination / "plan.json")
    write_timeline(destination, report)
    save(destination / "result.json", report)
    artifacts = [receipt(destination, p) for p in sorted(destination.rglob("*")) if p.is_file()]
    for item in artifacts:
        raw = (destination / item["file"]).read_bytes()
        require(PRIVATE_CANARY.encode() not in raw and b"\\Users\\" not in raw and b"/Users/" not in raw,
                "private canary or local account path in public summary")
    save(destination / "manifest.json", {"plan_sha256": report["plan_sha256"], "artifacts": artifacts})


def main(argv=None):
    from aios_room.native import find_qemu
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--public-out", type=Path, help="new directory for synthetic shareable receipts and comparison table")
    parser.add_argument("--rooms-dir", type=Path, help="new owner-private directory for retaining synthetic Room databases")
    parser.add_argument("--policy-base", type=Path, required=True)
    parser.add_argument("--policy-dir", type=Path, required=True)
    parser.add_argument("--policy-python", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--qualification", type=Path, help="accepted training receipt (default: policy-dir/qualification.json)")
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--iso", type=Path, default=ROOT / "kernel/build/aios-kernel.iso")
    parser.add_argument("--elf", type=Path, default=ROOT / "kernel/build/aios-kernel.bin")
    parser.add_argument("--qemu", type=Path)
    args = parser.parse_args(argv)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    plan = make_plan()
    require(sha(canonical(plan)) == FREEZE_SHA256, "behavior protocol differs from preregistration")
    save(out / "plan.json", plan)
    report = {"integrity": "INCOMPLETE", "started_utc": utc(), "plan_sha256": FREEZE_SHA256, "scenarios": {}}
    save(out / "result.json", report)
    resources = ExitStack()
    try:
        if args.rooms_dir is None:
            rooms = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="chesi-cycle-observer-")))
        else:
            rooms = args.rooms_dir.resolve()
            rooms.mkdir(parents=True, mode=0o700, exist_ok=False)
            report["retained_synthetic_rooms"] = str(rooms)
        require(re.fullmatch(r"[0-9a-f]{64}", args.adapter), "expected a frozen adapter SHA256")
        args.policy_base, args.policy_dir = args.policy_base.resolve(), args.policy_dir.resolve()
        args.iso, args.elf = args.iso.resolve(), args.elf.resolve()
        args.policy_python = args.policy_python.resolve(strict=True)
        args.qemu = (args.qemu or Path(find_qemu())).resolve(strict=True)
        adapter_path = args.policy_dir / (args.adapter + ".safetensors")
        require(file_digest(adapter_path) == args.adapter, "adapter bytes differ from selected digest")
        base_digest = file_digest(args.policy_base / "model.safetensors")
        qualification_path = args.qualification or (args.policy_dir / "qualification.json")
        qualification = qualified_training(qualification_path, args.adapter, base_digest)
        shutil.copy2(qualification_path, out / "training-receipt.json")
        native_section = text_section(args.elf.read_bytes())
        chat_digest = read_model(args.port, args.model, out)
        report.update(policy_base_sha256=base_digest, frozen_adapter_sha256=args.adapter, action_model=args.model,
                      selector_training=qualification,
                      action_model_sha256=chat_digest, selector_actions=ACTION_KINDS, selector_device=args.device,
                      execution_order="one product worker at a time; second scenario reverses treatment order",
                      iso_sha256=file_digest(args.iso), elf_sha256=file_digest(args.elf),
                      native_text_bytes=len(native_section), native_text_crc32=zlib.crc32(native_section),
                      observer_source_sha256=file_digest(Path(__file__)))
        incomplete = []
        for n, scenario in enumerate(SCENARIOS):
            folder = out / scenario.key
            folder.mkdir()
            scenario_rooms = rooms / scenario.key
            scenario_rooms.mkdir(mode=0o700)
            seed, room = create_seed(scenario_rooms / "seed", scenario)
            labels = {}
            case = report["scenarios"][scenario.key] = {"seed_sha256": file_digest(seed), "room": room, "arms": labels}
            for weight, memory in (ARMS if n % 2 == 0 else reversed(ARMS)):
                label = weight + "-" + memory
                arm = folder / label
                try:
                    labels[label] = observe_arm(args, arm, scenario_rooms / label, scenario, seed, room, weight, memory, base_digest,
                                                chat_digest, native_section)
                except (ValueError, OSError, KeyError, IndexError, TypeError, RuntimeError) as exc:
                    labels[label] = {"integrity": "INCOMPLETE", "error": f"{type(exc).__name__}: {exc}"}
                    incomplete.append(scenario.key + "/" + label)
                save(arm / "observation.json", labels[label])
                save(out / "result.json", report)
                print(scenario.key, label, labels[label].get("executed_sequence", labels[label].get("error")), flush=True)
            if all(item["integrity"] == "PASS" for item in labels.values()):
                case["contrasts"] = contrasts(labels)
                case["same_input_weight_comparisons"] = matched_logits(labels)
        require(file_digest(adapter_path) == args.adapter, "frozen artifact changed during experiment")
        require(not incomplete, "incomplete observed arms: " + ", ".join(incomplete))
        report["integrity"] = "PASS"
    except (ValueError, OSError, KeyError, IndexError, TypeError, RuntimeError) as exc:
        report.update(integrity="FAIL", error=f"{type(exc).__name__}: {exc}")
    finally:
        resources.close()
        report["finished_utc"] = utc()
        write_timeline(out, report)
        save(out / "result.json", report)
    print(json.dumps({k: report[k] for k in ("integrity", "error") if k in report}))
    if args.public_out and report["integrity"] == "PASS":
        share_observation(out, args.public_out.resolve())
    return int(report["integrity"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
