import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


HOSTED = Path(__file__).resolve().parents[3] / "hosted/linux"
sys.path.insert(0, str(HOSTED))
from aios_vm_coordinator import Coordinator
from aios_vm_worker import Worker


def ready(worker_id):
    return {"v": 1, "type": "READY", "worker_id": worker_id, "boot_id": str(uuid.uuid4()),
            "pid": 41, "uid": 1000, "cpu_count": 2, "mem_total_kib": 131072,
            "capabilities": ["sha256"]}


def target(frame):
    return frame["worker_id"], frame["boot_id"]


def run_guest(frame, job):
    return Worker(frame).handle(json.dumps(job).encode())


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "master.db"
        self.ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        self.a, self.b = map(ready, self.ids)
        self.master = self.open()

    def open(self):
        master = Coordinator(self.path, self.ids)
        self.addCleanup(master.close)
        return master

    def test_caller_id_survives_lost_submission_response_across_connections(self):
        job_id = str(uuid.uuid4())
        payload = "같은 입력\x00"
        self.master.submit(payload, job_id=job_id)  # The response never reached the caller.
        other = self.open()
        other.register(self.a)
        self.assertEqual(other.submit(payload, job_id=job_id), job_id)
        queued = other.status(job_id)
        self.assertEqual(queued["state"], "queued")
        with self.assertRaisesRegex(ValueError, "^job-conflict$"):
            other.submit(payload + "x", job_id=job_id)
        self.assertEqual(other.status(job_id), queued)
        task = other.claim(*target(self.a))
        self.assertEqual(self.master.submit(payload, job_id), job_id)
        self.assertEqual(self.master.pending(*target(self.a)), task)
        self.assertTrue(other.accept(run_guest(self.a, task)))
        done = other.status(job_id)
        self.assertEqual(self.master.submit(payload, job_id), job_id)
        self.assertEqual(self.master.status(job_id), done)
        self.assertIsNone(self.master.claim(*target(self.a)))
        cancelled = str(uuid.uuid4())
        self.master.submit(payload, cancelled)
        self.master.cancel(cancelled)
        self.assertEqual(other.submit(payload, cancelled), cancelled)
        with self.assertRaisesRegex(ValueError, "^job-conflict$"):
            other.submit("different", cancelled)
        self.assertEqual(other.status(cancelled)["state"], "cancelled")
        self.assertIsNone(other.claim(*target(self.a)))
        for invalid in ("", job_id.upper(), str(uuid.uuid5(uuid.NAMESPACE_DNS, "job.example"))):
            with self.assertRaisesRegex(ValueError, "^invalid-job$"):
                self.master.submit(payload, invalid)

    def test_new_process_recovers_exact_job_and_accepts_guest_replay(self):
        self.master.register(self.a)
        job = self.master.submit("한글\x00😀")
        task = self.master.claim(*target(self.a))
        guest = Worker(self.a)
        lost = guest.handle(json.dumps(task).encode())
        self.master.close()
        script = """
import json,sys
from aios_vm_coordinator import Coordinator
cfg=json.loads(sys.stdin.read())
with Coordinator(cfg['path'], cfg['workers']) as master:
    master.register(cfg['ready'])
    print(json.dumps(master.pending(cfg['ready']['worker_id'],cfg['ready']['boot_id'])))
"""
        out = subprocess.run([sys.executable, "-B", "-c", script], cwd=HOSTED, capture_output=True,
                             input=json.dumps({"path": str(self.path), "workers": self.ids, "ready": self.a}),
                             text=True, check=True, timeout=20)
        self.assertEqual(json.loads(out.stdout), task)
        recovered = self.open()
        self.assertIsNone(recovered.claim(*target(self.a)))
        replay = guest.handle(json.dumps(task).encode())
        self.assertTrue(replay["replayed"])
        self.assertTrue(recovered.accept(replay))
        self.assertFalse(recovered.accept(lost))
        self.assertEqual(recovered.status(job), {"job_id": job, "state": "done", "worker_id": self.ids[0],
                         "boot_id": self.a["boot_id"], "lease_id": task["lease_id"],
                         "result": {"sha256": hashlib.sha256("한글\x00😀".encode()).hexdigest(), "size_bytes": 11}})
        self.assertIsNone(recovered.pending(*target(self.a)))
        with self.assertRaisesRegex(ValueError, "^already-done$"):
            recovered.cancel(job)

    def test_offline_reassign_cancel_and_late_replies(self):
        for frame in (self.a, self.b):
            self.master.register(frame)
        job = self.master.submit("x")
        original = self.master.claim(*target(self.a))
        late_a = run_guest(self.a, original)
        self.master.offline(*target(self.a))
        self.assertEqual(self.master.status(job), dict(job_id=job, state="queued", worker_id=None,
                         boot_id=None, lease_id=None, result=None))
        retry = self.master.claim(*target(self.b))
        self.assertNotEqual(retry["lease_id"], original["lease_id"])
        self.assertEqual(retry["job_id"], original["job_id"])
        self.master.offline(*target(self.a))
        with self.assertRaisesRegex(ValueError, "^stale-lease$"):
            self.master.accept(late_a)
        self.assertEqual(self.master.pending(*target(self.b)), retry)
        self.master.cancel(job)
        self.master.cancel(job)
        with self.assertRaisesRegex(ValueError, "^cancelled$"):
            self.master.accept(run_guest(self.b, retry))
        self.assertEqual(self.master.status(job)["state"], "cancelled")
        self.assertEqual(self.master.status(job)["lease_id"], retry["lease_id"])
        self.assertIsNone(self.master.claim(*target(self.b)))

    def test_new_boot_retires_prior_generation_and_stale_offline_is_harmless(self):
        self.master.register(self.a)
        job = self.master.submit("")
        old = self.master.claim(*target(self.a))
        newer = ready(self.a["worker_id"])
        self.master.register(newer)
        retry = self.master.claim(*target(newer))
        self.assertEqual(retry["job_id"], job)
        self.master.offline(*target(self.a))
        with self.assertRaisesRegex(ValueError, "^stale-boot$"):
            self.master.register(self.a)
        with self.assertRaisesRegex(ValueError, "^stale-boot$"):
            self.master.claim(*target(self.a))
        with self.assertRaisesRegex(ValueError, "^stale-lease$"):
            self.master.accept(run_guest(self.a, old))
        self.assertEqual(self.master.pending(*target(newer)), retry)
        self.assertTrue(self.master.accept(run_guest(newer, retry)))
        self.assertEqual(self.master.status(job)["result"]["size_bytes"], 0)

    def test_strict_frames_and_integrity_checks_preserve_live_lease(self):
        for overrides in ({"worker_id": str(uuid.uuid4())}, {"boot_id": "x"}, {"cpu_count": True},
                          {"mem_total_kib": 0}, {"capabilities": ["sha256", "exec"]}, {"other": 1},
                          {"v": True}, {"type": "JOB"}, {"uid": -1}, {"pid": 0}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.master.register({**self.a, **overrides})
        self.master.register(self.a)
        self.master.register(self.a)
        with self.assertRaisesRegex(ValueError, "^conflicting-ready$"):
            self.master.register({**self.a, "pid": 42})
        with self.assertRaisesRegex(ValueError, "^stale-boot$"):
            self.master.register({**self.b, "boot_id": self.a["boot_id"]})
        for invalid in (None, "\ud800", "😀" * 1025):
            with self.assertRaises(ValueError):
                self.master.submit(invalid)
        job = self.master.submit("😀" * 1024)
        claim = self.master.claim(*target(self.a))
        frame = run_guest(self.a, claim)
        for overrides in ({"sha256": "1" * 64}, {"size_bytes": 1}, {"size_bytes": True},
                          {"replayed": 1}, {"v": True}, {"type": "STOPPED"}, {"extra": None},
                          {"worker_id": self.b["worker_id"]}, {"boot_id": str(uuid.uuid4())},
                          {"lease_id": str(uuid.uuid4())}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.master.accept({**frame, **overrides})
        self.assertEqual(self.master.status(job)["state"], "running")
        self.assertEqual(self.master.pending(*target(self.a)), claim)
        self.assertTrue(self.master.accept(frame))
        with self.assertRaisesRegex(ValueError, "^incorrect-result$"):
            self.master.accept({**frame, "sha256": "0" * 64})

    def test_two_clients_claim_atomically_and_keep_original_active_lease(self):
        for worker in (self.a, self.b):
            self.master.register(worker)
        first, second = self.master.submit("a"), self.master.submit("b")
        other = self.open()
        barrier = threading.Barrier(2)

        def acquire(master):
            barrier.wait(timeout=5)
            return master.claim(*target(self.a))

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(acquire, (self.master, other)))
        claims = [claim for claim in results if claim is not None]
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["job_id"], first)
        self.assertEqual(other.pending(*target(self.a)), claims[0])
        self.assertEqual(other.claim(*target(self.b))["job_id"], second)
        other.register(self.a)
        self.assertEqual(self.master.pending(*target(self.a)), claims[0])

    def test_foreign_database_different_allowlist_and_guest_capacity(self):
        with self.assertRaisesRegex(ValueError, "worker-allowlist-mismatch"):
            Coordinator(self.path, self.ids[:1])
        foreign = self.path.with_name("foreign.db")
        with closing(sqlite3.connect(foreign)) as db:
            db.execute("CREATE TABLE existing(v)")
        with self.assertRaisesRegex(ValueError, "foreign-database"):
            Coordinator(foreign, self.ids)
        self.master.register(self.a)
        with patch("aios_vm_coordinator.MAX_JOBS", 1):
            cancelled = self.master.submit("a")
            self.master.claim(*target(self.a))
            self.master.cancel(cancelled)
            self.master.submit("b")
            self.assertIsNone(self.master.claim(*target(self.a)))

    def test_two_workers_cannot_take_the_same_queued_job(self):
        self.master.register(self.a)
        self.master.register(self.b)
        job = self.master.submit("one")
        other = self.open()
        barrier = threading.Barrier(2)

        def acquire(args):
            master, frame = args
            barrier.wait(timeout=5)
            return master.claim(*target(frame))

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = list(pool.map(acquire, [(self.master, self.a), (other, self.b)]))
        claims = [claim for claim in attempts if claim is not None]
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["job_id"], job)
        self.assertEqual(self.master.status(job)["lease_id"], claims[0]["lease_id"])


if __name__ == "__main__":
    unittest.main()
