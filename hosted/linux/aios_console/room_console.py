"""Owner commands for the private Room directory provisioned by the guest's PID 1."""
from __future__ import annotations

import json
from pathlib import Path
import uuid

from aios_room import RoomError, RoomStore
from aios_room.store import _text


HELP = (
    'chesi remember {"name":"…","reason":"…","source":"…"}',
    'chesi task {"text":"…","source":"…"}',
    "chesi approve | chesi cancel | chesi status | chesi recall",
)
FIELDS = {"remember": {"name": "name", "reason": "reason", "source": "identity_source"},
          "task": {"text": "next_task", "source": "task_source"}}


def _distinct(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise RoomError("duplicate-field")
        obj[key] = value
    return obj


def _record(operation, raw):
    try:
        record = json.loads(raw, object_pairs_hook=_distinct)
    except (json.JSONDecodeError, RecursionError):
        raise RoomError("invalid-record") from None
    fields = FIELDS[operation]
    if type(record) is not dict or record.keys() != fields.keys():
        raise RoomError("invalid-record-fields")
    return {fields[key]: _text(fields[key], record[key]) for key in fields}


def _line(value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    # JSON already escapes ASCII controls. Escape invisible Unicode (e.g. bidi overrides)
    # in this terminal representation too, preserving the exact original JSON value.
    return "CHESI_ROOM " + "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in data)


class RoomCommands:
    def __init__(self, path):
        self.path = Path(path)
        self.pending = None

    def _store(self):
        if not self.path.is_absolute() or ".." in self.path.parts or not self.path.is_dir():
            raise RoomError("room-path-unavailable")
        return RoomStore(self.path)

    def _read(self, store):
        try:
            return {"state": "ready", **store.projection()}
        except RoomError as exc:
            if str(exc) != "room-uninitialized":
                raise
            return {"state": "empty", "room_id": None, "persona_id": None, "revision": 0,
                    "identity": None, "next_task": None}

    def _command(self, operation, raw):
        if operation == "help" and not raw:
            return {"state": "help", "commands": list(HELP)}
        if operation in FIELDS:
            if self.pending is not None:
                raise RoomError("approval-pending")
            fields = _record(operation, raw)
            revision = self._read(self._store())["revision"]
            if operation == "task" and not revision:
                raise RoomError("identity-required")
            self.pending = (operation, revision, str(uuid.uuid4()), fields)
            proposal = {k: fields[v] for k, v in FIELDS[operation].items()}
            return {"state": "approval-required", "operation": operation,
                    "expected_revision": revision, "proposal": proposal}
        if raw or operation not in ("status", "recall", "approve", "cancel"):
            raise RoomError("invalid-arguments")
        if operation in ("status", "recall"):
            view = self._read(self._store())
            if operation == "recall":
                return view
            return {k: view[k] for k in ("state", "room_id", "persona_id", "revision")}
        if self.pending is None:
            raise RoomError("nothing-to-approve")
        proposed, revision, request_id, fields = self.pending
        self.pending = None
        if operation == "cancel":
            return {"state": "cancelled", "operation": proposed}
        store = self._store()
        if revision == 0:
            view = store.initialize(request_id=request_id, **fields)
        else:
            view = store.update(expected_revision=revision, request_id=request_id, **fields)
        return {"state": "saved", "operation": proposed, "room_id": view["room_id"],
                "persona_id": view["persona_id"], "revision": view["revision"]}

    def execute(self, command, output):
        words = command.split(None, 2)
        operation = words[1] if len(words) > 1 else ""
        raw = words[2] if len(words) > 2 else ""
        try:
            value = self._command(operation, raw)
        except RoomError as exc:
            value = {"state": "error", "error": str(exc)}
        except OSError:
            value = {"state": "error", "error": "room-storage-unavailable"}
        # Only the owner's terminal receives text. The general session transcript
        # and COMMAND evidence do not duplicate approved or unapproved content.
        output.write(_line(value) + "\n")
        output.flush()
        metadata = {k: value[k] for k in ("state", "error", "revision", "expected_revision") if k in value}
        logged_args = [operation] if operation in (*FIELDS, "status", "recall", "approve", "cancel", "help") else []
        return logged_args, ("ERROR" if value["state"] == "error" else "OK"), metadata
