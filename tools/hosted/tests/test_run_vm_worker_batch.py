import codecs
from contextlib import ExitStack, closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_vm_worker_batch as batch
from aios_vm_coordinator import Coordinator
from aios_vm_worker import Worker


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "input.jsonl"
        self.db = self.root / "batch.sqlite"
        self.ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        self.assets = [self.root / "a", self.root / "b"]
        for folder, worker_id in zip(self.assets, self.ids):
            folder.mkdir()
            batch.save(folder / "boot.json", {"worker_id": worker_id})
        self.jobs = {str(uuid.uuid4()): payload for payload in ("", " \n한글\t ", "😀" * 1024)}
        self.write_jobs(self.jobs.items())

    def write_jobs(self, pairs):
        rows = [json.dumps({"job_id": job, "payload": value}, ensure_ascii=False) for job, value in pairs]
        self.input.write_bytes(codecs.BOM_UTF8 + ("\r\n".join(rows) + "\r\n").encode())

    def ready(self, worker_id):
        return {"v": 1, "type": "READY", "worker_id": worker_id, "boot_id": str(uuid.uuid4()),
                "pid": 43, "uid": 1000, "cpu_count": 2, "mem_total_kib": 321024,
                "capabilities": ["sha256"]}

    def run_batch(self, dirname):
        return batch.execute(self.input, self.assets, self.db, self.root / dirname, self.root / "unavailable-qemu")

    def test_all_lines_checked_before_submission(self):
        self.assertEqual(list(batch.read_jobs(self.input).items()), list(self.jobs.items()))
        first_job = next(iter(self.jobs))
        for i, extra in enumerate(((first_job, ""), (first_job, "different"),
                                   ("malformed", ""), (str(uuid.uuid4()), "😀" * 1024 + "x"))):
            self.write_jobs([*self.jobs.items(), extra])
            report = self.run_batch("reject" + str(i))
            self.assertEqual((report["outcome"], report["vm_boots"]), ("FAIL", 0))
            self.assertFalse(self.db.exists())
        self.input.write_bytes(b'{"job_id":"a","job_id":"b","payload":""}\n')
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            batch.read_jobs(self.input)
        self.input.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "empty batch"):
            batch.read_jobs(self.input)

    def test_database_is_bound_to_exact_order_payload_and_roster(self):
        batch.prepare_database(self.db, self.jobs, self.ids)
        batch.prepare_database(self.db, self.jobs, self.ids)
        for jobs, roster in ((dict(reversed(self.jobs.items())), self.ids),
                             ({**self.jobs, next(iter(self.jobs)): "changed"}, self.ids),
                             (dict(list(self.jobs.items())[:-1]), self.ids),
                             (self.jobs, list(reversed(self.ids)))):
            with self.assertRaisesRegex(ValueError, "differs"):
                batch.prepare_database(self.db, jobs, roster)
        with Coordinator(self.db, self.ids) as other:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable batch"):
                other.submit("unrelated")
        with closing(sqlite3.connect(self.db)) as db:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable batch"):
                db.execute("DELETE FROM batch_manifest")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable batch"):
                db.execute("UPDATE jobs SET payload='changed'")

    def test_preserves_unrelated_queue_and_refuses_competing_batch_controller(self):
        with Coordinator(self.db, self.ids) as other:
            existing = other.submit("belongs to another caller")
            self.assertEqual(self.run_batch("refused")["outcome"], "FAIL")
            self.assertEqual(other.status(existing)["state"], "queued")
        with batch.exclusive_batch(self.db), self.assertRaisesRegex(ValueError, "batch lock unavailable"):
            with batch.exclusive_batch(self.db):
                self.fail("lock was already held")

    def test_completed_cache_validates_all_results_without_qemu(self):
        batch.prepare_database(self.db, self.jobs, self.ids)
        ready = self.ready(self.ids[0])
        target = (ready["worker_id"], ready["boot_id"])
        guest = Worker(ready)
        with Coordinator(self.db, self.ids) as master:
            master.register(ready)
            for _ in self.jobs:
                job = master.claim(*target)
                master.accept(guest.handle(json.dumps(job).encode()))
            master.offline(*target)
        with patch.object(batch, "run_pair", side_effect=AssertionError("unexpected guest boot")):
            report = self.run_batch("cached")
            self.assertEqual((report["outcome"], report["cache_hit"], report["vm_boots"]), ("PASS", True, 0))
            self.assertEqual([row["job_id"] for row in report["jobs"]], list(self.jobs))
            self.assertTrue(all(row["cached"] and row["lease_id"] for row in report["jobs"]))
            self.assertEqual([row["size_bytes"] for row in report["jobs"]], [0, 10, 4096])
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("UPDATE jobs SET digest=?", ("0" * 64,))
            forged = self.run_batch("forged")
            self.assertEqual(forged["outcome"], "FAIL")
            self.assertIn("stored result", forged["errors"][0])

    def test_cancelled_batch_returns_nonzero_outcome_without_reviving_jobs(self):
        batch.prepare_database(self.db, self.jobs, self.ids)
        with Coordinator(self.db, self.ids) as master:
            for job in self.jobs:
                master.cancel(job)
        with patch.object(batch, "run_pair", side_effect=AssertionError("unexpected guest boot")):
            report = self.run_batch("cancelled")
        self.assertEqual((report["outcome"], report["cache_hit"], report["vm_boots"]), ("FAIL", False, 0))
        self.assertTrue(all(row["state"] == "cancelled" and row["sha256"] is None for row in report["jobs"]))

    def exercise_transport(self, failures):
        guests = []

        class Guest:
            def __init__(guest, ready, slot):
                guest.slot = slot
                guest.process = guest
                guest.pid = 9000 + slot
                guest.code = None
                guest.worker = Worker(ready)
                guest.reply = ready

            def poll(guest):
                return guest.code

            def wait(guest, *args, **kwargs):
                if args and args[0] == rb"reboot: Power down":
                    guest.code = 0
                return guest.code

            def send(guest, text):
                guest.reply = guest.worker.handle(text.encode("utf-8"))

        def start(argv, log, state):
            slot = len(guests)
            guest = Guest(self.ready(self.ids[slot]), slot)
            guests.append(guest)
            return guest

        def receive(guest, seconds=20):
            if guest.reply["type"] == "RESULT":
                fault = failures.get(guest.slot)
                if fault == "loss":
                    guest.code = 9
                    raise RuntimeError("guest exited before checkpoint")
                if fault == "corrupt":
                    return {**guest.reply, "sha256": "0" * 64}
            return guest.reply

        def finish(guest, state):
            if guest.code is None:
                state["host_killed"] = True
                guest.code = 9
            state["process_exit_code"] = guest.code

        with ExitStack() as stack:
            for name, func in (("prepare_boot", lambda image, tftp: json.loads((image / "boot.json").read_bytes())),
                               ("start_owned_guest", start), ("receive", receive), ("finish_owned_guest", finish),
                               ("verify_pxe", lambda *args, **kwargs: {"verified": True})):
                stack.enter_context(patch.object(batch, name, side_effect=func))
            return self.run_batch("live")

    def test_survivor_finishes_requeued_job_on_its_original_boot(self):
        report = self.exercise_transport({0: "loss"})
        self.assertEqual((report["outcome"], report["vm_boots"]), ("PASS", 2))
        first_id = next(iter(self.jobs))
        loss, = report["losses"]
        self.assertEqual((loss["job_id"], loss["worker_id"], loss["exit_code"]), (first_id, self.ids[0], 9))
        recovered = report["jobs"][0]
        self.assertNotEqual(recovered["lease_id"], loss["lease_id"])
        survivor = report["workers"][1]
        self.assertTrue(all(row["boot_id"] == survivor["boot_id"] and row["state"] == "done"
                            for row in report["jobs"]))
        events = [json.loads(x) for x in (self.root / "live/events.jsonl").read_text().splitlines()]
        first_sent = next(e for e in events if e["event"] == "sent")
        self.assertEqual((first_sent["job_id"], first_sent["lease_id"]), (first_id, loss["lease_id"]))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT SUM(online) FROM boots").fetchone()[0], 0)

    def test_both_lost_exit_instead_of_rebooting_or_dropping_jobs(self):
        report = self.exercise_transport({0: "loss", 1: "loss"})
        self.assertEqual((report["outcome"], report["vm_boots"], len(report["losses"])), ("FAIL", 2, 2))
        self.assertTrue(all(row["state"] == "queued" for row in report["jobs"]))
        self.assertIn("all owned workers exited", report["errors"][0])

    def test_live_guest_returning_wrong_hash_is_not_recoverable_process_loss(self):
        report = self.exercise_transport({0: "corrupt"})
        self.assertEqual((report["outcome"], report["losses"]), ("FAIL", []))
        self.assertEqual(report["errors"], ["incorrect-result"])
        self.assertTrue(all(row["state"] == "queued" for row in report["jobs"]))


if __name__ == "__main__":
    unittest.main()
