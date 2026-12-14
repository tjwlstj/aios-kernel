#!/usr/bin/env python3
"""Cold-boot a diskless Linux worker twice through QEMU's private PXE network."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "hosted"))
from qemu_image_recovery import finish_owned_guest, start_owned_guest
from lib.vm_worker_guest import command, digest, prepare_boot, receive, require, save
from lib.vm_worker_pxe import DEFAULT_GUEST_MAC, verify_pxe


def run_boot(qemu, tftp, folder, worker_id, previous):
    folder.mkdir()
    capture = folder / "network.pcap"
    argv = command(qemu, tftp, capture, DEFAULT_GUEST_MAC)
    save(folder / "launch.json", argv)
    vm = {"host_killed": False, "runner_error": None, "process_exit_code": None}
    guest = None
    started = time.monotonic()
    with (folder / "exchange.jsonl").open("x", encoding="utf-8", buffering=1) as wire:
        def log(direction, frame):
            wire.write(json.dumps({"ms": round(1000 * (time.monotonic() - started)),
                                   "direction": direction, "frame": frame}, ensure_ascii=False) + "\n")

        def exchange(request):
            log("master", request)
            guest.send(json.dumps(request, separators=(",", ":")))
            response = receive(guest)
            log("worker", response)
            return response

        try:
            guest = start_owned_guest(argv, folder / "serial.log", vm)
            ready = receive(guest, 150)
            log("worker", ready)
            require(ready.get("type") == "READY" and ready.get("v") == 1
                    and ready.get("worker_id") == worker_id, "unregistered worker")
            boot_id = ready["boot_id"]
            require(str(uuid.UUID(boot_id)) == boot_id, "invalid Linux boot ID")
            require(ready.get("uid") == 1000 and ready.get("pid", 0) > 1 and
                    ready.get("cpu_count") == 2 and 0 < ready.get("mem_total_kib", 0) <= 512 * 1024
                    and ready.get("capabilities") == ["sha256"], "unexpected guest inventory")
            target = {"v": 1, "worker_id": worker_id, "boot_id": boot_id}
            if previous:
                require(boot_id != previous["boot_id"], "boot generation reused")
                require(exchange(previous) == {**target, "type": "ERROR", "code": "stale-boot"},
                        "old assignment accepted after reboot")
            job = {**target, "type": "JOB", "job_id": str(uuid.uuid4()), "lease_id": str(uuid.uuid4()),
                   "payload": "AIOS 연산 확인 " + uuid.uuid4().hex}
            payload = job["payload"].encode()
            expected = {**target, "type": "RESULT", "job_id": job["job_id"], "lease_id": job["lease_id"],
                        "sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload), "replayed": False}
            require(exchange(job) == expected, "guest hash or assignment identity mismatch")
            require(exchange(job) == {**expected, "replayed": True}, "repeat assignment not idempotent")
            require(exchange({**job, "payload": "changed"}) == {**target, "type": "ERROR", "code": "job-conflict"},
                    "conflicting job accepted")
            require(exchange({**target, "type": "STOP"}) == {**target, "type": "STOPPED", "completed": 1},
                    "worker did not stop with exactly one completed job")
            guest.wait(rb"(?m)^AIOS_VM_WORKER_POWEROFF\r?$", 20)
            guest.wait(rb"reboot: Power down", 20)
            guest.process.wait(timeout=20)
        except BaseException as error:
            vm["runner_error"] = str(error)
            raise
        finally:
            if guest is not None:
                finish_owned_guest(guest, vm)
            save(folder / "process.json", vm)
    require(vm == {"host_killed": False, "runner_error": None, "process_exit_code": 0}, "unclean VM exit")
    serial = (folder / "serial.log").read_bytes()
    require(b"Linux version " in serial and b"Kernel panic" not in serial, "Linux boot evidence incomplete")
    pxe = verify_pxe(capture, ("boot.ipxe", "vmlinuz", "initrd.gz"))
    save(folder / "pxe.json", pxe)
    return {"ready": ready, "job": job, "result": expected, "stale_assignment_rejected": previous is not None,
            "qemu_exit": 0, "serial_sha256": hashlib.sha256(serial).hexdigest(), "pxe": pxe}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="new directory for both boots")
    parser.add_argument("--qemu", default=shutil.which("qemu-system-x86_64") or
                        r"C:\Program Files\qemu\qemu-system-x86_64.exe", type=Path)
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=False)
    verdict = {"outcome": "FAIL", "boots": [], "reason": "incomplete"}
    report = output / "verdict.json"
    save(report, verdict)
    try:
        tftp = output / "tftp"
        image = prepare_boot(args.assets, tftp)
        verdict.update(image=image, boot_script_sha256=digest(tftp / "boot.ipxe"),
                       qemu=subprocess.check_output([str(args.qemu), "--version"], text=True).splitlines()[0])
        previous = None
        for n in (1, 2):
            result = run_boot(args.qemu, tftp, output / f"boot-{n}", image["worker_id"], previous)
            verdict["boots"].append(result)
            save(report, verdict)
            previous = result["job"]
        verdict.update(outcome="PASS", reason="two diskless PXE boots, verified work, clean poweroffs")
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        verdict["reason"] = str(error)
    finally:
        save(report, verdict)
    print(verdict["outcome"], verdict["reason"], report)
    return 0 if verdict["outcome"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
