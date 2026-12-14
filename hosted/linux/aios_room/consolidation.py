"""Owner-authorized action windows and bounded, revision-scoped memory consolidation."""
from __future__ import annotations

import hashlib
import json
import re
import uuid

from .store import RoomError, _uuid
from . import work


_BUSY = "(phase IN ('active','quiet') OR weight_pending IS NOT NULL)"
_SCHEMA = (
    "ALTER TABLE room_jobs ADD COLUMN cycle_run TEXT",
    """CREATE TABLE room_cycles(
        run_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, rounds INTEGER NOT NULL, active_limit INTEGER NOT NULL,
        quiet_ms INTEGER NOT NULL, rest INTEGER NOT NULL, phase TEXT NOT NULL, round INTEGER NOT NULL DEFAULT 1,
        settled INTEGER NOT NULL DEFAULT 0, quiet_started_ns INTEGER, quiet_until_ns INTEGER,
        initial_adapter TEXT, weight_mode TEXT NOT NULL, adapter TEXT, weight_round INTEGER NOT NULL DEFAULT 0,
        weight_pending INTEGER, last_compaction TEXT, feedback TEXT)""",
    "CREATE UNIQUE INDEX room_one_cycle ON room_cycles((1)) WHERE " + _BUSY,
    """CREATE TABLE room_cycle_lease(run_id TEXT PRIMARY KEY, job_id TEXT UNIQUE NOT NULL,
        kind TEXT NOT NULL, eligible_mask INTEGER NOT NULL)""",
    """CREATE TABLE room_cycle_episodes(run_id TEXT NOT NULL, slot INTEGER NOT NULL, eligible_mask INTEGER NOT NULL,
        kind TEXT NOT NULL, outcome TEXT NOT NULL, earned INTEGER NOT NULL, possible INTEGER NOT NULL,
        PRIMARY KEY(run_id,slot))""",
    """CREATE TABLE room_cycle_history(run_id TEXT NOT NULL, kind TEXT NOT NULL, attempts INTEGER NOT NULL,
        successes INTEGER NOT NULL, earned INTEGER NOT NULL, possible INTEGER NOT NULL, PRIMARY KEY(run_id,kind))""",
    """CREATE TABLE room_cycle_weights(run_id TEXT NOT NULL, round INTEGER NOT NULL, parent TEXT, candidate TEXT,
        qualified INTEGER NOT NULL, PRIMARY KEY(run_id,round))""",
    """CREATE TRIGGER room_purge_cycles AFTER UPDATE OF revision ON room WHEN NEW.revision<>OLD.revision BEGIN
        DELETE FROM room_cycle_lease; DELETE FROM room_cycle_episodes; DELETE FROM room_cycle_history;
        DELETE FROM room_cycle_weights; DELETE FROM room_cycles; END""",
)


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='room_cycles' AND type='table'").fetchone()


def blocks_claims(db):
    return bool(_installed(db) and db.execute("SELECT 1 FROM room_cycles WHERE " + _BUSY).fetchone())


def _row(db, run_id):
    if run_id is None:
        row = db.execute("SELECT * FROM room_cycles ORDER BY rowid DESC LIMIT 1").fetchone()
    else:
        row = db.execute("SELECT * FROM room_cycles WHERE run_id=?", (_uuid(run_id),)).fetchone()
    if row is None:
        raise RoomError("unknown-cycle")
    return row


def _empty():
    return {k: {"attempts": 0, "successes": 0, "earned": 0, "possible": 0} for k in work.KINDS}


def _history(db, run_id):
    history = _empty()
    for row in db.execute("SELECT * FROM room_cycle_history WHERE run_id=?", (run_id,)):
        history[row["kind"]] = {key: row[key] for key in history[row["kind"]]}
    return history


def _digest(value):
    if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)):
        raise RoomError("invalid-adapter-digest")


def _mask(kinds):
    return sum(1 << work.KINDS.index(kind) for kind in kinds)


