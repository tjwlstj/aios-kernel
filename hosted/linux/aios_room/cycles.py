"""Bounded Room activity, consolidation intervals, and validated adapter changes."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import queue as thread_queue
import re
import subprocess
import threading
import time
import uuid

from aios_agent.inference import encoded, parse
from .autonomy import _execute
from .consolidation import RoomCycle
from .native import NativeRoom
from .store import RoomError, _private
from .work import KINDS, WorkQueue
from . import weight_model


ROOT = Path(__file__).resolve().parents[3]
TRAINER = ROOT / "tools/hosted/train_chesi_weights.py"
HASH = re.compile("[0-9a-f]{64}")


class WeightPolicy:
    """Use the local torch environment without changing the owner's system Python."""

    def __init__(self, python, base, artifacts, device):
        base = Path(base).resolve(strict=True)
        self.command = [str(Path(python).resolve(strict=True)), "-X", "utf8", "-B", "-u", str(TRAINER),
                        "serve", "--base", str(base), "--artifacts",
                        str(Path(artifacts).resolve()), "--device", device]
        self.responses = thread_queue.Queue()
        self.fit_timeout = 7200 if device == "cpu" else 600

    def __enter__(self):
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        return self

    def _read(self):
        try:
            while line := self.process.stdout.readline(262145):
                self.responses.put(line)
                if len(line) > 262144:
                    break
        finally:
            self.responses.put(None)

    def request(self, op, **values):
        self.process.stdin.write(encoded({"op": op, **values}) + b"\n")
        self.process.stdin.flush()
        try:
            line = self.responses.get(timeout=self.fit_timeout if op == "fit" else 180)
        except thread_queue.Empty:
            raise TimeoutError("local weight policy timed out") from None
        if not line:
            raise ValueError("local weight process exited without a result")
        reply = parse(line, maximum=262144)
        if reply.get("ok") is not True or not isinstance(reply.get("result"), dict):
            raise ValueError("local weight policy: " + str(reply.get("error", "invalid response"))[:400])
        return reply["result"]

    def __exit__(self, kind, err, tb):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)
        finally:
            self.reader.join(timeout=2)
            self.process.stdout.close()


@contextmanager
def _controller(store):
    # The OS releases this lock if the controller dies. Another owner command
    # can still stop this run or revoke the underlying revision at any time.
    path = store.root / "cycle-controller.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        _private(path, directory=False)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RoomError("cycle-controller-busy") from exc
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RoomError("cycle-controller-busy") from exc
        yield
    finally:
        os.close(fd)


def _features(eligible, history):
    return {"eligible": list(eligible),
            "history": {k: {field: history[k][field] for field in ("attempts", "successes")} for k in KINDS}}


def _prediction(result, features, adapter):
    scores = result.get("logits")
    if (result.get("adapter") != adapter or result.get("base_sha256") != weight_model.BASE_SHA
            or not isinstance(scores, dict) or set(scores) != set(KINDS)
            or any(type(v) not in (float, int) or not math.isfinite(v) for v in scores.values())):
        raise ValueError("invalid model identity or decision logits")
    if (result.get("action") not in features["eligible"] or result.get("raw_action") not in KINDS
            or scores[result["action"]] != max(scores[k] for k in features["eligible"])
            or scores[result["raw_action"]] != max(scores.values())):
        raise ValueError("action did not match the model logits and the room permissions")
    return {k: result[k] for k in ("action", "raw_action", "logits", "base_sha256", "adapter")}


def _outcome(row):
    result = row.get("result") or {}
    kind = row["kind"]
    if not result:
        quality = [0, 1]
    elif kind == "recall":
        quality = [result.get("matched", 0), result.get("total", 5)]
    elif kind == "health":
        quality = [result.get("passed", 0), result.get("checks", 2)]
    else:
        quality = [int(bool(result.get("steps"))), 1]
    return {"kind": kind, "job_id": row["job_id"], "state": row["state"], "quality": quality,
            "result_sha256": hashlib.sha256(encoded(result)).hexdigest() if result else None}


