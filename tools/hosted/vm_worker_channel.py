"""One loopback-only QEMU guestfwd connection, bound to a provisioned VM and boot session."""
from collections import deque
import errno
import hashlib
import json
import math
from pathlib import Path
import re
import socket
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hosted/linux"))
from aios_vm_net_worker import encoded
from aios_vm_worker import MAX_FRAME, MAX_JOBS, MAX_PAYLOAD, TARGET_FIELDS, unique_keys, valid_uuid
from aios_vm_coordinator import READY_FIELDS, RESULT_FIELDS


class WorkerLost(ConnectionError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class WorkerProtocolError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise WorkerProtocolError(reason)


def integer(value, minimum, maximum=2**63 - 1):
    return type(value) is int and minimum <= value <= maximum


def seconds(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


class NetworkChannel:
    def __init__(self, worker_id, session, *, suspect_after=2.0, lost_after=6.0, startup_timeout=180.0,
                 on_transition=None):
        require(valid_uuid(worker_id) and isinstance(session, str) and re.fullmatch(r"[0-9a-f]{32}", session),
                "invalid-channel-identity")
        require(all(seconds(x) for x in (suspect_after, lost_after, startup_timeout))
                and suspect_after < lost_after, "invalid-deadlines")
        require(on_transition is None or callable(on_transition), "invalid-transition-observer")
        self._on_transition = on_transition
        self.worker_id, self.session = worker_id, session
        self.suspect_after, self.lost_after = suspect_after, lost_after
        self._startup_deadline = time.monotonic() + startup_timeout
        self._poll = min(0.1, suspect_after / 4, (lost_after - suspect_after) / 4)
        self._cv = threading.Condition()
        self._closed = False
        self._error = self._ready = self._conn = self._pending = None
        self._seq, self._last_valid_ns, self._last_heartbeat_ns = 0, None, None
        self._stopped_ns = None
        self._replies = deque()
        self._events = deque(maxlen=4096)
        self._state = self._reason = None
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self._listener.bind(("127.0.0.1", 0))
            self._listener.listen(1)
            self._listener.settimeout(self._poll)
            self.address = self._listener.getsockname()
            self.port = self.address[1]
            self._transition("listening", "listener-ready")
            if self._error is not None:
                raise self._error
            self._thread = threading.Thread(target=self._reader, name="vm-worker-heartbeat", daemon=True)
            self._thread.start()
        except BaseException:
            self._listener.close()
            raise

    def _transition(self, state, reason):
        if self._state == "observer-error":
            return
        self._state, self._reason = state, reason
        event = {"state": state, "reason": reason, "monotonic_ns": time.monotonic_ns(),
                 "worker_id": self.worker_id, "boot_id": self._ready and self._ready["boot_id"],
                 "last_seq": self._seq, "last_heartbeat_ns": self._last_heartbeat_ns}
        self._events.append(event)
        if self._on_transition is not None:
            try:
                self._on_transition(dict(event))
            except Exception as exc:
                # A failed host journal must not retire a healthy guest as a network loss.
                self._on_transition = None
                self._error = RuntimeError("transition observer failed: " + str(exc))
                self._state, self._reason = "observer-error", str(self._error)
                self._events.append({**event, "state": self._state, "reason": self._reason,
                                     "monotonic_ns": time.monotonic_ns()})
                with self._cv:
                    self._cv.notify_all()

    @property
    def health(self):
        with self._cv:
            return {"state": self._state, "reason": self._reason, "worker_id": self.worker_id,
                    "boot_id": self._ready and self._ready["boot_id"], "last_seq": self._seq,
                    "last_heartbeat_ns": self._last_heartbeat_ns, "suspect_after": self.suspect_after,
                    "lost_after": self.lost_after}

    @property
    def events(self):
        with self._cv:
            return [dict(event) for event in self._events]

    def check(self):
        with self._cv:
            if self._error is not None:
                raise self._error
            if self._closed:
                raise RuntimeError("channel closed")
            return self.health

    def _record_error(self, error):
        if self._error is None and not self._closed:
            self._error = error
            state = "protocol-error" if isinstance(error, WorkerProtocolError) else "lost"
            self._transition(state, str(error))
            self._cv.notify_all()

    def _deadline(self, partial=False):
        if self._ready is None:
            if time.monotonic() >= self._startup_deadline:
                require(not partial, "incomplete-hello")
                raise TimeoutError("guest HELLO deadline")
            return
        if self._state == "stopped":
            require((time.monotonic_ns() - self._stopped_ns) / 1e9 < max(10, self.lost_after),
                    "peer-did-not-close-after-stop")
            return
        elapsed = (time.monotonic_ns() - self._last_valid_ns) / 1e9
        if elapsed >= self.lost_after:
            require(not partial, "incomplete-frame")
            raise WorkerLost("heartbeat-timeout")
        if elapsed >= self.suspect_after and self._state != "suspect":
            self._transition("suspect", "heartbeat-delayed")
            self._cv.notify_all()

    def _incoming(self, raw):
        try:
            frame = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
        except (ValueError, RecursionError) as exc:
            raise WorkerProtocolError("invalid-json") from exc
        require(type(frame) is dict, "invalid-frame")
        if self._ready is None:
            require(set(frame) == {"type", "session", "ready"} and frame["type"] == "HELLO"
                    and frame["session"] == self.session, "invalid-hello")
            r = frame["ready"]
            require(type(r) is dict and set(r) == READY_FIELDS and r["type"] == "READY" and integer(r["v"], 1, 1)
                    and r["worker_id"] == self.worker_id and valid_uuid(r["boot_id"], 4)
                    and r["boot_id"] != self.worker_id and r["capabilities"] == ["sha256"]
                    and integer(r["pid"], 1, 2**31-1) and integer(r["uid"], 0, 2**32-1)
                    and integer(r["cpu_count"], 1) and integer(r["mem_total_kib"], 1), "invalid-ready")
            self._deadline()
            self._ready, self._last_valid_ns = r, time.monotonic_ns()
            return
        require(self._state != "stopped", "frame-after-stop")
        require(integer(frame.get("v"), 1, 1) and frame.get("worker_id") == self.worker_id
                and frame.get("boot_id") == self._ready["boot_id"], "invalid-frame-target")
        kind = frame.get("type")
        if kind == "HEARTBEAT":
            require(set(frame) == TARGET_FIELDS | {"seq"} and integer(frame["seq"], 1)
                    and frame["seq"] == self._seq + 1, "invalid-heartbeat")
            self._deadline()
            self._seq = frame["seq"]
            self._last_valid_ns = self._last_heartbeat_ns = time.monotonic_ns()
            if self._state != "ready":
                self._transition("ready", "first-heartbeat" if self._seq == 1 else "heartbeat-recovered")
            return
        expected = self._pending
        require(self._seq and expected is not None, "unsolicited-frame")
        if kind == "RESULT":
            require(expected[0] == "JOB" and set(frame) == RESULT_FIELDS and type(frame["replayed"]) is bool
                    and (frame["job_id"], frame["lease_id"], frame["sha256"]) == expected[1:4]
                    and integer(frame["size_bytes"], 0, MAX_PAYLOAD) and frame["size_bytes"] == expected[4],
                    "invalid-result")
        elif kind == "STOPPED":
            require(expected[0] == "STOP" and set(frame) == TARGET_FIELDS | {"completed"}
                    and integer(frame["completed"], 0, MAX_JOBS), "invalid-stop")
        else:
            raise WorkerProtocolError("guest-error:" + str(frame.get("code", kind))[:96])
        self._deadline()
        if kind == "STOPPED":
            self._stopped_ns = time.monotonic_ns()
            self._transition("stopped", "guest-stopped")
        self._pending = None
        self._replies.append(frame)

    def _reader(self):
        buffer = bytearray()
        conn = None
        try:
            while conn is None:
                with self._cv:
                    if self._closed or self._error is not None:
                        return
                    self._deadline()
                try:
                    conn, peer = self._listener.accept()
                    require(peer[0] == "127.0.0.1", "unexpected-peer")
                except socket.timeout:
                    continue
            self._listener.close()
            conn.settimeout(self._poll)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self._cv:
                self._conn = conn
            while True:
                with self._cv:
                    if self._closed or self._error is not None:
                        return
                try:
                    part = conn.recv(8192)
                except socket.timeout:
                    with self._cv:
                        self._deadline(bool(buffer))
                    continue
                with self._cv:
                    if not part:
                        require(not buffer, "incomplete-frame")
                        if self._state == "stopped":
                            return
                        raise WorkerLost("eof")
                    buffer.extend(part)
                    while b"\n" in buffer:
                        end = buffer.index(10) + 1
                        require(end <= MAX_FRAME, "frame-too-large")
                        self._incoming(bytes(buffer[:end]))
                        del buffer[:end]
                    require(len(buffer) < MAX_FRAME, "frame-too-large")
                    self._deadline(bool(buffer))
                    self._cv.notify_all()
        except (WorkerProtocolError, OSError) as exc:
            with self._cv:
                if not isinstance(exc, (WorkerLost, WorkerProtocolError, TimeoutError)):
                    if buffer:
                        exc = WorkerProtocolError("incomplete-frame")
                    elif self._state == "stopped" and (isinstance(exc, (ConnectionResetError, ConnectionAbortedError))
                            or exc.errno in (errno.ECONNRESET, errno.ECONNABORTED, 10053, 10054)):
                        # Some QEMU/Windows guestfwd connections close with RST on
                        # poweroff after delivering the complete STOPPED receipt.
                        return
                    else:
                        exc = WorkerLost("connection-error")
                self._record_error(exc)
        finally:
            self._listener.close()
            if conn is not None:
                conn.close()

    def _wait(self, condition, timeout):
        require(seconds(timeout), "invalid-timeout")
        end = time.monotonic() + timeout
        while True:
            self.check()
            if condition():
                return
            require(self._state != "stopped", "worker-already-stopped")
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("worker operation deadline")
            self._cv.wait(left)

    def ready(self, timeout=160):
        with self._cv:
            self._wait(lambda: self._seq > 0, timeout)
            return {**self._ready, "capabilities": list(self._ready["capabilities"])}

    def send(self, frame):
        with self._cv:
            self.check()
            require(self._seq > 0 and self._state in ("ready", "suspect") and self._pending is None
                    and not self._replies, "worker-busy-or-unavailable")
            require(type(frame) is dict and integer(frame.get("v"), 1, 1)
                    and frame.get("worker_id") == self.worker_id
                    and frame.get("boot_id") == self._ready["boot_id"], "invalid-send-target")
            kind = frame.get("type")
            if kind == "JOB":
                require(set(frame) == TARGET_FIELDS | {"job_id", "lease_id", "payload"}
                        and valid_uuid(frame["job_id"], 4) and valid_uuid(frame["lease_id"], 4)
                        and frame["job_id"] != frame["lease_id"] and type(frame["payload"]) is str, "invalid-job")
                payload = frame["payload"].encode("utf-8")
                require(len(payload) <= MAX_PAYLOAD, "invalid-payload")
                pending = (kind, frame["job_id"], frame["lease_id"], hashlib.sha256(payload).hexdigest(), len(payload))
            else:
                require(kind == "STOP" and set(frame) == TARGET_FIELDS, "invalid-command")
                pending = (kind,)
            data = encoded(frame)
            try:
                self._deadline()
            except WorkerLost as exc:
                self._record_error(exc)
                raise
            self._pending = pending
            try:
                self._conn.sendall(data)
            except socket.timeout:
                raise TimeoutError("guest write deadline")
            except OSError as exc:
                # Reader owns EOF/protocol classification (including a truncated frame).
                self._cv.wait_for(lambda: self._error is not None or self._closed, timeout=self._poll + 0.2)
                self.check()
                raise ConnectionError("guest write failed before reader verdict") from exc

    def receive(self, timeout=30):
        with self._cv:
            self._wait(lambda: bool(self._replies), timeout)
            return self._replies.popleft()

    def finish(self, timeout=3):
        """After QEMU exits, drain through socket close and verify terminal framing."""
        require(seconds(timeout), "invalid-timeout")
        self._thread.join(timeout=timeout)
        with self._cv:
            snapshot = self.check()
            if self._thread.is_alive():
                raise TimeoutError("worker final transport drain deadline")
            require(snapshot["state"] == "stopped", "worker-stop-unconfirmed")
            return snapshot

    def close(self):
        with self._cv:
            if self._closed:
                return
            self._closed = True
            if self._state not in ("lost", "protocol-error", "stopped"):
                self._transition("closed", "host-closed")
            self._cv.notify_all()
            conn = self._conn
        self._listener.close()
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._thread.join(timeout=2)

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()
