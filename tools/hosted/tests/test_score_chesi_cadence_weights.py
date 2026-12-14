"""Exercise ordering, transitions and content-addressed caching without loading a model."""
import tempfile
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import score_chesi_cadence_weights as scoring


class ScoreTests(unittest.TestCase):
    def test_frozen_set_dedup_transitions_and_unmodified_source_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "initial.safetensors"
            a.write_bytes(b"first immutable source")
            b = root / "candidate.safetensors"
            b.write_bytes(b"measured final source")
            added = []
            evaluated = []

            class Engine:
                def __init__(self, base, artifacts, device):
                    self.artifacts = artifacts

                def select(self, digest):
                    source = self.artifacts / (digest + ".safetensors")
                    self.digest = scoring.wm.file_sha(source)
                    if self.digest != digest:
                        raise ValueError("fixture digest mismatch")
                    added.append((source, digest))

                def decisions(self, rows):
                    logits = dict(zip(scoring.wm.KINDS, (2., 1., 0.) if self.digest == scoring.wm.file_sha(a) else (1., 2., 0.)))
                    evaluated.extend((self.digest, scoring.wm.key(r)) for r in rows)
                    return [{"adapter": self.digest, "base_sha256": scoring.wm.BASE_SHA, "logits": logits,
                             "action": max(r["eligible"], key=logits.get), "raw_action": max(logits, key=logits.get)}
                            for r in rows]

            result = scoring.score(root, [("first", a), ("copy", a), ("changed", b)], "cpu", engine_factory=Engine)
            self.assertEqual(result["distinct_adapters"], 2)
            self.assertEqual(result["set"]["count"], 96)
            self.assertEqual(result["set"]["ordered_sha256"], scoring.ORDERED_SHA256)
            self.assertEqual([key for _, key in evaluated[:96]], [key for _, key in evaluated[96:]])
            self.assertEqual(len(evaluated), 192)
            self.assertEqual({p.name for p in root.iterdir()}, {a.name, b.name})
            self.assertTrue(all(not p.exists() for p, _ in added))
            arms = result["adapters"]
            self.assertEqual(arms["first"], arms["copy"])
            self.assertEqual(arms["copy"]["vs_reference"]["changed"], 0)
            delta = arms["changed"]["vs_reference"]
            self.assertGreater(delta["changed"], 0)
            self.assertGreater(delta["wrong_to_correct"], 0)
            self.assertGreater(delta["correct_to_wrong"], 0)
            self.assertEqual(arms["changed"]["correct"] - arms["first"]["correct"],
                             delta["wrong_to_correct"] - delta["correct_to_wrong"])
            self.assertEqual(96, sum(v for k, v in delta.items() if k not in ("changed", "raw_changed")))
            self.assertEqual(arms["changed"]["correct"], sum(arms["changed"]["by_kind"].values()))

    def test_bad_content_address_and_duplicate_labels_fail_before_loading_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            path = base / ("0" * 64 + ".safetensors")
            path.write_bytes(b"unrelated")
            def forbidden(*args):
                self.fail("should reject before opening a model")
            with self.assertRaisesRegex(ValueError, "filename"):
                scoring.score(base, [("fixed", path)], "cpu", engine_factory=forbidden)
            with self.assertRaisesRegex(ValueError, "uniquely"):
                scoring.score(base, [("fixed", path)] * 2, "cpu", engine_factory=forbidden)


if __name__ == "__main__":
    unittest.main()
