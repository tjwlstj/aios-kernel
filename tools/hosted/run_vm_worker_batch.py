#!/usr/bin/env python3
"""Run an ordered SHA-256 batch on two private diskless VMs, or reopen its results."""
import argparse
from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "hosted/linux"), str(ROOT / "tools/testkit"), str(ROOT / "tools/hosted")]
from aios_vm_coordinator import Coordinator
from aios_vm_worker import MAX_FRAME, MAX_JOBS, MAX_PAYLOAD, unique_keys, valid_uuid
from lib.vm_worker_guest import command, prepare_boot, receive, require, save
from lib.vm_worker_pxe import verify_pxe
from qemu_image_recovery import finish_owned_guest, start_owned_guest
from vm_worker_channel import NetworkChannel, WorkerLost

MACS = ("52:54:00:12:34:56", "52:54:00:12:34:57")
FROZEN_TRIGGERS = {
    "batch_no_insert": ("INSERT", "jobs"),
    "batch_no_delete": ("DELETE", "jobs"),
    "batch_no_job_edit": ("UPDATE OF sequence,job_id,payload", "jobs"),
    "batch_no_manifest_insert": ("INSERT", "batch_manifest"),
    "batch_no_manifest_edit": ("UPDATE", "batch_manifest"),
    "batch_no_manifest_delete": ("DELETE", "batch_manifest"),
}


def read_jobs(path):
    jobs = {}
    with path.open("rb") as stream:
        while True:
            line = stream.readline(MAX_FRAME + 1)
            if not line:
                break
            number = len(jobs) + 1
            try:
                require(len(line) <= MAX_FRAME, "input line too long")
                item = json.loads(line.decode("utf-8-sig" if number == 1 else "utf-8"),
                                  object_pairs_hook=unique_keys)
                require(type(item) is dict and set(item) == {"job_id", "payload"}, "invalid fields")
                job, payload = item["job_id"], item["payload"]
                require(valid_uuid(job, 4), "invalid UUIDv4 job_id")
                require(job not in jobs, "duplicate job_id")
                require(type(payload) is str and len(payload.encode("utf-8")) <= MAX_PAYLOAD, "invalid payload")
                jobs[job] = payload
            except (ValueError, RecursionError) as exc:
                raise ValueError(f"input line {number}: {exc}") from exc
    require(jobs, "empty batch")
    return jobs


