"""Independent observer checks; these tests never load a model or boot a guest."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import observe_chesi_cycles as observe


def off_parts():
    parts = []
    for indices in ((1,), (2, 3)):
        empty = {k: {"attempts": 0, "successes": 0, "earned": 0, "possible": 0} for k in observe.ACTION_KINDS}
        events, actual = [], []
        def event(tag, **data):
            events.append({"event": tag, "run_id": "run", "revision": 1, "time_ns": 100 + len(events),
                           "monotonic_ns": 2 + len(events), **data})
        event("start", round=indices[0], phase="active")
        for i in indices:
            job = f"job{i}"
            logits = {"health": 1, "recall": 0, "brief": -1}
            event("decision", round=i, slot=1, job_id=job, action="health", raw_action="health", logits=logits,
                  features={"eligible": list(observe.ACTION_KINDS), "history": observe.empty_history()},
                  base_sha256="base", adapter=None)
            event("action", round=i, slot=1, kind="health", job_id=job, state="completed",
                  result_sha256="result", quality=[2, 2])
            actual.append({"job_id": job, "kind": "health", "state": "completed", "result_sha256": "result",
                           "quality": [2, 2]})
        phase = "done" if indices[-1] == 3 else "active"
        r = min(3, indices[-1] + 1)
        event("finish", phase=phase, round=r, history=empty, raw_count=0)
        parts.append({"events": events, "actions": actual, "durable": {"phase": phase, "round": r, "episodes": [],
                                                                        "history": []},
                      "process": {"elapsed_ns": 123456}, "model_chats": 0})
    return parts


def on_parts():
    parts = off_parts()
    cold, resumed = parts
    def history(n):
        data = {k: {"attempts": 0, "successes": 0, "earned": 0, "possible": 0} for k in observe.ACTION_KINDS}
        data["health"] = {"attempts": n, "successes": n, "earned": 2*n, "possible": 2*n}
        return data
    cold["events"][-1].update(phase="quiet", round=1, raw_count=1)
    cold["durable"].update(phase="quiet", round=1, episodes=[{"kind": "health", "earned": 2, "possible": 2}])
    old = resumed["events"]
    resumed["events"] = [dict(old[0], phase="quiet", round=1)]
    for r in range(1, 4):
        quiet = 10**9 * 2*r
        common = {"run_id": "run", "revision": 1, "round": r}
        resumed["events"].extend([
            {"event": "rest", "raw_count": 1, "quiet_started_ns": quiet, "quiet_until_ns": quiet+10**9, **common},
            {"event": "consolidated", "compacted_count": r, "raw_count": 0, "history": history(r),
             "last_compaction": {"round": r, "before": 1, "after": 0, "elapsed_ms": 1000, "history": history(1)}, **common}])
        if r < 3:
            decision, action = old[2*r-1:2*r+1]
            decision["features"]["history"]["health"] = {"attempts": r, "successes": r}
            resumed["events"].extend([decision, action])
    resumed["events"].append(dict(old[-1], history=history(3)))
    resumed["durable"]["history"] = [{"kind": "health", **history(3)["health"]}]
    for i, event in enumerate(resumed["events"]):
        event.update(monotonic_ns=i+1, time_ns=10**10+i)
    return parts


class CycleObservationTests(unittest.TestCase):
    def test_frozen_scenarios_and_null_result(self):
        self.assertEqual(observe.sha(observe.canonical(observe.make_plan())), observe.FREEZE_SHA256)
        result = observe.assess(off_parts(), observe.SCENARIOS[0], "run", "off", "base", None)
        self.assertEqual(result["executed_sequence"], ["health"] * 3)
        self.assertEqual(result["consecutive_repeats"], 2)
        arms = {w + "-" + m: result for w, m in observe.ARMS}
        effects = observe.contrasts(arms)
        self.assertTrue(all(not row["changed_decisions"] for row in effects.values()))
        pair, = observe.matched_logits(arms)
        self.assertFalse(pair["weight_changed_choice_on_first_pair"])
        self.assertEqual(pair["max_absolute_logit_shift_on_first_pair"], 0)
        with self.assertRaises(ValueError):
            observe.contrasts({"base-on": result})

    def test_ineligible_raw_action_masked_after_scoring(self):
        eligible = observe.SCENARIOS[1].eligible
        features = {"eligible": list(eligible), "history": observe.empty_history()}
        scores = {"health": -2, "recall": 1, "brief": 2}
        observe.check_decision(features, scores, "brief", "recall", eligible, observe.empty_history())
        for raw, chosen in (("recall", "recall"), ("brief", "brief")):
            with self.assertRaises(ValueError):
                observe.check_decision(features, scores, raw, chosen, eligible, observe.empty_history())
        malformed = copy.deepcopy(features)
        malformed["history"]["recall"]["attempts"] = False
        with self.assertRaises(ValueError):
            observe.check_decision(malformed, scores, "brief", "recall", eligible, observe.empty_history())

    def test_restarted_episode_summary_and_subsequent_input_must_agree(self):
        def check(data):
            return observe.assess(data, observe.SCENARIOS[0], "run", "on", "base", None)
        self.assertEqual(len(check(on_parts())["compactions"]), 3)
        for field in ("earned", "elapsed_ms", "input", "rest", "disk"):
            parts = on_parts()
            events = parts[1]["events"]
            if field == "earned":
                events[2]["last_compaction"]["history"]["health"]["earned"] = 0
            elif field == "elapsed_ms":
                events[2]["last_compaction"]["elapsed_ms"] = 999
            elif field == "input":
                events[3]["features"]["history"]["health"]["attempts"] = 0
            elif field == "rest":
                del events[1]
            elif field == "disk":
                parts[0]["durable"]["episodes"][0]["possible"] = 0
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(parts)

    def test_crossed_weights_or_missing_receipts_cannot_pass(self):
        for operation in ("weights", "decision", "disk", "digest", "clock", "run", "foreign"):
            parts = off_parts()
            row = parts[0]["events"][1]
            if operation == "weights":
                row["adapter"] = "other"
            if operation == "decision":
                row["action"] = "brief"
            if operation == "disk":
                parts[0]["durable"]["episodes"] = [{"kind": "health"}]
            if operation == "digest":
                parts[0]["actions"][0]["result_sha256"] = "unrelated"
            if operation == "clock":
                parts[0]["events"][2]["monotonic_ns"] = 1
            if operation == "run":
                row["run_id"] = "foreign"
            if operation == "foreign":
                parts[1]["events"][0]["phase"] = "quiet"
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                observe.assess(parts, observe.SCENARIOS[0], "run", "off", "base", None)
