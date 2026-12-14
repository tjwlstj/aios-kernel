"""Drive one boot of the AIOS x86_64 kernel over its owned QEMU serial port."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time
import unicodedata

from .model import answer


PROMPT = b"aios# "
NATIVE_HOME = re.compile(
    r"\[STATE\] chesi home=Chesi scope=boot cell=1 node=101 node_kind=AI_SERVICE "
    r"present=1 source_bound=1 binding_generation=([1-9][0-9]*) source_instance=([1-9][0-9]*) "
    r"source_generation=([1-9][0-9]*) observation_only=1 persistent_owner_memory=unsupported pending=0"
)


class TurnCancelled(ValueError):
    """The model failed and the native kernel acknowledged cancellation."""


def _one(lines, prefix):
    rows = [s for s in lines if s.startswith(prefix)]
    if len(rows) != 1:
        raise ValueError("missing or ambiguous native response: " + prefix)
    return rows[0]


def _wire(text):
    raw = text.encode("utf-8")
    if (text == text.strip() and 0 < len(raw) <= 192
            and all(unicodedata.category(c)[0] != "C" and c not in "\u2028\u2029" for c in text)):
        return text
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def find_qemu():
    program = shutil.which("qemu-system-x86_64")
    if program:
        return program
    candidate = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "qemu/qemu-system-x86_64.exe"
    if candidate.is_file():
        return str(candidate)
    raise ValueError("qemu-system-x86_64 not found; pass --qemu")


class NativeRoom:
    def __init__(self, iso, qemu=None, serial_log=None, cartridge=None):
        self.iso = Path(iso).resolve(strict=True)
        self.qemu = qemu or find_qemu()
        self.chunks = queue.Queue()
        self.process = None
        self.log_path = serial_log
        self.log = None
        self.cartridge = cartridge

    def __enter__(self):
        cmd = [str(self.qemu), "-cdrom", str(self.iso), "-boot", "d", "-m", "256M", "-nic", "none",
               "-serial", "stdio", "-monitor", "none", "-display", "none", "-no-reboot"]
        if self.cartridge is not None:
            from .cartridge import MAX_BYTES
            path = Path(self.cartridge).resolve(strict=True)
            if not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
                raise ValueError("invalid cartridge file or size")
            cmd.extend(["-fw_cfg", "name=opt/chesi/room-v1,file=" + str(path).replace(",", ",,")])
        if self.log_path is not None:
            self.log = Path(self.log_path).open("xb")
        try:
            self.process = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, bufsize=0)
        except BaseException:
            if self.log is not None:
                self.log.close()
            raise
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            boot = self._prompt(60)
            if "[SHELL] Interactive shell started" not in boot:
                raise ValueError("native shell did not start")
            record = _one(self.command("state chesi"), "[STATE] chesi ")
            facts = NATIVE_HOME.fullmatch(record)
            if not facts:
                raise ValueError("native Chesi Room binding is unavailable")
            self.facts = {"cell": 1, "node": 101, "binding_generation": int(facts[1]),
                          "source_instance": int(facts[2]), "source_generation": int(facts[3]),
                          "scope": "boot", "observation_only": True}
            self.record = record
            return self
        except BaseException:
            self._close()
            raise

    def _read(self):
        try:
            while chunk := self.process.stdout.read(4096):
                if self.log is not None:
                    self.log.write(chunk)
                self.chunks.put(chunk)
        finally:
            self.chunks.put(None)

    def _prompt(self, timeout):
        deadline = time.monotonic() + timeout
        data = bytearray()
        while len(data) < 2 * 1024 * 1024:
            try:
                chunk = self.chunks.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty as exc:
                raise TimeoutError("native shell prompt timed out") from exc
            if chunk is None:
                raise ValueError("native shell exited before returning a prompt")
            data.extend(chunk)
            if data.endswith(b"\n" + PROMPT):
                return data[:-len(PROMPT)].decode("utf-8", errors="replace").splitlines()
        raise ValueError("native console response exceeded the size limit")

    def _send(self, line):
        # The polled guest has a 16-byte UART FIFO. Each echoed block confirms
        # consumption before the next one is sent, including on a busy host.
        raw = line.encode("utf-8")
        for start in range(0, len(raw), 8):
            block = raw[start:start + 8]
            self.process.stdin.write(block)
            self.process.stdin.flush()
            echoed = bytearray()
            while len(echoed) < len(block):
                try:
                    chunk = self.chunks.get(timeout=5)
                except queue.Empty as exc:
                    raise TimeoutError("native serial echo timed out") from exc
                if chunk is None or not block.startswith(echoed + chunk):
                    raise ValueError("native serial echo mismatch")
                echoed.extend(chunk)
        self.process.stdin.write(b"\n")
        self.process.stdin.flush()

    def command(self, line):
        self._send(line)
        return self._prompt(12)

    def ask(self, store, question, *, model, port, strategy="direct", check_work=None):
        if not question.strip() or len(question.encode("utf-8")) > 4096:
            raise ValueError("question must contain 1–4096 UTF-8 bytes")
        if check_work is not None:
            check_work()
        request = _one(self.command("chesi ask " + _wire(question)), "[CHESI] ")
        match = re.fullmatch(r"\[CHESI\] request id=([1-9][0-9]*) cell=1 node=101", request)
        if not match:
            raise ValueError("native request was not admitted")
        turn = int(match[1])
        try:
            if check_work is not None:
                check_work()
            result = answer(store, question, model=model, port=port,
                            native={**self.facts, "turn": turn}, strategy=strategy)
            if check_work is not None:
                check_work()
        except BaseException as exc:
            expected = f"[CHESI] cancelled id={turn}"
            if _one(self.command(f"chesi cancel {turn}"), "[CHESI] ") != expected:
                raise ValueError("native cancellation could not be confirmed")
            if isinstance(exc, (ValueError, OSError)):
                raise TurnCancelled(str(exc)) from exc
            raise
        payload = _wire(result["answer"])
        received = _one(self.command(f"chesi reply {turn} {payload}"), "[CHESI] ")
        if received != f"[CHESI] answer id={turn} text={payload}":
            raise ValueError("native answer acknowledgement mismatch")
        return {**result, "native_home": self.record, "native_request": request, "native_reply": received}

    def _close(self):
        try:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=10)
        finally:
            self.process.stdin.close()
            self.reader.join(timeout=5)
            self.process.stdout.close()
            if self.log is not None:
                self.log.close()

    def __exit__(self, error_type, error, traceback):
        try:
            if error_type is None:
                self._send("reboot")
                if self.process.wait(timeout=12) != 0:
                    raise ValueError("native kernel did not exit cleanly")
                self.reader.join(timeout=5)
                trailing = bytearray()
                while not self.chunks.empty():
                    chunk = self.chunks.get_nowait()
                    if chunk:
                        trailing.extend(chunk)
                if trailing.splitlines().count(b"[SHELL] reboot requested") != 1:
                    raise ValueError("native reboot was not acknowledged")
        finally:
            self._close()
