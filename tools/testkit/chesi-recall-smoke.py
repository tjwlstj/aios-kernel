"""Boot independent x86 guests and check a synthetic, explicitly archived room.

Run after building kernel/build/aios-kernel.iso. No model, Room database, or
owner credentials are needed. Every guest uses the regular strict shell lane.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import uuid
import zlib

from lib.common import BUILD_DIR, BuildLock
from lib.shell_lane import run_shell_lane


ROOM = uuid.UUID("8e7ddedb-f158-4043-b29b-85f9937eea8f")
PERSONA = uuid.UUID("c6e6ebac-331f-4508-b665-6f75ca591a88")
FIELDS = ("name", "reason", "identity_source", "next_task", "task_source")
VALUES = ("테스트 이름", "선택한 이름\n두 번째 줄", "테스트 소유자", "폴더\\메모 확인", "사용자\t기록")
HEADER = struct.Struct("<8sHHIQ16s16s5H2x")


def cartridge(values: tuple[bytes, ...], room: bytes = ROOM.bytes,
              persona: bytes = PERSONA.bytes, revision: int = 7) -> bytes:
    body = b"".join(values)
    header = HEADER.pack(b"CHESIRM1", 1, 1, HEADER.size + len(body) + 4,
                         revision, room, persona, *(len(v) for v in values))
    return header + body + struct.pack("<I", zlib.crc32(header + body))


def records(values: tuple[str, ...]) -> list[str]:
    lines = [f"[CHESI] recall status=archived source=owner-snapshot access=read-only "
             f"authority=none room={ROOM} persona={PERSONA} revision=7"]
    for name, text in zip(FIELDS, values):
        quoted = text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")
        lines.append(f"[CHESI] field name={name} bytes={len(text.encode())} text={quoted}")
    return [*lines, "[CHESI] recall end"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="new evidence directory (must not exist)")
    args = parser.parse_args()
    if args.out:
        output = args.out.resolve()
        output.mkdir(parents=True, exist_ok=False)
    else:
        output = Path(tempfile.mkdtemp(prefix="chesi-recall-", dir=BUILD_DIR))

    encoded = tuple(s.encode() for s in VALUES)
    original = cartridge(encoded)
    bad = ["[CHESI] recall status=invalid"]
    empty = ("",) * 5
    maximum = tuple("A" * n for n in (128, 2048, 1024, 2048, 1024))
    cases = [
        ("cold1", "archived.bin", original, records(VALUES)),
        ("cold2", "archived.bin", original, records(VALUES)),
        ("absent", None, None, ["[CHESI] recall status=absent"]),
        ("revoked", "revoked.bin", cartridge((b"",) * 5), records(empty)),
        ("maximum-size", "max.bin", cartridge(tuple(s.encode() for s in maximum)), records(maximum)),
        ("corrupt", "corrupt.bin", original[:-1] + bytes([original[-1] ^ 1]), bad),
        ("truncated", "truncated.bin", original[:-7], bad),
        ("invalid-utf8", "utf8.bin", cartridge((b"\xc0\x80", *encoded[1:])), bad),
        ("format-control", "format.bin", cartridge(("A\u070fB".encode(), *encoded[1:])), bad),
        ("invalid-room-id", "room-id.bin", cartridge(encoded, room=bytes(16)), bad),
        ("equal-ids", "equal-ids.bin", cartridge(encoded, persona=ROOM.bytes), bad),
        ("missing-provenance", "missing-source.bin", cartridge((*encoded[:4], b"")), bad),
        ("exceeds-size", "large.bin", bytes(6345), bad),
    ]
    iso = BUILD_DIR / "aios-kernel.iso"
    iso_hash = hashlib.sha256(iso.read_bytes()).hexdigest()
    manifest = {"iso_sha256": iso_hash, "cases": {}}
    for label, filename, raw, expected in cases:
        asset = output / filename if filename else None
        if asset and not asset.exists():
            asset.write_bytes(raw)
        if asset and asset.read_bytes() != raw:
            raise RuntimeError("cartridge changed between boots")
        if hashlib.sha256(iso.read_bytes()).hexdigest() != iso_hash:
            raise RuntimeError("ISO changed between boots")
        result = run_shell_lane(90, strict=True, skip_build=True, cartridge=asset,
                                recall_records=expected, output_dir=output / label)
        if not result["passed"] or not result["clean_exit"] or not result["boot_verdict"]["passed"]:
            raise RuntimeError(f"incomplete native boot: {label}")
        manifest["cases"][label] = {
            "passed": True, "cartridge_sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None,
            "exchanges": len(result["exchanges"]), "termination": result["termination"]["reason"],
        }
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"PASS {len(cases)} cold boots: {output}")
    return 0


if __name__ == "__main__":
    with BuildLock("chesi-recall:reuse"):
        raise SystemExit(main())
