from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

from lib.chesi_auto import STATUS, fields, text_section, verified_status
from lib.common import ToolError


class NativeAuditEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.line = ("[CHESI] auto state=done run=7 reason=verified target=kernel-text bytes=9000 "
                     "scan=9000 verify=9000 steps=12 step_budget=72 initial_chunk=256 next_chunk=4096 "
                     "learned_chunk=4096 adjustments=4 last_bytes=808 last_ns=24425 target_ns=200000 "
                     "crc1=123 crc2=123")

    def test_requires_actual_elf_crc_and_two_full_budgeted_sweeps(self):
        def check(text):
            status = fields(text, "[CHESI] auto ", STATUS)
            verified_status(status, 9000, 123, 7, "done", "verified")
        check(self.line)
        for old, new in (("crc2=123", "crc2=0"), ("crc1=123", "crc1=234"),
                         ("verify=9000", "verify=8999"), ("steps=12", "steps=73"),
                         ("steps=12", "steps=1"), ("last_ns=24425", "last_ns=0"),
                         ("run=7", "run=07"), ("state=done", "state=scan"),
                         ("crc2=123", "crc2=123 crc2=123")):
            with self.subTest(change=(old, new)), self.assertRaises(ToolError):
                check(self.line.replace(old, new))

    def test_rejects_truncated_or_non_elf_oracle(self):
        for data in (b"", bytes(64), b"\x7fELF" + bytes(28)):
            with self.subTest(size=len(data)), self.assertRaises(ToolError):
                text_section(data)

    def test_native_poll_boundaries(self):
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not compiler:
            self.skipTest("a native GCC-compatible C compiler is required")
        project = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / ("clock.exe" if os.name == "nt" else "clock")
            subprocess.run([compiler, "-std=gnu11", "-ffreestanding", "-Wall", "-Wextra", "-Werror",
                            "-I", str(project / "kernel/include"), str(Path(__file__).with_name("chesi_auto_clock.c")),
                            "-o", str(binary)], check=True, timeout=30)
            subprocess.run([str(binary)], check=True, timeout=5)
