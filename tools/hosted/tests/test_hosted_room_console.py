"""Exercise the provisioned command surface through the ordinary AIOS console."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_hosted_console import fixture, shell
from aios_room import RoomStore


class HostedRoomConsoleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.proc, self.sysfs = fixture(self.root)
        self.room = self.root / "owner"
        self.room.mkdir(mode=0o700)
        self.remember = 'chesi remember {"name":"보늬","reason":"작은  실험의 이유","source":"수첩 3"}'

    def session(self, commands, room=None):
        destination = self.root / uuid.uuid4().hex
        terminal = io.StringIO()
        with patch.dict(os.environ, {"AIOS_ROOM_DIR": str(self.room if room is None else room)}):
            code = shell.run_console(destination, input_stream=io.StringIO("\n".join([*commands, "exit", ""])),
                                     output_stream=terminal, proc_root=self.proc, sys_root=self.sysfs,
                                     test_system="Linux")
        self.assertEqual(code, 0)
        # The guest terminal is not line-echoed by the fixture.
        rows = [json.loads(line.partition("CHESI_ROOM ")[2]) for line in terminal.getvalue().splitlines()
                if "CHESI_ROOM " in line]
        return rows, terminal.getvalue(), destination

    def test_approval_and_new_sessions_preserve_exact_fields_and_hide_private_data(self):
        rows, _, _ = self.session(["chesi status", self.remember, "chesi recall", "chesi approve"])
        self.assertEqual([r["state"] for r in rows], ["empty", "approval-required", "empty", "saved"])
        first = rows[-1]
        task = {"text": '파일 "둘"과 경로 \\x를 확인', "source": "기록  A"}
        rows, output, evidence = self.session(["chesi task " + json.dumps(task), "chesi approve",
                                                "chesi approve", "chesi recall", "chesi status"])
        self.assertEqual(rows[1]["revision"], 2)
        self.assertEqual(rows[2]["error"], "nothing-to-approve")
        self.assertEqual(rows[-2]["identity"], {"name": "보늬", "reason": "작은  실험의 이유", "source": "수첩 3"})
        self.assertEqual(rows[-2]["next_task"], task)
        for key in ("persona_id", "room_id"):
            self.assertEqual(first[key], rows[-2][key])
        self.assertNotIn('파일', (evidence / 'console.log').read_text(encoding="utf-8"))
        self.assertNotIn('작은  실험', (evidence / 'session.events.jsonl').read_text(encoding="utf-8"))
        RoomStore(self.room).update(expected_revision=2, request_id=str(uuid.uuid4()), private_memo="비공개 확인값")
        rows, output, _ = self.session(["chesi recall"])
        self.assertEqual(rows[0]["revision"], 3)
        self.assertNotIn("비공개 확인값", output)
        self.assertNotIn("private_memo", rows[0])

    def test_proposals_require_an_explicit_approval_and_reject_extra_paths(self):
        rows, _, _ = self.session([self.remember, "chesi cancel", "chesi status", self.remember])
        self.assertEqual([r["state"] for r in rows], ["approval-required", "cancelled", "empty", "approval-required"])
        rows, _, _ = self.session(["chesi approve", "chesi task {}", 'chesi task {"text":"A","source":"S"}',
                                    'chesi remember {"name":"A","name":"B"}', "chesi status /tmp/other",
                                    'chesi remember {"name":"N","reason":"R","source":"S","file":"else"}'])
        self.assertEqual([r["error"] for r in rows], ["nothing-to-approve", "invalid-record-fields",
                         "identity-required", "duplicate-field", "invalid-arguments", "invalid-record-fields"])
        self.assertFalse((self.room / "room.sqlite3").exists())
        rows, _, _ = self.session(["chesi status"], self.root / "missing")
        self.assertEqual(rows[0]["error"], "room-path-unavailable")
        self.assertFalse((self.root / "missing").exists())
        rows, terminal, evidence = self.session([self.remember, "help"], "")
        self.assertEqual(rows, [])
        self.assertIn("Unknown command", terminal)
        self.assertNotIn("chesi help", terminal)
        self.assertNotIn("수첩", (evidence / "session.events.jsonl").read_text(encoding="utf-8"))

    def test_stale_owner_edit_is_fenced_and_cannot_be_approved_again(self):
        from aios_console.room_console import RoomCommands
        self.session([self.remember, "chesi approve"])
        client = RoomCommands(self.room)
        output = io.StringIO()
        staged = client.execute('chesi task {"text":"old","source":"s"}', output)
        self.assertEqual(staged[2]["expected_revision"], 1)
        RoomStore(self.room).update(expected_revision=1, request_id=str(uuid.uuid4()), next_task="new", task_source="s")
        self.assertEqual(client.execute("chesi approve", output)[2]["error"], "stale-revision")
        self.assertEqual(client.execute("chesi approve", output)[2]["error"], "nothing-to-approve")
        self.assertEqual(RoomStore(self.room).projection()["next_task"]["text"], "new")


if __name__ == "__main__":
    unittest.main()
