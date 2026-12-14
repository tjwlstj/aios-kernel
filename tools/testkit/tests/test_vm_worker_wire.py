import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from uuid import UUID

from lib.vm_worker_wire import inspect_worker_wire


MAC = bytes.fromhex("525400123456")
PEER = bytes.fromhex("52550a000264")
CLIENT, SERVICE = bytes([10,0,2,15]), bytes([10,0,2,100])
TARGET = {"v": 1, "worker_id": str(UUID(int=1, version=4)), "boot_id": str(UUID(int=2, version=4))}
READY = {**TARGET, "type":"READY", "pid":25, "uid":1000, "cpu_count":2, "mem_total_kib":50000, "capabilities":["sha256"]}
HELLO = {"type":"HELLO", "session":"01" * 16, "ready":READY}
BEAT = {**TARGET, "type":"HEARTBEAT", "seq":1}
PAYLOAD = "hello 가"
JOB = {**TARGET, "type":"JOB", "job_id":str(UUID(int=3, version=4)), "lease_id":str(UUID(int=4, version=4)),
       "payload":PAYLOAD}
RESULT = {**TARGET, "type":"RESULT", "job_id":JOB["job_id"], "lease_id":JOB["lease_id"], "replayed":False,
          "sha256":hashlib.sha256(PAYLOAD.encode()).hexdigest(), "size_bytes":len(PAYLOAD.encode())}
STOP = {**TARGET, "type":"STOP"}
STOPPED = {**TARGET, "type":"STOPPED", "completed":1}


def line(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def dump(frames):
    header = struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1)
    return header + b"".join(struct.pack("<IIII", 1, 0, len(frame), len(frame)) + frame for frame in frames)


def segment(up, seq, ack, flags, payload=b"", port=57545):
    link = (PEER + MAC if up else MAC + PEER) + b"\x08\x00"
    src, dst = (CLIENT, SERVICE) if up else (SERVICE, CLIENT)
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 40+len(payload), 0, 0, 64, 6, 0, src, dst)
    ports = (port, 4100) if up else (4100, port)
    tcp = struct.pack("!HHIIBBHHH", *ports, seq & 0xffffffff, ack & 0xffffffff, 0x50, flags, 2048, 0, 0)
    return link + ip + tcp + payload


class Trace:
    def __init__(self):
        self.cli, self.srv = 0xfffffff0, 8801
        self.frames = [segment(True, self.cli-1, 0, 2), segment(False, self.srv-1, self.cli, 18),
                       segment(True, self.cli, self.srv, 16)]

    def emit(self, up, data):
        seq, ack = (self.cli, self.srv) if up else (self.srv, self.cli)
        self.frames.append(segment(up, seq, ack, 24, data))
        if up:
            self.cli += len(data)
        else:
            self.srv += len(data)

    def talk(self):
        self.emit(True, line(HELLO) + line(BEAT))
        self.emit(False, line(JOB))
        self.emit(True, line(RESULT))
        self.emit(False, line(STOP))
        self.emit(True, line(STOPPED))


class WorkerWireTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "synthetic.pcap"

    def check(self, frames, *, loss=False):
        self.path.write_bytes(dump(frames))
        return inspect_worker_wire(self.path, MAC.hex(":"), allow_loss=loss)

    def test_fragmented_out_of_order_retransmitted_payload_and_wraparound(self):
        t = Trace()
        head, cli, srv = line(HELLO) + line(BEAT), t.cli, t.srv
        t.frames.extend([segment(True, cli+15, srv, 24, head[15:]),
                         segment(True, cli+17, srv, 24, head[17:35]),
                         segment(True, cli, srv, 24, head[:18])])
        t.cli += len(head)
        t.emit(False, line(JOB))
        t.emit(True, line(RESULT))
        t.emit(False, line(JOB))
        t.emit(True, line({**RESULT, "replayed":True}) + line({**BEAT, "seq":2}))
        t.emit(False, line(STOP))
        t.emit(True, line(STOPPED))
        t.frames.extend([segment(True, t.cli, t.srv, 17), segment(False, t.srv, t.cli+1, 17),
                         segment(True, t.cli+1, t.srv+1, 16)])
        result = self.check(t.frames)
        self.assertEqual(result["session"]["nonce"], HELLO["session"])
        self.assertEqual([r["packet"] for r in result["timeline"][:2]], [6,6])
        self.assertEqual(result["results"], [RESULT, {**RESULT, "replayed":True}])
        self.assertEqual(result["heartbeats"], [BEAT, {**BEAT,"seq":2}])
        self.assertEqual(result["stopped"], STOPPED)
        self.assertEqual(result["session"]["guest_fin_packet"], len(t.frames)-2)
        self.assertTrue(result["session"]["both_fins_acknowledged"])
        self.assertEqual(result["pcap_sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_loss_relaxes_terminal_exchange_only(self):
        t = Trace()
        t.emit(True, line(HELLO) + line(BEAT))
        t.emit(False, line(JOB))
        with self.assertRaisesRegex(ValueError, "missing terminal"):
            self.check(t.frames)
        self.assertIsNone(self.check(t.frames, loss=True)["stopped"])
        partial = segment(True, t.cli, t.srv, 24, b'{"type":')
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.check(t.frames + [partial], loss=True)
        with self.assertRaisesRegex(ValueError, "gap"):
            self.check(t.frames + [segment(True, t.cli+1, t.srv, 24, line(RESULT))], loss=True)
        with self.assertRaisesRegex(ValueError, "acknowledged absent"):
            self.check(t.frames + [segment(False, t.srv, t.cli+10, 16)], loss=True)

    def test_conflicting_bytes_foreign_guest_second_session_and_handshake(self):
        t = Trace()
        t.talk()
        cases = [
            (t.frames + [segment(True, 0xfffffff0, t.srv, 24, b"?")], "conflicting retransmitted"),
            ([t.frames[0][:6] + PEER + t.frames[0][12:], *t.frames[1:]], "MAC mismatch"),
            (t.frames + [segment(True, 7, 0, 2, port=57546)], "multiple worker"),
            (t.frames[1:], "initial guest SYN"),
            ([t.frames[0], segment(False, 8800, 3, 18), *t.frames[2:]], "incorrect SYN/ACK"),
            ([*t.frames[:2], segment(True, 0xfffffff0, 8800, 16), *t.frames[3:]], "outside bounded"),
            ([*t.frames[:-1], t.frames[-1][:-2]], "partial target"),
        ]
        for frames, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.check(frames)

    def test_application_identity_digest_direction_order_and_terminal_fences(self):
        bad = [
            (True,{**BEAT,"seq":3}), (True,{**BEAT,"seq":True}), (True,{**BEAT,"boot_id":TARGET["worker_id"]}),
            (True,HELLO), (True,JOB), (False,RESULT), (True,STOPPED),
            (True,{**RESULT,"sha256":"0"*64}), (True,{**RESULT,"size_bytes":True}),
            (True,{**RESULT,"lease_id":TARGET["boot_id"]}), (True,{**RESULT,"replayed":True}),
        ]
        for up, msg in bad:
            with self.subTest(message=msg):
                t = Trace()
                t.emit(True, line(HELLO) + line(BEAT))
                t.emit(False, line(JOB))
                t.emit(up,line(msg))
                with self.assertRaises(ValueError):
                    self.check(t.frames, loss=True)
        t = Trace()
        t.talk()
        t.emit(True, line({**BEAT,"seq":2}))
        with self.assertRaisesRegex(ValueError, "after STOPPED"):
            self.check(t.frames)
