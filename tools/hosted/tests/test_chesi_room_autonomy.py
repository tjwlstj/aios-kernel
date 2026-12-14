"""Check the worker's failure, retry and abstention decisions without starting a VM."""
import json
import http.client
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

HOSTED = Path(__file__).resolve().parents[3] / "hosted/linux"
sys.path.insert(0, str(HOSTED))
from aios_room import autonomy, learning
from aios_room.model import answer
from aios_room.native import NativeRoom, TurnCancelled
from aios_room.store import RoomStore
from aios_room.work import WorkQueue


DONE = ("[CHESI] auto state=done run=1 reason=verified target=kernel-text bytes=512 scan=512 "
        "verify=512 steps=4 step_budget=4 initial_chunk=256 next_chunk=512 learned_chunk=512 "
        "adjustments=1 last_bytes=256 last_ns=3000 target_ns=200000 crc1=56 crc2=56")


class Native:
    def __init__(self, status=None, reply=None):
        self.status = [DONE] if status is None else status
        self.reply = reply
        self.questions = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def command(self, command):
        if command == "chesi auto start":
            return ["[CHESI] auto started run=1"]
        if command == "chesi auto status":
            return self.status
        raise AssertionError(command)

    def ask(self, store, question, *, model, port, strategy, check_work=None):
        if check_work:
            check_work()
        self.questions.append(strategy)
        room = store.projection()
        text = self.reply(strategy, room)
        return {"revision": room["revision"], "room_id": room["room_id"], "approved_records": room,
                "model_digest": "3"*64, "answer": text}


class AutonomyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = RoomStore(Path(tmp.name) / "owner")
        self.view = self.store.initialize(name="체시", reason="같이 읽기", identity_source="이름 쪽지",
                                          next_task="관찰표 작성", task_source="온실 쪽지",
                                          request_id=str(uuid.uuid4()))

    def test_health_rejects_false_pass_beside_valid_record(self):
        for rows in ([DONE + " bytes=512"], [DONE, DONE], [DONE.replace("crc2=56", "crc2=55")],
                     [DONE.replace("verify=512", "verify=510")], [DONE.replace("steps=4", "steps=1")],
                     [DONE.replace("initial_chunk=256", "initial_chunk=257")], [DONE.replace(" last_ns=3000", "")],
                     [DONE, "*** KERNEL PANIC *** late panic"], [DONE, "[GUARD] FATAL reason=late"]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                autonomy.inspect_kernel(Native(rows))
        self.assertEqual(autonomy.inspect_kernel(Native())["crc32"], 56)

    def test_budget_reboot_learning_and_quiet_idle(self):
        def reply(strategy, view):
            if strategy == "brief":
                return '{"steps":["관찰표의 날짜와 온도 열을 만든다."]}'
            if strategy == "direct":
                return "{}"
            identity, task = view["identity"], view["next_task"]
            return json.dumps(dict(zip(learning.FIELDS, [identity["name"], identity["reason"],
                              identity["source"], task["text"], task["source"]])))

        guest = Native(reply=reply)
        opts = dict(iso="test", model="model", port=4, native_factory=lambda *args: guest)
        with patch.object(autonomy, "local_model", return_value=("model", "3"*64)):
            stop = autonomy.run_worker(self.store, **opts, max_jobs=1)
            self.assertEqual((stop["stop"], stop["pending"]), ("budget", 2))
            result = autonomy.run_worker(self.store, **opts)
            self.assertEqual((result["attempts"], result["partial_recalls"], result["stop"]), (2, 0, "drained"))
            self.assertEqual(guest.questions, ["direct", "labeled", "brief"])
            self.assertEqual(autonomy.run_worker(self.store, **opts)["boots"], 0)
            queue = WorkQueue(self.store)
            queue.enqueue("recall", request_id=str(uuid.uuid4()))
            self.assertEqual(autonomy.run_worker(self.store, **opts)["attempts"], 1)
            self.assertEqual(guest.questions, ["direct", "labeled", "brief", "labeled"])

    def test_ordinary_worker_reports_cycle_ownership_and_does_not_create_maintenance_in_its_quiet_window(self):
        from aios_room.consolidation import RoomCycle
        queue = WorkQueue(self.store)
        cycle = RoomCycle(queue)
        state = cycle.start(run_id=str(uuid.uuid4()), expected_revision=self.view["revision"],
                            rounds=1, active_limit=1, quiet_ms=100)
        claim = cycle.claim_action("health", decision_snapshot=state)
        queue.complete(claim, result={"schema": "room-health-v1", "checks": 2, "passed": 2})
        events = []
        result = autonomy.run_worker(self.store, iso="unused", native_factory=lambda *_: self.fail("unexpected boot"),
                                     on_event=events.append)
        self.assertEqual((result["stop"], result["attempts"], result["boots"], result["cycle_owned"]),
                         ("cycle-owned", 0, 0, True))
        self.assertEqual(events, [{"event": "idle", "pending": 0, "running": 0, "cycle_owned": True}])
        self.assertEqual([job["origin"] for job in queue.jobs()], ["cycle"])
        cycle.stop(expected_revision=self.view["revision"])
        self.assertNotIn("cycle_owned", queue.activity(include_cycle=True))

    def test_default_brief_is_data_and_retired_result_cannot_be_read(self):
        result = autonomy._brief_result(self.view, '{"steps":["테이블의 날짜 열을 만든다."]}')
        self.assertEqual(result["source"], "온실 쪽지")
        for text in ('{"steps":[]}', '{"steps":["a","a"]}', '{"steps":["a"],"source":"다른 쪽지"}',
                     '{"steps":["old"],"steps":["new"]}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                autonomy._brief_result(self.view, text)
        queue = WorkQueue(self.store)
        job = queue.enqueue("brief", request_id=str(uuid.uuid4()))
        lease = queue.claim()
        self.store.revoke("task", expected_revision=1, request_id=str(uuid.uuid4()))
        with self.assertRaises(ValueError):
            queue.complete(lease, result=result)
        self.assertIsNone(queue.get(job["job_id"])["result"])

    def test_model_swap_during_inference_cannot_earn_credit(self):
        response = {"done": True, "done_reason": "stop", "model": "tag:latest",
                    "message": {"role": "assistant", "content": '{"steps":["날짜를 적는다."]}'}}
        with patch("aios_room.model.local_model", side_effect=[("tag:latest", "a"*64), ("tag:latest", "b"*64)]), \
             patch("aios_room.model._exchange", return_value=response) as transport:
            with self.assertRaisesRegex(ValueError, "model changed"):
                answer(self.store, "초안", model="tag:latest", port=1, strategy="brief")
        payload = json.loads(transport.call_args.args[-1])
        evidence = json.loads(payload["messages"][1]["content"])
        self.assertEqual(evidence, {"task": "관찰표 작성", "source": "온실 쪽지", "request": "초안"})

    def test_cancel_during_inference_discards_reply_and_skips_other_strategy(self):
        q = WorkQueue(self.store)
        queued = q.enqueue("recall", request_id=str(uuid.uuid4()))
        job = q.claim()
        native = object.__new__(NativeRoom)
        native.facts = {"cell": 1, "node": 101}
        commands = []

        def serial(line):
            commands.append(line)
            return ["[CHESI] request id=1 cell=1 node=101" if line.startswith("chesi ask") else
                    "[CHESI] cancelled id=1"]

        def stop_inflight(*args, **kwargs):
            q.stop(queued["job_id"])
            return {"answer": "unused"}

        native.command = serial
        with patch.object(autonomy, "local_model", return_value=("model", "3"*64)), \
             patch("aios_room.native.answer", side_effect=stop_inflight) as model, self.assertRaises(TurnCancelled):
            autonomy._execute(q, native, self.store, job, "model", 1)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(len(commands), 2)
        self.assertEqual(commands[-1], "chesi cancel 1")
        self.assertEqual(q.get(job["job_id"])["state"], "stopped")
        self.assertEqual(q.job_strategy_totals("3"*64)["direct"]["trials"], 0)

    def test_truncated_http_response_reaches_recoverable_error_path(self):
        from aios_room.model import _exchange
        with patch("http.client.HTTPConnection") as client:
            resp = client.return_value.getresponse.return_value
            resp.status = 200
            resp.read.side_effect = http.client.IncompleteRead(b"{")
            with self.assertRaises(ConnectionError):
                _exchange(12345, "GET", "/api/tags")
            client.return_value.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