def manifest_hash(jobs, worker_ids):
    content = json.dumps([1, worker_ids, list(jobs.items())], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def prepare_database(path, jobs, worker_ids):
    """Publish a complete private DB once; never adopt or extend a different queue."""
    fingerprint = manifest_hash(jobs, worker_ids)
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".aios-batch-") as tmp:
            stage = Path(tmp) / "batch.sqlite"
            with Coordinator(stage, worker_ids) as master:
                for job, payload in jobs.items():
                    master.submit(payload, job)
            with closing(sqlite3.connect(stage)) as db, db:
                db.execute("CREATE TABLE batch_manifest (digest TEXT NOT NULL)")
                db.execute("INSERT INTO batch_manifest VALUES(?)", (fingerprint,))
                for name, (operation, table) in FROZEN_TRIGGERS.items():
                    db.execute(f"""CREATE TRIGGER {name} BEFORE {operation} ON {table}
                               BEGIN SELECT RAISE(ABORT,'immutable batch membership'); END""")
            os.link(stage, path)  # Atomic, no overwrite even if another application creates this path.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='batch_manifest'").fetchone(),
                "not a dedicated batch database")
        require(db.execute("SELECT digest FROM batch_manifest").fetchall() == [(fingerprint,)],
                "batch input or worker roster differs from this database")
        require(set(FROZEN_TRIGGERS) <= {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")},
                "batch membership protections missing")
        require(db.execute("SELECT job_id,payload FROM jobs ORDER BY sequence").fetchall() == list(jobs.items()),
                "stored jobs differ from the requested batch")
    return fingerprint


@contextmanager
def exclusive_batch(path):
    # Release the writer reservation automatically on process loss on Linux or Windows.
    with closing(sqlite3.connect(str(path) + ".batch-lock", timeout=0, isolation_level=None)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise ValueError("batch lock unavailable: " + str(exc)) from exc
        yield


def job_report(master, jobs, cached):
    rows = []
    for job, payload in jobs.items():
        status = master.status(job)
        result = status.pop("result")
        if status["state"] == "done":
            raw = payload.encode("utf-8")
            require(result == {"size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()},
                    "stored result disagrees with input " + job)
        rows.append({**status, "sha256": result["sha256"] if result else None,
                     "size_bytes": result["size_bytes"] if result else None, "cached": job in cached})
    return rows


def transmit(guest, frame):
    guest.send(json.dumps(frame, ensure_ascii=False, separators=(",", ":")))


class SerialChannel:
    def __init__(self, guest):
        self.guest = guest

    def ready(self, timeout):
        return receive(self.guest, timeout)

    def send(self, frame):
        transmit(self.guest, frame)

    def receive(self, timeout=20):
        return receive(self.guest, timeout)


def run_pair(master, qemu, output, assets, worker_ids, jobs, report, remaining, event):
    guests = []
    channels = []
    sessions = []
    assignments = []
    responses = []
    network = report["transport"] == "tcp"
    completed = 0
    with ExitStack() as stack:
        for index, (image, worker_id, mac) in enumerate(zip(assets, worker_ids, MACS)):
            folder = output / f"worker-{index + 1}"
            folder.mkdir(parents=True)
            if network:
                session = secrets.token_hex(16)
                transitions = stack.enter_context((folder / "health.jsonl").open("x", encoding="utf-8", buffering=1))
                channel = NetworkChannel(worker_id, session, on_transition=lambda row, log=transitions:
                                         log.write(json.dumps(row) + "\n"))
                stack.callback(lambda ch=channel, path=folder: save(path / "health.json", ch.events))
                stack.callback(channel.close)
                manifest = prepare_boot(image, folder / "tftp", session=session)
                argv = command(qemu, folder / "tftp", folder / "network.pcap", mac, forward_port=channel.port)
                sessions.append(session)
            else:
                manifest = prepare_boot(image, folder / "tftp")
                argv = command(qemu, folder / "tftp", folder / "network.pcap", mac)
            require(manifest["worker_id"] == worker_id, "worker image changed")
            save(folder / "launch.json", argv)
            save(folder / "image.json", manifest)
            vm = {"host_killed": False, "runner_error": None, "process_exit_code": None}
            stack.callback(save, folder / "process.json", vm)
            guest = start_owned_guest(argv, folder / "serial.log", vm)
            stack.callback(finish_owned_guest, guest, vm)
            vm["pid"] = guest.process.pid
            save(folder / "started.json", {"pid": vm["pid"], "worker_id": worker_id, "argv": argv})
            guests.append((guest, vm, folder))
            channels.append(channel if network else SerialChannel(guest))
            assignments.append([])
            responses.append([])
            report["vm_boots"] += 1

        targets = []
        for index, ((guest, vm, _), worker_id) in enumerate(zip(guests, worker_ids)):
            ready = channels[index].ready(160)
            require(ready.get("worker_id") == worker_id and ready.get("uid") == 1000
                    and ready.get("cpu_count") == 2 and 0 < ready.get("mem_total_kib", 0) <= 512 * 1024,
                    "unexpected VM identity or resources")
            master.register(ready)
            stack.callback(master.offline, worker_id, ready["boot_id"])
            targets.append((worker_id, ready["boot_id"]))
            report["workers"].append(ready)
            event("ready", slot=index + 1, pid=vm["pid"], worker_id=worker_id, boot_id=ready["boot_id"])

        active = set(range(len(guests)))
        counts = [0, 0]
        def retire(index, stage, reason):
            guest, vm, _ = guests[index]
            code = guest.process.poll()
            worker_id, boot_id = targets[index]
            pending = master.pending(worker_id, boot_id)
            master.offline(worker_id, boot_id)
            active.remove(index)
            record = {"slot": index + 1, "pid": vm["pid"], "worker_id": worker_id, "boot_id": boot_id,
                      "exit_code": code, "qemu_alive_at_retirement": code is None, "reason": reason,
                      "stage": stage, "job_id": pending["job_id"] if pending else None,
                      "lease_id": pending["lease_id"] if pending else None}
            report["losses"].append(record)
            event("lost", **record)

        def observe_exit(index, stage, wait_for_exit=False):
            guest, vm, _ = guests[index]
            code = guest.process.poll()
            if code is None and wait_for_exit:
                try:
                    code = guest.process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    return False
            if code is None:
                return False
            require(code != 0, "guest exited cleanly before its STOP receipt")
            retire(index, stage, "process-exit")
            return True

        def transport(index, stage, operation):
            try:
                return operation()
            except WorkerLost as exc:
                retire(index, stage, exc.reason)
                return None
            except (OSError, RuntimeError) as exc:
                # A transport fault is recoverable only after this very process exited.
                # Guest protocol, integrity and PXE evidence errors remain fatal.
                if isinstance(exc, RuntimeError) and str(exc) != "guest exited before checkpoint":
                    raise
                if not observe_exit(index, stage, wait_for_exit=True):
                    raise
                return None

        while completed < remaining:
            for index in sorted(active):
                if not observe_exit(index, "before-claim") and network:
                    transport(index, "heartbeat", channels[index].check)
            require(active, "all owned workers exited with unfinished jobs")
            if all(counts[index] >= MAX_JOBS for index in active):
                break
            flights = []
            workers_before_send = len(active)
            for index in sorted(active):
                guest, vm, _ = guests[index]
                frame = master.claim(*targets[index])
                if frame is not None:
                    require(frame["job_id"] in jobs and frame["payload"] == jobs[frame["job_id"]],
                            "unexpected job from dedicated queue")
                    assignments[index].append(frame)
                    event("assigned", slot=index + 1, pid=vm["pid"], **{k: frame[k] for k in
                          ("worker_id", "boot_id", "job_id", "lease_id")})
                    transport(index, "send", lambda: channels[index].send(frame))
                    if index in active:
                        event("sent", slot=index + 1, pid=vm["pid"], **{k: frame[k] for k in
                              ("worker_id", "boot_id", "job_id", "lease_id")})
                        flights.append((index, frame))
            require(active, "all owned workers exited with unfinished jobs")
            if not flights:
                if len(active) < workers_before_send:
                    continue
                raise ValueError("unfinished jobs unavailable")
            for index, frame in flights:
                response = transport(index, "receive", lambda: channels[index].receive(30))
                if index not in active:
                    continue
                require(isinstance(response, dict), "invalid result frame")
                require(all(response.get(k) == frame[k] for k in ("job_id", "lease_id", "worker_id", "boot_id")),
                        "result has wrong source or assignment")
                require(master.accept(response), "unexpected duplicate result")
                responses[index].append(response)
                counts[index] += 1
                completed += 1
        require(active, "all owned workers exited")
        for index in sorted(active):
            guest, _, _ = guests[index]
            target = {"worker_id": targets[index][0], "boot_id": targets[index][1]}
            channels[index].send({"v": 1, "type": "STOP", **target})
            require(channels[index].receive() == {"v": 1, "type": "STOPPED", **target, "completed": counts[index]},
                    "worker stop receipt disagrees with accepted jobs")
            guest.wait(rb"(?m)^AIOS_VM_WORKER_POWEROFF\r?$", 20)
            guest.wait(rb"reboot: Power down", 20)
            require(guest.process.wait(timeout=20) == 0, "guest exited abnormally")
            if network:
                channels[index].finish()
    for index, ((_, vm, folder), mac) in enumerate(zip(guests, MACS)):
        require((index not in active or vm["process_exit_code"] == 0)
                and (not vm["host_killed"] or (network and index not in active)) and vm["runner_error"] is None,
                "guest transport did not exit cleanly")
        save(folder / "pxe.json", verify_pxe(folder / "network.pcap", ("boot.ipxe", "vmlinuz", "initrd.gz"),
                                              guest_mac=mac))
        if network:
            from lib.vm_worker_wire import inspect_worker_wire
            serial = (folder / "serial.log").read_bytes()
            require(b"Linux version " in serial and b"Kernel panic" not in serial and
                    not any(line.startswith(b"{") for line in serial.splitlines()),
                    "network guest serial boot or data path disagrees")
            wire = inspect_worker_wire(folder / "network.pcap", mac, allow_loss=index not in active)
            require(wire["hello"]["session"] == sessions[index] and
                    wire["ready"]["worker_id"] == targets[index][0] and wire["ready"]["boot_id"] == targets[index][1],
                    "captured TCP worker differs from registered session")
            if index in active:
                require(channels[index].health["state"] == "stopped", "healthy channel lacked terminal STOPPED")
                require(wire["jobs"] == assignments[index] and wire["results"] == responses[index],
                        "captured TCP assignments or results differ from this run")
            else:
                require(wire["jobs"] == assignments[index][:len(wire["jobs"])] and
                        wire["results"][:len(responses[index])] == responses[index], "lost worker wire disagrees")
            save(folder / "wire.json", wire)
    return completed


def execute(input_path, assets, db_path, output, qemu, *, transport="serial", on_event=None):
    output.mkdir(parents=True, exist_ok=False)
    report = {"outcome": "FAIL", "cache_hit": False, "vm_boots": 0, "worker_ids": [],
              "workers": [], "jobs": [], "losses": [], "errors": [], "transport": transport}
    save(output / "results.json", {**report, "errors": ["batch invocation did not finish"]})
    try:
        jobs = read_jobs(input_path)
        require(transport in ("serial", "tcp"), "unknown transport")
        images = [json.loads((path / "boot.json").read_bytes()) for path in assets]
        require(all(image.get("profile", "serial") == ("network" if transport == "tcp" else "serial")
                    for image in images), "transport and image profile differ")
        worker_ids = [image["worker_id"] for image in images]
        require(len(worker_ids) == 2 and all(valid_uuid(worker) for worker in worker_ids)
                and worker_ids[0] != worker_ids[1], "two distinct provisioned worker UUIDs required")
        report["worker_ids"] = worker_ids
        with exclusive_batch(db_path):
            report["manifest_sha256"] = prepare_database(db_path, jobs, worker_ids)
            with Coordinator(db_path, worker_ids) as master, (output / "events.jsonl").open(
                    "x", encoding="utf-8", buffering=1) as events:
                def event(name, **fields):
                    row = {"event": name, "time_ns": time.time_ns(), **fields}
                    events.write(json.dumps(row) + "\n")
                    if on_event is not None:
                        on_event(row)

                cached = {job for job in jobs if master.status(job)["state"] == "done"}
                report["cache_hit"] = len(cached) == len(jobs)
                try:
                    remaining = sum(master.status(job)["state"] in ("queued", "running") for job in jobs)
                    cohort = 1
                    while remaining:
                        count = run_pair(master, qemu, output / f"boot-{cohort}", assets, worker_ids,
                                         jobs, report, remaining, event)
                        require(count > 0, "no completed jobs in this guest pair")
                        remaining -= count
                        cohort += 1
                finally:
                    report["jobs"] = job_report(master, jobs, cached)
                require(all(row["state"] == "done" for row in report["jobs"]), "batch has unfinished jobs")
                report["outcome"] = "PASS"
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
        report["errors"].append(str(exc))
    save(output / "results.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="UTF-8 JSONL, one {job_id,payload} per line")
    parser.add_argument("--assets-a", type=Path, required=True)
    parser.add_argument("--assets-b", type=Path, required=True)
    parser.add_argument("--db", type=Path, required=True, help="exclusive batch database path in a local directory")
    parser.add_argument("--out", type=Path, required=True, help="fresh results directory")
    parser.add_argument("--transport", choices=("serial", "tcp"), default="serial",
                        help="worker data channel; tcp requires --network images")
    parser.add_argument("--qemu", type=Path, default=shutil.which("qemu-system-x86_64")
                        or r"C:\Program Files\qemu\qemu-system-x86_64.exe")
    args = parser.parse_args()
    try:
        report = execute(args.input, [args.assets_a, args.assets_b], args.db.resolve(), args.out.resolve(), args.qemu,
                         transport=args.transport)
    except OSError as exc:
        parser.exit(1, f"{exc}\n")
    print(report["outcome"], args.out.resolve() / "results.json")
    for error in report["errors"]:
        print(error, file=sys.stderr)
    return 0 if report["outcome"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
