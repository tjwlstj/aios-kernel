"""Durable, read-only Chesi jobs attached to one owner-approved Room.

Only a live lease can publish one result at its original owner revision.
Physical observations may be repeated after a crash. The committed result and
its scores are recorded once. SQLite serializes these transitions with owner
edits, which purge old result bodies before the new Room revision is visible.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import time
import uuid

from .store import RoomError, RoomStore, _uuid
from . import consolidation

KINDS = ("health", "recall", "brief")
STRATEGIES = ("direct", "labeled")
RECALL_CONTEXT = "ko-room-recall-v1"
MAX_ATTEMPTS = 3
FAILURES = frozenset(("execution-failed", "model-unavailable", "invalid-result", "interrupted"))
_HEALTH_DETAILS = {"bytes", "crc32", "steps", "initial_chunk", "learned_chunk"}


def _encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _integer(value, low, high, error):
    if type(value) is not int or not low <= value <= high:
        raise RoomError(error)
    return value


def task_signature(view):
    if not view.get("next_task"):
        raise RoomError("no-approved-task")
    basis = {key: view[key] for key in ("room_id", "persona_id", "revision", "next_task")}
    return hashlib.sha256(_encoded(basis).encode("utf-8")).hexdigest()


def _score(matched, total, *, maximum):
    _integer(total, 1, maximum, "invalid-work-score")
    _integer(matched, 0, total, "invalid-work-score")


def _scope(model_digest, context):
    if (not isinstance(model_digest, str) or len(model_digest) != 64
            or any(c not in "0123456789abcdef" for c in model_digest)
            or context != RECALL_CONTEXT):
        raise RoomError("invalid-strategy-scope")


def _pair(scores):
    if not isinstance(scores, dict) or set(scores) != set(STRATEGIES):
        raise RoomError("invalid-comparison")
    for entry in scores.values():
        if not isinstance(entry, dict) or set(entry) != {"matched", "total"} or entry["total"] != 5:
            raise RoomError("invalid-comparison")
        _score(entry["matched"], entry["total"], maximum=5)
    return scores["direct"]["matched"], scores["labeled"]["matched"]


def _result_text(kind, result, view):
    if not isinstance(result, dict) or result.get("schema") != "room-" + kind + "-v1":
        raise RoomError("invalid-work-result")
    if kind == "health":
        basic = {"schema", "checks", "passed"}
        if set(result) not in (basic, basic | _HEALTH_DETAILS):
            raise RoomError("invalid-work-result")
        _score(result["passed"], result["checks"], maximum=65535)
        for field in _HEALTH_DETAILS & result.keys():
            if field == "crc32":
                _integer(result[field], 0, 2**32 - 1, "invalid-health-evidence")
            else:
                _integer(result[field], 1, 2**63 - 1, "invalid-health-evidence")
    elif kind == "recall":
        if set(result) != {"schema", "matched", "total"}:
            raise RoomError("invalid-work-result")
        _score(result["matched"], result["total"], maximum=5)
    elif kind == "brief":
        if (set(result) != {"schema", "task_sha256", "source", "steps"}
                or result["task_sha256"] != task_signature(view)
                or result["source"] != view["next_task"]["source"]):
            raise RoomError("invalid-brief-source")
        steps = result["steps"]
        if not isinstance(steps, list) or not 1 <= len(steps) <= 5:
            raise RoomError("invalid-brief-steps")
        for step in steps:
            if (not isinstance(step, str) or not step.strip() or len(step.encode("utf-8")) > 2048
                    or not step.isprintable()):
                raise RoomError("invalid-brief-steps")
    else:
        raise RoomError("unknown-work-kind")
    return _encoded(result)


def _available(kind, view):
    if kind == "health":
        return True
    if kind == "recall":
        return view["identity"] is not None or view["next_task"] is not None
    return kind == "brief" and view["next_task"] is not None


_SCHEMA = (
    """CREATE TABLE room_jobs (
        job_id TEXT NOT NULL PRIMARY KEY, kind TEXT NOT NULL,
        origin TEXT NOT NULL CHECK(origin IN ('owner','maintenance')),
        revision INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending'
        CHECK(state IN ('pending','running','completed','failed','stopped')),
        attempts INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
        lease_id TEXT, started_ns INTEGER, expires_ns INTEGER, last_lease TEXT,
        reason TEXT, result TEXT, completion_digest TEXT)""",
    """CREATE UNIQUE INDEX room_maintenance_once ON room_jobs(revision,kind)
       WHERE origin='maintenance'""",
    """CREATE UNIQUE INDEX room_single_worker ON room_jobs(state) WHERE state='running'""",
    """CREATE TABLE room_paired_scores (
        origin TEXT NOT NULL, sample_id TEXT NOT NULL, model_digest TEXT NOT NULL,
        context TEXT NOT NULL, revision INTEGER NOT NULL,
        direct INTEGER NOT NULL, labeled INTEGER NOT NULL,
        PRIMARY KEY(origin,sample_id))""",
    """CREATE INDEX room_pair_scope ON room_paired_scores(model_digest,context)""",
    """CREATE TABLE room_job_scores (
        job_id TEXT NOT NULL PRIMARY KEY, model_digest TEXT NOT NULL, context TEXT NOT NULL,
        strategy TEXT NOT NULL, matched INTEGER NOT NULL, possible INTEGER NOT NULL,
        paired INTEGER NOT NULL)""",
    """CREATE INDEX room_score_scope ON room_job_scores(model_digest,context)""",
    """CREATE TRIGGER room_invalidate_work AFTER UPDATE OF revision ON room
       WHEN NEW.revision <> OLD.revision
       BEGIN
         UPDATE room_jobs SET
           reason=CASE WHEN state IN ('pending','running') THEN 'room-changed' ELSE reason END,
           state=CASE WHEN state IN ('pending','running') THEN 'stopped' ELSE state END,
           result=NULL, completion_digest=NULL, last_lease=NULL, lease_id=NULL, expires_ns=NULL,
           started_ns=NULL WHERE revision<>NEW.revision AND
                                  (state IN ('pending','running') OR result IS NOT NULL);
       END""",
)


class WorkQueue:
    def __init__(self, store: RoomStore, *, clock_ns=time.time_ns):
        self.store = store
        self.clock_ns = clock_ns

    @contextmanager
    def _transaction(self):
        # The work tables extend existing schema-1 Rooms lazily. Never create a
        # Room or an approval from a worker. Trigger and tables migrate together.
        with self.store._connect(write=True) as db:
            view = self.store._read(db)
            if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='room_jobs'").fetchone():
                for statement in _SCHEMA:
                    db.execute(statement)
            now = self.clock_ns()
            expired = db.execute("""UPDATE room_jobs SET
                         state=CASE WHEN attempts>=? THEN 'failed' ELSE 'pending' END,
                         failures=failures+1, reason='lease-expired',
                         last_lease=NULL, lease_id=NULL, expires_ns=NULL, started_ns=NULL
                         WHERE state='running' AND (expires_ns<=? OR started_ns>?)""",
                       (MAX_ATTEMPTS, now, now))
            if expired.rowcount:
                consolidation.settle_expired(db, now)
            yield db, view, now

    @staticmethod
    def _find(db, job_id):
        row = db.execute("SELECT * FROM room_jobs WHERE job_id=?", (_uuid(job_id),)).fetchone()
        if not row:
            raise RoomError("unknown-job")
        return row

    @staticmethod
    def _public(row, view, *, result=True):
        out = {key: row[key] for key in ("job_id", "kind", "origin", "revision", "state",
                                         "attempts", "failures", "reason")}
        if "cycle_run" in row.keys() and row["cycle_run"] is not None:
            out["origin"] = "cycle"
        if result:
            raw = row["result"] if row["revision"] == view["revision"] else None
            out["result"] = json.loads(raw) if raw is not None else None
        return out

    def enqueue(self, kind, *, request_id, expected_revision=None):
        if kind not in KINDS:
            raise RoomError("unknown-work-kind")
        _uuid(request_id)
        if expected_revision is not None:
            _integer(expected_revision, 1, 2**63 - 1, "invalid-expected-revision")
        with self._transaction() as (db, view, _):
            prior = db.execute("SELECT * FROM room_jobs WHERE job_id=?", (request_id,)).fetchone()
            if prior:
                if (prior["kind"] != kind or self._public(prior, view, result=False)["origin"] != "owner"
                        or expected_revision is not None and expected_revision != prior["revision"]):
                    raise RoomError("idempotency-conflict")
                return self._public(prior, view)
            if expected_revision is not None and view["revision"] != expected_revision:
                raise RoomError("stale-revision")
            if not _available(kind, view):
                raise RoomError("approval-required-for-work")
            db.execute("INSERT INTO room_jobs(job_id,kind,origin,revision) VALUES(?,?,'owner',?)",
                       (request_id, kind, view["revision"]))
            return self._public(self._find(db, request_id), view)

    def _maintain(self, db, view):
        added = []
        for kind in KINDS:
            if not _available(kind, view):
                continue
            key = str(uuid.uuid5(uuid.UUID(view["room_id"]), f"maintenance/{view['revision']}/{kind}"))
            # UUIDs supplied explicitly by an owner remain in their own scope.
            # Maintenance deduplication belongs to the revision/kind index.
            if db.execute("SELECT 1 FROM room_jobs WHERE job_id=? AND origin='owner'", (key,)).fetchone():
                key = str(uuid.uuid4())
            new = db.execute("""INSERT INTO room_jobs(job_id,kind,origin,revision)
                              VALUES(?,?,'maintenance',?) ON CONFLICT(revision,kind)
                              WHERE origin='maintenance' DO NOTHING""", (key, kind, view["revision"]))
            if new.rowcount:
                added.append(self._public(self._find(db, key), view))
        return added

    def ensure_maintenance(self):
        with self._transaction() as (db, view, _):
            return self._maintain(db, view)

    def claim(self, *, maintenance=False, lease_seconds=600):
        _integer(lease_seconds, 1, 86400, "invalid-lease-duration")
        with self._transaction() as (db, view, now):
            if consolidation.blocks_claims(db):
                return None
            if maintenance:
                self._maintain(db, view)
            if db.execute("SELECT 1 FROM room_jobs WHERE state='running'").fetchone():
                return None
            next_row = db.execute("""SELECT job_id FROM room_jobs WHERE state='pending' AND revision=?
                                  ORDER BY (origin='owner') DESC, rowid LIMIT 1""", (view["revision"],)).fetchone()
            if not next_row:
                return None
            return self._claim_job(db, view, now, next_row["job_id"], lease_seconds)

    def _claim_job(self, db, view, now, job_id, lease_seconds):
        lease = str(uuid.uuid4())
        until = now + lease_seconds * 1_000_000_000
        db.execute("""UPDATE room_jobs SET state='running', attempts=attempts+1, reason=NULL,
                         lease_id=?, started_ns=?, expires_ns=?, last_lease=NULL WHERE job_id=?""",
                   (lease, now, until, job_id))
        return {**self._public(self._find(db, job_id), view, result=False),
                "lease_id": lease, "expires_ns": until}

    def _leased(self, db, view, claim):
        if not isinstance(claim, dict):
            raise RoomError("invalid-claim")
        row = self._find(db, claim.get("job_id"))
        lease = _uuid(claim.get("lease_id"))
        if row["revision"] != view["revision"] or claim.get("revision") != view["revision"]:
            raise RoomError("stale-revision")
        if row["lease_id"] != lease and row["last_lease"] != lease:
            raise RoomError("lease-not-current")
        return row, lease

    def check_claim(self, claim):
        """Recheck ownership, revision and expiry before the next unit of work."""
        with self._transaction() as (db, view, _):
            row, lease = self._leased(db, view, claim)
            if row["state"] != "running" or row["lease_id"] != lease:
                raise RoomError("lease-not-current")

    def complete(self, claim, *, result, strategy_score=None, comparison_scores=None):
        with self._transaction() as (db, view, now):
            row, lease = self._leased(db, view, claim)
            job_id = row["job_id"]
            raw = _result_text(row["kind"], result, view)
            selected = None
            paired = None
            if strategy_score is not None:
                if (row["kind"] != "recall" or not isinstance(strategy_score, dict)
                        or set(strategy_score) != {"model_digest", "context", "strategy"}
                        or strategy_score["strategy"] not in STRATEGIES or result["total"] != 5):
                    raise RoomError("invalid-strategy-score")
                _scope(strategy_score["model_digest"], strategy_score["context"])
                selected = (strategy_score["model_digest"], strategy_score["context"], strategy_score["strategy"])
            if comparison_scores is not None:
                paired = _pair(comparison_scores)
                if selected is None or comparison_scores[selected[2]]["matched"] != result["matched"]:
                    raise RoomError("comparison-score-mismatch")
            signature = hashlib.sha256(_encoded([result, strategy_score, comparison_scores]).encode()).hexdigest()
            if row["state"] == "completed" and row["last_lease"] == lease:
                if row["completion_digest"] != signature:
                    raise RoomError("completion-conflict")
                return self._public(row, view)
            if row["state"] != "running" or row["lease_id"] != lease:
                raise RoomError("lease-not-current")
            db.execute("""UPDATE room_jobs SET state='completed', result=?, completion_digest=?,
                         last_lease=lease_id, lease_id=NULL, expires_ns=NULL, started_ns=NULL,
                         reason=NULL WHERE job_id=?""", (raw, signature, job_id))
            if selected:
                db.execute("INSERT INTO room_job_scores VALUES(?,?,?,?,?,?,?)",
                           (job_id, *selected, result["matched"], result["total"], int(paired is not None)))
            if paired is not None:
                db.execute("INSERT INTO room_paired_scores VALUES('job',?,?,?,?,?,?)",
                           (job_id, *selected[:2], view["revision"], *paired))
            consolidation.settle(db, now, job_id, "completed", result)
            return self._public(self._find(db, job_id), view)

    def fail(self, claim, reason="execution-failed"):
        if reason not in FAILURES:
            raise RoomError("invalid-failure-reason")
        with self._transaction() as (db, view, now):
            row, lease = self._leased(db, view, claim)
            if row["last_lease"] == lease and row["state"] in ("pending", "failed") and row["reason"] == reason:
                return self._public(row, view)
            if row["state"] != "running" or row["lease_id"] != lease:
                raise RoomError("lease-not-current")
            state = "failed" if row["attempts"] >= MAX_ATTEMPTS else "pending"
            db.execute("""UPDATE room_jobs SET state=?, failures=failures+1, reason=?,
                         last_lease=lease_id, lease_id=NULL, expires_ns=NULL, started_ns=NULL
                         WHERE job_id=?""", (state, reason, row["job_id"]))
            consolidation.settle(db, now, row["job_id"], "failed")
            return self._public(self._find(db, row["job_id"]), view)

    def stop(self, job_id):
        _uuid(job_id)
        with self._transaction() as (db, view, now):
            stopped = db.execute("""UPDATE room_jobs SET state='stopped', reason='owner-stop', lease_id=NULL,
                         expires_ns=NULL, started_ns=NULL, last_lease=NULL
                         WHERE job_id=? AND state IN ('pending','running')""", (job_id,))
            if stopped.rowcount:
                consolidation.settle(db, now, job_id, "stopped")
            return self._public(self._find(db, job_id), view)

    def get(self, job_id):
        with self._transaction() as (db, view, _):
            return self._public(self._find(db, job_id), view)

    def jobs(self, limit=20):
        _integer(limit, 1, 1000, "invalid-list-limit")
        with self._transaction() as (db, view, _):
            rows = db.execute("SELECT * FROM room_jobs ORDER BY rowid DESC LIMIT ?", (limit,))
            return [self._public(row, view, result=False) for row in rows]

    def activity(self, *, include_cycle=False):
        with self._transaction() as (db, view, _):
            counts = {"pending": 0, "running": 0}
            for state, count in db.execute("""SELECT state,count(*) FROM room_jobs WHERE
                                           revision=? AND state IN ('pending','running') GROUP BY state""",
                                           (view["revision"],)):
                counts[state] = count
            if include_cycle and consolidation.blocks_claims(db):
                counts["cycle_owned"] = True
            return counts

    @staticmethod
    def _paired_totals(db, model_digest, context):
        row = db.execute("""SELECT count(*), COALESCE(sum(direct),0), COALESCE(sum(labeled),0)
                         FROM room_paired_scores WHERE model_digest=? AND context=?""",
                         (model_digest, context)).fetchone()
        return {strategy: {"trials": row[0], "matched": row[i], "possible": 5 * row[0]}
                for i, strategy in enumerate(STRATEGIES, 1)}

    def record_practice(self, *, sample_id, model_digest, scores, expected_revision, context=RECALL_CONTEXT):
        _uuid(sample_id)
        _scope(model_digest, context)
        _integer(expected_revision, 1, 2**63 - 1, "invalid-expected-revision")
        pair = _pair(scores)
        with self._transaction() as (db, view, _):
            record = (model_digest, context, expected_revision, *pair)
            prior = db.execute("""SELECT model_digest,context,revision,direct,labeled FROM room_paired_scores
                               WHERE origin='practice' AND sample_id=?""", (sample_id,)).fetchone()
            if prior is not None and tuple(prior) != record:
                raise RoomError("idempotency-conflict")
            if prior is None:
                if view["revision"] != expected_revision:
                    raise RoomError("stale-revision")
                db.execute("INSERT INTO room_paired_scores VALUES('practice',?,?,?,?,?,?)", (sample_id, *record))
            return self._paired_totals(db, model_digest, context)

    def strategy_totals(self, model_digest, context=RECALL_CONTEXT):
        _scope(model_digest, context)
        with self._transaction() as (db, _, _now):
            return self._paired_totals(db, model_digest, context)

    def _job_totals(self, model_digest, context, unpaired):
        _scope(model_digest, context)
        result = {key: {"trials": 0, "matched": 0, "possible": 0} for key in STRATEGIES}
        with self._transaction() as (db, _, _now):
            rows = db.execute("""SELECT strategy,count(*),sum(matched),sum(possible)
                            FROM room_job_scores WHERE model_digest=? AND context=?
                            AND (?=0 OR paired=0) GROUP BY strategy""", (model_digest, context, int(unpaired)))
            for strategy, trials, matched, possible in rows:
                result[strategy] = {"trials": trials, "matched": matched, "possible": possible}
        return result

    def job_strategy_totals(self, model_digest, context=RECALL_CONTEXT):
        return self._job_totals(model_digest, context, False)

    def unpaired_job_strategy_totals(self, model_digest, context=RECALL_CONTEXT):
        return self._job_totals(model_digest, context, True)
