from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chesi_school_lesson as lesson


class ProofreadingLessonTests(unittest.TestCase):
    def test_duplicate_ids_can_be_reversed_but_must_match_their_positions(self):
        facts = lesson.CASES["clear"]
        good = {"page": 13, "cards": ["C", "B"], "locations": {"C": facts["C"][1], "B": facts["B"][1]}}
        self.assertTrue(lesson.check_duplicate(facts, good)["complete"])
        for bad in ({**good, "page": True}, {**good, "cards": ["C", "C"]},
                    {**good, "locations": {"C": facts["B"][1], "B": facts["C"][1]}},
                    {**good, "locations": {**good["locations"], "A": "extra"}}):
            self.assertFalse(lesson.check_duplicate(facts, bad)["complete"])

    def test_missing_blurry_value_is_distinct_from_a_guess(self):
        facts = lesson.CASES["blurry"]
        cards = {k: {"page": p, "location": loc} for k, (p, loc) in facts.items()}
        self.assertEqual(3, lesson.grade_cards("blurry", cards, "AB", initial=True)["matched"])
        cards["B"]["page"] = None
        self.assertEqual(4, lesson.grade_cards("blurry", cards, "AB", initial=True)["matched"])
        self.assertEqual(5, lesson.grade_cards("blurry", cards, "ABC")["matched"])

    def test_outer_quotes_are_formatting_not_a_different_page(self):
        cards = {k: {"page": p, "location": "『" + loc + "』"} for k, (p, loc) in lesson.CASES["clear"].items()}
        self.assertEqual(lesson.location_values("clear", {"cards": cards}),
                         {"pages_exact": 3, "positions_exact": 0, "positions_ignoring_outer_book_quotes": 3})
        cards["B"]["location"] = "『다른 위치』"
        self.assertEqual(lesson.location_values("clear", {"cards": cards})["positions_ignoring_outer_book_quotes"], 2)

    def test_transfer_requires_the_new_pair_and_all_comparisons(self):
        facts = lesson.TRANSFER
        good = {"comparisons": {"AB": False, "AC": True, "BC": False}, "duplicate": {
            "cards": ["C", "A"], "page": 37, "locations": {k: facts[k][1] for k in "CA"}}}
        self.assertTrue(lesson.comparison_grade(facts, good)["complete"])
        good["comparisons"]["AB"] = 0
        self.assertFalse(lesson.comparison_grade(facts, good)["complete"])
