import gzip
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_framework_image as builder

sys.path.insert(0, str(builder.HOSTED))
from aios_console.shell import source_hashes


class FrameworkImageTests(unittest.TestCase):
    def test_console_payload_matches_live_console_provenance(self):
        entries, hashes = builder.console_files(builder.HOSTED)
        self.assertEqual(hashes, source_hashes())
        self.assertEqual(set(entries), {"opt/aios/" + name for name in hashes})
        for name, (mode, data) in entries.items():
            self.assertEqual(mode, stat.S_IFREG | 0o444)
            self.assertEqual(hashlib.sha256(data).hexdigest(), hashes[name.removeprefix("opt/aios/")])

    def test_changed_module_and_wrong_modloop_fail_before_packaging(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            with mock.patch.object(builder, "run7", return_value=b"other modloop"):
                with self.assertRaisesRegex(ValueError, "wrong Alpine"):
                    builder.usb_files("7z", work / "iso", work)
            with mock.patch.object(builder, "MODLOOP_SHA256", hashlib.sha256(b"known").hexdigest()), \
                    mock.patch.object(builder, "run7", side_effect=(b"known", b"other module")):
                with self.assertRaisesRegex(ValueError, "wrong pinned kernel module"):
                    builder.usb_files("7z", work / "iso", work)

    def test_volume_superblock_matches_exact_label_type_and_nonzero_uuid(self):
        expected = UUID("74ae77ba-1584-491a-9302-a79d9352cf0c")
        header = bytearray(1024)
        header[56:58] = b"\x53\xef"
        header[96] = 0x40
        header[104:120] = expected.bytes
        header[120:136] = b"AIOS_ROOM_DATA".ljust(16, b"\0")
        self.assertEqual(builder.filesystem_uuid(bytes(header)), str(expected))
        for start, end in ((56, 58), (96, 100), (104, 120), (120, 136)):
            with self.subTest(offset=start), self.assertRaisesRegex(ValueError, "filesystem-identity"):
                changed = header[:]
                changed[start:end] = bytes(end - start)
                builder.filesystem_uuid(bytes(changed))
        with self.assertRaisesRegex(ValueError, "filesystem-identity"):
            builder.filesystem_uuid(bytes(header[:-1]))

    @unittest.skipUnless(os.name == "posix" and getattr(os, "geteuid", lambda: -1)() == 0,
                         "root-only guest ownership logic requires a private POSIX test directory")
    def test_existing_wrong_owner_and_link_untouched(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            room = root / "room"
            room.mkdir(mode=0o750)
            before = room.stat()
            with self.assertRaisesRegex(ValueError, "room-directory"):
                builder.prepare_room(root)
            after = room.stat()
            self.assertEqual((before.st_mode, before.st_uid, before.st_gid),
                             (after.st_mode, after.st_uid, after.st_gid))
            room.rmdir()
            target = root / "unrelated"
            target.mkdir()
            room.symlink_to(target, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "room-directory"):
                builder.prepare_room(root)
            self.assertTrue(room.is_symlink())
            room.unlink()
            builder.prepare_room(root)
            self.assertEqual((room.stat().st_uid, room.stat().st_gid, stat.S_IMODE(room.stat().st_mode)),
                             (1000, 1000, 0o700))
            builder.prepare_room(root)

    def test_volume_helper_requires_explicit_profile(self):
        basic, persistent = builder.init_script(), builder.init_script(room_volume=True)
        self.assertNotIn(b"AIOS_ROOM_DIR", basic)
        self.assertNotIn(b"aios-room-volume.py", basic)
        self.assertIn(b"AIOS_ROOM_DIR=/mnt/aios-room/room", persistent)
        self.assertLess(persistent.index(b"aios-room-volume.py mount"), persistent.index(b"export AIOS_ROOM_DIR"))
        self.assertLess(persistent.index(b"aios-room-volume.py unmount"), persistent.index(b"AIOS_FRAMEWORK_EXIT"))
        self.assertNotIn(b"mkfs", persistent)
        helper = builder.volume_program()
        compile(helper, "/opt/aios-room-volume.py", "exec")
        self.assertEqual(set(builder.ROOM_SOURCES), {"aios_console/room_console.py",
                                                     "aios_room/__init__.py", "aios_room/store.py"})

    def test_manifest_matches_generated_artifacts_and_refuses_reuse(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            disk, kernel, output = work / "disk", work / "kernel", work / "output"
            disk.write_bytes(b"test-disk")
            kernel.write_bytes(b"test-kernel")
            with mock.patch.object(builder, "DISK_SHA256", builder.digest(disk)), \
                    mock.patch.object(builder, "KERNEL_SHA256", builder.digest(kernel)), \
                    mock.patch.object(builder, "run7"), mock.patch.object(builder, "usb_files", return_value={}), \
                    mock.patch.object(builder, "export_runtime", return_value={}):
                manifest = builder.build_image(disk, kernel, "7z", work / "iso", output)
                with self.assertRaises(FileExistsError):
                    builder.build_image(disk, kernel, "7z", work / "iso", output)
                volume_output = work / "volume"
                persistent = builder.build_image(disk, kernel, "7z", work / "iso", volume_output,
                                                 room_volume=True)
            self.assertEqual(manifest, json.loads((output / "framework.json").read_text("utf-8")))
            self.assertEqual(manifest["kernel_sha256"], builder.digest(output / "vmlinuz"))
            image = output / "initramfs.cpio.gz"
            self.assertEqual(manifest["initramfs_sha256"], builder.digest(image))
            archive = gzip.decompress(image.read_bytes())
            self.assertIn(builder.init_script(), archive)
            self.assertIn(b"opt/aios/aios-console.py\0", archive)
            self.assertEqual(manifest["source_sha256"], source_hashes())
            self.assertNotIn("profile", manifest)
            self.assertNotIn("room_source_sha256", manifest)
            self.assertEqual(persistent["profile"], "room-volume-v1")
            self.assertEqual(persistent["room_source_sha256"],
                             {name: builder.digest(builder.HOSTED / name) for name in builder.ROOM_SOURCES})
            self.assertEqual(persistent["source_sha256"], manifest["source_sha256"])
            self.assertNotEqual(persistent["initramfs_sha256"], manifest["initramfs_sha256"])
            volume_archive = gzip.decompress((volume_output / "initramfs.cpio.gz").read_bytes())
            for name in builder.ROOM_SOURCES:
                member = f"opt/aios/{name}\0".encode()
                self.assertIn(member, volume_archive)
                self.assertNotIn(member, archive)
            self.assertIn(builder.volume_program(), volume_archive)


if __name__ == "__main__":
    unittest.main()
