"""Explicit read-only export for AIOS native firmware input opt/chesi/room-v1."""
from __future__ import annotations

import os
from pathlib import Path
import struct
import tempfile
import unicodedata
import uuid
import zlib

from .store import _private


HEADER = struct.Struct("<8sHHIQ16s16s5H2x")
FIELDS = ("name", "reason", "identity_source", "next_task", "task_source")
LIMITS = (128, 2048, 1024, 2048, 1024)
CRC = struct.Struct("<I")
MAX_BYTES = HEADER.size + sum(LIMITS) + CRC.size


def _fields(view):
    identity = view["identity"] or {}
    task = view["next_task"] or {}
    return (identity.get("name", ""), identity.get("reason", ""), identity.get("source", ""),
            task.get("text", ""), task.get("source", ""))


def _validate_text(value, limit):
    data = value.encode("utf-8")
    if (value and not value.strip()) or len(data) > limit or any(c not in "\t\n" and
                                (unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                                 or 0x13439 <= ord(c) <= 0x1343F)
                                for c in value):
        raise ValueError("field cannot be represented by the native room cartridge")
    return data


def encode(view):
    values = [_validate_text(value, limit) for value, limit in zip(_fields(view), LIMITS)]
    if len(set(bool(v) for v in values[:3])) != 1 or len(set(bool(v) for v in values[3:])) != 1:
        raise ValueError("incomplete native room fields")
    ids = [uuid.UUID(view[key]) for key in ("room_id", "persona_id")]
    if ids[0] == ids[1] or any(item.version != 4 for item in ids) or not 0 < view["revision"] < 2**63:
        raise ValueError("invalid room identity or revision")
    total = HEADER.size + sum(map(len, values)) + CRC.size
    header = HEADER.pack(b"CHESIRM1", 1, 1, total, view["revision"], ids[0].bytes, ids[1].bytes, *map(len, values))
    body = header + b"".join(values)
    return body + CRC.pack(zlib.crc32(body))


def expected_native_records(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if not HEADER.size + CRC.size <= len(raw) <= MAX_BYTES:
        raise ValueError("invalid archived room size")
    magic, version, flags, total, revision, room, persona, *lengths = HEADER.unpack_from(raw)
    if (magic, version, flags, total) != (b"CHESIRM1", 1, 1, len(raw)):
        raise ValueError("invalid archived room header")
    if sum(lengths) + HEADER.size + CRC.size != len(raw):
        raise ValueError("invalid archived field sizes")
    cursor = HEADER.size
    fields = []
    for length in lengths:
        fields.append(raw[cursor:cursor + length].decode("utf-8"))
        cursor += length
    name, reason, source, next_task, task_source = fields
    view = {"room_id": str(uuid.UUID(bytes=room)), "persona_id": str(uuid.UUID(bytes=persona)),
            "revision": revision, "identity": {"name": name, "reason": reason, "source": source},
            "next_task": {"text": next_task, "source": task_source}}
    if encode(view) != raw:
        raise ValueError("archived checksum or encoding mismatch")
    lines = ["[CHESI] recall status=archived source=owner-snapshot access=read-only authority=none "
             f"room={view['room_id']} persona={view['persona_id']} revision={revision}"]
    for field, length, text in zip(FIELDS, lengths, fields):
        escaped = text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")
        lines.append(f"[CHESI] field name={field} bytes={length} text={escaped}")
    return [*lines, "[CHESI] recall end"]


def export(store, expected_revision, destination):
    view = store.projection()
    if view["revision"] != expected_revision:
        raise ValueError("stale-revision")
    raw = encode(view)
    dest = Path(destination).absolute()
    _private(dest.parent, directory=True)
    # Publish only a complete new file. Existing owner snapshots are immutable.
    with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".chesi-export-", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        _private(temporary, directory=False)
        with temporary.open("r+b") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if store.projection() != view:
            raise ValueError("room changed during export")
        os.link(temporary, dest)
    finally:
        temporary.unlink()
    return {"kind": "archived-owner-snapshot", "authority": "none", "revision": expected_revision,
            "file": str(dest), "bytes": len(raw)}
