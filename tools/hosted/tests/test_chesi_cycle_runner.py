"""Regression checks for controller recovery, interval records and model publication."""
from contextlib import nullcontext, redirect_stdout
import io
from pathlib import Path
import json
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hosted/linux"))
from aios_room import cli, cycles, weight_model
from aios_room.consolidation import RoomCycle
from aios_room.store import RoomStore
from aios_room.work import WorkQueue


class TestRunner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.store = RoomStore(self.base / "room")
        self.store.initialize(name="체시", reason="합성", identity_source="테스트", request_id=str(uuid.uuid4()))
        self.store.revoke("identity", request_id=str(uuid.uuid4()), expected_revision=1)

    def test_single_eligible_resume_and_dwell(self):
        class Policy:
            def request(self, op, **args):
                if op != "predict":
                    raise AssertionError("a fixed choice should not initiate a weight fit")
                return {"base_sha256": weight_model.BASE_SHA, "raw_action": "recall", "action": "health",
                        "adapter": None, "logits": {"health": 1.0, "recall": 3.0, "brief": 0.0}}

        def settle(q, native, store, job, model, port):
            return q.complete(job, result={"schema": "room-health-v1", "checks": 2, "passed": 2})

        opts = dict(rounds=2, active_steps=1, rest_seconds=.025, memory="on", weights="adaptive",
                    policy_python="unused", policy_base=self.base, policy_dir=self.base, iso="test",
                    policy_factory=lambda *args: nullcontext(Policy()), native_factory=lambda *a: nullcontext(None))
        with patch.object(cycles, "_execute", side_effect=settle):
            first = cycles.run_cycles(self.store, **opts, max_actions=1)
            self.assertEqual(first["phase"], "quiet")
            second = cycles.run_cycles(self.store, **opts, events=self.base / "events.jsonl")
        self.assertEqual(first["run_id"], second["run_id"])
        self.assertEqual((second["phase"], second["compacted_count"], second["raw_count"]), ("done", 2, 0))
        events = [json.loads(s) for s in (self.base / "events.jsonl").read_text(encoding="utf8").splitlines()]
        self.assertTrue(all(e["last_compaction"]["elapsed_ms"] >= 25 for e in events if e["event"] == "consolidated"))
        decision, = (e for e in events if e["event"] == "decision")
        self.assertEqual(decision["features"]["history"]["health"], {"attempts": 1, "successes": 1})

    def test_reject_renamed_or_unearned_candidate(self):
        artifact = self.base / "example"
        artifact.write_bytes(b"synthetic adapter for the gate guard")
        sha = weight_model.file_sha(artifact)
        artifact.rename(self.base / (sha + ".safetensors"))
        states = weight_model.examples("gate", weight_model.GATE_SEED, 96)
        import hashlib
        digest = hashlib.sha256("".join(weight_model.key(s) for s in states).encode()).hexdigest()
        prior = dict(count=96, correct=30, by_kind=dict(health=10, recall=10, brief=10), raw_ineligible=3)
        better = dict(count=96, correct=31, by_kind=dict(health=11, recall=10, brief=10), raw_ineligible=3)
        report = dict(parent=None, base_sha256=weight_model.BASE_SHA, candidate=sha, qualified=True,
                      changed_tensors=2, trainable_tensors=2, tensor_delta_l2=.5, feedback_rows=1,
                      reserved_feedback=0, feedback_gradient_norm=.5, gate=dict(parent=prior, candidate=better,
                                                                              set_sha256=digest))
        self.assertTrue(cycles._validated_fit(report, None, self.base, 1))
        self.assertFalse(cycles._validated_fit(dict(report, feedback_gradient_norm=0), None, self.base, 1))
        with self.assertRaises(ValueError):
            cycles._validated_fit(dict(report, qualified=False), None, self.base, 1)
        (self.base / (sha + ".safetensors")).write_bytes(b"unexpected bytes")
        with self.assertRaises(ValueError):
            cycles._validated_fit(report, None, self.base, 1)

    def test_last_interrupted_slot_returns_nonzero_without_opening_a_model_or_vm(self):
        q = WorkQueue(self.store)
        cycle = RoomCycle(q)
        for rest in (True, False):
            with self.subTest(rest=rest):
                run_id = str(uuid.uuid4())
                snapshot = cycle.start(run_id=run_id, expected_revision=2, rounds=1, active_limit=1,
                                       quiet_ms=int(rest), rest=rest)
                cycle.claim_action("health", decision_snapshot=snapshot)
                stdout = io.StringIO()
                args = ["--room-dir", str(self.store.root), "work", "cycle", "--run-id", run_id,
                        "--model", "unused", "--rounds", "1", "--active-steps", "1", "--weights", "base",
                        "--memory", "on" if rest else "off", "--rest-seconds", ".001" if rest else "0",
                        "--policy-python", sys.executable, "--policy-base", str(self.base),
                        "--policy-dir", str(self.base)]
                with redirect_stdout(stdout), patch.object(cycles.WeightPolicy, "__enter__", side_effect=AssertionError), \
                     patch.object(cycles.NativeRoom, "__enter__", side_effect=AssertionError):
                    self.assertEqual(cli.main(args), 2)
                result = json.loads(stdout.getvalue())
                self.assertEqual((result["actions_this_invocation"], result["recovered_actions"],
                                  result["imperfect_this_invocation"], result["imperfect_actions"]), (0, 1, 1, 1))
                if rest:
                    # A later restart sees the durable failure even after the
                    # orphan was fenced and its short-term record compacted.
                    stdout = io.StringIO()
                    with redirect_stdout(stdout):
                        self.assertEqual(cli.main(args), 2)
                    repeat = json.loads(stdout.getvalue())
                    self.assertEqual((repeat["recovered_actions"], repeat["imperfect_this_invocation"],
                                      repeat["imperfect_actions"], repeat["imperfect_scope"]),
                                     (0, 0, 1, "completed-run"))

    def test_impossible_selection_rejected(self):
        record = dict(action="brief", raw_action="brief", logits=dict(health=0, recall=1, brief=9),
                      adapter=None, base_sha256=weight_model.BASE_SHA)
        features = {"eligible": ["health", "recall"]}
        with self.assertRaises(ValueError):
            cycles._prediction(record, features, None)
        self.assertEqual(cycles._prediction(dict(record, action="recall"), features, None)["raw_action"], "brief")
        with self.assertRaises(ValueError):
            cycles._prediction(dict(record, action="recall", base_sha256="0" * 64), features, None)
