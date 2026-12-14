"""Run four matched, local Chesi memory-cadence treatments in separate synthetic Rooms."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import uuid

import observe_chesi_cycles as obs
from framework_room_volume import create_private_directory
from open_chesi import local_config, selected_engine
from aios_room import weight_model
from aios_room.native import find_qemu


ADAPTER = "6b21c8d3e9b318f94435f9f983f4eaa39de4acbf1fd9135c52b87d50b18738d0"
MODEL = "cellivane-compare-1.7b-cpu:latest"
MODEL_DIGEST = "297358f55cd7356168f18fa01a07863725497ff2a26c2eac00a87f0ddae02b8f"
SCENARIO = obs.Scenario("weather-register", "윤슬", "날씨 관측 기록의 작성자를 구분하려고",
                        "관측소의 파란 등록표", "빗물 눈금 세 개를 읽고 측정 순서를 표에 적는다",
                        "우량계 옆의 당번 수첩")
ARM_ORDER = ("fixed-1", "fixed-3", "adaptive-3", "adaptive-1")
FREEZE_SHA256 = "383d9584be3f5801583e59948da061cd8b857acf04cf090edef89eb8501601ca"


def plan():
    arms = []
    for label in ARM_ORDER:
        mode, width = label.split("-")
        cadence = int(width)
        arms.append({"label": label, "weight_mode": mode, "cadence": cadence,
                     "rounds": 6 // cadence, "rest_seconds": cadence})
    return {"schema": "chesi-cadence-v1", "scenario": asdict(SCENARIO), "arms": arms,
            "actions_per_arm": 6, "quiet_seconds_per_arm": 6, "memory": "on", "initial_adapter": ADAPTER,
            "base_sha256": weight_model.BASE_SHA, "model": MODEL, "model_digest": MODEL_DIGEST,
            "order": list(ARM_ORDER), "eligibility": list(SCENARIO.eligible),
            "probe": "one direct approved-context recall after six actions, detached from queue and training",
            "contrasts": ["fixed-1 vs fixed-3: summary availability at fixed weights",
                          "adaptive-1 vs adaptive-3: joint change in summary and training frequency",
                          "adaptive vs fixed at each cadence: effect of offering gated training"],
            "limitations": ["one synthetic owner projection and one ordered rollout per condition",
                            "equal action and prescribed quiet budgets; model calls, optimizer steps and runtime may differ",
                            "selector receives aggregate action history; generator receives approved Room fields"]}


def copy_one_model(source, destination):
    """Keep the observed raw model inventory confined to this pinned local experiment."""
    relative = Path("manifests-v2/ollama.com/library/cellivane-compare-1.7b-cpu/latest")
    manifest = source / relative
    if not manifest.is_file():
        relative = Path("manifests/registry.ollama.ai/library/cellivane-compare-1.7b-cpu/latest")
        manifest = source / relative
    raw = manifest.read_bytes()
    obs.require(obs.sha(raw) == MODEL_DIGEST, "approved action model manifest digest mismatch")
    target = destination / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(raw)
    blobs = destination / "blobs"
    blobs.mkdir()
    contents = json.loads(raw)
    for item in [contents["config"], *contents["layers"]]:
        digest = item["digest"].removeprefix("sha256:")
        obs.require(re.fullmatch("[a-f0-9]{64}", digest) and type(item["size"]) is int, "invalid local model blob")
        name = "sha256-" + digest
        shutil.copyfile(source / "blobs" / name, blobs / name)
        obs.require((blobs / name).stat().st_size == item["size"] and obs.file_digest(blobs / name) == digest,
                    "action model blob does not match pinned local manifest")
        if item["mediaType"] == "application/vnd.ollama.image.model":
            metadata = source / "metadata" / (name + ".json")
            if metadata.is_file():
                (destination / "metadata").mkdir(exist_ok=True)
                shutil.copyfile(metadata, destination / "metadata" / metadata.name)


def cycle_command(args, arm, store, directory, run_id, port):
    return [sys.executable, "-B", "-X", "utf8", obs.ROOT / "hosted/linux/aios-console.py", "chesi",
            "--room-dir", store.root, "work", "cycle", "--run-id", run_id, "--rounds", str(arm["rounds"]),
            "--active-steps", str(arm["cadence"]), "--rest-seconds", str(arm["rest_seconds"]),
            "--memory", "on", "--weights", arm["weight_mode"], "--adapter", ADAPTER,
            "--policy-dir", directory / "policy", "--policy-base", args.policy_base,
            "--policy-python", args.policy_python, "--device", args.device, "--model", MODEL, "--port", str(port),
            "--iso", args.iso, "--qemu", args.qemu, "--serial-log", directory / "kernel.serial.log",
            "--events", directory / "events.jsonl"]


def clone_private_room(database, destination, projection):
    store = obs.RoomStore(create_private_directory(destination))
    shutil.copyfile(database, store.path)
    store.path.chmod(0o600)
    obs.require(obs.file_digest(store.path) == obs.file_digest(database) and store.projection() == projection,
                "private Room clone differs from the approved seed")
    return store


def run_arm(args, arm, seed, room, base_port, section):
    from chesi_cadence_probe import run_probe

    directory = args.out / arm["label"]
    create_private_directory(directory)
    store = clone_private_room(seed, directory / "room", room)
    seed_sha = obs.file_digest(store.path)
    shutil.copyfile(store.path, directory / "initial-room.sqlite3")
    obs.require(obs.file_digest(directory / "initial-room.sqlite3") == seed_sha, "initial Room archive mismatch")
    policy = directory / "policy"
    policy.mkdir(mode=0o700)
    source = args.policy_dir / (ADAPTER + ".safetensors")
    shutil.copyfile(source, policy / source.name)
    obs.require(obs.file_digest(policy / source.name) == ADAPTER, "private arm policy initialization failed")
    run_id = str(uuid.uuid4())
    initial = {**arm, "run_id": run_id, "seed_sha256": seed_sha, "initial_adapter": ADAPTER,
               "eligible": list(SCENARIO.eligible), "initial_policy_files": [source.name]}
    obs.save(directory / "initial.json", initial)
    wire = directory / "model-wire"
    wire.mkdir()
    with obs.observe(base_port, wire) as (port, chats, exchanges):
        proc = obs.run_cli(cycle_command(args, arm, store, directory, run_id, port),
                           directory / "process", timeout=args.timeout, accepted_exit_codes=(0, 2))
    obs.validate_wire(wire, exchanges, MODEL, MODEL_DIGEST, obs.PRIVATE_CANARY)
    journal, serial = directory / "events.jsonl", directory / "kernel.serial.log"
    for path in (journal, serial):
        obs.require(obs.PRIVATE_CANARY.encode() not in path.read_bytes(), "private canary in production trace")
    events = [json.loads(row) for row in journal.read_bytes().splitlines()]
    obs.require(events and events[-1]["event"] == "finish" and events[-1]["phase"] == "done" and
                proc["exit_code"] == (2 if events[-1]["imperfect_actions"] else 0), "incomplete cycle or exit mismatch")
    action_events = [e for e in events if e["event"] == "action"]
    jobs = [obs.read_job(store.path, e["job_id"], room) for e in action_events]
    actions = obs.audit_actions(serial, jobs, chats, room, MODEL, section)
    decisions = [e for e in events if e["event"] == "decision"]
    obs.require(len(actions) == len(decisions) == 6 and all(d["action"] == a["kind"] and
                d["job_id"] == a["job_id"] and e["quality"] == a["quality"] and
                e["result_sha256"] == a["result_sha256"] for d, e, a in zip(decisions, action_events, actions)),
                "actual job differs from the selection or independent wire and native receipt")
    durable = obs.durable_snapshot(store.path, run_id)
    probe = run_probe(store, room, out=directory / "probe", model=MODEL, port=base_port,
                      model_digest=MODEL_DIGEST, private_canary=obs.PRIVATE_CANARY)
    result = {**initial, "actions": actions, "durable": durable, "process_pid": proc["pid"],
              "elapsed_seconds": proc["elapsed_ns"] / 1e9, "model_calls": len(chats),
              "selected_sequence": [d["action"] for d in decisions], "probe": probe}
    obs.save(directory / "arm.json", result)
    return result


def options(argv):
    settings = json.loads((obs.ROOT / "build/chesi-cycle-local.json").read_text("utf-8-sig"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new private directory for synthetic experiment evidence")
    parser.add_argument("--policy-base", type=Path, default=Path(settings["policy_base"]))
    parser.add_argument("--policy-python", type=Path, default=Path(settings["policy_python"]))
    parser.add_argument("--policy-dir", type=Path, default=Path(settings["policy_dir"]), help="read-only qualified seed weights")
    parser.add_argument("--device", choices=("cuda", "cpu"), default=settings.get("device", "cuda"))
    parser.add_argument("--models-dir", type=Path, help="local model store; only pinned action-model files are selected")
    parser.add_argument("--iso", type=Path, default=obs.ROOT / "kernel/build/aios-kernel.iso")
    parser.add_argument("--elf", type=Path, default=obs.ROOT / "kernel/build/aios-kernel.bin")
    parser.add_argument("--qemu", type=Path)
    parser.add_argument("--timeout", type=int, default=1800, help="maximum seconds per six-action arm")
    args = parser.parse_args(argv)
    if not 60 <= args.timeout <= 7200:
        parser.error("--timeout must be between 60 and 7200 seconds")
    for key in ("out", "policy_base", "policy_python", "policy_dir", "iso", "elf"):
        setattr(args, key, getattr(args, key).resolve())
    args.qemu = (args.qemu or Path(find_qemu())).resolve(strict=True)
    return args


def main(argv=None):
    args = options(argv)
    create_private_directory(args.out)
    protocol = plan()
    obs.require(obs.sha(obs.canonical(protocol)) == FREEZE_SHA256, "experiment plan differs from frozen protocol")
    obs.save(args.out / "plan.json", protocol)
    report = {"integrity": "INCOMPLETE", "started_utc": obs.utc(),
              "plan_sha256": obs.sha(obs.canonical(protocol)), "arms": {}}
    obs.save(args.out / "result.json", report)
    try:
        config = local_config()
        obs.require(config.get("model") == MODEL and config.get("model_digest") == MODEL_DIGEST,
                    "configured local model differs from the preregistered actor")
        obs.require(obs.file_digest(args.policy_base / "model.safetensors") == weight_model.BASE_SHA and
                    obs.file_digest(args.policy_dir / (ADAPTER + ".safetensors")) == ADAPTER, "wrong policy inputs")
        qualification = args.policy_dir / "qualification-v2.json"
        obs.qualified_training(qualification, ADAPTER, weight_model.BASE_SHA)
        shutil.copyfile(qualification, args.out / "training-receipt.json")
        section = obs.text_section(args.elf.read_bytes())
        (args.out / "kernel-text.bin").write_bytes(section)
        obs.save(args.out / "assets.json", {"iso_sha256": obs.file_digest(args.iso),
                 "elf_sha256": obs.file_digest(args.elf), "kernel_text_sha256": obs.sha(section),
                 "kernel_text_bytes": len(section), "qualification_sha256": obs.file_digest(qualification),
                 "observer_sha256": obs.file_digest(Path(__file__)), "device": args.device})
        seed, room = obs.create_seed(create_private_directory(args.out / "seed"), SCENARIO)
        obs.save(args.out / "seed.json", {"room": room, "seed_sha256": obs.file_digest(seed)})
        with tempfile.TemporaryDirectory(prefix=".pinned-model-", dir=args.out) as temporary:
            models = Path(temporary)
            copy_one_model(args.models_dir or Path(config["models_dir"]), models)
            engine = argparse.Namespace(existing_port=None, models_dir=models, model=MODEL, ollama=None, auto=True)
            with selected_engine(engine) as (model, port):
                obs.require(model == MODEL and obs.read_model(port, model, args.out) == MODEL_DIGEST,
                            "private engine loaded another action model")
                for arm in protocol["arms"]:
                    print(f"{obs.utc()} starting {arm['label']}", flush=True)
                    observed = run_arm(args, arm, seed, room, port, section)
                    report["arms"][arm["label"]] = {"selected": observed["selected_sequence"],
                        "probe_matched": observed["probe"]["matched"], "probe_total": observed["probe"]["total"],
                        "model_calls": observed["model_calls"], "elapsed_seconds": observed["elapsed_seconds"]}
                    obs.save(args.out / "result.json", report)
                    print(f"{obs.utc()} completed {arm['label']}: {observed['selected_sequence']}", flush=True)
        from verify_chesi_cadence import verify_trial
        replay = verify_trial(args.out)
        obs.save(args.out / "replay.json", replay)
        obs.require(replay.get("integrity") == "PASS", "independent offline trial verification failed")
        report.update(integrity="PASS", finished_utc=obs.utc())
    except Exception as exc:
        report.update(integrity="FAIL", error=f"{type(exc).__name__}: {exc}", finished_utc=obs.utc())
    obs.save(args.out / "result.json", report)
    print(json.dumps({"integrity": report["integrity"], "error": report.get("error")}, ensure_ascii=False), flush=True)
    return int(report["integrity"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
