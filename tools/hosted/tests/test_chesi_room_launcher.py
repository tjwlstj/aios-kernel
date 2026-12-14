"""First-run consent and repeat-session launcher behavior."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import open_chesi as launcher


class LauncherTests(unittest.TestCase):
    def test_cancel_leaves_missing_room_uninitialized(self):
        with tempfile.TemporaryDirectory() as root:
            store = launcher.RoomStore(Path(root) / "room")
            with patch("builtins.input", side_effect=["", "직접 선택", "", "", "취소"]), \
                    redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "취소"):
                launcher.first_visit(store)
            self.assertFalse(store.root.exists())

    def test_approval_then_second_entry_uses_original_user_values(self):
        with tempfile.TemporaryDirectory() as root:
            store = launcher.RoomStore(Path(root) / "room")
            choices = ["체시", "이유 1", "출처 1", "다음 작업", "출처 2", "저장"]
            with patch("builtins.input", side_effect=choices), redirect_stdout(io.StringIO()):
                first = launcher.first_visit(store)
            self.assertEqual(first["identity"], {"name": "체시", "reason": "이유 1", "source": "출처 1"})
            self.assertEqual(first["next_task"], {"text": "다음 작업", "source": "출처 2"})
            with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
                self.assertEqual(launcher.first_visit(launcher.RoomStore(store.root)), first)

    def test_existing_port_skips_managed_server_and_local_machine_config(self):
        with tempfile.TemporaryDirectory() as root:
            iso = Path(root) / "stub.iso"
            iso.touch()
            with patch.object(launcher, "local_config", side_effect=AssertionError("unexpected config")), \
                    patch.object(launcher, "owned_engine", side_effect=AssertionError("unexpected launch")), \
                    patch.object(launcher, "choose_model", return_value=("fixture:latest", "a" * 64)), \
                    patch.object(launcher, "first_visit", return_value={"revision": 3}), \
                    patch.object(launcher.cli, "main", return_value=0) as session, redirect_stdout(io.StringIO()):
                code = launcher.main(["--existing-port", "11111", "--room-dir", str(root), "--model", "fixture",
                                      "--qemu", "test-qemu", "--iso", str(iso)])
            self.assertEqual(code, 0)
            self.assertIn("native", session.call_args.args[0])
            self.assertIn("11111", session.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
