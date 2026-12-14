"""Durable, bounded active/quiet/weight transitions in the real owner database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

HOSTED = Path(__file__).resolve().parents[3] / "hosted/linux"
sys.path.insert(0, str(HOSTED))
from aios_room.consolidation import RoomCycle
from aios_room.store import RoomError, RoomStore
from aios_room.work import WorkQueue


def key():
    return str(uuid.uuid4())


GOOD = {"schema": "room-health-v1", "passed": 2, "checks": 2}
PARTIAL = {"schema": "room-recall-v1", "matched": 3, "total": 5}
FULL = {**PARTIAL, "matched": 5}
HASH = "1" * 64
HASH2 = "2" * 64


class RoomCycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "room"
        self.store = RoomStore(self.root)
        self.store.initialize(name="OWNER-FIELD", reason="OWNER-REASON", identity_source="OWNER-SOURCE",
                              next_task="OWNER-TASK", task_source="OWNER-PROVENANCE", private_memo="PRIVATE-MEMO",
                              request_id=key())
        self.now = 100_000_000_000
        self.queue = WorkQueue(self.store, clock_ns=lambda: self.now)
        self.cycle = RoomCycle(self.queue)
        self.runid = key()

    def start(self, **opts):
        return self.cycle.start(**{**dict(run_id=self.runid, expected_revision=1, rounds=2, active_limit=2,
                                          quiet_ms=100), **opts})

    def take(self, kind, snapshot=None):
        return self.cycle.claim_action(kind, decision_snapshot=snapshot or self.cycle.observe())

    def finish(self, kind, result):
        claim = self.take(kind)
        completed = self.queue.complete(claim, result=result)
        self.assertEqual(self.queue.complete(claim, result=result), completed)
        return claim

    def wake(self):
        self.now += 100_000_000
        return self.cycle.advance()

    def test_two_rounds_exact_compaction_and_no_claim_during_final_rest(self):
        initial = self.start()
        self.assertEqual(self.start(), initial)
        with self.assertRaisesRegex(RoomError, "cycle-start-conflict"):
            self.start(active_limit=3)
        self.finish("health", GOOD)
        self.finish("recall", PARTIAL)
        quiet = self.cycle.observe()
        self.assertEqual((quiet["phase"], quiet["raw_count"], quiet["compacted_count"], quiet["eligible"]),
                         ("quiet", 2, 0, []))
        self.assertIsNone(self.queue.claim())
        with self.assertRaisesRegex(RoomError, "stale-cycle-decision"):
            self.take("brief", initial)
        self.now += 99_999_999
        self.assertEqual(self.cycle.advance()["remaining_ms"], 1)
        self.now += 1
        with ThreadPoolExecutor(5) as pool:
            advanced = list(pool.map(lambda _: self.cycle.advance(), range(5)))
        self.assertTrue(all(s == advanced[0] for s in advanced))
        active = advanced[0]
        self.assertEqual((active["round"], active["slot"], active["raw_count"], active["compacted_count"]),
                         (2, 1, 0, 2))
        self.assertEqual(active["last_compaction"]["elapsed_ms"], 100)
        self.assertEqual(active["history"]["recall"], {"attempts": 1, "successes": 0, "earned": 3, "possible": 5})
        self.assertEqual(active["history"]["health"], {"attempts": 1, "successes": 1, "earned": 2, "possible": 2})
        with self.assertRaisesRegex(RoomError, "stale-cycle-decision"):
            self.take("health", initial)
        self.finish("recall", FULL)
        self.finish("recall", FULL)
        self.assertEqual(self.cycle.observe()["phase"], "quiet")
        self.assertIsNone(self.queue.claim())
        done = self.wake()
        self.assertEqual((done["phase"], done["round"], done["compacted_count"]), ("done", 2, 4))
        self.assertEqual(self.cycle.advance(), done)
        self.assertEqual(done["history"]["recall"], {"attempts": 3, "successes": 2, "earned": 13, "possible": 15})
        self.assertEqual(self.cycle.episodes(), [])
        self.queue.enqueue("health", request_id=key())
        self.assertEqual(self.queue.claim()["origin"], "owner")

    def test_quiet_off_has_same_opportunities_and_no_persisted_window(self):
        self.start(rest=False, quiet_ms=0, initial_adapter=HASH, weight_mode="fixed")
        for i in range(4):
            observation = self.cycle.observe()
            self.assertEqual((observation["round"], observation["slot"]), (i // 2 + 1, i % 2 + 1))
            self.assertEqual(observation["adapter"], HASH)
            self.finish("health", GOOD)
        done = self.cycle.observe()
        self.assertEqual((done["phase"], done["raw_count"], done["compacted_count"]), ("done", 0, 0))
        self.assertIsNone(done["last_compaction"])
        self.assertEqual(self.cycle.episodes(), [])

    def test_owner_precedence_races_and_cancel_mid_turn(self):
        initial = self.start()
        owner = self.queue.enqueue("recall", request_id=key())
        with self.assertRaisesRegex(RoomError, "stale-cycle-decision"):
            self.take("health", initial)
        restricted = self.cycle.observe()
        self.assertEqual(restricted["eligible"], ["recall"])
        with ThreadPoolExecutor(5) as pool:
            leases = list(pool.map(lambda _: self.take("recall", restricted), range(5)))
        winner, = [lease for lease in leases if lease]
        self.assertEqual((winner["job_id"], winner["origin"], winner["cycle_slot"]), (owner["job_id"], "owner", 1))
        self.queue.stop(winner["job_id"])
        self.assertEqual(self.cycle.episodes()[0]["outcome"], "stopped")
        next_lease = self.take("health")
        self.assertEqual(next_lease["origin"], "cycle")
        self.cycle.stop(expected_revision=1)
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.queue.complete(next_lease, result=GOOD)
        self.assertEqual(self.cycle.episodes(), [])
        self.assertEqual(self.cycle.stop(expected_revision=1)["phase"], "stopped")
        self.queue.enqueue("health", request_id=key())
        self.assertEqual(self.queue.claim()["origin"], "owner")

    def test_expiry_clock_rollback_and_failed_generated_jobs_do_not_leak(self):
        self.start(active_limit=1)
        claim = self.cycle.claim_action("recall", decision_snapshot=self.cycle.observe(), lease_seconds=1)
        self.now += 1_000_000_000
        self.assertEqual(self.cycle.observe()["phase"], "quiet")
        self.assertEqual(self.queue.get(claim["job_id"])["state"], "failed")
        self.assertEqual(self.cycle.episodes()[0]["outcome"], "expired")
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.queue.complete(claim, result=FULL)
        self.now -= 60_000_000_000
        self.assertEqual(self.cycle.advance()["remaining_ms"], 100)
        self.assertEqual(self.wake()["round"], 2)
        claim2 = self.take("health")
        self.assertEqual(self.queue.fail(claim2)["state"], "failed")
        self.assertEqual(self.queue.fail(claim2)["state"], "failed")
        self.assertEqual(self.wake()["compacted_count"], 2)
        self.assertIsNone(self.queue.claim())

    def test_cycle_stop_cancels_running_individual_job_and_releases_other_owner_work(self):
        first = self.queue.enqueue("recall", request_id=key())
        other = self.queue.enqueue("health", request_id=key())
        state = self.start()
        claim = self.take("recall", state)
        self.assertEqual(claim["job_id"], first["job_id"])
        self.cycle.stop(run_id=self.runid, expected_revision=1)
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.queue.complete(claim, result=FULL)
        canceled = self.queue.get(first["job_id"])
        self.assertEqual((canceled["state"], canceled["reason"], canceled["result"]), ("stopped", "owner-stop", None))
        remaining = self.queue.claim()
        self.assertEqual((remaining["origin"], remaining["job_id"]), ("owner", other["job_id"]))
        self.queue.complete(remaining, result=GOOD)
        self.assertIsNone(self.queue.claim())

    def test_new_os_controller_can_fence_abandoned_slot_and_retry_individual_owner_job(self):
        old = self.queue.enqueue("recall", request_id=key())
        initial = self.start(active_limit=2)
        stale = self.take("recall", initial)
        replacement = RoomCycle(WorkQueue(RoomStore(self.root), clock_ns=lambda: self.now))
        recovered = replacement.recover_controller(self.runid, expected_revision=1)
        self.assertEqual(recovered, {"job_id": old["job_id"], "kind": "recall", "round": 1, "slot": 1,
                                     "state": "pending", "reason": "interrupted"})
        self.assertIsNone(replacement.recover_controller(self.runid, 1))
        self.assertEqual(replacement.episodes()[0]["outcome"], "interrupted")
        retry = replacement.claim_action("recall", decision_snapshot=replacement.observe())
        self.assertEqual((retry["job_id"], retry["cycle_slot"], retry["attempts"]), (old["job_id"], 2, 2))
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.queue.complete(stale, result=FULL)
        self.queue.complete(retry, result=FULL)
        self.assertEqual(self.wake()["history"]["recall"],
                         {"attempts": 2, "successes": 1, "earned": 5, "possible": 6})
        generated = self.take("health")
        self.assertEqual(replacement.recover_controller(self.runid, 1)["state"], "failed")
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.queue.complete(generated, result=GOOD)
        self.store.revoke("task", expected_revision=1, request_id=key())
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            replacement.recover_controller(self.runid, 1)

    def test_revoking_during_lease_never_replays_obsolete_owner_task(self):
        old = self.queue.enqueue("brief", request_id=key())
        self.queue.enqueue("recall", request_id=key())
        self.start()
        claim = self.take("brief")
        self.assertEqual(claim["job_id"], old["job_id"])
        self.store.revoke("task", expected_revision=1, request_id=key())
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            self.queue.check_claim(claim)
        self.assertEqual(self.queue.get(old["job_id"])["state"], "stopped")
        self.assertIsNone(self.queue.claim())
        self.assertEqual([r["kind"] for r in self.queue.ensure_maintenance()], ["health", "recall"])
        active = self.start(run_id=key(), expected_revision=2)
        self.assertEqual((active["eligible"], active["compacted_count"]), (["health", "recall"], 0))
        with self.assertRaisesRegex(RoomError, "stale-cycle-decision"):
            self.take("brief", active)

    def test_qualified_weight_parent_replay_conflict_restart_and_final_rejection(self):
        self.start(weight_mode="adaptive", active_limit=1)
        owner = self.queue.enqueue("recall", request_id=key())
        self.assertEqual(self.finish("recall", PARTIAL)["job_id"], owner["job_id"])
        state = self.wake()
        feedback = state["last_compaction"]["feedback"]
        self.assertEqual((state["weight_pending"], state["round"]), (1, 2))
        self.assertEqual((feedback[0]["features"]["eligible"], feedback[0]["action"], feedback[0]["success"]),
                         (["recall"], "recall", False))
        self.assertTrue(all(x == {"attempts": 0, "successes": 0} for x in feedback[0]["features"]["history"].values()))
        self.assertEqual(RoomCycle(WorkQueue(self.store, clock_ns=lambda: self.now)).advance(), state)
        with self.assertRaisesRegex(RoomError, "cycle-weights-pending"):
            self.take("health")
        args = dict(round_number=1, expected_revision=1, parent=None, candidate=HASH, qualified=True)
        with ThreadPoolExecutor(4) as pool:
            verdicts = list(pool.map(lambda _: self.cycle.publish_weights(self.runid, **args), range(4)))
        self.assertTrue(all(v == verdicts[0] for v in verdicts))
        with self.assertRaisesRegex(RoomError, "weight-verdict-conflict"):
            self.cycle.publish_weights(self.runid, **{**args, "qualified": False})
        self.assertNotIn("feedback", self.cycle.observe()["last_compaction"])
        self.assertEqual(self.cycle.weight_state(self.runid)["adapter"], HASH)
        self.finish("health", GOOD)
        final = self.wake()
        self.assertEqual((final["phase"], final["weight_pending"]), ("done", 2))
        self.assertIsNone(self.queue.claim())
        with self.assertRaisesRegex(RoomError, "stale-weight-verdict"):
            self.cycle.publish_weights(self.runid, round_number=2, expected_revision=1, parent=None,
                                       candidate=HASH2, qualified=False)
        verdict = self.cycle.publish_weights(self.runid, round_number=2, expected_revision=1, parent=HASH,
                                             candidate=HASH2, qualified=False)
        self.assertEqual((verdict["promoted"], verdict["adapter"]), (False, HASH))
        self.assertEqual(self.cycle.observe()["weight_round"], 2)

    def test_owner_revision_atomically_discards_all_cycle_memory_and_invalidates_promotion(self):
        self.start(weight_mode="adaptive", active_limit=1)
        self.finish("recall", PARTIAL)
        self.wake()
        with closing(sqlite3.connect(self.store.path)) as db:
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE name LIKE 'room_cycle%' AND type='table'")]
            dump = json.dumps([db.execute("SELECT * FROM " + t).fetchall() for t in tables])
            for secret in ("OWNER-FIELD", "OWNER-REASON", "OWNER-SOURCE", "OWNER-TASK", "OWNER-PROVENANCE", "PRIVATE-MEMO"):
                self.assertNotIn(secret, dump)
            self.store.revoke("identity", expected_revision=1, request_id=key())
            self.assertTrue(all(db.execute("SELECT count(*) FROM " + t).fetchone()[0] == 0 for t in tables))
        with self.assertRaisesRegex(RoomError, "unknown-cycle"):
            self.cycle.observe(self.runid)
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            self.cycle.publish_weights(self.runid, expected_revision=1, round_number=1, parent=None,
                                       candidate=HASH, qualified=True)

    def test_real_quiet_dwell_survives_new_process(self):
        queue = WorkQueue(self.store)
        cycle = RoomCycle(queue)
        state = cycle.start(expected_revision=1, run_id=self.runid, rest=True, quiet_ms=350,
                            active_limit=1, rounds=1)
        claim = cycle.claim_action("health", decision_snapshot=state)
        begin = time.monotonic()
        queue.complete(claim, result=GOOD)
        self.assertEqual(cycle.observe()["phase"], "quiet")
        other = ("import sys,json,time;from pathlib import Path;"
                 "sys.path.insert(0,sys.argv[1]);from aios_room.store import RoomStore;"
                 "from aios_room.work import WorkQueue;from aios_room.consolidation import RoomCycle;"
                 "c=RoomCycle(WorkQueue(RoomStore(Path(sys.argv[2]))));s=c.observe();"
                 "time.sleep(s['remaining_ms']/1000);print(json.dumps(c.advance()))")
        final = json.loads(subprocess.check_output([sys.executable, "-B", "-c", other, str(HOSTED), str(self.root)]))
        self.assertEqual(final["phase"], "done")
        self.assertGreaterEqual(final["last_compaction"]["elapsed_ms"], 350)
        self.assertGreaterEqual(time.monotonic() - begin, 0.35)


if __name__ == "__main__":
    unittest.main()
