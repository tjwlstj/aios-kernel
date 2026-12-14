"""Loopback fixture for the detached recall measurement; no model process is used."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chesi_cadence_probe as probe
from aios_room import RoomStore


NAME = "fixture:latest"
DIGEST = "b" * 64
SECRET = "fixture-private-cadence"


@contextmanager
def backend(content, *, done=True):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def request_json(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append((self.path, body))
            if self.path == "/api/tags":
                value = {"models": [{"name": NAME, "digest": DIGEST}]}
            elif self.path == "/api/show":
                value = {"details": {"format": "fixture", "parameter_size": "fixture"}}
            else:
                value = {"model": NAME, "done": done, "done_reason": "stop",
                         "message": {"role": "assistant", "content": content}}
            encoded = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        do_POST = request_json
        do_GET = request_json

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, calls
        finally:
            server.shutdown()
            thread.join()


class CadenceProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = RoomStore(self.root / "room")
        self.room = self.store.initialize(name="열쇠", reason="시험 문장", identity_source="카드",
                                          private_memo=SECRET, request_id=str(uuid.uuid4()))
        self.args = dict(model=NAME, model_digest=DIGEST, private_canary=SECRET)
        self.out = self.root / "probe"

    def test_one_generation_partial_grade_and_replay(self):
        answer = {"name": "틀림", "reason": "시험 문장", "identity_source": "카드", "next_task": None, "task_source": None}
        before = self.store.path.read_bytes()
        with backend(json.dumps(answer, ensure_ascii=False)) as (port, calls):
            result = probe.run_probe(self.store, self.room, out=self.out, port=port, **self.args)
        self.assertEqual([name for name, _ in calls].count("/api/chat"), 1)
        self.assertEqual(result["generations"], 1)
        self.assertEqual((result["matched"], result["total"], result["complete"]), (4, 5, False))
        self.assertFalse(result["fields"]["name"])
        self.assertEqual(result, probe.verify_probe(self.out, self.room, **self.args))
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertFalse(any(SECRET.encode() in f.read_bytes() for f in self.out.iterdir()))
        with self.assertRaises(FileExistsError):
            probe.run_probe(self.store, self.room, out=self.out, port=port, **self.args)

        req = self.out / "wire-03-chat.request"
        raw = req.read_bytes()
        data = json.loads(raw)
        data["messages"][1]["content"] = "{}"
        req.write_bytes(probe.encoded(data))
        with self.assertRaisesRegex(ValueError, "projection"):
            probe.verify_probe(self.out, self.room, **self.args)
        req.write_bytes(raw)
        (self.out / "wire-06-chat.request").write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "unexpected probe capture"):
            probe.verify_probe(self.out, self.room, **self.args)

    def test_incomplete_generation_or_wrong_room_never_gets_a_verdict(self):
        with backend("{}", done=False) as (port, calls):
            with self.assertRaisesRegex(ValueError, "unexpected probe room"):
                probe.run_probe(self.store, dict(self.room, revision=12), out=self.out, port=port, **self.args)
            self.assertFalse(calls)
            with self.assertRaisesRegex(ValueError, "complete answer"):
                probe.run_probe(self.store, self.room, out=self.out, port=port, **self.args)
        self.assertEqual(json.loads((self.out / "result.json").read_bytes())["integrity"], "INCOMPLETE")
        self.assertEqual([name for name, _ in calls].count("/api/chat"), 1)


if __name__ == "__main__":
    unittest.main()
