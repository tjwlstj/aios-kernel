#!/usr/bin/env python3
"""Exercise the normal TCP batch while delaying one VM and disconnecting its virtual NIC."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import shutil
import socket
import sys
import time
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/hosted"))
import run_vm_worker_batch as batch
from lib.vm_worker_guest import require, save


class Qmp:
    def __init__(self, stack, folder):
        self.log = stack.enter_context((folder / "qmp.jsonl").open("x", encoding="utf-8", buffering=1))
        self.listener = stack.enter_context(socket.socket())
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.listener.settimeout(5)
        self.stack = stack
        self.serial = 0
        self.events = []

    def record(self, direction, message):
        self.log.write(json.dumps({"monotonic_ns": time.monotonic_ns(), "direction": direction,
                                   "message": message}) + "\n")

    def read(self):
        line = self.stream.readline(65536)
        require(line.endswith(b"\n"), "missing QMP frame")
        row = json.loads(line)
        self.record("qemu", row)
        if "event" in row:
            self.events.append(row["event"])
        return row

    def attach(self):
        connection, _ = self.listener.accept()
        self.stack.enter_context(connection)
        connection.settimeout(5)
        self.stream = self.stack.enter_context(connection.makefile("rwb", buffering=0))
        require("QMP" in self.read(), "missing QMP greeting")
        self.execute("qmp_capabilities")

    def execute(self, operation, **arguments):
        self.serial += 1
        request = {"execute": operation, "arguments": arguments, "id": self.serial}
        self.record("host", request)
        self.stream.write(json.dumps(request).encode("ascii") + b"\n")
        while True:
            reply = self.read()
            if "event" in reply:
                continue
            require(reply.get("id") == self.serial and "return" in reply, "QMP request failed: " + str(reply))
            return reply["return"]


def scenario(root, name, assets, qemu):
    folder = root / name
    folder.mkdir()
    jobs = [{"job_id": str(uuid.uuid4()), "payload": text} for text in
            ("가상 워커 A", "가상 워커 B", "두 번째 작업\n둘째 줄", "가" * 1364 + "🌙")]
    inputs = folder / "input.jsonl"
    inputs.write_text("".join(json.dumps(j, ensure_ascii=False) + "\n" for j in jobs), encoding="utf-8")
    output = folder / "run"
    assigned = None
    with ExitStack() as stack:
        monitor = Qmp(stack, folder)
        original = batch.command

        def instrument(qemu, tftp, capture, mac, **kwargs):
            argv = original(qemu, tftp, capture, mac, **kwargs)
            if mac == batch.MACS[1]:
                port = monitor.listener.getsockname()[1]
                argv += ["-qmp", f"tcp:127.0.0.1:{port},server=off"]
            return argv

        def intervene(event):
            nonlocal assigned
            if (name == "short-pause" and assigned is not None and event["event"] == "sent"
                    and event["lease_id"] == assigned["lease_id"]):
                time.sleep(3.2)
                monitor.execute("cont")
                require(monitor.execute("query-status")["running"] is True and "RESUME" in monitor.events,
                        "guest resume not observed")
                return
            if assigned is not None or event["event"] != "assigned" or event["slot"] != 2:
                return
            assigned = event
            monitor.attach()
            require(monitor.execute("query-status")["running"] is True, "target VM was not running")
            if name == "short-pause":
                monitor.execute("stop")
                require(monitor.execute("query-status")["status"] == "paused" and "STOP" in monitor.events,
                        "guest pause not observed")
            else:
                monitor.execute("set_link", name="aiosnic", up=False)
                require(monitor.execute("query-status")["running"] is True, "NIC loss also stopped guest CPU")

        # Only the second VM receives a test monitor. Delivery and loss decisions use the ordinary runner.
        stack.enter_context(patch.object(batch, "command", instrument))
        result = batch.execute(inputs, assets, folder / "master.sqlite", output, qemu,
                               transport="tcp", on_event=intervene)
    require(result["outcome"] == "PASS", str(result["errors"]))
    require(result["vm_boots"] == 2 and assigned and len(result["jobs"]) == len(jobs), "incomplete fixture")
    for original, row in zip(jobs, result["jobs"]):
        data = original["payload"].encode()
        require(row["job_id"] == original["job_id"] and row["state"] == "done" and
                row["sha256"] == hashlib.sha256(data).hexdigest() and row["size_bytes"] == len(data),
                "batch result differs from source")
    target = next(row for row in result["jobs"] if row["job_id"] == assigned["job_id"])
    health = json.loads((output / "boot-1/worker-2/health.json").read_bytes())
    suspect = next((i for i, entry in enumerate(health) if entry["state"] == "suspect"), None)
    require(suspect is not None, "delayed worker never entered suspect state")
    after = health[suspect+1:]
    if name == "short-pause":
        require(not result["losses"] and target["lease_id"] == assigned["lease_id"] and
                target["boot_id"] == assigned["boot_id"] and
                any(h["state"] == "ready" and h["last_seq"] > health[suspect]["last_seq"] for h in after),
                "temporary delay failed to recover on the original lease")
    else:
        require(len(result["losses"]) == 1 and any(h["state"] == "lost" for h in after), "no confirmed loss")
        loss, = result["losses"]
        require(loss["qemu_alive_at_retirement"] and loss["reason"] == "heartbeat-timeout" and
                loss["job_id"] == assigned["job_id"] and loss["lease_id"] == assigned["lease_id"] and
                target["boot_id"] == result["workers"][0]["boot_id"] and target["lease_id"] != loss["lease_id"],
                "network loss was not recovered by the already running peer")
    return {"jobs_done": len(jobs), "vm_boots": result["vm_boots"], "target_job": target,
            "original_assignment": assigned, "health": health, "losses": result["losses"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("assets-a", "assets-b", "out"):
        parser.add_argument("--" + flag, type=Path)
    parser.add_argument("--verify", type=Path, help="replay an existing network fault experiment without booting")
    parser.add_argument("--qemu", type=Path, default=shutil.which("qemu-system-x86_64") or
                        r"C:\Program Files\qemu\qemu-system-x86_64.exe")
    args = parser.parse_args()
    if args.verify:
        from lib.vm_worker_network_evidence import verify_network_check
        if any((args.assets_a, args.assets_b, args.out)):
            parser.error("--verify takes only the recorded experiment directory")
        try:
            print(json.dumps(verify_network_check(args.verify.resolve()), indent=2))
        except (ValueError, OSError, KeyError, RuntimeError) as exc:
            print("FAIL", exc, file=sys.stderr)
            return 1
        return 0
    if not all((args.assets_a, args.assets_b, args.out)):
        parser.error("a new run requires --assets-a, --assets-b and --out")
    folder = args.out.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    verdict = {"outcome": "FAIL", "reason": "incomplete", "scenarios": {}}
    save(folder / "verdict.json", verdict)
    try:
        for name in ("short-pause", "link-down"):
            verdict["scenarios"][name] = scenario(folder, name, [args.assets_a, args.assets_b], args.qemu)
            save(folder / "verdict.json", verdict)
        from lib.vm_worker_network_evidence import verify_network_check
        verdict.update(evidence=verify_network_check(folder), outcome="PASS",
                       reason="verified recovery from delay and retirement on NIC loss")
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        verdict["reason"] = str(exc)
    finally:
        save(folder / "verdict.json", verdict)
    print(verdict["outcome"], verdict["reason"], folder)
    return int(verdict["outcome"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
