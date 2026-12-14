"""Pure-Python split isolation, bounded decision data and qualification checks."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hosted/linux"))
from aios_room import weight_model as wm


def features(health, recall, brief, eligible=wm.KINDS):
    return wm.checked({"eligible": list(eligible),
                       "history": {k: {"attempts": a, "successes": s}
                                   for k, (a, s) in zip(wm.KINDS, (health, recall, brief))}})


class WeightPolicyTests(unittest.TestCase):
    def test_evidence_is_limited_to_eligible_jobs_and_bounded_counters(self):
        row = features((1, 0), (1, 1), (0, 0))
        self.assertEqual(wm.oracle(row), "brief")
        self.assertEqual(wm.oracle(features((1, 0), (1, 1), (0, 0), ("recall","health"))), "health")
        self.assertEqual(wm.oracle(features((6, 3), (2, 1), (1, 1))), "recall")
        self.assertEqual(wm.oracle(features((2, 2), (2, 2), (2, 2))), "health")
        negatives = [dict(row, owner="private"), dict(row, eligible=[]), dict(row, eligible=["health","health"])]
        for bad in negatives:
            with self.assertRaises(ValueError):
                wm.checked(bad)
        for bad in ((True, 0), (0, 1), (1_000_001, 1), (2, -1)):
            with self.assertRaises(ValueError):
                features(bad, (1, 0), (2, 1))

    def test_fixed_splits_disjoint_and_gate_balanced(self):
        splits = [wm.examples("train", 31871, 96), wm.examples("gate", wm.GATE_SEED, 96), wm.final_test()]
        hashes = [{wm.key(r) for r in rows} for rows in splits]
        self.assertEqual(len(set.union(*hashes)), 288)
        for rows in splits:
            for kind in wm.KINDS:
                self.assertEqual(sum(wm.oracle(r) == kind for r in rows), 32)
        self.assertEqual(splits[1], wm.examples("gate", wm.GATE_SEED, 96))
        preliminary = {wm.key(r) for r in wm.examples("test", wm.PRELIMINARY_TEST_SEED, 96)}
        self.assertTrue(preliminary.isdisjoint(hashes[2]))

    def test_gate_rejects_flat_lost_class_or_more_ineligible_raw_choices(self):
        base = {"correct": 12, "raw_ineligible": 2, "by_kind": {k:4 for k in wm.KINDS}}
        gain = dict(base, correct=14, by_kind={"health":6,"recall":4,"brief":4})
        self.assertTrue(wm.gate_accept(base, gain))
        self.assertFalse(wm.gate_accept(base, base))
        self.assertFalse(wm.gate_accept(base, dict(gain, raw_ineligible=3)))
        self.assertFalse(wm.gate_accept(base, dict(gain, by_kind={"health":8,"recall":3,"brief":3})))
