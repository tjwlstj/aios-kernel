import hashlib
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vm_worker_channel import NetworkChannel, WorkerLost, WorkerProtocolError
from aios_vm_net_worker import encoded, read_session, run_connected
from aios_vm_worker import MAX_FRAME, Worker


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.worker = str(uuid.uuid4())
        self.session = uuid.uuid4().hex
        self.base = {"v": 1, "worker_id": self.worker, "boot_id": str(uuid.uuid4())}
        self.ready = {**self.base, "type": "READY", "pid": 11, "uid": 1000,
                      "cpu_count": 2, "mem_total_kib": 1024, "capabilities": ["sha256"]}
        self.hello = {"type": "HELLO", "session": self.session, "ready": self.ready}
        self.stop = {**self.base, "type": "STOP"}

    def channel(self, **options):
        channel = NetworkChannel(self.worker, self.session, **options)
        self.addCleanup(channel.close)
        return channel

    def peer(self, channel, handshake=True):
        peer = socket.create_connection(channel.address, timeout=1)
        self.addCleanup(peer.close)
        if handshake:
            peer.sendall(encoded(self.hello) + encoded(self.pulse(1)))
            self.assertEqual(channel.ready(2), self.ready)
        return peer

    def pulse(self, seq):
        return {**self.base, "type": "HEARTBEAT", "seq": seq}

    def job(self):
        return {**self.base, "type": "JOB", "job_id": str(uuid.uuid4()), "lease_id": str(uuid.uuid4()),
                "payload": "체시\x00🧪"}

    def until(self, condition, seconds=3):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            time.sleep(.005)
        self.assertTrue(condition())

    def test_guest_heartbeats_during_busy_work_and_clean_stop(self):
        channel = self.channel(suspect_after=.3, lost_after=.9)
        started, release = threading.Event(), threading.Event()
        original = Worker.handle
        result = []

        def slow(worker, frame):
            if b'"JOB"' in frame:
                started.set()
                if not release.wait(2):
                    raise ValueError("test release timed out")
            return original(worker, frame)

        def guest():
            with socket.create_connection(channel.address, timeout=1) as conn:
                result.append(run_connected(conn, self.ready, self.session, heartbeat_seconds=.03))

        with patch.object(Worker, "handle", slow):
            thread = threading.Thread(target=guest, daemon=True)
            thread.start()
            self.assertEqual(channel.ready(2), self.ready)
            self.assertGreaterEqual(channel.health["last_seq"], 1)
            job = self.job()
            channel.send(job)
            self.assertTrue(started.wait(1))
            previous = channel.health["last_seq"]
            self.until(lambda: channel.health["last_seq"] >= previous + 3)
            self.assertEqual(channel.health["state"], "ready")
            release.set()
            reply = channel.receive(2)
            self.assertEqual(reply["sha256"], hashlib.sha256(job["payload"].encode()).hexdigest())
            self.assertEqual(reply["lease_id"], job["lease_id"])
            channel.send(self.stop)
            self.assertEqual(channel.receive(2), {**self.base, "type": "STOPPED", "completed": 1})
            thread.join(2)
            self.assertEqual(result, [0])
            self.assertEqual(channel.health["state"], "stopped")

    def test_suspect_recovers_then_missed_deadline_retires_even_with_tcp_open(self):
        channel = self.channel(suspect_after=.14, lost_after=.65)
        peer = self.peer(channel)
        self.until(lambda: channel.health["state"] == "suspect")
        self.assertEqual(channel.check()["state"], "suspect")
        peer.sendall(encoded(self.pulse(2)))
        self.until(lambda: channel.health["state"] == "ready" and channel.health["last_seq"] == 2)
        self.assertEqual(channel.events[-1]["reason"], "heartbeat-recovered")
        # No foreground read or send is required to detect the second silence.
        self.until(lambda: channel.health["state"] == "lost")
        with self.assertRaisesRegex(WorkerLost, "^heartbeat-timeout$"):
            channel.check()
        with self.assertRaisesRegex(WorkerLost, "^heartbeat-timeout$"):
            channel.send(self.job())
        history = [entry["state"] for entry in channel.events]
        self.assertEqual(history, ["listening", "ready", "suspect", "ready", "suspect", "lost"])
        last = channel.events[-1]
        self.assertEqual(last["last_heartbeat_ns"], channel.health["last_heartbeat_ns"])
        self.assertGreaterEqual(last["monotonic_ns"] - last["last_heartbeat_ns"], 650_000_000)

    def test_eof_and_incomplete_or_invalid_frame_are_distinct(self):
        for raw, exc, reason in ((b"", WorkerLost, "eof"), (b"{", WorkerProtocolError, "incomplete-frame"),
                                 (b"{bad}\n", WorkerProtocolError, "invalid-json"),
                                 (b"x" * MAX_FRAME, WorkerProtocolError, "frame-too-large"),
                                 (b'{"v":1,"v":1}\n', WorkerProtocolError, "invalid-json")):
            with self.subTest(reason=reason), self.channel() as channel:
                peer = self.peer(channel)
                if raw:
                    peer.sendall(raw)
                peer.shutdown(socket.SHUT_WR)
                with self.assertRaisesRegex(exc, reason):
                    channel.receive(2)

    def test_bad_session_boot_sequence_and_result_are_protocol_failures(self):
        with self.channel() as channel:
            peer = self.peer(channel, False)
            peer.sendall(encoded({**self.hello, "session": uuid.uuid4().hex}))
            with self.assertRaisesRegex(WorkerProtocolError, "invalid-hello"):
                channel.ready(1)
        for change in ({"seq": 1}, {"seq": True}, {"seq": 3}, {"boot_id": str(uuid.uuid4())},
                       {"worker_id": str(uuid.uuid4())}, {"other": "field"}):
            with self.subTest(change=change), self.channel() as channel:
                peer = self.peer(channel)
                peer.sendall(encoded({**self.pulse(2), **change}))
                with self.assertRaises(WorkerProtocolError):
                    channel.receive(1)
                self.assertEqual(channel.health["state"], "protocol-error")
                self.assertEqual(channel.health["last_seq"], 1)
        with self.channel() as channel:
            peer = self.peer(channel)
            job = self.job()
            channel.send(job)
            reply = Worker(self.ready).handle(encoded(job))
            peer.sendall(encoded({**reply, "sha256": "a" * 64}))
            with self.assertRaisesRegex(WorkerProtocolError, "invalid-result"):
                channel.receive(1)

    def test_valid_results_do_not_refresh_heartbeat_deadline(self):
        channel = self.channel(suspect_after=.15, lost_after=.8)
        peer = self.peer(channel)
        stamp = channel.health["last_heartbeat_ns"]
        self.until(lambda: channel.health["state"] == "suspect")
        job = self.job()
        channel.send(job)
        reply = Worker(self.ready).handle(encoded(job))
        peer.sendall(encoded(reply))
        self.assertEqual(channel.receive(.4), reply)
        self.assertEqual(channel.health["last_heartbeat_ns"], stamp)
        self.assertEqual(channel.health["state"], "suspect")
        with self.assertRaisesRegex(WorkerLost, "heartbeat-timeout"):
            channel.receive(2)

    def test_tcp_reset_after_stopped_preserves_receipt_only_at_frame_boundary(self):
        stopped = {**self.base, "type": "STOPPED", "completed": 0}
        linger = struct.pack("HH" if os.name == "nt" else "ii", 1, 0)
        for tail in (b"", b'{"v":'):
            with self.subTest(tail=tail), self.channel() as channel:
                peer = self.peer(channel)
                channel.send(self.stop)
                peer.sendall(encoded(stopped) + tail)
                self.assertEqual(channel.receive(1), stopped)
                with self.assertRaises(TimeoutError):
                    channel.finish(.03)
                peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
                peer.close()
                if tail:
                    with self.assertRaisesRegex(WorkerProtocolError, "incomplete-frame"):
                        channel.finish(1)
                else:
                    self.assertEqual(channel.finish(1)["state"], "stopped")
                    self.assertEqual(channel.events[-1]["reason"], "guest-stopped")
        with self.channel() as channel:
            peer = self.peer(channel)
            channel.send(self.stop)
            peer.sendall(encoded(stopped) + encoded(self.pulse(2)))
            with self.assertRaisesRegex(WorkerProtocolError, "frame-after-stop"):
                channel.receive(1)

    def test_hello_alone_does_not_make_channel_ready_and_waits_are_bounded(self):
        channel = self.channel()
        peer = self.peer(channel, False)
        peer.sendall(encoded(self.hello))
        with self.assertRaises(TimeoutError):
            channel.ready(.06)
        peer.sendall(encoded(self.pulse(1)))
        self.assertEqual(channel.ready(1), self.ready)
        with self.assertRaisesRegex(WorkerProtocolError, "invalid-send-target"):
            channel.send({**self.stop, "boot_id": str(uuid.uuid4())})
        with self.assertRaises(TimeoutError):
            channel.receive(.05)
        channel.close()
        channel.close()
        self.assertEqual(channel.health["state"], "closed")

    def test_transition_hook_receives_independent_copies_starting_at_listen(self):
        log = []
        def observe(row):
            log.append(dict(row))
            row["state"] = "changed outside the channel"
        channel = self.channel(on_transition=observe)
        self.assertEqual(log[0]["state"], "listening")
        peer = self.peer(channel)
        peer.close()
        with self.assertRaises(WorkerLost):
            channel.receive(2)
        self.assertEqual([row["state"] for row in log], ["listening", "ready", "lost"])
        self.assertEqual(log, channel.events)

    def test_broken_transition_sink_is_a_host_error(self):
        def observe(row):
            if row["state"] == "ready":
                raise OSError("unwritable test sink")
        channel = self.channel(on_transition=observe)
        peer = self.peer(channel, False)
        peer.sendall(encoded(self.hello) + encoded(self.pulse(1)))
        with self.assertRaisesRegex(RuntimeError, "transition observer failed"):
            channel.ready(1)
        self.assertEqual(channel.health["state"], "observer-error")

    def test_cmdline_session_is_unique_and_canonical(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cmdline"
            path.write_text("console=ttyS0 aios_session=" + self.session)
            self.assertEqual(read_session(path), self.session)
            for value in ("", "aios_session", "aios_session=" + "A" * 32,
                          "aios_session=" + self.session + " aios_session=" + self.session):
                path.write_text(value)
                with self.assertRaisesRegex(ValueError, "invalid boot session"):
                    read_session(path)


if __name__ == "__main__":
    unittest.main()
