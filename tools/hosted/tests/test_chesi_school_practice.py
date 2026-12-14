"""Check the calendar boundary and continuation of the dated teacher notebook."""
from contextlib import nullcontext
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chesi_school_explore as explore
import chesi_school_practice as school


class SchoolPracticeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.start = date(2026, 11, 28)
        (self.root / "start-date.txt").write_text(str(self.start), encoding="utf-8")

    def review_session(self, day, previous_day, answers):
        # A previous dated receipt is enough to exercise the review path. All
        # learner calls stay inside this temporary, deterministic fixture.
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            root = Path(folder)
            (root / "start-date.txt").write_text(str(self.start), encoding="utf-8")
            previous = root / f"day-{previous_day:02d}"
            previous.mkdir()
            note = f"연습용 이전 수첩 {previous_day}"
            (previous / "practice.json").write_text(
                json.dumps({"day": previous_day, "teacher_note": note}), encoding="utf-8")
            calls = {}

            def reply(attempt, label, **request):
                self.assertNotIn(label, calls)
                calls[label] = request
                return {"answer": answers.get(label, "미응답")}

            with patch.object(explore, "school_engine", return_value=nullcontext(("test", 0, "fixture"))), \
                 patch.object(explore, "chat", side_effect=reply):
                result = school.run(root, day, self.start + timedelta(days=day - 1))
                saved = json.loads((root / f"day-{day:02d}" / "practice.json").read_bytes())
                self.assertEqual(result, saved)
        return saved["trials"], calls, note

    def test_card_review_keeps_the_first_answer_and_each_learners_comparison(self):
        # Deliberately reverse all three comparisons, so leaking the graded
        # comparisons into the final question would be observable.
        wrong = {"pair-DE": "다르다", "pair-DF": "같다", "pair-EF": "같다"}
        expected = {"pair-DE": "같다", "pair-DF": "다르다", "pair-EF": "다르다"}
        for initial, final in (("EF", "DE"), ("DE", "DF")):
            with self.subTest(initial=initial):
                answers = {"review": initial, **wrong, "review-after-pairs": final}
                trials, calls, note = self.review_session(2, 1, answers)
                chain = list(answers)
                self.assertEqual(list(calls)[:len(chain)], chain)
                review = trials["review"]
                self.assertEqual((review["answer"], review["expected"], review["matched"]),
                                 (initial, "DE", initial == "DE"))
                self.assertFalse(review["note_shown"])
                self.assertEqual(calls["review"]["prompt"], review["question"])
                cards = {"D": "D는 32쪽", "E": "E는 32쪽", "F": "F는 19쪽"}
                for fact in cards.values():
                    self.assertIn(fact, review["question"])
                for label, answer in wrong.items():
                    pair = label.removeprefix("pair-")
                    self.assertEqual(trials[label]["answer"], answer)
                    self.assertEqual(trials[label]["expected"], expected[label])
                    self.assertFalse(trials[label]["matched"])
                    pair_prompt = calls[label]["prompt"]
                    for card, fact in cards.items():
                        self.assertEqual(fact in pair_prompt, card in pair)
                    self.assertIn("같다", pair_prompt)
                    self.assertIn("다르다", pair_prompt)
                after = trials["review-after-pairs"]
                self.assertEqual((after["answer"], after["expected"], after["matched"]),
                                 (final, "DE", final == "DE"))
                wire = calls["review-after-pairs"]
                directions, recorded = wire["prompt"].rsplit("\n", 1)
                own = {label.removeprefix("pair-"): answer for label, answer in wrong.items()}
                self.assertEqual(json.loads(recorded), own)
                self.assertEqual(after["learner_comparisons"], own)
                self.assertIn(review["question"], directions)
                self.assertNotIn(note, directions)
                self.assertNotRegex(directions + wire["system"], r"(?<![A-Z])(?:DE|DF|EF)(?![A-Z])")
                self.assertEqual(wire["schema"], calls["review"]["schema"])
                self.assertFalse(after["note_shown"])

    def test_scaffold_follows_the_last_practised_lesson_across_calendar_gaps(self):
        _, calls, _ = self.review_session(4, 1, {"review": "DE"})
        self.assertIn("review-after-pairs", calls)
        trials, calls, _ = self.review_session(4, 2, {"review": "틀림"})
        for label in ("pair-DE", "pair-DF", "pair-EF", "review-after-pairs"):
            self.assertNotIn(label, calls)
            self.assertNotIn(label, trials)
        self.assertTrue(trials["review-with-note"]["note_shown"])

    def test_date_guard_idempotency_and_prior_note(self):
        with patch.object(explore, "school_engine", return_value=nullcontext(("test", 0, "fixture"))), \
             patch.object(explore, "chat", return_value={"answer": "틀림"}) as chat:
            with self.assertRaises(ValueError):
                school.run(self.root, 2, self.start)
            with self.assertRaises(ValueError):
                school.run(self.root, 7, self.start + timedelta(days=7))
            first = school.run(self.root, 1, self.start)
            calls = chat.call_count
            self.assertEqual(school.run(self.root, 1, self.start), first)
            self.assertEqual(chat.call_count, calls)
            second = school.run(self.root, 2, self.start + timedelta(days=1))
        self.assertEqual(second["previous_practice_day"], 1)
        self.assertFalse(second["trials"]["review"]["note_shown"])
        self.assertTrue(second["trials"]["review-with-note"]["note_shown"])
        self.assertNotEqual(second["trials"]["review"]["question"], first["trials"]["first"]["question"])
        self.assertTrue(all(not t["matched"] for t in second["trials"].values()))

    def test_partial_exploration_and_measured_failure(self):
        (self.root / "explore-01").mkdir()
        path = self.root / "explore-01-retry-01"
        path.mkdir()
        (path / "result.json").write_text(json.dumps(dict(selected="내 놀이", model_digest="fixture",
                                                          lesson_pass=False)), encoding="utf-8")
        (path / "free-time.json").write_text("{}", encoding="utf-8")
        self.assertFalse(school.status(self.root, self.start)["days"][0]["exploration"])
        (path / "lesson.json").write_text("{}", encoding="utf-8")
        self.assertEqual(school.status(self.root, self.start)["days"][0]["exploration_folder"], path.name)
        self.assertFalse(any(row["due"] for row in school.status(self.root, self.start + timedelta(days=7))["days"]))
