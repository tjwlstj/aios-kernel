"""Run owner-room work locally and learn from independently checked model answers."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
import re
import time
import unicodedata

from aios_agent.inference import parse

from . import learning
from .model import local_model
from .native import NativeRoom
from .store import RoomError
from .work import WorkQueue, task_signature


BRIEF_QUESTION = (
    "승인된 다음 작업을 시작할 수 있게 구체적인 다음 행동을 한국어로 한 문장씩 제안해 줘."
)


def _native_record(native, command, prefix):
    lines = native.command(command)
    if any(re.match(r"^(?:\*\*\* KERNEL PANIC|!!! EXCEPTION|\[SELFTEST\].*\bFAIL\b|\[GUARD\].*\bFATAL\b)", line)
           for line in lines):
        raise ValueError("native inspection reported a kernel failure")
    records = [line for line in lines if line.startswith("[CHESI] ")]
    if len(records) != 1 or not records[0].startswith(prefix):
        raise ValueError("unexpected native maintenance response")
    return records[0][len(prefix):]


def _numbers(record):
    values = {}
    for token in record.split():
        key, sep, value = token.partition("=")
        if not sep or not value or key in values:
            raise ValueError("ambiguous native maintenance record")
        values[key] = int(value) if re.fullmatch(r"(?:0|[1-9][0-9]{0,19})", value) else value
    return values


def inspect_kernel(native, check_work=None):
    if check_work is not None:
        check_work()
    started = _native_record(native, "chesi auto start", "[CHESI] auto started run=")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", started):
        raise ValueError("native inspection failed to start")
    deadline = time.monotonic() + 135
    try:
        while time.monotonic() < deadline:
            if check_work is not None:
                check_work()
            data = _numbers(_native_record(native, "chesi auto status", "[CHESI] auto "))
            if data.get("run") != int(started) or data.get("target") != "kernel-text":
                raise ValueError("native inspection identity changed")
            if data.get("state") == "done":
                keys = ("bytes", "scan", "verify", "steps", "step_budget", "initial_chunk", "next_chunk",
                        "learned_chunk", "adjustments", "last_bytes", "last_ns", "target_ns", "crc1", "crc2")
                chunks = (256, 512, 1024, 2048, 4096)
                if not all(type(data.get(k)) is int for k in keys) or not (
                        data.get("reason") == "verified" and 0 < data["bytes"] <= 1024 * 1024
                        and data["scan"] == data["verify"] == data["bytes"]
                        and 2 * ((data["bytes"] + 4095) // 4096) <= data["steps"] <= data["step_budget"]
                        and data["step_budget"] == 2 * ((data["bytes"] + 255) // 256)
                        and data["initial_chunk"] in chunks and data["learned_chunk"] == data["next_chunk"] in chunks
                        and 0 <= data["adjustments"] <= data["steps"] and data["target_ns"] == 200000
                        and 0 < data["last_bytes"] <= min(4096, data["bytes"]) and data["last_ns"] > 0
                        and 0 <= data["crc1"] == data["crc2"] <= 0xffffffff):
                    raise ValueError("incomplete native verification")
                return {"schema": "room-health-v1", "checks": 2, "passed": 2, "bytes": data["bytes"],
                        "crc32": data["crc1"], "steps": data["steps"], "initial_chunk": data["initial_chunk"],
                        "learned_chunk": data["learned_chunk"]}
            if data.get("state") not in ("scan", "verify"):
                raise ValueError("native inspection ended without verification")
            time.sleep(0.15)
        raise TimeoutError("native inspection expired")
    except BaseException:
        # A terminal inspection refuses stop. Never adopt or stop another run.
        current = _numbers(_native_record(native, "chesi auto status", "[CHESI] auto "))
        if current.get("run") == int(started) and current.get("state") in ("scan", "verify"):
            stopped = _native_record(native, "chesi auto stop", "[CHESI] auto stopped run=")
            if stopped != started:
                raise ValueError("native stop not acknowledged")
        raise


def _brief_result(room, text):
    try:
        output = parse(text.encode("utf-8"), maximum=16384)
    except RecursionError:
        raise ValueError("brief response exceeded JSON depth limit") from None
    task = room["next_task"]
    if not task or set(output) != {"steps"}:
        raise ValueError("brief requires an approved task and a list of steps")
    steps = output["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 3:
        raise ValueError("brief needs one to three steps")
    for step in steps:
        if (not isinstance(step, str) or not step.strip() or len(step.encode("utf-8")) > 1024
                or any(unicodedata.category(char).startswith("C") or char in "\u2028\u2029" for char in step)):
            raise ValueError("invalid brief step")
    if len(set(s.strip() for s in steps)) != len(steps):
        raise ValueError("duplicate brief step")
    return {"schema": "room-brief-v1", "task_sha256": task_signature(room),
            "source": task["source"], "steps": steps}


def _recall(queue, native, store, job, room, model, port):
    name, digest = local_model(port, model)
    paired = queue.strategy_totals(digest)
    counts = learning.combined_totals(paired, queue.unpaired_job_strategy_totals(digest))
    first = learning.preferred_strategy(digest, counts)
    scores = {}

    def measure(strategy):
        reply = native.ask(store, learning.QUESTION, model=name, port=port, strategy=strategy,
                           check_work=lambda: queue.check_claim(job))
        if reply["model_digest"] != digest or reply["revision"] != job["revision"] or reply["room_id"] != room["room_id"]:
            raise ValueError("model or room changed during recall")
        grade = learning.grade_answer(room, reply["answer"], strategy)
        scores[strategy] = {"matched": grade["matched"], "total": grade["total"]}
        return grade["complete"]

    full = measure(first)
    # Establish a paired baseline with both actual answers. A later miss always
    # reopens the comparison even when yesterday's preference was decisive.
    if not all(paired[key]["trials"] for key in learning.STRATEGIES) or not full:
        measure(learning.choose_strategy(counts, exclude=(first,)))
    best = max(scores, key=lambda key: scores[key]["matched"])
    return queue.complete(job, result={"schema": "room-recall-v1", **scores[best]},
                          strategy_score={"model_digest": digest, "context": learning.RECALL_CONTEXT,
                                          "strategy": best},
                          comparison_scores=scores if len(scores) == len(learning.STRATEGIES) else None)


def _execute(queue, native, store, job, model, port):
    room = store.projection()
    if room["revision"] != job["revision"]:
        raise RoomError("stale-revision")
    queue.check_claim(job)
    if job["kind"] == "health":
        result = inspect_kernel(native, check_work=lambda: queue.check_claim(job))
    elif job["kind"] == "recall":
        return _recall(queue, native, store, job, room, model, port)
    elif job["kind"] == "brief" and room["next_task"]:
        question = (BRIEF_QUESTION if job["attempts"] == 1 else
                    "지난 초안을 채택할 수 없었어. 이 작업에 당장 필요한 첫 행동 한 가지만 한 문장으로 적어.")
        reply = native.ask(store, question, model=model, port=port, strategy="brief",
                           check_work=lambda: queue.check_claim(job))
        if (reply["revision"] != room["revision"] or reply["room_id"] != room["room_id"]
                or reply["approved_records"]["next_task"] != room["next_task"]):
            raise ValueError("room changed during brief")
        result = _brief_result(room, reply["answer"])
    else:
        raise ValueError("unsupported work for this room")
    return queue.complete(job, result=result)


def run_worker(store, *, iso, qemu=None, model=None, port=11434, max_jobs=12, watch_seconds=0,
               serial_log=None, on_event=None, native_factory=NativeRoom, model_provider=None):
    """Drain real work, optionally observing new room revisions until the watch expires."""
    if type(max_jobs) is not int or not 1 <= max_jobs <= 1000:
        raise ValueError("max-jobs must be 1..1000")
    if type(watch_seconds) is not int or not 0 <= watch_seconds <= 86400:
        raise ValueError("watch-seconds must be 0..86400")
    if serial_log is not None and Path(serial_log).exists():
        raise FileExistsError("choose a new serial log path")
    queue = WorkQueue(store)
    deadline = time.monotonic() + watch_seconds
    attempted = 0
    issues = 0
    incomplete = set()
    exhausted = set()
    boots = 0
    unclean = 0
    idle_state = None
    first_poll = True
    with ExitStack() as stack:
        native = None
        while attempted < max_jobs:
            if watch_seconds and not first_poll and time.monotonic() >= deadline:
                break
            first_poll = False
            job = queue.claim(maintenance=True, lease_seconds=900)
            if job is None:
                active = queue.activity(include_cycle=True)
                ownership = (bool(active["running"]), bool(active.get("cycle_owned")))
                if on_event and ownership != idle_state:
                    on_event({"event": "idle", **active})
                idle_state = ownership
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(1.0, remaining))
                continue
            attempted += 1
            idle_state = None
            if on_event:
                on_event({"event": "started", "job_id": job["job_id"], "kind": job["kind"]})
            try:
                if native is None:
                    boots += 1
                    trace = serial_log
                    if trace is not None and boots > 1:
                        trace = Path(trace).with_name(Path(trace).name + f".boot{boots}")
                    native = stack.enter_context(native_factory(iso, qemu, trace))
                if job["kind"] != "health" and model_provider is not None:
                    queue.check_claim(job)
                    model, port = model_provider()
                outcome = _execute(queue, native, store, job, model, port)
            except KeyboardInterrupt:
                try:
                    queue.fail(job, reason="interrupted")
                except RoomError:
                    pass  # A concurrent owner revision or stop already invalidated this lease.
                raise
            except (OSError, ValueError) as exc:
                try:
                    reason = "model-unavailable" if isinstance(exc, ConnectionError) else "invalid-result"
                    outcome = queue.fail(job, reason=reason)
                except RoomError:
                    # Read the winning cancellation/revision/lease state. A DB
                    # failure here is propagated to the command and stops work.
                    outcome = queue.get(job["job_id"])
                issues += 1
                if native is not None:
                    # Release this guest before the retry. NativeRoom cleans up
                    # the process even when orderly exit itself reports failure.
                    native = None
                    try:
                        stack.close()
                    except (ValueError, OSError):
                        unclean += 1
            result = outcome.get("result") or {}
            if result.get("schema") == "room-recall-v1" and result["matched"] < result["total"]:
                incomplete.add(job["job_id"])
            if outcome["state"] == "failed":
                exhausted.add(job["job_id"])
            if on_event:
                event = {"event": "settled", "job_id": job["job_id"], "kind": job["kind"],
                         "state": outcome["state"], "attempt": job["attempts"], "reason": outcome.get("reason")}
                if result.get("schema") == "room-recall-v1":
                    event.update(matched=result["matched"], total=result["total"])
                on_event(event)
            if watch_seconds and time.monotonic() >= deadline:
                break
    active = queue.activity(include_cycle=True)
    if attempted == max_jobs and (watch_seconds or active["pending"] or active["running"]):
        stopped = "budget"
    elif watch_seconds and time.monotonic() >= deadline:
        stopped = "watch-ended"
    elif active.get("cycle_owned"):
        stopped = "cycle-owned"
    elif active["pending"] or active["running"]:
        stopped = "busy"
    else:
        stopped = "drained"
    return {"attempts": attempted, "unsuccessful_attempts": issues, "failed_jobs": len(exhausted),
            "partial_recalls": len(incomplete), "boots": boots, "unclean_exits": unclean, **active, "stop": stopped}
