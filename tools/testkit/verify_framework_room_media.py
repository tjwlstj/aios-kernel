"""Check the recovered Room database directly from a completed synthetic QEMU disk."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys

from lib import framework_room as room

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hosted"))
from framework_room_volume import digest, inspect_volume, local_path
from image_host_lock import image_lock


def operation_digest(command, revision, fields):
    payload = json.dumps([command, revision, fields], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return room.sha(payload.encode("utf-8"))


def inspect_database(contents, fixture, proof):
    room.require(contents.startswith(b"SQLite format 3\x00"), "invalid Room database header")
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(contents)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        room.require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity check failed")
        room.require(db.execute("PRAGMA application_id").fetchone() == (0x41524F4D,)
                     and db.execute("PRAGMA user_version").fetchone() == (1,), "unexpected Room format")
        tables = db.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name").fetchall()
        room.require(tables == [("operations",), ("room",)], "unexpected database objects for synthetic trial")
        rows = db.execute("""SELECT singleton, room_id, persona_id, revision, name, reason, identity_source,
                             next_task, task_source, private_memo FROM room""").fetchall()
        expected = (1, proof["room_id"], proof["persona_id"], 2, fixture["name"], fixture["reason"],
                    fixture["identity_source"], fixture["task"], fixture["task_source"], "")
        room.require(rows == [expected], "recovered database differs from approved guest records")
        operations = db.execute("SELECT request_id, digest, revision FROM operations ORDER BY revision").fetchall()
    identity = {key: fixture[key] for key in ("name", "reason", "identity_source")}
    identity.update(next_task=None, task_source=None, private_memo="")
    task = {"next_task": fixture["task"], "task_source": fixture["task_source"]}
    room.require([(digest_value, rev) for _, digest_value, rev in operations] == [
        (operation_digest("initialize", 0, identity), 1), (operation_digest("update", 1, task), 2)
    ], "approval ledger differs from the two approved commands")
    requests = [request for request, _, _ in operations]
    room.require(all(room.canonical_uuid(v) for v in requests) and len(set(requests)) == 2, "invalid approval IDs")
    return {"sqlite_integrity_check": "ok", "database_sha256": room.sha(contents), "database_bytes": len(contents),
            "revision": 2, "approved_revisions": [1, 2], "matching_fields": 5}


def inspect_trial(trial, raw, sevenzip):
    record = room.read(trial, "verdict.json")
    modes = {"two-cold-boots": "--verify-room", "room-power-cut": "--verify-room-power-cut"}
    room.require(record.get("outcome") == "PASS" and record.get("mode") in modes, "expected a finished Room proof")
    process = subprocess.run([sys.executable, "-B", "-X", "utf8", str(HERE / "framework-boot.py"),
                              modes[record["mode"]], str(trial)], capture_output=True, check=True, timeout=60)
    proof = json.loads(process.stdout)
    room.require(proof.get("outcome") == "PASS" and proof["restored_revision"] == 2, "serial replay failed")
    raw = local_path(raw)
    sevenzip = shutil.which(str(sevenzip))
    room.require(sevenzip, "local 7-Zip CLI required")
    with image_lock(raw.parent, root=raw.parent):
        volume = inspect_volume(raw)
        disk_hash = digest(raw)
        room.require(volume["fs_uuid"] == proof["fs_uuid"] and disk_hash == proof["final_sha256"],
                     "disk does not match the completed recovery proof")
        listing = subprocess.check_output([sevenzip, "l", "-tExt", "-slt", "-ba", "-sccUTF-8", "--",
                                           str(raw), "room/*"], timeout=30).decode("utf-8")
        entries = re.findall(r"(?m)^Path = (.+)$", listing.replace("\r", "").replace("\\", "/"))
        room.require(entries == ["room/room.sqlite3"], "recovered Room directory has missing or extra files")
        db_bytes = subprocess.check_output([sevenzip, "x", "-tExt", "-so", "--", str(raw), "room/room.sqlite3"],
                                           timeout=30)
        result = inspect_database(db_bytes, room.read(trial, "fixture.json"), proof)
        room.require(digest(raw) == disk_hash, "managed disk changed during inspection")
    return {"outcome": "PASS", "mode": record["mode"], "fs_uuid": proof["fs_uuid"], "disk_sha256": disk_hash,
            "room_id": proof["room_id"], "persona_id": proof["persona_id"],
            "sevenzip_sha256": digest(Path(sevenzip)), "sqlite_version": sqlite3.sqlite_version, **result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--room-volume", type=Path, required=True)
    parser.add_argument("--sevenzip", default="7z")
    parser.add_argument("--out", type=Path, help="new optional JSON result")
    args = parser.parse_args()
    try:
        result = inspect_trial(args.trial.resolve(), args.room_volume, args.sevenzip)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError) as exc:
        result = {"outcome": "FAIL", "error": str(exc)}
    data = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with args.out.open("x", encoding="utf-8") as stream:
            stream.write(data + "\n")
    print(data)
    return int(result["outcome"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
