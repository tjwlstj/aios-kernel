"""Room work lifecycle, attribution, transaction and redaction checks."""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid

HOSTED = Path(__file__).resolve().parents[3] / "hosted/linux"
sys.path.insert(0, str(HOSTED))
from aios_room.store import RoomError, RoomStore
from aios_room.work import MAX_ATTEMPTS, RECALL_CONTEXT, WorkQueue, task_signature


def identifier():
    return str(uuid.uuid4())


def enqueue_batch(root):
    queue = WorkQueue(RoomStore(root))
    jobs = []
    for _ in range(8):
        jobs.append(queue.enqueue("health", request_id=identifier())["job_id"])
        queue.jobs(limit=1)
    return jobs


HEALTH = {"schema": "room-health-v1", "checks": 2, "passed": 2}
MODEL = "ab" * 32
SELECTED = {"model_digest": MODEL, "context": RECALL_CONTEXT, "strategy": "labeled"}
PAIR = {"direct": {"matched": 2, "total": 5}, "labeled": {"matched": 4, "total": 5}}
RECALL = {"schema": "room-recall-v1", "matched": 4, "total": 5}


class WorkQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = RoomStore(Path(self.temp.name) / "room")
        self.view = self.store.initialize(name="체시", reason="같이 점검", identity_source="소유자",
                                          next_task="이전 작업", task_source="이전 출처",
                                          private_memo="SECRET-MEMO", request_id=identifier())
        self.now = 10_000_000_000
        self.q = WorkQueue(self.store, clock_ns=lambda: self.now)

    def submit(self, kind):
        return self.q.enqueue(kind, request_id=identifier())

    def test_maintenance_bound_to_approval_and_owner_job_precedence(self):
        jobs = self.q.ensure_maintenance()
        self.assertEqual([job["kind"] for job in jobs], ["health", "recall", "brief"])
        self.assertEqual(self.q.ensure_maintenance(), [])
        owner = self.submit("health")
        self.assertEqual(self.q.enqueue("health", request_id=owner["job_id"]), owner)
        with self.assertRaisesRegex(RoomError, "idempotency-conflict"):
            self.q.enqueue("recall", request_id=owner["job_id"])
        running = self.q.claim()
        self.assertEqual(running["job_id"], owner["job_id"])
        self.assertEqual(self.q.activity(), {"pending": 3, "running": 1})
        self.assertIsNone(self.q.claim())
        self.assertNotIn("lease_id", self.q.get(owner["job_id"]))
        self.assertNotIn("lease_id", self.q.jobs()[0])
        self.q.stop(owner["job_id"])
        self.q.stop(jobs[1]["job_id"])
        self.assertEqual(self.q.ensure_maintenance(), [])
        self.store.revoke("task", request_id=identifier(), expected_revision=1)
        self.assertEqual(self.q.get(jobs[0]["job_id"])["reason"], "room-changed")
        self.assertEqual([j["kind"] for j in self.q.ensure_maintenance()], ["health", "recall"])
        self.store.revoke("identity", request_id=identifier(), expected_revision=2)
        self.assertEqual([j["kind"] for j in self.q.ensure_maintenance()], ["health"])
        with self.assertRaisesRegex(RoomError, "approval-required-for-work"):
            self.submit("brief")
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            self.q.enqueue("health", request_id=identifier(), expected_revision=1)

    def test_concurrent_claim_has_one_winner_and_single_result(self):
        self.submit("health")
        with ThreadPoolExecutor(max_workers=5) as workers:
            claims = list(workers.map(lambda _: self.q.claim(), range(5)))
        winners = [c for c in claims if c is not None]
        self.assertEqual(len(winners), 1)
        claim = winners[0]
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.q.complete(dict(claim, lease_id=identifier()), result=HEALTH)
        health = dict(HEALTH, bytes=1024, crc32=0xffffffff, steps=2, initial_chunk=128, learned_chunk=256)
        with ThreadPoolExecutor(max_workers=2) as workers:
            outputs = list(workers.map(lambda _: self.q.complete(claim, result=health), range(2)))
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(self.q.get(claim["job_id"])["result"], health)
        self.assertEqual(outputs[0]["attempts"], 1)
        with self.assertRaisesRegex(RoomError, "completion-conflict"):
            self.q.complete(claim, result=HEALTH)

    def test_processes_concurrently_read_and_write_one_room(self):
        with ProcessPoolExecutor(max_workers=5) as pool:
            batches = list(pool.map(enqueue_batch, [self.store.root] * 5))
        jobs = {job for batch in batches for job in batch}
        self.assertEqual(len(jobs), 40)
        self.assertEqual({r["job_id"] for r in self.q.jobs(limit=100)}, jobs)

    def test_recheck_requires_a_live_lease_and_current_revision(self):
        self.submit("health")
        first = self.q.claim(lease_seconds=1)
        self.assertIsNone(self.q.check_claim(first))
        self.now += 1_000_000_000
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.q.check_claim(first)
        retry = self.q.claim()
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.q.check_claim(first)
        self.q.stop(retry["job_id"])
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.q.check_claim(retry)
        self.submit("health")
        complete = self.q.claim()
        self.q.complete(complete, result=HEALTH)
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.q.check_claim(complete)
        self.submit("health")
        revoked = self.q.claim()
        self.store.revoke("task", expected_revision=1, request_id=identifier())
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            self.q.check_claim(revoked)

    def test_real_process_exit_and_recovery_fence_old_lease_and_complete_once(self):
        owner = self.submit("health")
        command = ("import json,pathlib,sys;sys.path.insert(0,sys.argv[1]);"
                   "from aios_room.store import RoomStore;from aios_room.work import WorkQueue;"
                   "q=WorkQueue(RoomStore(pathlib.Path(sys.argv[2])),clock_ns=lambda:10000000000);"
                   "print(json.dumps(q.claim(lease_seconds=2)))")
        old = json.loads(subprocess.check_output(
            [sys.executable, "-B", "-c", command, str(HOSTED), str(self.store.root)]))
        self.assertEqual(old["job_id"], owner["job_id"])
        self.assertIsNone(self.q.claim())
        self.now += 2_000_000_000
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.q.complete(old, result=HEALTH)
        new = self.q.claim()
        self.assertNotEqual(old["lease_id"], new["lease_id"])
        self.assertEqual((new["attempts"], new["failures"]), (2, 1))
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.q.fail(old)
        self.assertEqual(self.q.complete(new, result=HEALTH)["state"], "completed")

    def test_retry_stop_and_backwards_clock(self):
        owner = self.submit("health")
        claim = self.q.claim()
        self.now -= 1
        self.assertEqual(self.q.get(owner["job_id"])["reason"], "lease-expired")
        for attempt in range(2, MAX_ATTEMPTS + 1):
            running = self.q.claim()
            self.assertEqual(running["attempts"], attempt)
            result = self.q.fail(running, "interrupted")
            self.assertEqual(self.q.fail(running, "interrupted"), result)
            self.assertEqual(result["failures"], attempt)
        self.assertIsNone(self.q.claim())
        self.assertEqual(self.q.get(owner["job_id"])["state"], "failed")
        another = self.submit("health")
        live = self.q.claim()
        self.assertEqual(self.q.stop(another["job_id"])["reason"], "owner-stop")
        with self.assertRaisesRegex(RoomError, "lease-not-current"):
            self.q.complete(live, result=HEALTH)
        self.assertEqual(self.q.activity(), {"pending": 0, "running": 0})

    def test_brief_source_checks_and_revision_purges_persisted_text(self):
        self.submit("brief")
        live = self.q.claim()
        result = {"schema": "room-brief-v1", "task_sha256": task_signature(self.view),
                  "source": "이전 출처", "steps": ["원본 문서 확인", "요약을 작성"]}
        for bad in (dict(result, source="guess"), dict(result, task_sha256="a"*64),
                    dict(result, steps=[""]), dict(result, owner_memo="SECRET-MEMO")):
            with self.assertRaises(RoomError):
                self.q.complete(live, result=bad)
        self.q.complete(live, result=result)
        self.assertNotIn("원본 문서 확인", repr(self.q.jobs()))
        self.assertNotIn("SECRET-MEMO", repr(self.q.get(live["job_id"])))
        self.assertEqual(self.q.get(live["job_id"])["result"], result)
        self.store.revoke("task", expected_revision=1, request_id=identifier())
        # Check physical result removal before opening WorkQueue again.
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute("SELECT result FROM room_jobs").fetchone(), (None,))
        self.assertIsNone(self.q.get(live["job_id"])["result"])
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            self.q.complete(live, result=result)

    def test_scores_paired_and_unpaired_are_atomic_and_not_double_counted(self):
        practice = dict(sample_id=identifier(), model_digest=MODEL, expected_revision=1, scores=PAIR)
        self.q.record_practice(**practice)
        self.assertEqual(self.q.record_practice(**practice)["direct"]["trials"], 1)
        with self.assertRaisesRegex(RoomError, "idempotency-conflict"):
            self.q.record_practice(**dict(practice, scores=dict(PAIR, direct={"matched": 3, "total": 5})))
        self.submit("recall")
        claim = self.q.claim()
        with self.assertRaisesRegex(RoomError, "comparison-score-mismatch"):
            self.q.complete(claim, result=dict(RECALL, matched=3), strategy_score=SELECTED, comparison_scores=PAIR)
        self.q.complete(claim, result=RECALL, strategy_score=SELECTED, comparison_scores=PAIR)
        self.q.complete(claim, result=RECALL, strategy_score=SELECTED, comparison_scores=PAIR)
        self.submit("recall")
        self.q.complete(self.q.claim(), result=RECALL, strategy_score=SELECTED)
        self.assertEqual(self.q.strategy_totals(MODEL)["labeled"], {"trials": 2, "matched": 8, "possible": 10})
        self.assertEqual(self.q.job_strategy_totals(MODEL)["labeled"], {"trials": 2, "matched": 8, "possible": 10})
        self.assertEqual(self.q.unpaired_job_strategy_totals(MODEL)["labeled"],
                         {"trials": 1, "matched": 4, "possible": 5})
        self.assertEqual(self.q.strategy_totals("ff" * 32)["direct"]["trials"], 0)
        self.assertEqual(self.q.job_strategy_totals(MODEL)["direct"]["trials"], 0)

    def test_partial_score_insert_rolls_back_job_result_then_retry(self):
        self.submit("recall")
        live = self.q.claim()
        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
            db.execute("CREATE TRIGGER break_pair BEFORE INSERT ON room_paired_scores "
                       "BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaisesRegex(RoomError, "room-storage-unavailable"):
            self.q.complete(live, result=RECALL, strategy_score=SELECTED, comparison_scores=PAIR)
        self.assertEqual(self.q.get(live["job_id"])["state"], "running")
        self.assertEqual(self.q.job_strategy_totals(MODEL)["labeled"]["trials"], 0)
        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
            db.execute("DROP TRIGGER break_pair")
        self.q.complete(live, result=RECALL, strategy_score=SELECTED, comparison_scores=PAIR)
        self.assertEqual(self.q.strategy_totals(MODEL)["direct"]["trials"], 1)

    def test_owner_change_during_work_never_commits_stale_score(self):
        self.submit("recall")
        live = self.q.claim()
        self.store.revoke("identity", request_id=identifier(), expected_revision=1)
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            self.q.complete(live, result=RECALL, strategy_score=SELECTED, comparison_scores=PAIR)
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            self.q.record_practice(sample_id=identifier(), model_digest=MODEL, scores=PAIR, expected_revision=1)
        self.assertEqual(self.q.strategy_totals(MODEL)["labeled"]["trials"], 0)
        self.assertEqual(self.q.get(live["job_id"])["state"], "stopped")


if __name__ == "__main__":
    unittest.main()
