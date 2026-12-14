#!/usr/bin/env python3
"""Compare a bounded Lean execution with the public RoomStore on one synthetic history.

    py -3 tools/research/formal/room/check.py --lean <path-to-lean>

The reports and private synthetic databases remain in build/room-formal/.
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "hosted/linux"))
from aios_room.store import RoomError, RoomStore


def request():
    return str(uuid.uuid4())


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def synthetic_trace(run):
    if os.name == "nt":
        # Children of this newly allocated directory inherit only the running owner's grant.
        csv_row = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"], encoding="oem")
        sid = next(csv.reader(csv_row.splitlines()))[1]
        subprocess.run(["icacls", str(run), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
                       check=True, stdout=subprocess.DEVNULL)
    primary = RoomStore(run / "left")
    twin = RoomStore(run / "right")
    rows = []

    def observe(label, store, operation, kwargs, refusal=None):
        try:
            returned = operation(**kwargs)
        except RoomError as exc:
            if refusal != str(exc):
                raise
            accepted = False
        else:
            if refusal or returned != store.projection():
                raise ValueError(f"unexpected store result in {label}")
            accepted = True
        projection = RoomStore(store.root).projection()
        rows.append({"step": label, "accepted": accepted, "projection": projection})

    init = dict(name="Chesi", reason="watch", identity_source="note-1", next_task="chart",
                task_source="task-note", private_memo="initial memo", request_id=request())
    observe("initialized", primary, primary.initialize, init)
    # All SQLite transactions are closed. Compare two revisions differing only in their private memo.
    twin.root.mkdir(mode=0o700)
    shutil.copy2(primary.path, twin.path)
    for label, store, value in [("keep-left", primary, "left memo"), ("keep-right", twin, "right memo")]:
        observe(label, store, store.update, dict(private_memo=value, expected_revision=1, request_id=request()))
        if store.owner_view()["private_memo"] != value:
            raise ValueError(f"private memo setup failed in {label}")
    update = dict(reason="map", identity_source="note-2", expected_revision=2, request_id=request())
    observe("approve", primary, primary.update, update)
    observe("stale", primary, primary.update, dict(update, request_id=request()), "stale-revision")
    observe("conflict", primary, primary.update, dict(update, name="Lumen"), "idempotency-conflict")
    observe("revoke", primary, primary.revoke, dict(field="identity", expected_revision=3, request_id=request()))
    observe("old-update", primary, primary.update, update)
    observe("old-init", primary, primary.initialize, init)
    observe("restore", primary, primary.update, dict(name="Lumen", reason="light", identity_source="note-3",
                                                   expected_revision=4, request_id=request()))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean", default="lean", help="pinned compiler or elan proxy on PATH")
    lean = parser.parse_args().lean
    parent = REPO / "build/room-formal"
    parent.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="comparison-", dir=parent))
    print(run, flush=True)
    version = subprocess.check_output([lean, "--version"], cwd=HERE, text=True).strip()
    pin = (HERE / "lean-toolchain").read_text().strip().split(":v")[-1]
    if f"version {pin}," not in version or "819816b2e0a3bf405af45ae5c7af2491d8f5bee6" not in version:
        raise ValueError(f"unexpected Lean compiler: {version}")
    env = {**os.environ, "LEAN_PATH": str(run)}
    subprocess.run([lean, "-o", str(run / "IdentityGate.olean"), "IdentityGate.lean"],
                   cwd=HERE, env=env, check=True)
    actual = synthetic_trace(run)
    write_json(run / "python.json", actual)
    first = actual[0]["projection"]
    output = subprocess.check_output([lean, "--run", "Conformance.lean", first["room_id"], first["persona_id"]],
                                     cwd=HERE, env=env, encoding="utf-8")
    expected = [json.loads(line) for line in output.splitlines()]
    write_json(run / "lean.json", expected)
    # Canonical JSON comparison also distinguishes booleans from integers.
    same = json.dumps(expected, sort_keys=True) == json.dumps(actual, sort_keys=True)
    files = [HERE / "IdentityGate.lean", HERE / "Conformance.lean", Path(__file__),
             REPO / "hosted/linux/aios_room/store.py"]
    write_json(run / "result.json", {"pass": same, "compiler": version, "python": sys.version,
               "steps": [row["step"] for row in actual],
               "sources": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}})
    if not same:
        raise ValueError(f"Lean and Python traces differ in {run}")
    print(f"Matched {len(actual)} projections and transition outcomes")


if __name__ == "__main__":
    main()
