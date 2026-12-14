import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import framework_room_volume as volume


def write_test_superblock(path, identity):
    header = bytearray(1024)
    struct.pack_into("<I", header, 4, volume.SIZE // 1024)
    struct.pack_into("<H", header, 56, 0xef53)
    struct.pack_into("<II", header, 92, 4, 0x40)
    header[104:120] = UUID(identity).bytes
    header[120:136] = volume.LABEL.encode("ascii").ljust(16, b"\0")
    with path.open("r+b") as stream:
        stream.seek(1024)
        stream.write(header)


class VolumeTests(unittest.TestCase):
    def test_create_only_and_reopen_mutable_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "volume"
            raw = volume.create(directory, write_test_superblock)
            initial = volume.inspect_volume(raw)
            with raw.open("r+b") as stream:
                stream.seek(16384)
                stream.write(b"fixture")
            self.assertEqual(initial, volume.inspect_volume(raw))
            self.assertNotEqual(volume.digest(raw), initial["initial_sha256"])
            with self.assertRaises(FileExistsError):
                volume.create(directory, lambda *_: self.fail("reformatted an existing volume"))

    def test_invalid_identity_geometry_and_hardlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "volume"
            raw = volume.create(directory, write_test_superblock)
            manifest = directory / "volume.json"
            original = manifest.read_bytes()
            wrong = json.loads(original)
            wrong["fs_uuid"] = "00000000-0000-4000-8000-000000000000"
            manifest.write_text(json.dumps(wrong))
            with self.assertRaisesRegex(ValueError, "provisioning record"):
                volume.inspect_volume(raw)
            manifest.write_bytes(original)
            alias = directory / "alias"
            alias.hardlink_to(raw)
            with self.assertRaises(ValueError):
                volume.inspect_volume(raw)
            alias.unlink()
            with raw.open("r+b") as stream:
                stream.seek(1024 + 4)
                stream.write(b"\x01\x00\x00\x00")
            with self.assertRaisesRegex(ValueError, "ext4"):
                volume.inspect_volume(raw)

    def test_failed_format_cannot_be_opened_or_retried_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "incomplete"
            with self.assertRaisesRegex(ValueError, "ext4"):
                volume.create(directory, lambda *_: None)
            self.assertFalse((directory / "volume.json").exists())
            with self.assertRaises(FileExistsError):
                volume.create(directory, write_test_superblock)
