"""Independently check the guest's owner-started .text audit against its ELF."""
from __future__ import annotations

import hashlib
import json
import re
import struct
import time
import zlib
from pathlib import Path

from lib.common import ToolError


def require(condition, message):
    if not condition:
        raise ToolError("native auto audit: " + message)


def text_section(elf: bytes) -> bytes:
    header = struct.Struct("<16sHHIQQQIHHHHHH")
    section = struct.Struct("<IIQQQQIIQQ")
    require(len(elf) >= header.size, "truncated ELF header")
    ident, kind, machine, version, _, _, offset, _, _, _, _, entry_size, count, strings = header.unpack_from(elf)
    require(ident[:7] == b"\x7fELF\x02\x01\x01" and (kind, machine, version) == (2, 62, 1), "wrong ELF")
    require(entry_size == section.size and 0 < strings < count and offset + count * entry_size <= len(elf),
            "invalid section table")
    sections = [section.unpack_from(elf, offset + i * entry_size) for i in range(count)]

    def payload(row):
        start, size = row[4:6]
        require(start + size <= len(elf), "truncated section")
        return elf[start:start + size]

    names = payload(sections[strings])
    matches = []
    for row in sections:
        start = row[0]
        end = names.find(b"\0", start)
        require(start < len(names) and end >= start, "unterminated section name")
        if names[start:end] == b".text":
            require(row[1] == 1 and row[2] & 7 == 6, "text is not read-only executable PROGBITS")
            matches.append(payload(row))
    require(len(matches) == 1 and 0 < len(matches[0]) <= 1024 * 1024, "invalid native text")
    return matches[0]


STATUS = ("state run reason target bytes scan verify steps step_budget initial_chunk next_chunk "
          "learned_chunk adjustments last_bytes last_ns target_ns crc1 crc2").split()
EVIDENCE = "run step before elapsed_ns after next_bytes has_reference reference".split()
CHUNKS = (256, 512, 1024, 2048, 4096)


def fields(line, prefix, keys):
    require(line.startswith(prefix), "unexpected record")
    tokens = [token.partition("=") for token in line[len(prefix):].split(" ")]
    require([key for key, _, _ in tokens] == keys, "field order, duplicate or missing field")
    result = {}
    for key, sep, value in tokens:
        require(sep == "=" and value, "missing field value")
        if key in {"state", "reason", "target"}:
            result[key] = value
        else:
            require(re.fullmatch(r"0|[1-9][0-9]{0,19}", value), "invalid numeric field " + key)
            result[key] = int(value)
    return result


def verified_status(status, size, checksum, run, state, reason):
    require((status["state"], status["run"], status["reason"], status["target"]) ==
            (state, run, reason, "kernel-text"), "unexpected terminal state")
    require(status["bytes"] == status["scan"] == status["verify"] == size and
            status["crc1"] == status["crc2"] == checksum, "guest bytes or checksum differ from ELF")
    require(2 * ((size + 4095) // 4096) <= status["steps"] <= status["step_budget"] == 2 * ((size + 255) // 256) and
            status["initial_chunk"] in CHUNKS and status["next_chunk"] in CHUNKS and
            status["target_ns"] == 200000 and 0 < status["last_bytes"] <= 4096 and status["last_ns"] > 0,
            "invalid work or time budget")


def verify_native_auto(session, elf_path: Path, trace_path: Path):
    elf = elf_path.read_bytes()
    section = text_section(elf)
    size, checksum = len(section), zlib.crc32(section)
    with trace_path.open("w", encoding="utf-8") as trace:
        def exchange(cmd):
            cursor = session.cursor()
            session.send_line("chesi auto " + cmd)
            require(session.wait_for_prompt(15, start_at=cursor), "missing prompt after " + cmd)
            physical = [line.rstrip("\r") for line in session.text()[cursor:].split("\n")]
            require(len(physical) == 3 and physical[0] == "chesi auto " + cmd and physical[-1] == "aios# ",
                    "ambiguous serial response for " + cmd)
            trace.write(json.dumps({"at_ns": time.monotonic_ns(), "command": cmd, "record": physical[1]}) + "\n")
            trace.flush()
            return physical[1]

        def expect(cmd, answer):
            require(exchange(cmd) == "[CHESI] auto " + answer, cmd + " returned the wrong result")

        def status():
            return fields(exchange("status"), "[CHESI] auto ", STATUS)

        def evidence():
            return fields(exchange("evidence"), "[CHESI] auto evidence ", EVIDENCE)

        initial = status()
        require(initial["state"] == "idle" and initial["run"] == initial["steps"] == 0, "guest not idle")
        expect("stop", "error reason=inactive")
        expect("start 4294967296", "error reason=syntax")
        expect(f"start {checksum}", "started run=1")
        # No status query or host decision drives this work. Allow the slowest
        # 256-byte schedule at the canonical 100 Hz PIT plus scheduling slack.
        quiet = session.cursor()
        time.sleep(2 + 2 * ((size + 255) // 256) / 100)
        require(session.cursor() == quiet, "unsolicited kernel output during work")
        completed = status()
        verified_status(completed, size, checksum, 1, "done", "verified")
        require(completed["initial_chunk"] == 256 and completed["learned_chunk"] == completed["next_chunk"] and
                completed["adjustments"] > 0, "missing measured calibration")
        first = evidence()
        require(first["run"] == 1 and 0 < first["step"] < completed["steps"] and first["elapsed_ns"] > 0 and
                first["before"] in CHUNKS and first["after"] in CHUNKS and first["next_bytes"] == first["after"] and
                first["has_reference"] == 1 and first["reference"] == checksum, "missing adaptation receipt")
        target = completed["target_ns"]
        require((first["elapsed_ns"] < target // 2 and first["after"] == 2 * first["before"]) or
                (first["elapsed_ns"] > target and 2 * first["after"] == first["before"]),
                "choice does not follow measured cost")

        expect("start", "started run=2")
        expect("start", "error reason=busy")
        expect("stop", "stopped run=2")
        cancelled = status()
        require((cancelled["state"], cancelled["reason"], cancelled["run"]) == ("stopped", "owner-stop", 2)
                and cancelled["initial_chunk"] == completed["learned_chunk"] and
                0 < cancelled["steps"] < cancelled["step_budget"] and cancelled["verify"] < size,
                "bad stop or missing prior calibration")
        time.sleep(0.15)
        require(status() == cancelled, "stopped work continued")

        expect(f"start {checksum ^ 1}", "started run=3")
        deadline = time.monotonic() + 45
        while True:
            time.sleep(0.15)
            failed = status()
            if failed["state"] not in {"scan", "verify"}:
                break
            require(time.monotonic() < deadline, "reference test timed out")
        verified_status(failed, size, checksum, 3, "failed", "reference")
        require(failed["learned_chunk"] == completed["learned_chunk"] and
                evidence()["reference"] == (checksum ^ 1), "failed run changed the accepted calibration")
    return {"outcome": "PASS", "elf_sha256": hashlib.sha256(elf).hexdigest(),
            "text_sha256": hashlib.sha256(section).hexdigest(), "text_bytes": size, "text_crc32": checksum,
            "completed": completed, "first_adjustment": first, "stopped": cancelled, "reference_failure": failed}