def _validated_fit(report, parent, directory, feedback_rows):
    if (report.get("parent") != parent or report.get("base_sha256") != weight_model.BASE_SHA
            or not HASH.fullmatch(str(report.get("candidate", ""))) or type(report.get("qualified")) is not bool):
        raise ValueError("invalid model qualification identity")
    gate = report.get("gate")
    if not isinstance(gate, dict):
        raise ValueError("missing model qualification results")
    states = weight_model.examples("gate", weight_model.GATE_SEED, 96)
    digest = hashlib.sha256("".join(weight_model.key(state) for state in states).encode()).hexdigest()
    if gate.get("set_sha256") != digest:
        raise ValueError("qualification inputs changed")
    for key in ("parent", "candidate"):
        row = gate.get(key)
        if not isinstance(row, dict) or row.get("count") != len(states) or not isinstance(row.get("by_kind"), dict):
            raise ValueError("incomplete qualification")
        if (set(row["by_kind"]) != set(KINDS) or any(type(v) is not int or not 0 <= v <= 32
                for v in row["by_kind"].values()) or row["correct"] != sum(row["by_kind"].values())
                or type(row.get("raw_ineligible")) is not int or not 0 <= row["raw_ineligible"] <= len(states)):
            raise ValueError("invalid qualification counters")
    if report["qualified"] != weight_model.gate_accept(gate["parent"], gate["candidate"]):
        raise ValueError("qualification verdict disagrees with observed scores")
    if (not (0 < report.get("changed_tensors", 0) <= report.get("trainable_tensors", 0))
            or not 0 < report.get("tensor_delta_l2", 0) < math.inf
            or report.get("feedback_rows", -1) + report.get("reserved_feedback", -1) != feedback_rows):
        raise ValueError("invalid parameter or feedback evidence")
    candidate = Path(directory) / (report["candidate"] + ".safetensors")
    if weight_model.file_sha(candidate) != report["candidate"]:
        raise ValueError("candidate artifact digest mismatch")
    return report["qualified"] and report["feedback_rows"] > 0 and 0 < report["feedback_gradient_norm"] < math.inf


def _train_window(policy, cycle, snapshot, directory):
    compact = snapshot["last_compaction"]
    feedback = []
    for row in compact["feedback"]:
        features = _features(row["features"]["eligible"], row["features"]["history"])
        counts = features["history"]
        least = min(counts[k]["attempts"] for k in features["eligible"])
        useful = row["success"] and counts[row["action"]]["attempts"] == least
        feedback.append({"features": features, "action": row["action"], "reward": 1 if useful else -1})
    if not feedback:
        raise ValueError("no checked action feedback for this consolidation")
    # The post-rest signal is derived entirely from actual settled outcomes.
    observations = [_features(feedback[-1]["features"]["eligible"], snapshot["history"])]
    round_number = snapshot["weight_pending"]
    if all(len(row["features"]["eligible"]) == 1 for row in feedback):
        update = {"candidate": None, "skipped": "only-one-eligible-action"}
        qualified = False
    else:
        update = policy.request("fit", parent=snapshot["adapter"], feedback=feedback,
                                observations=observations, seed=7331 + round_number)
        qualified = _validated_fit(update, snapshot["adapter"], directory, len(feedback))
    published = cycle.publish_weights(snapshot["run_id"], round_number=round_number,
                                      expected_revision=snapshot["revision"], parent=snapshot["adapter"],
                                      candidate=update["candidate"], qualified=qualified)
    return {"fit": update, "published": published, "feedback_rows": len(feedback)}


