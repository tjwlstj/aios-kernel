"""Rebuild Room evidence from the guest stream. Exercise rejected counterexamples."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4


SCRIPT = Path(__file__).resolve().parents[1] / "framework-boot.py"
SPEC = importlib.util.spec_from_file_location("tested_framework_boot", SCRIPT)
boot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(boot)
room = boot.room


class Evidence:
    def __init__(self, root):
        self.root = root
        fixture = room.make_fixture()
        boot.save(root / "fixture.json", fixture)
        self.fs = str(uuid4())
        ids = {"room_id": str(uuid4()), "persona_id": str(uuid4())}
        self.disk = {"schema": "aios-room-volume-v1", "serial": room.MEDIA_SERIAL, "label": room.MEDIA_SERIAL,
                     "size_bytes": 33554432, "fs_uuid": self.fs, "initial_sha256": "1" * 64}
        boot.save(root / "volume.json", self.disk)
        m = {"profile": "room-volume-v1", "schema": "aios-hosted-framework-v1", "schema_version": 1,
             "kernel_sha256": "4" * 64, "initramfs_sha256": "5" * 64,
             "source_sha256": {k: "a" * 64 for k in boot.TASK_SOURCES}, "room_source_sha256": {k: "0" * 64 for k in room.ROOM_FILES}}
        boot.save(root / "framework-input.json", m)
        manifest_sha = boot.digest(root / "framework-input.json")
        iso = {"iso_sha256": "f" * 64, "framework_manifest_sha256": manifest_sha,
               "initramfs_sha256": m["initramfs_sha256"], "kernel_sha256": m["kernel_sha256"]}
        boot.save(root / "iso-input.json", iso)
        raw = root / "volume,1" / "room.raw"
        self.launch = {"argv": boot.qemu_argv("qemu", root, root / "boot.iso") + room.volume_args(raw),
                       "iso": str(root / "boot.iso"), "room_volume": str(raw), "volume_fs_uuid": self.fs,
                       "qemu_sha256": "2" * 64, "source_sha256": m["source_sha256"], "room_source_sha256": m["room_source_sha256"],
                       "sha256": {"framework.json": manifest_sha, "iso_sidecar": boot.digest(root / "iso-input.json"),
                                  "iso": iso["iso_sha256"], "vmlinuz": m["kernel_sha256"], "initramfs.cpio.gz": m["initramfs_sha256"]}}
        empty = {"state": "empty", "revision": 0, "room_id": None, "persona_id": None}
        identity = {"name": fixture["name"], "reason": fixture["reason"], "source": fixture["identity_source"]}
        task = {"text": fixture["task"], "source": fixture["task_source"]}
        r1 = {"state": "ready", "schema_version": 1, "revision": 1, **ids, "identity": identity, "next_task": None}
        r2 = {**r1, "revision": 2, "next_task": task}
        first = [empty, {"state": "approval-required", "operation": "remember", "expected_revision": 0, "proposal": identity},
                 {**empty, "identity": None, "next_task": None}, {"state": "saved", "operation": "remember", "revision": 1, **ids},
                 {"state": "approval-required", "operation": "task", "expected_revision": 1, "proposal": task}, r1,
                 {"state": "saved", "operation": "task", "revision": 2, **ids}, r2]
        self.boots = [str(uuid4()), str(uuid4())]
        for phase, records in enumerate((first, [{"state": "ready", "revision": 2, **ids}, r2]), 1):
            sub = root / f"boot-{phase}"
            sub.mkdir()
            boot.save(sub / "launch.json", self.launch)
            boot.save(sub / "process.json", {"host_killed": False, "runner_error": None, "process_exit_code": 0,
                      "pid": phase + 100, "started_ns": phase * 10, "finished_ns": phase * 10 + 5})
            boot.save(sub / "media.json", {"before": str(phase) * 64, "after": str(phase + 1) * 64})
            bid = self.boots[phase - 1]
            umount = f"{room.UNMOUNT} uuid={self.fs} boot_id={bid}"
            text = [f"{room.MOUNT} uuid={self.fs} boot_id={bid} path=/mnt/aios-room/room", boot.START,
                    "  Startup READY | 2 CPUs | RAM 468.30 MiB"]
            exchanges = []
            for i, cmd in enumerate(room.commands(fixture, phase)):
                rows = ["AIOS session closed.", umount] if cmd == "exit" else ["CHESI_ROOM " + json.dumps(records[i])]
                text.extend(["aios> " + cmd, *rows])
                exchanges.append({"command": cmd, "response": rows})
            text.extend([boot.EXIT, "[    12.237] reboot: Power down", ""])
            (sub / "serial.log").write_bytes("\r\n".join(text).encode())
            boot.save(sub / "exchanges.json", exchanges)


class RoomBootTest(unittest.TestCase):
    def test_korean_fixture_is_literal_utf8_and_legacy_commands_keep_their_exact_bytes(self):
        fixture = room.make_fixture()
        room.validate_fixture(fixture)
        first, second = room.commands(fixture, 1), room.commands(fixture, 2)
        self.assertIn("별솔 체시".encode("utf-8"), first[1].encode("utf-8"))
        self.assertIn("수첩에 그리기".encode("utf-8"), first[4].encode("utf-8"))
        self.assertNotIn(r"\u", first[1] + first[4])
        self.assertEqual(second, ("chesi status", "chesi recall", "exit"))
        legacy = {k: k + "-" + uuid4().hex for k in fixture}
        room.validate_fixture(legacy)
        old = {"name": legacy["name"], "reason": legacy["reason"], "source": legacy["identity_source"]}
        self.assertEqual(room.commands(legacy, 1)[1].encode("ascii"),
                         ("chesi remember " + json.dumps(old, separators=(",", ":"))).encode("ascii"))
        for bad in ({**fixture, "name": legacy["name"]}, {**fixture, "name": fixture["name"][:-1]},
                    {**fixture, "name": fixture["name"] + "\n"}, {**fixture, "reason": fixture["task"]},
                    {**fixture, "task": fixture["task"][:-32] + fixture["name"][-32:]}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "invalid synthetic"):
                room.validate_fixture(bad)

    def test_raw_replay_needs_two_processes_approvals_and_only_read_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            evidence = Evidence(root)
            self.assertEqual(room.verify(root, boot.check_serial)["boot_ids"], evidence.boots)
            logfile = root / "boot-2/serial.log"
            before = logfile.read_bytes()
            for source, replacement in ((b"aios> chesi recall", b"aios> chesi remember prior answer"),
                    (b'"revision": 2', b'"revision": 3'), (evidence.boots[1].encode(), evidence.boots[0].encode()),
                    (b"AIOS_ROOM_VOLUME_UNMOUNTED", b"missing unmount")):
                with self.subTest(source=source):
                    logfile.write_bytes(before.replace(source, replacement))
                    with self.assertRaises(ValueError):
                        room.verify(root, boot.check_serial)
            logfile.write_bytes(before)
            log1 = root / "boot-1/serial.log"
            before = log1.read_bytes()
            log1.write_bytes(before.replace(b"aios> chesi approve", b"aios> chesi status", 1))
            with self.assertRaisesRegex(ValueError, "guest input"):
                room.verify(root, boot.check_serial)

    def test_launch_media_and_overlap_counterexamples(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = Evidence(root)
            self.assertIn("volume,,1", fixture.launch["argv"][-3])
            for name, replacement in [("launch.json", {"argv": fixture.launch["argv"] + ["-nic", "user"]}),
                    ("media.json", {"before": "f" * 64}), ("process.json", {"started_ns": 12}),
                    ("process.json", {"host_killed": True}), ("process.json", {"pid": 101})]:
                with self.subTest(name=name, replacement=replacement):
                    path = root / "boot-2" / name
                    old = path.read_bytes()
                    boot.save(path, {**json.loads(old), **replacement})
                    with self.assertRaises(ValueError):
                        room.verify(root, boot.check_serial)
                    path.write_bytes(old)

    def test_missing_volume_must_refuse_before_any_console_and_power_off(self):
        serial = b"AIOS_ROOM_VOLUME_ERROR reason=missing-device\nAIOS_FRAMEWORK_EXIT code=1\n[  5.234] reboot: Power down\n"
        boot.check_missing(serial)
        for bad in (serial + b"more\n", serial.replace(b"code=1", b"code=0"),
                    serial.replace(b"missing-device", b"filesystem-identity"), b"aios> \n" + serial,
                    boot.START.encode() + b"\n" + serial, serial.replace(b"reboot: Power down", b"no shutdown")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                boot.check_missing(bad)

    def test_old_medium_cannot_launch_acceptance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = root / "room.raw"
            raw.write_bytes(b"edited")
            with patch("framework_room_volume.inspect_volume", return_value={"initial_sha256": "a" * 64}), \
                 patch("framework_room_volume.create_private_directory", side_effect=lambda p: p.mkdir()), \
                 patch.object(boot, "start_owned_guest") as start:
                _, verdict = boot.run_managed(root, root / "out", "qemu", root / "boot.iso", raw, interactive=False)
            self.assertEqual(verdict["outcome"], "FAIL")
            self.assertIn("fresh unused", verdict["reason"])
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