def _snapshot(db, view, now, row):
    run_id = row["run_id"]
    out = {k: row[k] for k in ("run_id", "revision", "phase", "round", "rounds", "active_limit", "quiet_ms",
                                "quiet_started_ns", "quiet_until_ns", "initial_adapter", "adapter", "weight_mode", "weight_round",
                                "weight_pending")}
    out["rest"] = bool(row["rest"])
    out["remaining_ms"] = max(0, ((row["quiet_until_ns"] or now) - now + 999999) // 1000000)
    out["slot"] = row["settled"] + 1 if row["phase"] == "active" else None
    out["history"] = _history(db, run_id)
    out["raw_count"] = db.execute("SELECT count(*) FROM room_cycle_episodes WHERE run_id=?", (run_id,)).fetchone()[0]
    out["compacted_count"] = sum(kind["attempts"] for kind in out["history"].values())
    out["last_compaction"] = json.loads(row["last_compaction"]) if row["last_compaction"] else None
    if row["feedback"]:
        compact = json.loads(row["feedback"])
        out["last_compaction"]["feedback"] = [
            {"features": {"eligible": [k for i, k in enumerate(work.KINDS) if mask & (1 << i)],
                          "history": compact["history"]}, "action": work.KINDS[action], "success": bool(success)}
            for mask, action, success in compact["slots"]]
    ready = row["phase"] == "active" and row["weight_pending"] is None
    out["busy"] = bool(db.execute("SELECT 1 FROM room_cycle_lease WHERE run_id=?", (run_id,)).fetchone())
    owner = {}
    allowed = [k for k in work.KINDS if work._available(k, view)]
    if ready:
        for job in db.execute("""SELECT kind, job_id FROM room_jobs WHERE revision=? AND state='pending'
                                 AND origin='owner' AND cycle_run IS NULL ORDER BY rowid""", (view["revision"],)):
            if job["kind"] in allowed:
                owner.setdefault(job["kind"], job["job_id"])
    out["eligible"] = [k for k in allowed if not owner or k in owner] if ready and not out["busy"] else []
    basis = [run_id, row["revision"], row["round"], out["slot"], row["phase"], row["weight_round"], row["adapter"],
             out["eligible"], owner, out["history"]]
    out["decision_token"] = hashlib.sha256(work._encoded(basis).encode()).hexdigest()
    return out


def settle_expired(db, now):
    if _installed(db):
        row = db.execute("""SELECT l.job_id FROM room_cycle_lease l JOIN room_jobs j USING(job_id)
                            WHERE j.state IN ('pending','failed') AND j.reason='lease-expired'""").fetchone()
        if row:
            settle(db, now, row["job_id"], "expired")


def settle(db, now, job_id, outcome, result=None):
    """Runs inside the queue's winning lease transition, including expiry/stop."""
    if not _installed(db):
        return
    lease = db.execute("SELECT * FROM room_cycle_lease WHERE job_id=?", (job_id,)).fetchone()
    if not lease:
        return
    run_id, kind = lease["run_id"], lease["kind"]
    row = _row(db, run_id)
    if row["phase"] != "active":
        raise RoomError("invalid-cycle-lease")
    settled = row["settled"] + 1
    earned, possible = 0, 1
    if result is not None:
        earned, possible = {"health": (result.get("passed"), result.get("checks")),
                            "recall": (result.get("matched"), result.get("total")), "brief": (1, 1)}[kind]
        if earned < possible:
            outcome = "partial"
    if row["rest"]:
        db.execute("INSERT INTO room_cycle_episodes VALUES(?,?,?,?,?,?,?)",
                   (run_id, settled, lease["eligible_mask"], kind, outcome, earned, possible))
    # Each generated job is a single opportunity. Independently enqueued
    # owner jobs retain their ordinary retry rules at the next decision.
    db.execute("UPDATE room_jobs SET state='failed' WHERE job_id=? AND cycle_run=? AND state='pending'",
               (job_id, run_id))
    db.execute("DELETE FROM room_cycle_lease WHERE run_id=?", (run_id,))
    if settled < row["active_limit"]:
        db.execute("UPDATE room_cycles SET settled=? WHERE run_id=?", (settled, run_id))
    elif row["rest"]:
        db.execute("""UPDATE room_cycles SET settled=?, phase='quiet', quiet_started_ns=?, quiet_until_ns=?
                      WHERE run_id=?""", (settled, now, now + row["quiet_ms"] * 1000000, run_id))
    else:
        final = row["round"] == row["rounds"]
        db.execute("UPDATE room_cycles SET settled=0,phase=?, round=round+? WHERE run_id=?",
                   ("done" if final else "active", int(not final), run_id))


class RoomCycle:
    def __init__(self, queue):
        self.queue = queue

    def start(self, *, run_id, expected_revision, rounds, active_limit, quiet_ms, rest=True,
              initial_adapter=None, weight_mode="base"):
        _uuid(run_id)
        work._integer(expected_revision, 1, 2**63 - 1, "invalid-expected-revision")
        work._integer(rounds, 1, 64, "invalid-cycle-rounds")
        work._integer(active_limit, 1, 64, "invalid-cycle-limit")
        if type(rest) is not bool or weight_mode not in ("base", "fixed", "adaptive"):
            raise RoomError("invalid-cycle-mode")
        work._integer(quiet_ms, 1 if rest else 0, 60000, "invalid-cycle-quiet")
        _digest(initial_adapter)
        if weight_mode == "base" and initial_adapter is not None:
            raise RoomError("unexpected-base-adapter")
        with self.queue._transaction() as (db, view, now):
            if view["revision"] != expected_revision:
                raise RoomError("stale-revision")
            if not _installed(db):
                for stmt in _SCHEMA:
                    db.execute(stmt)
            config = (expected_revision, rounds, active_limit, quiet_ms, int(rest), initial_adapter, weight_mode)
            existing = db.execute("""SELECT revision,rounds,active_limit,quiet_ms,rest,initial_adapter,weight_mode
                                     FROM room_cycles WHERE run_id=?""", (run_id,)).fetchone()
            if existing:
                if tuple(existing) != config:
                    raise RoomError("cycle-start-conflict")
            else:
                if blocks_claims(db) or db.execute("SELECT 1 FROM room_jobs WHERE state='running'").fetchone():
                    raise RoomError("room-busy")
                db.execute("""INSERT INTO room_cycles(run_id,revision,rounds,active_limit,quiet_ms,rest,
                           initial_adapter,weight_mode,phase,adapter) VALUES(?,?,?,?,?,?,?,?,'active',?)""",
                           (run_id, *config, initial_adapter))
            return _snapshot(db, view, now, _row(db, run_id))

    def observe(self, run_id=None):
        with self.queue._transaction() as (db, view, now):
            if not _installed(db):
                raise RoomError("unknown-cycle")
            return _snapshot(db, view, now, _row(db, run_id))

    status = observe

    def recover_controller(self, run_id, expected_revision):
        """Called only after a replacement controller holds the room's OS lock."""
        _uuid(run_id)
        work._integer(expected_revision, 1, 2**63 - 1, "invalid-expected-revision")
        with self.queue._transaction() as (db, view, now):
            if view["revision"] != expected_revision:
                raise RoomError("stale-revision")
            if not _installed(db):
                return None
            row = _row(db, run_id)
            if row["phase"] != "active":
                return None
            job = db.execute("""SELECT j.job_id,j.kind,j.lease_id,j.attempts,j.cycle_run
                                FROM room_cycle_lease l JOIN room_jobs j ON j.job_id=l.job_id AND j.kind=l.kind
                                WHERE l.run_id=? AND j.revision=? AND j.state='running'""",
                             (run_id, expected_revision)).fetchone()
            if job is None:
                return None
            lease = _uuid(job["lease_id"])
            state = "failed" if job["cycle_run"] is not None or job["attempts"] >= work.MAX_ATTEMPTS else "pending"
            fenced = db.execute("""UPDATE room_jobs SET state=?,failures=failures+1,reason='interrupted',
                                last_lease=lease_id,lease_id=NULL,expires_ns=NULL,started_ns=NULL
                                WHERE job_id=? AND state='running' AND lease_id=?""", (state, job["job_id"], lease))
            if fenced.rowcount != 1:
                raise RoomError("invalid-cycle-lease")
            settle(db, now, job["job_id"], "interrupted")
            return {"job_id": job["job_id"], "kind": job["kind"], "round": row["round"],
                    "slot": row["settled"] + 1, "state": state, "reason": "interrupted"}

    def claim_action(self, kind, *, decision_snapshot, lease_seconds=900):
        work._integer(lease_seconds, 1, 86400, "invalid-lease-duration")
        if kind not in work.KINDS or not isinstance(decision_snapshot, dict):
            raise RoomError("invalid-cycle-decision")
        run_id = _uuid(decision_snapshot.get("run_id"))
        with self.queue._transaction() as (db, view, now):
            if not _installed(db) or view["revision"] != decision_snapshot.get("revision"):
                raise RoomError("stale-cycle-decision")
            row = _row(db, run_id)
            current = _snapshot(db, view, now, row)
            if current["busy"]:
                return None
            if row["weight_pending"] is not None:
                raise RoomError("cycle-weights-pending")
            decision_keys = ("run_id", "revision", "round", "slot", "rest", "adapter", "weight_mode", "weight_round",
                             "eligible", "history", "decision_token")
            if (kind not in current["eligible"]
                    or any(current[k] != decision_snapshot.get(k) for k in decision_keys)):
                raise RoomError("stale-cycle-decision")
            owner = db.execute("""SELECT job_id FROM room_jobs WHERE origin='owner' AND cycle_run IS NULL
                                  AND revision=? AND state='pending' AND kind=? ORDER BY rowid LIMIT 1""",
                               (view["revision"], kind)).fetchone()
            job_id = owner[0] if owner else str(uuid.uuid4())
            if not owner:
                # The owner authorizes this bounded run once. The marker
                # distinguishes generated work from individually enqueued work.
                db.execute("""INSERT INTO room_jobs(job_id,kind,origin,revision,cycle_run)
                              VALUES(?,?,'owner',?,?)""", (job_id, kind, view["revision"], run_id))
            claim = self.queue._claim_job(db, view, now, job_id, lease_seconds)
            db.execute("INSERT INTO room_cycle_lease VALUES(?,?,?,?)", (run_id, job_id, kind, _mask(current["eligible"])))
            return {**claim, "cycle_run": run_id, "cycle_round": row["round"], "cycle_slot": current["slot"]}

    def advance(self, run_id=None):
        with self.queue._transaction() as (db, view, now):
            if not _installed(db):
                raise RoomError("unknown-cycle")
            row = _row(db, run_id)
            run_id = row["run_id"]
            if row["phase"] == "quiet":
                if now < row["quiet_started_ns"]:
                    db.execute("UPDATE room_cycles SET quiet_started_ns=?,quiet_until_ns=? WHERE run_id=?",
                               (now, now + row["quiet_ms"] * 1000000, run_id))
                elif now >= row["quiet_until_ns"]:
                    self._compact(db, now, row)
            return _snapshot(db, view, now, _row(db, run_id))

    @staticmethod
    def _compact(db, now, row):
        run_id = row["run_id"]
        episodes = db.execute("SELECT * FROM room_cycle_episodes WHERE run_id=? ORDER BY slot", (run_id,)).fetchall()
        if [e["slot"] for e in episodes] != list(range(1, row["active_limit"] + 1)):
            raise RoomError("incomplete-cycle-window")
        prior = {k: {key: values[key] for key in ("attempts", "successes")}
                 for k, values in _history(db, run_id).items()}
        diff, feedback = _empty(), []
        for episode in episodes:
            kind = episode["kind"]
            values = diff[kind]
            success = episode["outcome"] == "completed"
            values["attempts"] += 1
            values["successes"] += int(success)
            values["earned"] += episode["earned"]
            values["possible"] += episode["possible"]
            if row["weight_mode"] == "adaptive":
                feedback.append([episode["eligible_mask"], work.KINDS.index(kind), int(success)])
        for kind, values in diff.items():
            if values["attempts"]:
                db.execute("""INSERT INTO room_cycle_history VALUES(?,?,?,?,?,?) ON CONFLICT(run_id,kind)
                              DO UPDATE SET attempts=attempts+excluded.attempts, successes=successes+excluded.successes,
                              earned=earned+excluded.earned, possible=possible+excluded.possible""",
                           (run_id, kind, values["attempts"], values["successes"], values["earned"], values["possible"]))
        db.execute("DELETE FROM room_cycle_episodes WHERE run_id=?", (run_id,))
        final = row["round"] == row["rounds"]
        summary = {"round": row["round"], "before": len(episodes), "after": 0, "history": diff,
                   "elapsed_ms": (now - row["quiet_started_ns"]) // 1000000}
        db.execute("""UPDATE room_cycles SET phase=?,round=round+?,settled=0,quiet_started_ns=NULL,quiet_until_ns=NULL,
                      last_compaction=?,feedback=?,weight_pending=? WHERE run_id=?""",
                   ("done" if final else "active", int(not final), work._encoded(summary),
                    work._encoded({"history": prior, "slots": feedback}) if feedback else None,
                    row["round"] if feedback else None, run_id))

    def episodes(self, run_id=None):
        with self.queue._transaction() as (db, _, _now):
            if not _installed(db):
                raise RoomError("unknown-cycle")
            key = _row(db, run_id)["run_id"]
            return [dict(row) for row in db.execute("""SELECT slot,kind,outcome,earned,possible
                         FROM room_cycle_episodes WHERE run_id=? ORDER BY slot""", (key,))]

    def weight_state(self, run_id):
        state = self.observe(run_id)
        return {key: state[key] for key in ("run_id", "revision", "adapter", "weight_round", "weight_pending", "weight_mode")}

    def publish_weights(self, run_id, *, round_number, expected_revision, parent, candidate, qualified):
        _uuid(run_id)
        work._integer(round_number, 1, 64, "invalid-cycle-round")
        work._integer(expected_revision, 1, 2**63 - 1, "invalid-expected-revision")
        _digest(parent)
        _digest(candidate)
        if type(qualified) is not bool or (qualified and candidate is None):
            raise RoomError("invalid-weight-verdict")
        with self.queue._transaction() as (db, view, _):
            if view["revision"] != expected_revision or not _installed(db):
                raise RoomError("stale-revision")
            row = _row(db, run_id)
            if row["weight_mode"] != "adaptive" or row["phase"] == "stopped":
                raise RoomError("cycle-weights-unavailable")
            prior = db.execute("SELECT parent,candidate,qualified FROM room_cycle_weights WHERE run_id=? AND round=?",
                               (run_id, round_number)).fetchone()
            if prior:
                if tuple(prior) != (parent, candidate, int(qualified)):
                    raise RoomError("weight-verdict-conflict")
            else:
                if row["weight_pending"] != round_number or row["adapter"] != parent:
                    raise RoomError("stale-weight-verdict")
                db.execute("INSERT INTO room_cycle_weights VALUES(?,?,?,?,?)",
                           (run_id, round_number, parent, candidate, int(qualified)))
                db.execute("""UPDATE room_cycles SET adapter=?,weight_pending=NULL,weight_round=?,feedback=NULL
                              WHERE run_id=?""", (candidate if qualified else parent, round_number, run_id))
            return {"run_id": run_id, "round": round_number, "adapter": candidate if qualified else parent,
                    "promoted": qualified, "parent": parent, "candidate": candidate}

    def stop(self, *, expected_revision, run_id=None):
        work._integer(expected_revision, 1, 2**63 - 1, "invalid-expected-revision")
        with self.queue._transaction() as (db, view, now):
            if view["revision"] != expected_revision or not _installed(db):
                raise RoomError("stale-revision")
            row = _row(db, run_id)
            key = row["run_id"]
            if row["phase"] not in ("done", "stopped") or row["weight_pending"] is not None:
                db.execute("""UPDATE room_jobs SET state='stopped',reason='owner-stop',lease_id=NULL,expires_ns=NULL,
                              last_lease=NULL,started_ns=NULL WHERE job_id IN
                              (SELECT job_id FROM room_cycle_lease WHERE run_id=?)""", (key,))
                db.execute("DELETE FROM room_cycle_lease WHERE run_id=?", (key,))
                db.execute("DELETE FROM room_cycle_episodes WHERE run_id=?", (key,))
                db.execute("""UPDATE room_cycles SET phase='stopped',weight_pending=NULL,feedback=NULL,
                              quiet_started_ns=NULL, quiet_until_ns=NULL WHERE run_id=?""", (key,))
            return _snapshot(db, view, now, _row(db, key))
