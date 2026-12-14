#!/usr/bin/env python3
"""Send SHA work and independent heartbeats over the private VM network."""
import json
import re
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aios_vm_worker import MAX_FRAME, PROC, WORKER_ID_PATH, Worker, identify


ENDPOINT = ("10.0.2.100", 4100)
HEARTBEAT_SECONDS = 0.5


def read_session(path):
    fields = [word.partition("=")[2] for word in path.read_text(encoding="ascii").split()
              if word.partition("=")[0] == "aios_session"]
    if len(fields) != 1 or re.fullmatch(r"[0-9a-f]{32}", fields[0]) is None:
        raise ValueError("invalid boot session")
    return fields[0]


def encoded(frame):
    data = json.dumps(frame, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"
    if len(data) > MAX_FRAME:
        raise ValueError("frame too large")
    return data


def run_connected(sock, ready, session, *, heartbeat_seconds=HEARTBEAT_SECONDS):
    worker = Worker(ready)
    sock.settimeout(2)
    lock = threading.Lock()
    stopping = threading.Event()
    heartbeat = {**worker.target, "type": "HEARTBEAT"}
    sock.sendall(encoded({"type": "HELLO", "session": session, "ready": ready}))
    sock.sendall(encoded({**heartbeat, "seq": 1}))

    def pulse():
        seq = 1
        while not stopping.wait(heartbeat_seconds):
            try:
                with lock:
                    if stopping.is_set():
                        return
                    seq += 1
                    sock.sendall(encoded({**heartbeat, "seq": seq}))
            except OSError:
                stopping.set()
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return

    timer = threading.Thread(target=pulse, name="sha-worker-heartbeat", daemon=True)
    timer.start()
    buffer = bytearray()
    partial_since = None
    try:
        while not stopping.is_set():
            if partial_since is not None and time.monotonic() - partial_since > 10:
                raise ValueError("incomplete host frame")
            try:
                chunk = sock.recv(8192)
            except socket.timeout:
                continue
            if not chunk:
                raise ConnectionError("host EOF before STOP")
            if not buffer:
                partial_since = time.monotonic()
            buffer.extend(chunk)
            while b"\n" in buffer:
                boundary = buffer.index(10) + 1
                if boundary > MAX_FRAME:
                    raise ValueError("host frame too large")
                line = bytes(buffer[:boundary])
                del buffer[:boundary]
                partial_since = time.monotonic() if buffer else None
                reply = worker.handle(line)
                with lock:
                    if reply["type"] == "STOPPED":
                        stopping.set()
                    sock.sendall(encoded(reply))
                if reply["type"] == "STOPPED":
                    return 0
            if len(buffer) >= MAX_FRAME:
                raise ValueError("host frame too large")
        raise ConnectionError("heartbeat transport failed")
    finally:
        stopping.set()
        timer.join(timeout=3)


def main():
    try:
        session = read_session(PROC / "cmdline")
        ready = identify(WORKER_ID_PATH, PROC)
        with socket.create_connection(ENDPOINT, timeout=12) as sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return run_connected(sock, ready, session)
    except (OSError, ValueError) as exc:
        print("AIOS VM network worker:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
