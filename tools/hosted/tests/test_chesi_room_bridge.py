"""Exercise the real CLI, HTTP request bytes and native turn correlation."""
import http.server
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
import zlib
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "hosted/linux/aios-chesi.py"
sys.path.insert(0, str(CLI.parent))
from aios_room.native import NativeRoom, _wire
from aios_room.cartridge import CRC, HEADER, export
from aios_room.store import RoomStore


class LocalModel(http.server.BaseHTTPRequestHandler):
    def reply(self, value):
        body = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        assert self.path == "/api/tags"
        self.reply({"models": [{"name": "fixture:latest", "digest": "a" * 64}]})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/show":
            self.reply(self.server.model_info)
        elif self.path == "/api/chat":
            self.server.requests.append(raw)
            if self.server.during_chat:
                self.server.during_chat()
            self.reply({"model": "fixture:latest", "done": True, "done_reason": "stop",
                        "message": {"role": "assistant", "content": "체시"}})
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass


class BridgeTests(unittest.TestCase):
    def test_owner_export_is_versioned_checksum_protected_and_exclusive(self):
        with tempfile.TemporaryDirectory() as directory:
            private = Path(directory)
            store = RoomStore(private / "room")
            public = store.initialize(name="체시", reason="잎 기록", identity_source="owner/3",
                                      private_memo="never-export", request_id=str(uuid.uuid4()))
            dest = private / "garden.room"
            with self.assertRaisesRegex(ValueError, "stale-revision"):
                export(store, 2, dest)
            export(store, 1, dest)
            raw = dest.read_bytes()
            header = HEADER.unpack_from(raw)
            self.assertEqual(header[:5], (b"CHESIRM1", 1, 1, len(raw), 1))
            self.assertEqual(uuid.UUID(bytes=header[5]), uuid.UUID(public["room_id"]))
            self.assertEqual(header[-2:], (0, 0))
            self.assertEqual(CRC.unpack(raw[-4:])[0], zlib.crc32(raw[:-4]))
            self.assertIn("잎 기록".encode(), raw)
            self.assertNotIn(b"never-export", raw)
            store.revoke("identity", expected_revision=1, request_id=str(uuid.uuid4()))
            with self.assertRaises(FileExistsError):
                export(store, 2, dest)
            self.assertEqual(dest.read_bytes(), raw)
            next_dest = private / "revoked.room"
            export(store, 2, next_dest)
            self.assertEqual(HEADER.unpack_from(next_dest.read_bytes())[-5:], (0, 0, 0, 0, 0))

    def test_separate_processes_and_actual_http_projection(self):
        with tempfile.TemporaryDirectory() as directory, http.server.HTTPServer(("127.0.0.1", 0), LocalModel) as server:
            server.requests = []
            server.during_chat = None
            server.model_info = {"details": {"format": "gguf", "parameter_size": "1B"}}
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            common = [sys.executable, "-X", "utf8", "-B", str(CLI), "--room-dir", str(Path(directory) / "room")]

            def run(*args, memo=None):
                return subprocess.run([*common, *args], input=memo, text=True, encoding="utf-8",
                                      capture_output=True, timeout=15)

            try:
                initial = run("init", "--name", "체시", "--reason", "씨앗을 돌보기 위해",
                              "--identity-source", "owner/1", "--next-task", "새잎 기록",
                              "--task-source", "owner/2", "--private-memo-stdin", memo="private-fixture-948")
                self.assertEqual(initial.returncode, 0, initial.stderr)
                room = json.loads(initial.stdout)
                args = ("ask", "--model", "fixture", "--port", str(server.server_port), "왜 체시야?")
                first = run(*args)
                self.assertEqual(first.returncode, 0, first.stderr)
                from hashlib import sha256
                self.assertEqual(json.loads(first.stdout)["request_sha256"], sha256(server.requests[0]).hexdigest())
                projected = json.loads(json.loads(server.requests[0])["messages"][1]["content"])["room"]
                self.assertEqual(projected, room)
                self.assertNotIn(b"private-fixture-948", server.requests[0])
                edit = run("revoke", "identity", "--expected-revision", "1")
                self.assertEqual(edit.returncode, 0, edit.stderr)
                second = run(*args)
                self.assertEqual(second.returncode, 0, second.stderr)
                self.assertNotIn("씨앗".encode(), server.requests[1])
                self.assertNotIn(b"owner/1", server.requests[1])
                self.assertNotIn(b"private-fixture-948", server.requests[1])
                server.model_info["remote_host"] = "example.invalid"
                self.assertNotEqual(run(*args).returncode, 0)
                self.assertEqual(len(server.requests), 2)
                del server.model_info["remote_host"]
                server.during_chat = lambda: run("revoke", "task", "--expected-revision", "2")
                stale = run(*args)
                self.assertNotEqual(stale.returncode, 0)
                self.assertEqual(stale.stdout, "")
                self.assertIn("discarded", stale.stderr)
            finally:
                server.shutdown()
                thread.join(3)

    def test_native_refusal_correlation_and_data_only_reply(self):
        native = NativeRoom.__new__(NativeRoom)
        native.facts, native.record = {"cell": 1, "node": 101}, "test"
        control_text = "hello\nreboot"
        wire = _wire(control_text)
        self.assertTrue(wire.startswith("sha256:"))
        self.assertNotIn("\n", wire)
        self.assertEqual(_wire("체시"), "체시")
        start = ["[CHESI] request id=4 cell=1 node=101"]
        with patch.object(native, "command", side_effect=[start, [f"[CHESI] answer id=4 text={wire}"]]) as commands, \
             patch("aios_room.native.answer", return_value={"answer": control_text}):
            native.ask(None, "안녕", model="test", port=1)
            self.assertEqual(commands.call_args.args[0], f"chesi reply 4 {wire}")
        with patch.object(native, "command", side_effect=[start, ["[CHESI] cancelled id=4"]]) as commands, \
             patch("aios_room.native.answer", side_effect=ValueError("offline")):
            with self.assertRaisesRegex(ValueError, "offline"):
                native.ask(None, "hello", model="test", port=1)
            self.assertEqual(commands.call_args.args[0], "chesi cancel 4")
        with patch.object(native, "command", return_value=start + start), patch("aios_room.native.answer") as model:
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                native.ask(None, "hello", model="test", port=1)
            model.assert_not_called()
