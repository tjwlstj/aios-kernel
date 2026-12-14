"""Drive the two Windows launchers with redirected input, without starting a VM."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]


@unittest.skipUnless(os.name == "nt", "requires Windows cmd.exe")
class FrameworkLauncherInputTests(unittest.TestCase):
    def test_file_and_pipe_reach_the_interactive_runner_unchanged(self):
        commands = ["chesi status", 'chesi task {"text":"한글","source":"로컬"}', "exit"]
        data = ("\r\n".join(commands) + "\r\n").encode("utf-8")
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary) / "framework with spaces"
            for profile in ("aios-framework/basic", "aios-framework-room/durable"):
                iso = stage / "build" / profile / "bios/aios-framework.iso"
                iso.parent.mkdir(parents=True)
                iso.touch()
            for name in ("OPEN_AIOS_VM.cmd", "OPEN_AIOS_ROOM_VM.cmd"):
                shutil.copyfile(ROOT / name, stage / name)
            runner = stage / "tools/testkit/framework-boot.py"
            runner.parent.mkdir(parents=True)
            runner.write_text(
                "import json, sys\n"
                "print(json.dumps({'argv':sys.argv[1:], 'commands':sys.stdin.read().splitlines()}))\n",
                encoding="utf-8")
            input_file = stage / "input.txt"
            input_file.write_bytes(data)
            for launcher, room in (("OPEN_AIOS_VM.cmd", False), ("OPEN_AIOS_ROOM_VM.cmd", True)):
                command = [os.environ["COMSPEC"], "/d", "/c", launcher, "--qemu", "absent-test-qemu.exe"]
                for kind in ("file", "pipe"):
                    with self.subTest(launcher=launcher, kind=kind):
                        if kind == "file":
                            with input_file.open("rb") as source:
                                proc = subprocess.run(command, cwd=stage, stdin=source, capture_output=True,
                                                      timeout=15, check=True)
                        else:
                            proc = subprocess.run(command, cwd=stage, input=data, capture_output=True,
                                                  timeout=15, check=True)
                        result = json.loads(proc.stdout)
                        self.assertEqual(result["commands"], commands)
                        self.assertIn("--interactive", result["argv"])
                        self.assertEqual("--room-volume" in result["argv"], room)


if __name__ == "__main__":
    unittest.main()
