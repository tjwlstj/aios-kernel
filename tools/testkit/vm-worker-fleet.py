#!/usr/bin/env python3
"""Exercise one persistent master and two diskless Linux workers on private QEMU networks."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from lib.vm_worker_guest import command, digest, prepare_boot, receive, require, save
from lib.vm_worker_pxe import verify_pxe

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/hosted"))
from qemu_image_recovery import finish_owned_guest, start_owned_guest

MACS = {"a": "52:54:00:12:34:56", "b": "52:54:00:12:34:57"}
MASTER = ROOT / "tools/hosted/vm_worker_master.py"


class Process:
    def __init__(self, folder, argv, log):
        self.folder = folder
        self.state = {"host_killed": False, "runner_error": None, "process_exit_code": None}
        save(folder / "launch.json", argv)
        self.io = start_owned_guest(argv, folder / log, self.state)
        self.pid = self.io.process.pid
        self.state["pid"] = self.pid
        self.closed = False

    def close(self):
        if not self.closed:
            finish_owned_guest(self.io, self.state)
            self.closed = True
            save(self.folder / "process.json", self.state)

    def expect_loss(self):
        require(self.io.process.poll() is None, "process exited before scheduled fault")
        self.close()
        require(self.state["host_killed"] and self.state["process_exit_code"] not in (None, 0)
                and self.state["runner_error"] is None, "expected process loss not observed")

    def expect_exit(self):
        self.io.process.wait(timeout=20)
        self.close()
        require(self.state["process_exit_code"] == 0 and not self.state["host_killed"]
                and self.state["runner_error"] is None, "process did not exit cleanly")


class Master(Process):
    def call(self, op, *, rejection=None, **fields):
        message = json.dumps({"op": op, **fields}, separators=(",", ":")).encode("ascii") + b"\n"
        with (self.folder / "requests.jsonl").open("ab") as stream:
            stream.write(message)
        self.io.process.stdin.write(message)
        self.io.process.stdin.flush()
        reply = receive(self.io)
        if rejection is not None:
            require(reply == {"ok": False, "error": rejection}, f"{op}: expected {rejection}, got {reply}")
            return
        require(reply.get("ok") is True and "value" in reply, f"{op}: {reply}")
        return reply["value"]


def exercise(output, qemu, assets, event):
    with ExitStack() as cleanup:
        workers, images, targets = {}, {}, {}
        for name in MACS:
            folder = output / ("worker-" + name)
            folder.mkdir()
            tftp = folder / "tftp"
            images[name] = prepare_boot(assets[name], tftp)
            save(folder / "image.json", images[name])
        ids = [images[key]["worker_id"] for key in MACS]
        require(ids[0] != ids[1], "each guest needs its own provisioned image UUID")
        for name, mac in MACS.items():
            folder = output / ("worker-" + name)
            worker = Process(folder, command(qemu, folder / "tftp", folder / "network.pcap", mac), "serial.log")
            workers[name] = worker
            cleanup.callback(worker.close)

        def start_master(index):
            folder = output / f"master-{index}"
            folder.mkdir()
            argv = [sys.executable, "-I", "-B", "-u", str(MASTER), "--db", str(output / "master.sqlite"),
                    "--worker-id", ids[0], "--worker-id", ids[1]]
            instance = Master(folder, argv, "replies.jsonl")
            cleanup.callback(instance.close)
            return instance

        master = start_master(1)
        for name, worker in workers.items():
            frame = receive(worker.io, 160)
            require(frame["worker_id"] == images[name]["worker_id"] and frame.get("uid") == 1000
                    and frame.get("cpu_count") == 2 and 0 < frame.get("mem_total_kib", 0) <= 512 * 1024,
                    "guest identity or resources differ from launch")
            master.call("register", ready=frame)
            targets[name] = {key: frame[key] for key in ("worker_id", "boot_id")}
            event("ready", worker=name, frame=frame)
        require(targets["a"]["boot_id"] != targets["b"]["boot_id"], "duplicate guest boot ID")

        def submit(name):
            payload = f"AIOS 독립 작업 {name} {uuid.uuid4()}"
            fields = {"job_id": str(uuid.uuid4())} if name == "x" else {}
            job_id = master.call("submit", payload=payload, **fields)
            require(not fields or job_id == fields["job_id"], "submit changed caller's job ID")
            event("submitted", name=name, job_id=job_id, payload=payload)
            return job_id

        def assign(name, job_id):
            frame = master.call("claim", **targets[name])
            require(frame and frame["job_id"] == job_id and
                    all(frame[key] == value for key, value in targets[name].items()), "unexpected assignment")
            event("assigned", worker=name, frame=frame)
            return frame

        def transmit(name, frame):
            workers[name].io.send(json.dumps(frame, separators=(",", ":")))

        def result(name, frame):
            response = receive(workers[name].io)
            require(response.get("type") == "RESULT" and all(response.get(key) == frame[key]
                    for key in ("worker_id", "boot_id", "job_id", "lease_id")), "mismatched worker reply")
            event("worker-result", worker=name, frame=response)
            return response

        def accept(name, frame):
            require(master.call("accept", frame=frame) is True, "fresh result was not committed")
            event("accepted", worker=name, frame=frame)

        jobs = {name: submit(name) for name in ("x", "y")}
        first, second = assign("a", jobs["x"]), assign("b", jobs["y"])
        master.expect_loss()
        old_pid = master.pid
        master = start_master(2)
        pending = [master.call("pending", **targets[key]) for key in ("a", "b")]
        require(pending == [first, second], "persisted leases changed on master restart")
        event("master-reopened", previous_pid=old_pid, pid=master.pid, pending=pending)
        repeated = master.call("submit", job_id=first["job_id"], payload=first["payload"])
        require(repeated == jobs["x"] and master.call("pending", **targets["a"]) == first,
                "submit retry lost the original job or lease")
        event("resubmitted", name="x", job_id=repeated, payload=first["payload"])

        transmit("a", first)
        transmit("b", second)
        delayed = result("a", first)
        accept("b", result("b", second))
        workers["a"].expect_loss()
        event("lost", worker="a", exit_code=workers["a"].state["process_exit_code"])
        master.call("offline", **targets["a"])
        event("offline", worker="a")
        retry = assign("b", jobs["x"])
        require(retry["lease_id"] != first["lease_id"], "lost lease reused")
        master.call("accept", frame=delayed, rejection="stale-lease")
        event("rejected", reason="stale-lease", frame=delayed)
        transmit("b", retry)
        recovered = result("b", retry)
        accept("b", recovered)
        require(master.call("accept", frame=recovered) is False, "repeated completion counted twice")
        event("duplicate", frame=recovered)

        jobs["z"] = submit("z")
        last = assign("b", jobs["z"])
        transmit("b", last)
        late = result("b", last)
        master.call("cancel", job_id=jobs["z"])
        event("cancelled", job_id=jobs["z"])
        master.call("accept", frame=late, rejection="cancelled")
        event("rejected", reason="cancelled", frame=late)
        save(output / "final-jobs.json", {key: master.call("status", job_id=job_id)
                                          for key, job_id in jobs.items()})
        transmit("b", {"v": 1, "type": "STOP", **targets["b"]})
        stopped = receive(workers["b"].io)
        require(stopped == {"v": 1, "type": "STOPPED", **targets["b"], "completed": 3},
                "survivor job count mismatch")
        event("stopped", worker="b", frame=stopped)
        workers["b"].io.wait(rb"(?m)^AIOS_VM_WORKER_POWEROFF\r?$", 20)
        workers["b"].io.wait(rb"reboot: Power down", 20)
        workers["b"].expect_exit()
        master.call("offline", **targets["b"])
        event("offline", worker="b")
        master.io.process.stdin.close()
        master.expect_exit()
        for name, worker in workers.items():
            proof = verify_pxe(worker.folder / "network.pcap", ("boot.ipxe", "vmlinuz", "initrd.gz"),
                               guest_mac=MACS[name])
            save(worker.folder / "pxe.json", proof)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("assets-a", "assets-b", "out"):
        parser.add_argument("--" + flag, type=Path)
    parser.add_argument("--verify", type=Path, help="independently replay existing evidence without booting or writing")
    parser.add_argument("--qemu", type=Path, default=shutil.which("qemu-system-x86_64") or
                        r"C:\Program Files\qemu\qemu-system-x86_64.exe")
    args = parser.parse_args()
    if args.verify:
        if any((args.assets_a, args.assets_b, args.out)):
            parser.error("--verify takes only an existing evidence directory")
        from lib.vm_fleet_evidence import verify_fleet
        try:
            print(json.dumps(verify_fleet(args.verify), ensure_ascii=True, indent=2))
        except (ValueError, OSError, RuntimeError, KeyError) as error:
            print("FAIL", error, file=sys.stderr)
            return 1
        return 0
    if not all((args.assets_a, args.assets_b, args.out)):
        parser.error("a new run requires --assets-a, --assets-b and --out")
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=False)
    verdict = {"outcome": "FAIL", "reason": "incomplete"}
    save(output / "verdict.json", verdict)
    try:
        save(output / "run.json", {"qemu": subprocess.check_output([str(args.qemu), "--version"],
                                      text=True).splitlines()[0], "qemu_sha256": digest(args.qemu),
                                  "master_sha256": digest(MASTER), "runner_sha256": digest(Path(__file__)),
                                  "coordinator_sha256": digest(ROOT / "hosted/linux/aios_vm_coordinator.py")})
        with (output / "events.jsonl").open("x", encoding="utf-8", buffering=1) as stream:
            seq = 0
            start = time.monotonic()

            def event(kind, **fields):
                nonlocal seq
                seq += 1
                stream.write(json.dumps({"seq": seq, "event": kind, "ms": round(1000 * (time.monotonic() - start)),
                                         **fields}, ensure_ascii=False) + "\n")

            exercise(output, args.qemu, {"a": args.assets_a, "b": args.assets_b}, event)
        from lib.vm_fleet_evidence import verify_fleet
        verdict.update(evidence=verify_fleet(output), outcome="PASS", reason="verified two-worker recovery")
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
        verdict["reason"] = str(error)
    finally:
        save(output / "verdict.json", verdict)
    print(verdict["outcome"], verdict["reason"], output)
    return 0 if verdict["outcome"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