def run_cycles(store, *, rounds, active_steps, rest_seconds, memory, weights, policy_python, policy_base,
               policy_dir, model=None, port=11434, model_provider=None, device="cuda", adapter=None,
               run_id=None, max_actions=None, events=None, serial_log=None, iso, qemu=None,
               policy_factory=WeightPolicy, native_factory=NativeRoom, on_event=None, resume_defaults=()):
    view = store.projection()
    work = WorkQueue(store)
    cycle = RoomCycle(work)
    elapsed_actions = 0
    recovered_actions = 0
    imperfect = 0
    with _controller(store), ExitStack() as resources:
        native_sessions = resources.enter_context(ExitStack())
        engine = policy_factory(policy_python, policy_base, policy_dir, device)
        journal = resources.enter_context(Path(events).open("x", encoding="utf-8")) if events else None
        if serial_log is not None and Path(serial_log).exists():
            raise FileExistsError("choose a new serial log")
        try:
            prior = cycle.observe(run_id)
        except RoomError as exc:
            if str(exc) != "unknown-cycle":
                raise
            prior = None
        if prior and run_id is None and (prior["phase"] in ("active", "quiet") or prior["weight_pending"]):
            run_id = prior["run_id"]
        if prior and prior["run_id"] == run_id:
            if "rounds" in resume_defaults:
                rounds = prior["rounds"]
            if "active_steps" in resume_defaults:
                active_steps = prior["active_limit"]
            if "rest_seconds" in resume_defaults:
                rest_seconds = prior["quiet_ms"] / 1000
            if "memory" in resume_defaults:
                memory = "on" if prior["rest"] else "off"
            if "weights" in resume_defaults:
                weights = prior["weight_mode"]
            if "adapter" in resume_defaults:
                adapter = prior["initial_adapter"]
        if weights == "adaptive" and adapter is None and prior and prior["weight_mode"] == "adaptive":
            if prior["run_id"] == run_id:
                adapter = prior["initial_adapter"]
            elif run_id is None and prior["phase"] == "done" and not prior["weight_pending"]:
                adapter = prior["adapter"]
        run_id = run_id or str(uuid.uuid4())
        if memory not in ("on", "off") or weights not in ("base", "fixed", "adaptive"):
            raise ValueError("invalid cycle comparison arm")
        if (weights == "base" and adapter is not None or weights == "fixed" and adapter is None
                or adapter is not None and not HASH.fullmatch(adapter) or weights == "adaptive" and memory == "off"):
            raise ValueError("invalid initial adapter or adaptive cycle without a consolidation interval")
        if (not math.isfinite(rest_seconds) or not 0 <= rest_seconds <= 60 or
                (memory == "on" and rest_seconds < 0.001) or
                (max_actions is not None and not 1 <= max_actions <= 256)):
            raise ValueError("invalid rest duration or invocation action budget")
        state = cycle.start(run_id=run_id, expected_revision=view["revision"], rounds=rounds,
                            active_limit=active_steps, quiet_ms=round(rest_seconds * 1000) if memory == "on" else 0,
                            rest=memory == "on", weight_mode=weights, initial_adapter=adapter)

        def emit(event, **fields):
            row = {"event": event, "run_id": run_id, "time_ns": time.time_ns(), "monotonic_ns": time.monotonic_ns(),
                   "revision": state["revision"], **fields}
            if journal:
                journal.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                journal.flush()
            if on_event:
                on_event(row)

        policy = None
        native = None
        quiet_round = None
        boots = 0
        stale = 0
        emit("start", phase=state["phase"], round=state["round"], weights=weights, memory=memory)
        if state["busy"]:
            recovered = cycle.recover_controller(run_id, expected_revision=view["revision"])
            if recovered:
                recovered_actions += 1
                imperfect += 1
                emit("recovered", **recovered)
        while True:
            state = cycle.observe(run_id)
            if state["revision"] != view["revision"]:
                raise RoomError("stale-cycle-revision")
            if state["phase"] == "stopped":
                break
            if state.get("weight_pending") is not None:
                if policy is None:
                    policy = resources.enter_context(engine)
                update = _train_window(policy, cycle, state, policy_dir)
                emit("update", round=state["weight_pending"], **update)
                continue
            if state["phase"] == "done" or max_actions is not None and elapsed_actions >= max_actions:
                break
            if state["phase"] == "quiet":
                if quiet_round != state["round"]:
                    emit("rest", round=state["round"], quiet_started_ns=state["quiet_started_ns"],
                         quiet_until_ns=state["quiet_until_ns"], raw_count=state["raw_count"])
                    quiet_round = state["round"]
                after = cycle.advance(run_id)
                if (after["phase"] in ("active", "done") and after["last_compaction"]
                        and after["last_compaction"]["round"] == state["round"]):
                    receipt = {k: v for k, v in after["last_compaction"].items() if k != "feedback"}
                    emit("consolidated", round=state["round"], last_compaction=receipt,
                         history=after["history"], raw_count=after["raw_count"], compacted_count=after["compacted_count"])
                elif after["phase"] == "quiet":
                    time.sleep(min(0.35, after["remaining_ms"] / 1000))
                continue
            if not state["eligible"]:
                raise RoomError("cycle-has-no-admissible-action")
            if policy is None:
                policy = resources.enter_context(engine)
            features = _features(state["eligible"], state["history"])
            result = _prediction(policy.request("predict", adapter=state["adapter"], features=features),
                                 features, state["adapter"])
            try:
                job = cycle.claim_action(result["action"], decision_snapshot=state, lease_seconds=900)
            except RoomError as exc:
                if str(exc) == "stale-cycle-decision" and stale < 8 and store.projection()["revision"] == view["revision"]:
                    stale += 1
                    continue
                raise
            stale = 0
            if job is None:
                raise RoomError("cycle-work-busy")
            try:
                emit("decision", round=state["round"], slot=state["slot"], job_id=job["job_id"],
                     features=features, decision_token=state["decision_token"], **result)
            except BaseException:
                work.fail(job, reason="interrupted")
                raise
            try:
                if native is None:
                    work.check_claim(job)
                    boots += 1
                    trace = Path(str(serial_log) + f".boot{boots}") if boots > 1 and serial_log else serial_log
                    native = native_sessions.enter_context(native_factory(iso, qemu, trace))
                if job["kind"] != "health" and model_provider:
                    work.check_claim(job)
                    model, port = model_provider()
                outcome = _execute(work, native, store, job, model, port)
            except KeyboardInterrupt:
                try:
                    work.fail(job, reason="interrupted")
                except RoomError:
                    pass
                raise
            except (ValueError, OSError) as exc:
                try:
                    outcome = work.fail(job, reason="execution-failed")
                except RoomError:
                    outcome = work.get(job["job_id"])
                emit("error", round=state["round"], slot=state["slot"], error_type=type(exc).__name__)
                native = None
                native_sessions.close()
            measurement = _outcome(outcome)
            if outcome["state"] != "completed" or measurement["quality"][0] != measurement["quality"][1]:
                imperfect += 1
            emit("action", round=state["round"], slot=state["slot"], **measurement)
            elapsed_actions += 1
        # Completion can follow an earlier process's failed slot, including a
        # lease that expired before this controller opened the database.
        completed_history = state["phase"] == "done" and state["rest"]
        report_imperfect = (sum(v["attempts"] - v["successes"] for v in state["history"].values())
                            if completed_history else imperfect)
        summary = {"run_id": run_id, "phase": state["phase"], "round": state["round"],
                   "actions_this_invocation": elapsed_actions, "recovered_actions": recovered_actions,
                   "imperfect_this_invocation": imperfect, "imperfect_actions": report_imperfect,
                   "imperfect_scope": "completed-run" if completed_history else "invocation",
                   "weight_mode": weights, "adapter": state["adapter"],
                   "raw_count": state["raw_count"], "compacted_count": state["compacted_count"],
                   "history": state["history"]}
        emit("finish", **{k: v for k, v in summary.items() if k != "run_id"})
        return summary
