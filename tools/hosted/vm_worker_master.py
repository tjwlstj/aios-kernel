#!/usr/bin/env python3
"""Control a local diskless-worker queue using one JSON request and reply per line."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hosted" / "linux"))
from aios_vm_coordinator import Coordinator
from aios_vm_worker import unique_keys


def serve(coordinator, source, sink):
    actions = {
        "register": (coordinator.register, ("ready",)),
        "submit": (coordinator.submit, ("payload",)),
        "claim": (coordinator.claim, ("worker_id", "boot_id")),
        "pending": (coordinator.pending, ("worker_id", "boot_id")),
        "accept": (coordinator.accept, ("frame",)),
        "offline": (coordinator.offline, ("worker_id", "boot_id")),
        "cancel": (coordinator.cancel, ("job_id",)),
        "status": (coordinator.status, ("job_id",)),
    }
    for line in source:
        try:
            request = json.loads(line, object_pairs_hook=unique_keys)
            if not isinstance(request, dict) or not isinstance(request.get("op"), str):
                raise ValueError("expected an object with an operation")
            if request["op"] not in actions:
                raise ValueError("unknown operation")
            action, fields = actions[request["op"]]
            if request["op"] == "submit" and "job_id" in request:
                fields = ("payload", "job_id")
            if set(request) != {"op", *fields}:
                raise ValueError("unexpected operation fields")
            value = action(*(request[key] for key in fields))
            reply = {"ok": True, "value": value}
        except (ValueError, KeyError, TypeError, RecursionError) as error:
            reply = {"ok": False, "error": str(error)}
        sink.write(json.dumps(reply, separators=(",", ":")) + "\n")
        sink.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--worker-id", action="append", required=True,
                        help="provisioned worker UUID (repeat for each worker)")
    args = parser.parse_args()
    with Coordinator(args.db, args.worker_id) as coordinator:
        serve(coordinator, sys.stdin, sys.stdout)


if __name__ == "__main__":
    main()
