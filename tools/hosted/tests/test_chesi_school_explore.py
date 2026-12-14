import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chesi_school_explore as school


class SourceLessonTests(unittest.TestCase):
    def test_delayed_choices_move_and_only_missed_items_receive_reading(self):
        card = {"title":"가상 교실", "publisher":"시험 선생님", "url":"https://example.org/synthetic",
                "facts":{"F1":"선생님만 갖는 힌트 731", "F2":"선생님만 갖는 힌트 852"},
                "questions":[{"id":"Q1", "question":"가상 문양은?", "options":{"A":"세모","B":"네모","C":"원"},
                              "answer":"B", "evidence":"F1"},
                             {"id":"Q2", "question":"가상 색은?", "options":{"A":"파랑","B":"보라","C":"하양"},
                              "answer":"A", "evidence":"F2"}]}
        rows, key = school.recall_questions(card, 71)
        self.assertEqual((rows, key), school.recall_questions(card, 71))
        original = {q["id"]:q for q in card["questions"]}
        for row in rows:
            target = key[row["id"]]
            old = original[target["source_id"]]
            self.assertEqual(row["options"][target["choice"]], old["options"][old["answer"]])
            self.assertTrue(all(row["options"][letter] != old["options"][letter] for letter in ("A","B","C")))
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            def respond(label, **args):
                seen.append(label)
                wire = json.loads(args["prompt"].split("\n",1)[1])
                self.assertTrue(all(set(q) == {"id","question","options"} for q in wire["questions"]))
                self.assertTrue(all(q["id"].startswith("R") for q in wire["questions"]))
                self.assertNotIn("evidence", args["prompt"] + json.dumps(args["schema"]))
                if label == "recall-unaided":
                    self.assertEqual(set(wire), {"questions"})
                    for hidden in (*card["facts"].values(), card["url"], card["title"], "teacher_key", "F1", "F2"):
                        self.assertNotIn(hidden, args["prompt"])
                    return {"R1":key["R1"]["choice"],"R2":"모름"}
                self.assertTrue((run/"source-recall-unaided.json").exists())
                self.assertEqual([q["id"] for q in wire["questions"]], ["R2"])
                self.assertEqual(wire["reading"], list(card["facts"].values()))
                return {"R2":key["R2"]["choice"]}
            result = school.recall_source(run, respond, card, seed=71)
            self.assertEqual(seen, ["recall-unaided","recall-aided"])
            self.assertEqual((result["unaided"]["correct"], result["unaided"]["total"]), (1, 2))
            self.assertEqual((result["aided_missed_only"]["correct"], result["aided_missed_only"]["total"]), (1, 1))
        with tempfile.TemporaryDirectory() as tmp:
            def perfect(label, **kwargs):
                self.assertEqual(label, "recall-unaided")
                return {k:v["choice"] for k,v in key.items()}
            result = school.recall_source(Path(tmp), perfect, card, seed=71)
            self.assertIsNone(result["aided_missed_only"])

    def test_preserves_failed_attempt_and_leaves_unchecked_note_ungraded(self):
        card = school.validate_card(school.NASA_CARD)
        with tempfile.TemporaryDirectory() as tmp:
            def respond(label, **args):
                if label == "study-note":
                    return {"note":"검증하지 않은 자유 문장"}
                packet = json.loads(args["prompt"].split("\n")[1])
                self.assertTrue(all(set(q) == {"id","question","options"} for q in packet["questions"]))
                q1 = "C" if label == "study-1" else "B"
                return {"Q1":{"answer":q1,"evidence":"F1"},"Q2":{"answer":"A","evidence":"F2"}}
            result = school.lesson(Path(tmp), respond, card)
            self.assertFalse(result["observations"][0]["matched"]["Q1"])
            self.assertTrue(result["pass"])
            self.assertEqual(result["note_assessment"], "ungraded_free_text")

    def test_declining_another_free_turn_does_not_generate_a_scene(self):
        calls = []
        def respond(label, **args):
            calls.append(label)
            return {"선택":"여기까지","속편":""}
        with tempfile.TemporaryDirectory() as tmp:
            school.follow_play(Path(tmp), respond, {"title":"이름"})
            self.assertEqual(calls, ["free-followup"])
