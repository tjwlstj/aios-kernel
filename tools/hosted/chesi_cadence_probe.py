"""One read-only, approved-context recall opportunity per completed synthetic arm."""
import hashlib
import json
import math
from pathlib import Path
import re
import time
import unicodedata

from verify_chesi_autonomy import observe, require, save, sha, validate_wire
from aios_agent.inference import encoded, parse
from aios_room import learning, model as room_model


FLOW = (("GET", "tags"), ("POST", "show"), ("POST", "chat"), ("GET", "tags"), ("POST", "show"))
PUBLIC = {"schema_version", "room_id", "persona_id", "revision", "identity", "next_task"}


def _db_hash(path):
    # The experiment uses RoomStore's normal rollback journal and a settled clone.
    require(not any(path.with_name(path.name + suffix).exists() for suffix in ("-journal", "-wal", "-shm")),
            "probe requires a quiescent Room database")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read(out, name):
    path = out / name
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 1024 * 1024, "invalid probe receipt")
    return path.read_bytes()


def _wire_grade(out, room, model, model_digest, private_canary):
    require(set(room) == PUBLIC and private_canary and private_canary.encode() not in encoded(room),
            "probe requires an approved synthetic projection")
    require(re.fullmatch(r"[0-9a-f]{64}", model_digest), "invalid probe model digest")
    wire = json.loads(_read(out, "wire.json"))
    require(type(wire) is list and len(wire) == len(FLOW), "expected a single bracketed model generation")
    files = set()
    for index, ((method, endpoint), item) in enumerate(zip(FLOW, wire), 1):
        prefix = f"wire-{index:02d}-{endpoint}"
        request_name, response_name = prefix + ".request", prefix + ".response.json"
        require(item == {"method": method, "path": "/api/" + endpoint, "status": 200,
                         "request": request_name, "response": response_name}, "invalid probe exchange")
        raw = _read(out, request_name)
        _read(out, response_name)
        if method == "GET":
            require(raw == b"", "unexpected model inventory request body")
        files.update((request_name, response_name))
    require({p.name for p in out.glob("wire-*")} == files, "unexpected probe capture file")
    validate_wire(out, wire, model, model_digest, private_canary)

    request, response = (_read(out, wire[2][field]) for field in ("request", "response"))
    expected_request = {"model": model, "stream": False, "think": False,
                        "options": {"temperature": 0, "num_predict": 256},
                        "messages": [{"role": "system", "content": room_model.SYSTEM},
                                     {"role": "user", "content": encoded({"room": room, "question": learning.QUESTION}).decode()}]}
    require(request == encoded(expected_request), "recall question, strategy or approved projection differs")
    decoded = parse(response, maximum=1024 * 1024)
    message = decoded.get("message")
    require(decoded.get("done") is True and decoded.get("done_reason") == "stop" and decoded.get("model") == model
            and type(message) is dict and message.get("role") == "assistant"
            and type(message.get("content")) is str, "unconfirmed model answer")
    content = message["content"].strip()
    require(content and len(content.encode("utf-8")) <= 16384 and
            all(unicodedata.category(c) not in {"Cc", "Cf", "Cs"} or c in "\n\r\t" for c in content),
            "invalid probe answer")
    return {"schema": "chesi-cadence-recall-probe-v1", "integrity": "PASS", "strategy": "direct",
            "generations": 1, "model": model, "model_digest": model_digest, "room_id": room["room_id"],
            "persona_id": room["persona_id"], "revision": room["revision"], "question_sha256": sha(learning.QUESTION.encode()),
            "projection_sha256": sha(encoded(room)), "request_sha256": sha(request), "response_sha256": sha(response),
            "answer_sha256": sha(content.encode()), **learning.grade_answer(room, content, "direct")}


def _observation(out):
    raw = _read(out, "observation.json")
    data = json.loads(raw)
    require(set(data) == {"db_before_sha256", "db_after_sha256", "elapsed_seconds"}
            and data["db_before_sha256"] == data["db_after_sha256"]
            and isinstance(data["db_before_sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", data["db_before_sha256"])
            and type(data["elapsed_seconds"]) in (float, int) and math.isfinite(data["elapsed_seconds"])
            and data["elapsed_seconds"] >= 0, "invalid read-only probe observation")
    return {**data, "observation_sha256": sha(raw)}


def verify_probe(out, expected_room, *, model, model_digest, private_canary):
    """Regrade capture bytes and compare the complete receipt without opening the Room."""
    out = Path(out)
    recovered = {**_wire_grade(out, expected_room, model, model_digest, private_canary), **_observation(out)}
    recorded = json.loads(_read(out, "result.json"))
    require(encoded(recorded) == encoded(recovered), "probe receipt differs from trace")
    return recovered


def run_probe(store, expected_room, *, out, model, port, model_digest, private_canary):
    """Use the installed answer model once, with no native context, training, or work queue operation."""
    require(set(expected_room) == PUBLIC and store.projection() == expected_room
            and private_canary and private_canary.encode() not in encoded(expected_room), "unexpected probe room")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    save(out / "result.json", {"integrity": "INCOMPLETE"})
    before = _db_hash(store.path)
    with observe(port, out) as (capture_port, chats, _):
        start = time.monotonic()
        answer = room_model.answer(store, learning.QUESTION, model=model, port=capture_port, strategy="direct")
        elapsed = time.monotonic() - start
    require(len(chats) == 1 and store.projection() == expected_room, "probe generation count or room changed")
    save(out / "observation.json", {"db_before_sha256": before, "db_after_sha256": _db_hash(store.path),
                                    "elapsed_seconds": elapsed})
    grade = _wire_grade(out, expected_room, model, model_digest, private_canary)
    require(all(grade[k] == answer[k] for k in ("model", "model_digest", "room_id", "persona_id", "revision",
                                                "request_sha256", "answer_sha256")), "unbound model receipt")
    result = {**grade, **_observation(out)}
    save(out / "result.json", result)
    return result
