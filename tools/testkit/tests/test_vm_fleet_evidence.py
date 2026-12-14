"""Post-run acceptance tests. Set AIOS_VM_FLEET_TEST_RUN for a saved full QEMU run."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing

from lib.vm_fleet_evidence import _check_masters, _qemu_fields, verify_fleet
from lib.vm_worker_guest import command


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def read_jsonl(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class FleetProtocolTests(unittest.TestCase):
    def test_qemu_path_commas_round_trip_without_consuming_other_options(self):
        worker = Path("lab,one,,two") / "worker-a"
        tftp, pcap = worker / "tftp", worker / "network.pcap"
        args = command(Path("qemu"), tftp, pcap, "52:54:00:12:34:56")
        self.assertEqual(_qemu_fields(args[args.index("-netdev") + 1]),
                         ["user", "id=lab", "restrict=on", "ipv6=off", "tftp=" + tftp.resolve().as_posix(),
                          "bootfile=boot.ipxe"])
        self.assertEqual(_qemu_fields(args[-1]), ["filter-dump", "id=wire", "netdev=lab", "file=" + pcap.resolve().as_posix()])
        self.assertEqual(_qemu_fields("user,tftp=path,,,hostfwd=tcp"),
                         ["user", "tftp=path,", "hostfwd=tcp"])
        for bad in ("user,restrict=on,,hostfwd=tcp", "filter-dump,file=bad\0path"):
            with self.subTest(argument=bad), self.assertRaises(ValueError):
                _qemu_fields(bad)

    def test_empty_run_and_duplicate_json_fields_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                verify_fleet(root)
            (root / "events.jsonl").write_bytes(b'{"seq":1,"seq":1,"event":"ready"}\n')
            with self.assertRaisesRegex(ValueError, "duplicate JSON field"):
                verify_fleet(root)

    def test_raw_master_decisions_and_process_receipts_are_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = {s: {"worker_id":"worker-" + s, "boot_id":"boot-" + s} for s in "ab"}
            jobs = {k: {"lease_id":"test-lease-" + k} for k in ("xa","yb")}
            frame = {"lease_id":"test-old-lease"}
            restart = {"previous_pid":27,"pid":41}
            proc = {"a":{"pid":11},"b":{"pid":23}}
            events = [{"event":"ready","worker":"a","frame":target["a"]}, {"event":"master-reopened"},
                      {"event":"rejected","reason":"stale-lease","frame":frame}]
            records = [
                ([{"op":"register","ready":target["a"]}], [{"ok":True,"value":None}]),
                ([{"op":"pending",**target["a"]}, {"op":"pending",**target["b"]}, {"op":"accept","frame":frame}],
                 [{"ok":True,"value":jobs["xa"]}, {"ok":True,"value":jobs["yb"]}, {"ok":False,"error":"stale-lease"}])
            ]
            for i, (requests, replies) in enumerate(records, 1):
                path = root / ("master-" + str(i))
                path.mkdir()
                pid = restart["previous_pid" if i == 1 else "pid"]
                write_json(path / "process.json", {"pid":pid,"host_killed":i == 1,"runner_error":None,
                                                   "process_exit_code":1 if i == 1 else 0})
                write_json(path / "launch.json", ["python","/tools/hosted/vm_worker_master.py","--db","/lab/master.sqlite",
                                                  "--worker-id","worker-a","--worker-id","worker-b"])
                write_jsonl(path / "requests.jsonl", requests)
                write_jsonl(path / "replies.jsonl", replies)
            def replay():
                return _check_masters(root, events, target, jobs, {}, restart, proc)
            self.assertEqual(replay(), [1,3])
            raw_file = root / "master-2/replies.jsonl"
            original = raw_file.read_bytes()
            wrong_rows = read_jsonl(raw_file)
            wrong_rows[-1] = {"ok": True,"value":True}
            write_jsonl(raw_file, wrong_rows)
            with self.assertRaisesRegex(ValueError, "raw coordinator"):
                replay()
            raw_file.write_bytes(original)
            p = root / "master-1/process.json"
            value = json.loads(p.read_bytes())
            value["host_killed"] = False
            write_json(p, value)
            with self.assertRaisesRegex(ValueError, "coordinator lifetime"):
                replay()


class RecordedFleetTests(unittest.TestCase):
    def test_preserved_run_and_mutated_copies(self):
        configured = os.environ.get("AIOS_VM_FLEET_TEST_RUN")
        if not configured:
            self.skipTest("set AIOS_VM_FLEET_TEST_RUN to a complete two-worker QEMU recording")
        original = Path(configured).resolve(strict=True)
        report = verify_fleet(original)
        self.assertEqual(report["event_count"], 25)
        self.assertEqual(report["master_request_reply_counts"], [6,18])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "recording"
            # Copies isolate all mutations, including SQLite pages, from the user's preserved recording.
            shutil.copytree(original, root)
            launch_file = root / "worker-a/launch.json"
            original_launch = launch_file.read_bytes()
            arguments = json.loads(original_launch)
            for option in ("-netdev", "-object"):
                pos = arguments.index(option) + 1
                arguments[pos] = arguments[pos].replace("/worker-a/", ",,lab/worker-a/")
            write_json(launch_file, arguments)
            self.assertEqual(verify_fleet(root), report)
            arguments[arguments.index("-netdev") + 1] += ",hostfwd=tcp::23456-:22"
            write_json(launch_file, arguments)
            with self.assertRaisesRegex(ValueError, "private TFTP boot network"):
                verify_fleet(root)
            launch_file.write_bytes(original_launch)
            cases = [
                ("worker-a/serial.log", "raw guest frame mismatch",
                 lambda b: b.replace(b'"type":"RESULT"', b'"type":"ERROR"', 1)),
                ("worker-b/serial.log", "orderly shutdown",
                 lambda b: b.replace(b"AIOS_VM_WORKER_POWEROFF", b"missing-poweroff")),
                ("worker-a/process.json", "host-initiated loss",
                 lambda b: json.dumps(dict(json.loads(b), host_killed=False)).encode()),
                ("worker-a/launch.json", "unexpected QEMU",
                 lambda b: json.dumps(json.loads(b) + ["-drive", "file=elsewhere.raw"]).encode()),
                ("worker-b/pxe.json", "raw capture",
                 lambda b: json.dumps(dict(json.loads(b), guest_mac="52:54:00:12:34:56")).encode()),
                ("worker-a/network.pcap", "truncated pcap", lambda b: b[:-1]),
                ("master-2/replies.jsonl", "raw coordinator",
                 lambda b: b.replace(b'{"ok":false,"error":"stale-lease"}', b'{"ok":true,"value":true}', 1)),
                ("master-2/requests.jsonl", "raw coordinator",
                 lambda b: b.replace(b'"op":"pending"', b'"op":"claim"', 1)),
                ("master-2/process.json", "coordinator lifetime",
                 lambda b: json.dumps(dict(json.loads(b), pid=1)).encode()),
                ("events.jsonl", "missing or ambiguous resubmitted",
                 lambda b: b.replace(b'"event": "resubmitted"', b'"event": "submitted-again"', 1)),
            ]
            for filename, message, change in cases:
                with self.subTest(file=filename):
                    p = root / filename
                    old = p.read_bytes()
                    new = change(old)
                    self.assertNotEqual(hashlib.sha256(old).digest(), hashlib.sha256(new).digest())
                    p.write_bytes(new)
                    try:
                        with self.assertRaisesRegex(ValueError, message):
                            verify_fleet(root)
                    finally:
                        p.write_bytes(old)
            with closing(sqlite3.connect(root / "master.sqlite")) as db:
                db.execute("UPDATE jobs SET digest=? WHERE state='cancelled'", ("0" * 64,))
                db.commit()
            with self.assertRaisesRegex(ValueError, "SQLite final assignment"):
                verify_fleet(root)
            self.assertEqual(verify_fleet(original), report)
