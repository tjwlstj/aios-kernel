#!/usr/bin/env python3
"""One Linux guest's SHA-256 worker on a private, raw serial JSON-lines channel.

The image-provisioned worker UUID labels this VM. It is not hardware attestation.
Requests and replay records are scoped to the active worker and Linux boot.
"""
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path


WORKER_ID_PATH = Path("/etc/aios-vm-worker-id")
PROC = Path("/proc")
MAX_PAYLOAD = 4096
MAX_FRAME = 32768  # Allows all 4096 bytes to be represented by JSON escape sequences.
MAX_JOBS = 128
TARGET_FIELDS = {"v", "type", "worker_id", "boot_id"}


def valid_uuid(value, version=None):
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return (parsed.variant == uuid.RFC_4122 and str(parsed) == value
            and (version is None or parsed.version == version))


def identify(worker_id_path, proc):
    worker_id = worker_id_path.read_text(encoding="ascii").rstrip("\n")
    boot_id = (proc / "sys/kernel/random/boot_id").read_text(encoding="ascii").rstrip("\n")
    if not valid_uuid(worker_id) or not valid_uuid(boot_id, 4) or worker_id == boot_id:
        raise ValueError("invalid guest identity")
    with (proc / "cpuinfo").open(encoding="ascii", errors="replace") as stream:
        cpu_count = sum(line.partition(":")[0].strip() == "processor" for line in stream)
    mem_total = None
    with (proc / "meminfo").open(encoding="ascii") as stream:
        for line in stream:
            fields = line.split()
            if len(fields) == 3 and fields[0] == "MemTotal:" and fields[2] == "kB":
                mem_total = int(fields[1])
                break
    if not cpu_count or mem_total is None or mem_total <= 0:
        raise ValueError("unavailable guest resources")
    return {"v": 1, "type": "READY", "worker_id": worker_id, "boot_id": boot_id,
            "pid": os.getpid(), "uid": os.getuid(), "cpu_count": cpu_count,
            "mem_total_kib": mem_total, "capabilities": ["sha256"]}


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


class Worker:
    def __init__(self, ready):
        self.target = {"v": 1, "worker_id": ready["worker_id"], "boot_id": ready["boot_id"]}
        self.jobs = {}
        self.leases = set()

    def error(self, code):
        return {**self.target, "type": "ERROR", "code": code}

    def handle(self, frame):
        try:
            request = json.loads(frame.decode("utf-8"), object_pairs_hook=unique_keys)
        except (ValueError, RecursionError):
            return self.error("invalid-json")
        if not isinstance(request, dict) or type(request.get("v")) is not int or request["v"] != 1:
            return self.error("invalid-request")
        operation = request.get("type")
        if operation not in ("JOB", "STOP"):
            return self.error("invalid-request")
        expected = TARGET_FIELDS if operation == "STOP" else TARGET_FIELDS | {"job_id", "lease_id", "payload"}
        if set(request) != expected:
            return self.error("invalid-request")
        if request["boot_id"] != self.target["boot_id"]:
            return self.error("stale-boot")
        if request["worker_id"] != self.target["worker_id"]:
            return self.error("wrong-worker")
        if operation == "STOP":
            return {**self.target, "type": "STOPPED", "completed": len(self.jobs)}

        job = request["job_id"]
        lease = request["lease_id"]
        if not valid_uuid(job, 4) or not valid_uuid(lease, 4) or job == lease:
            return self.error("invalid-id")
        if not isinstance(request["payload"], str):
            return self.error("invalid-payload")
        try:
            payload = request["payload"].encode("utf-8")
        except UnicodeEncodeError:
            return self.error("invalid-payload")
        if len(payload) > MAX_PAYLOAD:
            return self.error("payload-too-large")
        previous = self.jobs.get(job)
        if previous is not None:
            old_lease, old_payload, digest = previous
            if old_lease != lease or old_payload != payload:
                return self.error("job-conflict")
        else:
            if lease in self.leases:
                return self.error("lease-conflict")
            if len(self.jobs) >= MAX_JOBS:
                return self.error("capacity")
            digest = hashlib.sha256(payload).hexdigest()
            self.jobs[job] = (lease, payload, digest)
            self.leases.add(lease)
        return {**self.target, "type": "RESULT", "job_id": job, "lease_id": lease,
                "sha256": digest, "size_bytes": len(payload), "replayed": previous is not None}


def emit(output, value):
    output.write(json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n")
    output.flush()


def serve(ready, incoming, outgoing):
    worker = Worker(ready)
    emit(outgoing, ready)
    while True:
        frame = incoming.readline(MAX_FRAME + 1)
        if not frame:
            return 2
        if len(frame) > MAX_FRAME:
            while frame and not frame.endswith(b"\n"):
                frame = incoming.readline(MAX_FRAME + 1)
            response = worker.error("frame-too-large")
        elif not frame.endswith(b"\n"):
            emit(outgoing, worker.error("incomplete-frame"))
            return 2
        else:
            response = worker.handle(frame)
        emit(outgoing, response)
        if response["type"] == "STOPPED":
            return 0


def main():
    try:
        ready = identify(WORKER_ID_PATH, PROC)
        return serve(ready, sys.stdin.buffer, sys.stdout.buffer)
    except (OSError, ValueError) as exc:
        print("AIOS VM worker:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
