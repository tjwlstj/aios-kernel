"""Field-grounded recall scores, model-scoped persistence and transactional practice."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

HOSTED = Path(__file__).resolve().parents[3] / "hosted/linux"
sys.path.insert(0, str(HOSTED))
from aios_room import learning
from aios_room.store import RoomError, RoomStore
from aios_room.work import WorkQueue


class RoomLearningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.owner = RoomStore(Path(self.temp.name) / "room")
        self.owner.initialize(name="Private name", reason="Private reason", identity_source="Private source",
                              private_memo="SECRET-MEMO-7", request_id=str(uuid.uuid4()))
        self.room = self.owner.projection()
        self.wanted = dict(name="Private name", reason="Private reason", identity_source="Private source",
                           next_task=None, task_source=None)

    def grade(self, text):
        return learning.grade_answer(self.room, text, "direct")

    def test_grader_checks_complete_value_in_its_own_slot(self):
        self.assertTrue(self.grade(json.dumps(self.wanted))["complete"])
        swapped = dict(self.wanted, reason=self.wanted["identity_source"], identity_source=self.wanted["reason"])
        self.assertEqual(self.grade(json.dumps(swapped))["matched"], 3)
        self.assertEqual(self.grade(json.dumps({"name": self.wanted["name"]}))["matched"], 1)
        for bad in (dict(self.wanted, note="extra"), dict(self.wanted, reason=[self.wanted["reason"]])):
            self.assertFalse(self.grade(json.dumps(bad))["valid_format"])
        self.assertFalse(self.grade('{"name":"x","name":"y"}')["valid_format"])
        self.assertEqual(self.grade(json.dumps(self.wanted) + "\nother claims")["matched"], 0)
        self.assertFalse(self.grade(json.dumps(dict(self.wanted, task_source="null")))["complete"])

    def test_schema_constrains_types_without_inserting_accepted_values(self):
        schema = learning.response_schema(self.room)
        self.assertEqual(schema["properties"]["next_task"], {"type": "null"})
        self.assertEqual(schema["properties"]["reason"], {"type": "string"})
        self.assertNotIn("Private", json.dumps(schema))
        self.assertNotIn("enum", json.dumps(schema))

    def test_policy_uses_field_rates_and_keeps_direct_for_ties(self):
        empty = learning.combined_totals()
        self.assertEqual(learning.choose_strategy(empty), "direct")
        data = {"direct": {"trials": 2, "matched": 7, "possible": 10},
                "labeled": {"trials": 1, "matched": 4, "possible": 5}}
        self.assertEqual(learning.choose_strategy(data), "labeled")
        self.assertEqual(learning.choose_strategy(data, exclude=("labeled",)), "direct")
        self.assertEqual(learning.combined_totals(data, data)["direct"]["trials"], 4)
        data["direct"]["possible"] = 11
        with self.assertRaises(ValueError):
            learning.choose_strategy(data)

    def test_qualified_practice_only_selects_for_a_room_without_observations(self):
        q = WorkQueue(self.owner)
        qualified = ("d704d6d3aa43c17d4b6784b0cabcfb8510d9e8111031f92b63139e81a360c95a",
                     "297358f55cd7356168f18fa01a07863725497ff2a26c2eac00a87f0ddae02b8f")
        for digest in qualified:
            empty = q.strategy_totals(digest)
            self.assertEqual(learning.preferred_strategy(digest, empty), "labeled")
            self.assertEqual(learning.preferred_strategy(digest, empty, exclude=("labeled",)), "direct")
            self.assertEqual(q.strategy_totals(digest), learning.combined_totals())
        self.assertEqual(learning.preferred_strategy("a" * 64, learning.combined_totals()), "direct")
        scores = {"direct": {"matched": 5, "total": 5}, "labeled": {"matched": 4, "total": 5}}
        q.record_practice(sample_id=str(uuid.uuid4()), model_digest=qualified[0],
                          scores=scores, expected_revision=self.room["revision"])
        observed = q.strategy_totals(qualified[0])
        self.assertEqual(learning.preferred_strategy(qualified[0], observed), "direct")
        observed["labeled"]["matched"] = 5
        self.assertEqual(learning.preferred_strategy(qualified[0], observed), "direct")
        self.assertEqual(learning.preferred_strategy(qualified[1], q.strategy_totals(qualified[1])), "labeled")

    def test_practice_persists_scores_and_rejects_alias_or_revision_changes(self):
        tag, digest = "model:local", "c" * 64
        seed = str(uuid.uuid4())
        def synthetic_reply(room, question, *, model, port, strategy):
            view = room.projection()
            self.assertNotEqual(view["room_id"], self.room["room_id"])
            self.assertNotIn("Private", json.dumps(view))
            self.assertNotIn("SECRET-MEMO-7", json.dumps(view))
            self.assertEqual(question, learning.QUESTION)
            data = view["identity"]
            task = view["next_task"]
            body = dict(name=data["name"], reason=data["reason"], identity_source=data["source"],
                        next_task=task["text"], task_source=task["source"])
            return dict(model_digest=digest, answer=json.dumps(body if strategy == "labeled" else {}),
                        request_sha256="a" * 64, answer_sha256="b" * 64)
        options = dict(model=tag, port=1, samples=1, seed=seed)
        with patch("aios_room.model.local_model", return_value=(tag, digest)), \
             patch("aios_room.model.answer", side_effect=synthetic_reply):
            first = learning.train_recall(self.owner, **options)
            again = learning.train_recall(self.owner, **options)
        self.assertEqual(first, again)
        recovered = WorkQueue(RoomStore(self.owner.root))
        self.assertEqual(learning.choose_strategy(recovered.strategy_totals(digest)), "labeled")
        self.assertEqual(recovered.strategy_totals(digest)["labeled"]["trials"], 1)
        self.assertEqual(recovered.strategy_totals("d" * 64), learning.combined_totals())
        def revise(room, question, **kwargs):
            if kwargs["strategy"] == "direct":
                self.owner.revoke("identity", expected_revision=1, request_id=str(uuid.uuid4()))
            return synthetic_reply(room, question, **kwargs)
        options["seed"] = str(uuid.uuid4())
        with patch("aios_room.model.local_model", return_value=(tag, digest)), \
             patch("aios_room.model.answer", side_effect=revise), self.assertRaisesRegex(RoomError, "stale-revision"):
            learning.train_recall(self.owner, **options)
        self.assertEqual(recovered.strategy_totals(digest)["direct"]["trials"], 1)
        with patch("aios_room.model.local_model", return_value=(tag, "b" * 64)), \
             patch("aios_room.model.answer", side_effect=synthetic_reply), self.assertRaisesRegex(ValueError, "model changed"):
            learning.train_recall(self.owner, **options)


if __name__ == "__main__":
    unittest.main()
