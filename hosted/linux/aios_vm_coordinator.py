"""Durable host queue for the private serial SHA-256 VM worker protocol."""
import hashlib
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager

from aios_vm_worker import MAX_JOBS, MAX_PAYLOAD, valid_uuid


APP_ID = 0x4149564D
BASE_FIELDS = {"v", "type", "worker_id", "boot_id"}
READY_FIELDS = BASE_FIELDS | {"pid", "uid", "cpu_count", "mem_total_kib", "capabilities"}
RESULT_FIELDS = BASE_FIELDS | {"job_id", "lease_id", "sha256", "size_bytes", "replayed"}
SCHEMA = (
    "CREATE TABLE workers (worker_id TEXT PRIMARY KEY NOT NULL)",
    """CREATE TABLE boots (
        boot_id TEXT PRIMARY KEY NOT NULL, worker_id TEXT NOT NULL REFERENCES workers,
        ready TEXT NOT NULL, online INTEGER NOT NULL CHECK(online IN (0,1)),
        assignments INTEGER NOT NULL DEFAULT 0 CHECK(assignments>=0))""",
    "CREATE UNIQUE INDEX current_boot ON boots(worker_id) WHERE online=1",
    """CREATE TABLE jobs (
        sequence INTEGER PRIMARY KEY, job_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('queued','running','done','cancelled')),
        worker_id TEXT REFERENCES workers, boot_id TEXT REFERENCES boots, lease_id TEXT UNIQUE,
        digest TEXT, size_bytes INTEGER)""",
    "CREATE UNIQUE INDEX busy_worker ON jobs(worker_id) WHERE state='running'",
    "CREATE INDEX queue_order ON jobs(sequence) WHERE state='queued'",
)


def _check(condition, code):
    if not condition:
        raise ValueError(code)


def _integer(value, minimum, maximum=2**63 - 1):
    return type(value) is int and minimum <= value <= maximum


def _frame(frame, kind, fields):
    _check(type(frame) is dict and set(frame) == fields and frame["type"] == kind
           and _integer(frame["v"], 1, 1), "invalid-frame")


