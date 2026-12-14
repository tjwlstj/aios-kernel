"""Observe the owner launcher learning from six real jobs in an isolated synthetic room."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

import observe_chesi_cycles as observer
from aios_room import weight_model


SCENARIO = observer.Scenario("bookmarks", "물결", "책갈피의 색을 기억하려고", "공방의 기록",
                             "책갈피 세 장의 색을 기록할 표를 준비한다", "작업 수첩")
PLAN = {"scenario": SCENARIO.key, "rounds": 3, "actions_per_round": 2, "rest_seconds": 1,
        "initial_adapter": None, "memory": "on", "weights": "adaptive", "restart_after_actions": 2}


def run_part(args, room, store, run_id, stage, model_digest, section):
    directory = args.out / stage
    directory.mkdir()
    wire_directory = directory / "model-wire"
    wire_directory.mkdir()
    serial, journal = directory / "serial.log", directory / "events.jsonl"
    if os.name == "nt":
        command = [observer.ROOT / "OPEN_CHESI_CYCLE.cmd"]
    else:
        command = [sys.executable, "-X", "utf8", "-B", observer.ROOT / "tools/hosted/open_chesi.py", "--cycle"]
    with observer.observe(args.port, wire_directory) as (port, chats, wire):
        command.extend(["--room-dir", store.root, "--run-id", run_id, "--model", args.model,
                        "--existing-port", str(port), "--serial-log", serial, "--events", journal,
                        "--policy-base", args.policy_base, "--policy-python", args.policy_python,
                        "--policy-dir", args.policy_dir, "--device", args.device])
        if stage == "cold":
            command.extend(["--rounds", "3", "--active-steps", "2", "--rest-seconds", "1",
                            "--weights", "adaptive", "--memory", "on", "--max-actions", "2"])
        process = observer.run_cli(command, directory / "process", timeout=1500, accepted_exit_codes=(0, 2))
    observer.validate_wire(wire_directory, wire, args.model, model_digest, observer.PRIVATE_CANARY)
    events = [json.loads(line) for line in journal.read_bytes().splitlines()]
    observer.require(events and events[-1]["event"] == "finish" and
                     process["exit_code"] == (2 if events[-1]["imperfect_actions"] else 0),
                     "launcher exit does not match the reported quality")
    for path in (journal, serial):
        observer.require(observer.PRIVATE_CANARY.encode() not in path.read_bytes(), "private memo exposed")
    jobs = [observer.read_job(store.path, e["job_id"], room) for e in events if e["event"] == "action"]
    actions = observer.audit_actions(serial, jobs, chats, room, args.model, section)
    part = {"events": events, "actions": actions, "pid": process["pid"], "chats": len(chats),
            "durable": observer.durable_snapshot(store.path, run_id)}
    observer.save(directory / "observed.json", part)
    return part


def assess(parts, run_id, artifacts):
    require = observer.require
    cold, resumed = parts
    require(cold["pid"] != resumed["pid"] and cold["durable"]["phase"] == "quiet"
            and len(cold["durable"]["episodes"]) == 2 and cold["durable"]["adapter"] is None
            and resumed["events"][0]["phase"] == "quiet", "pending actions did not cross process restart")
    history = observer.empty_history()
    active_adapter = None
    rounds = []
    seen = set()
    for r in range(1, 4):
        events = [e for part in parts for e in part["events"] if e.get("round") == r
                  and e["event"] not in ("start", "finish")]
        require([e["event"] for e in events] == ["decision", "action", "decision", "action", "rest",
                "consolidated", "update"], "incomplete or reordered activity/rest/training window")
        require(all(e["run_id"] == run_id and e["revision"] == 1 for e in events), "foreign event")
        decisions = [events[0], events[2]]
        actions = [events[1], events[3]]
        for slot, (d, a) in enumerate(zip(decisions, actions), 1):
            observer.check_decision(d["features"], d["logits"], d["raw_action"], d["action"], SCENARIO.eligible, history)
            actual, = [j for part in parts for j in part["actions"] if j["job_id"] == a["job_id"]]
            require(d["base_sha256"] == weight_model.BASE_SHA and d["adapter"] == active_adapter
                    and d["slot"] == a["slot"] == slot and d["job_id"] == a["job_id"]
                    and a["job_id"] not in seen and d["action"] == a["kind"] == actual["kind"]
                    and a["quality"] == actual["quality"] and actual["result_sha256"] == a["result_sha256"],
                    "decision did not produce the observed job result")
            seen.add(a["job_id"])
        for a in actions:
            row = history[a["kind"]]
            row["attempts"] += 1
            row["successes"] += int(a["quality"][0] == a["quality"][1])
        rest, compact, update = events[-3:]
        c = compact["last_compaction"]
        require(rest["quiet_until_ns"] - rest["quiet_started_ns"] == 1_000_000_000 and
                compact["time_ns"] >= rest["quiet_until_ns"] and c["elapsed_ms"] >= 1000 and
                (rest["raw_count"], c["before"], c["after"], compact["raw_count"]) == (2, 2, 0, 0)
                and compact["compacted_count"] == 2 * r and
                all(history[k].items() <= compact["history"][k].items() for k in history),
                "settled outcomes were not consolidated after the requested interval")
        fit, published = update["fit"], update["published"]
        before, after = fit["gate"]["parent"], fit["gate"]["candidate"]
        require(fit["base_sha256"] == weight_model.BASE_SHA and fit["parent"] == active_adapter
                and fit["feedback_rows"] + fit["reserved_feedback"] == 2 and fit["feedback_rows"] > 0
                and fit["feedback_gradient_norm"] > 0 and fit["changed_tensors"] == 32
                and fit["tensor_delta_l2"] > 0 and fit["qualified"] == weight_model.gate_accept(before, after)
                and weight_model.file_sha(artifacts / (fit["candidate"] + ".safetensors")) == fit["candidate"]
                and published["promoted"] == fit["qualified"] and published["parent"] == active_adapter
                and published["candidate"] == fit["candidate"], "unconfirmed weight update")
        if published["promoted"]:
            active_adapter = fit["candidate"]
        require(active_adapter == published["adapter"], "incorrect active adapter after update")
        rounds.append({"round": r, "policy_before": fit["parent"], "actions": actions, "rest_ms": c["elapsed_ms"],
                       "compaction": [c["before"], c["after"]], "history": compact["history"],
                       "fit": fit, "promoted": published["promoted"], "policy_after": active_adapter})
    final = resumed["durable"]
    require(final["phase"] == "done" and not final["episodes"] and final["adapter"] == active_adapter and
            all(history[h["kind"]].items() <= h.items() for h in final["history"])
            and sum(h["attempts"] for h in final["history"]) == 6, "final durable state mismatch")
    return rounds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--policy-base", type=Path, required=True)
    parser.add_argument("--policy-dir", type=Path, required=True)
    parser.add_argument("--policy-python", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    observer.save(args.out / "plan.json", PLAN)
    report = {"integrity": "INCOMPLETE", "started_utc": observer.utc(), "plan": PLAN}
    observer.save(args.out / "result.json", report)
    try:
        run_id = str(uuid.uuid4())
        model_digest = observer.read_model(args.port, args.model, args.out)
        section = observer.text_section((observer.ROOT / "kernel/build/aios-kernel.bin").read_bytes())
        with tempfile.TemporaryDirectory(prefix="chesi-adaptive-observation-") as directory:
            database, room = observer.create_seed(Path(directory) / "room", SCENARIO)
            store = observer.RoomStore(database.parent)
            parts = [run_part(args, room, store, run_id, stage, model_digest, section) for stage in ("cold", "resume")]
            report.update(rounds=assess(parts, run_id, args.policy_dir), run_id=run_id, model=args.model,
                          model_digest=model_digest, process_ids=[p["pid"] for p in parts],
                          model_calls=sum(p["chats"] for p in parts))
        observer.require(weight_model.file_sha(args.policy_base / "model.safetensors") == weight_model.BASE_SHA,
                         "base checkpoint changed")
        report.update(integrity="PASS", base_sha256=weight_model.BASE_SHA)
    except (ValueError, OSError, KeyError, RuntimeError, TypeError, IndexError) as exc:
        report.update(integrity="FAIL", error=f"{type(exc).__name__}: {exc}")
    finally:
        report["finished_utc"] = observer.utc()
        observer.save(args.out / "result.json", report)
    print(json.dumps({k: report[k] for k in ("integrity", "error") if k in report}), flush=True)
    return int(report["integrity"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