class Coordinator:
    """One SQLite file per provisioned worker group. Its IDs are operational labels.

    A master restart reopens outstanding leases. Offlining a guest retires that
    boot permanently, so a late frame cannot revive its work.
    """

    def __init__(self, db_path, expected_worker_ids):
        ids = list(expected_worker_ids)
        _check(ids and all(valid_uuid(worker) for worker in ids)
               and len(set(ids)) == len(ids), "invalid-worker-allowlist")
        self.expected = frozenset(ids)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(db_path, isolation_level=None, timeout=10, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA synchronous=FULL")
            with self._transaction() as db:
                app = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if app == 0 and version == 0:
                    _check(not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone(), "foreign-database")
                    for statement in SCHEMA:
                        db.execute(statement)
                    db.executemany("INSERT INTO workers VALUES(?)", [(worker,) for worker in sorted(ids)])
                    db.execute(f"PRAGMA application_id={APP_ID}")
                    db.execute("PRAGMA user_version=1")
                else:
                    _check(app == APP_ID and version == 1, "foreign-database")
                    saved = {row[0] for row in db.execute("SELECT worker_id FROM workers")}
                    _check(saved == self.expected, "worker-allowlist-mismatch")
        except BaseException:
            self._db.close()
            raise

    @contextmanager
    def _transaction(self, write=True):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield self._db
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def close(self):
        with self._lock:
            self._db.close()

    def _target(self, worker_id, boot_id):
        _check(valid_uuid(worker_id) and worker_id in self.expected, "unknown-worker")
        _check(valid_uuid(boot_id, 4) and worker_id != boot_id, "invalid-boot")

    def _current(self, db, worker_id, boot_id):
        self._target(worker_id, boot_id)
        row = db.execute("SELECT * FROM boots WHERE worker_id=? AND boot_id=? AND online=1",
                         (worker_id, boot_id)).fetchone()
        _check(row is not None, "stale-boot")
        return row

    @staticmethod
    def _retire(db, worker_id, boot_id):
        db.execute("""UPDATE jobs SET state='queued', worker_id=NULL, boot_id=NULL, lease_id=NULL
                      WHERE state='running' AND worker_id=? AND boot_id=?""", (worker_id, boot_id))
        db.execute("UPDATE boots SET online=0 WHERE worker_id=? AND boot_id=?", (worker_id, boot_id))

    def register(self, ready):
        _frame(ready, "READY", READY_FIELDS)
        worker, boot = ready["worker_id"], ready["boot_id"]
        self._target(worker, boot)
        _check(_integer(ready["pid"], 1, 2**31 - 1) and _integer(ready["uid"], 0, 2**32 - 1)
               and _integer(ready["cpu_count"], 1) and _integer(ready["mem_total_kib"], 1)
               and ready["capabilities"] == ["sha256"], "invalid-ready")
        encoded = json.dumps(ready, sort_keys=True, separators=(",", ":"))
        with self._transaction() as db:
            prior = db.execute("SELECT * FROM boots WHERE boot_id=?", (boot,)).fetchone()
            if prior is not None:
                _check(prior["worker_id"] == worker and prior["online"], "stale-boot")
                _check(prior["ready"] == encoded, "conflicting-ready")
                return
            current = db.execute("SELECT boot_id FROM boots WHERE worker_id=? AND online=1",
                                 (worker,)).fetchone()
            if current is not None:
                self._retire(db, worker, current["boot_id"])
            db.execute("INSERT INTO boots(boot_id,worker_id,ready,online) VALUES(?,?,?,1)",
                       (boot, worker, encoded))

    def offline(self, worker_id, boot_id):
        self._target(worker_id, boot_id)
        with self._transaction() as db:
            previous = db.execute("SELECT online FROM boots WHERE worker_id=? AND boot_id=?",
                                  (worker_id, boot_id)).fetchone()
            _check(previous is not None, "unknown-boot")
            if previous["online"]:
                self._retire(db, worker_id, boot_id)

    def submit(self, payload, job_id=None):
        _check(type(payload) is str and len(payload) <= MAX_PAYLOAD
               and len(payload.encode("utf-8")) <= MAX_PAYLOAD, "invalid-payload")
        if job_id is None:
            job_id = str(uuid.uuid4())
        else:
            _check(valid_uuid(job_id, 4), "invalid-job")
        with self._transaction() as db:
            prior = db.execute("SELECT payload FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if prior is None:
                db.execute("INSERT INTO jobs(job_id,payload,state) VALUES(?,?,'queued')", (job_id, payload))
            else:
                _check(prior["payload"] == payload, "job-conflict")
        return job_id

    @staticmethod
    def _job_frame(row):
        return {"v": 1, "type": "JOB", **{key: row[key] for key in
                ("worker_id", "boot_id", "job_id", "lease_id", "payload")}}

    def pending(self, worker_id, boot_id):
        """Retrieve the exact live JOB after transport loss or a master restart."""
        with self._transaction(write=False) as db:
            self._current(db, worker_id, boot_id)
            row = db.execute("SELECT * FROM jobs WHERE worker_id=? AND boot_id=? AND state='running'",
                             (worker_id, boot_id)).fetchone()
            return self._job_frame(row) if row is not None else None

    def claim(self, worker_id, boot_id):
        with self._transaction() as db:
            boot = self._current(db, worker_id, boot_id)
            if boot["assignments"] >= MAX_JOBS or db.execute(
                    "SELECT 1 FROM jobs WHERE worker_id=? AND state='running'", (worker_id,)).fetchone():
                return None
            row = db.execute("SELECT job_id FROM jobs WHERE state='queued' ORDER BY sequence LIMIT 1").fetchone()
            if row is None:
                return None
            lease = str(uuid.uuid4())
            db.execute("""UPDATE jobs SET state='running',worker_id=?,boot_id=?,lease_id=? WHERE job_id=?""",
                       (worker_id, boot_id, lease, row["job_id"]))
            db.execute("UPDATE boots SET assignments=assignments+1 WHERE boot_id=?", (boot_id,))
            return self._job_frame(self._job(db, row["job_id"]))

    @staticmethod
    def _job(db, job_id):
        _check(valid_uuid(job_id, 4), "invalid-job")
        row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        _check(row is not None, "unknown-job")
        return row

    def accept(self, frame):
        _frame(frame, "RESULT", RESULT_FIELDS)
        worker, boot, job, lease = (frame[key] for key in ("worker_id", "boot_id", "job_id", "lease_id"))
        _check(valid_uuid(job, 4) and valid_uuid(lease, 4) and job != lease
               and type(frame["replayed"]) is bool and _integer(frame["size_bytes"], 0, MAX_PAYLOAD)
               and isinstance(frame["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", frame["sha256"]),
               "invalid-result")
        with self._transaction() as db:
            self._target(worker, boot)
            row = self._job(db, job)
            _check(row["state"] != "cancelled", "cancelled")
            _check(row["state"] in ("running", "done") and (worker, boot, lease) ==
                   (row["worker_id"], row["boot_id"], row["lease_id"]), "stale-lease")
            self._current(db, worker, boot)
            payload = row["payload"].encode("utf-8")
            _check(hashlib.sha256(payload).hexdigest() == frame["sha256"]
                   and len(payload) == frame["size_bytes"], "incorrect-result")
            if row["state"] == "done":
                return False
            db.execute("UPDATE jobs SET state='done',digest=?,size_bytes=? WHERE job_id=?",
                       (frame["sha256"], frame["size_bytes"], job))
            return True

    def cancel(self, job_id):
        with self._transaction() as db:
            row = self._job(db, job_id)
            _check(row["state"] != "done", "already-done")
            db.execute("UPDATE jobs SET state='cancelled' WHERE job_id=?", (job_id,))

    def status(self, job_id):
        with self._transaction(write=False) as db:
            row = self._job(db, job_id)
            result = {key: row[key] for key in ("job_id", "state", "worker_id", "boot_id", "lease_id")}
            result["result"] = {"sha256": row["digest"], "size_bytes": row["size_bytes"]} if row["state"] == "done" else None
            return result
