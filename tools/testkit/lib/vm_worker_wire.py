"""Replay the SHA-256 worker's application protocol from a guest-side QEMU Ethernet capture."""

import hashlib
import json
from pathlib import Path
import re
import struct
from uuid import UUID

from .vm_worker_pxe import _frames, mac_bytes


GUEST_IP = bytes((10, 0, 2, 15))
HOST_IP = bytes((10, 0, 2, 100))
SERVICE_PORT = 4100
UP = "guest_to_host"
DOWN = "host_to_guest"
MAX_STREAM = 4 * 1024 * 1024
MAX_LINE = 32768
MAX_MESSAGES_PER_DIRECTION = 16384
MASK = 0xffffffff


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _tcp(frame, mac):
    if frame[12:14] != b"\x08\x00":
        return None
    _need(len(frame) >= 34, "truncated IPv4 header")
    if frame[23] != 6:
        return None
    hosts = (frame[26:30], frame[30:34])
    if hosts not in ((GUEST_IP, HOST_IP), (HOST_IP, GUEST_IP)):
        return None
    iph = (frame[14] & 15) * 4
    size, _, frag = struct.unpack_from("!HHH", frame, 16)
    _need(frame[14] >> 4 == 4 and iph >= 20 and size >= iph + 20 and len(frame) >= 14 + size,
          "partial target TCP/IP packet")
    _need(not frag & 0x3fff, "fragmented target TCP/IP packet")
    start = 14 + iph
    src, dst, seq, ack = struct.unpack_from("!HHII", frame, start)
    up = hosts[0] == GUEST_IP
    if (dst if up else src) != SERVICE_PORT:
        return None
    _need((frame[6:12] if up else frame[:6]) == mac, "worker TCP guest MAC mismatch")
    hdr = (frame[start + 12] >> 4) * 4
    _need(20 <= hdr <= size - iph, "invalid TCP header length")
    return (UP if up else DOWN, src if up else dst, seq, ack, frame[start + 13],
            frame[start + hdr:14 + size])


class _Stream:
    def __init__(self):
        self.isn = None
        self.data = bytearray()
        self.covered = bytearray()
        self.contiguous = 0
        self.deliveries = []
        self.fin = None
        self.fin_packet = None
        self.acked = 0

    def offset(self, seq):
        _need(self.isn is not None, "TCP stream begins mid-connection")
        offset = (seq - self.isn - 1) & MASK
        _need(offset <= MAX_STREAM + 1, "TCP sequence outside bounded window")
        return offset

    def add(self, seq, data, fin, packet):
        start = self.offset(seq)
        end = start + len(data)
        _need(end <= MAX_STREAM and (self.fin is None or end <= self.fin), "data exceeds stream or FIN")
        if fin:
            _need(end >= len(self.data) and self.fin in (None, end), "conflicting TCP FIN position")
            self.fin = end
            if self.fin_packet is None:
                self.fin_packet = packet
        if not data:
            return
        if end > len(self.data):
            padding = b"\0" * (end - len(self.data))
            self.data.extend(padding)
            self.covered.extend(padding)
        if self.covered.find(b"\x01", start, end) >= 0:
            for pos, byte in enumerate(data, start):
                _need(not self.covered[pos] or self.data[pos] == byte, "conflicting retransmitted TCP bytes")
        self.data[start:end] = data
        self.covered[start:end] = b"\x01" * len(data)
        if start <= self.contiguous < end:
            gap = self.covered.find(b"\x00", self.contiguous)
            self.contiguous = len(self.data) if gap < 0 else gap
            self.deliveries.append((self.contiguous, packet))

    def messages(self):
        _need(self.contiguous == len(self.data) and self.fin in (None, self.contiguous), "gap in captured TCP stream")
        _need(self.acked <= len(self.data) + int(self.fin is not None), "peer acknowledged absent TCP bytes")
        pos = delivery = count = 0
        while pos < len(self.data):
            count += 1
            _need(count <= MAX_MESSAGES_PER_DIRECTION, "worker message count exceeds bound")
            end = self.data.find(b"\n", pos, pos + MAX_LINE + 1)
            _need(end >= 0 and end - pos + 1 <= MAX_LINE, "incomplete or oversized worker JSON line")
            while self.deliveries[delivery][0] < end + 1:
                delivery += 1
            try:
                frame = json.loads(self.data[pos:end].decode("utf-8"), object_pairs_hook=_unique)
            except RecursionError as exc:
                raise ValueError("worker JSON exceeds nesting limit") from exc
            _need(type(frame) is dict, "worker JSON must be an object")
            yield self.deliveries[delivery][1], frame
            pos = end + 1


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        _need(key not in obj, "duplicate worker JSON field")
        obj[key] = value
    return obj


def _uuid(value, version=None):
    if not isinstance(value, str):
        return False
    try:
        uid = UUID(value)
    except ValueError:
        return False
    return str(uid) == value and (version is None or uid.version == version)


def _target(frame, ready, kind, extra):
    _need(set(frame) == {"v", "type", "worker_id", "boot_id"} | extra and frame["type"] == kind
          and type(frame["v"]) is int and frame["v"] == 1
          and all(frame[k] == ready[k] for k in ("worker_id", "boot_id")), "invalid " + kind + " frame or target")


def _protocol(timeline, allow_loss):
    _need(timeline and timeline[0]["direction"] == UP, "missing guest HELLO")
    hello = timeline[0]["frame"]
    _need(set(hello) == {"type", "session", "ready"} and hello["type"] == "HELLO"
          and isinstance(hello["session"], str) and re.fullmatch("[0-9a-f]{32}", hello["session"]), "invalid HELLO")
    ready = hello["ready"]
    _need(type(ready) is dict and _uuid(ready.get("worker_id")) and _uuid(ready.get("boot_id"), 4)
          and ready["boot_id"] != ready["worker_id"], "invalid READY identity")
    _target(ready, ready, "READY", {"pid", "uid", "cpu_count", "mem_total_kib", "capabilities"})
    _need(all(type(ready[k]) is int and ready[k] > 0 for k in ("pid", "cpu_count", "mem_total_kib"))
          and type(ready["uid"]) is int and ready["uid"] == 1000 and ready["capabilities"] == ["sha256"],
          "invalid READY credentials or capabilities")
    jobs, results, beats = [], [], []
    seen_jobs, leases, answered = {}, set(), set()
    stop = stopped = None
    for row in timeline[1:]:
        frame, direction = row["frame"], row["direction"]
        kind = frame.get("type")
        _need(stopped is None, "application traffic after STOPPED")
        if kind == "HEARTBEAT" and direction == UP:
            _target(frame, ready, kind, {"seq"})
            _need(type(frame["seq"]) is int and frame["seq"] == len(beats) + 1, "heartbeat sequence gap or reuse")
            beats.append(frame)
        elif kind == "JOB" and direction == DOWN:
            _target(frame, ready, kind, {"job_id", "lease_id", "payload"})
            job, lease = frame["job_id"], frame["lease_id"]
            _need(stop is None and _uuid(job, 4) and _uuid(lease, 4) and job != lease
                  and isinstance(frame["payload"], str) and len(frame["payload"].encode("utf-8")) <= 4096,
                  "invalid job or late dispatch")
            if job in seen_jobs:
                _need(frame == seen_jobs[job], "same job with conflicting lease or payload")
            else:
                _need(lease not in leases and len(seen_jobs) < 128, "lease reuse or worker capacity exceeded")
                seen_jobs[job] = frame
                leases.add(lease)
            jobs.append(frame)
        elif kind == "RESULT" and direction == UP:
            _target(frame, ready, kind, {"job_id", "lease_id", "replayed", "size_bytes", "sha256"})
            _need(len(results) < len(jobs), "unsolicited result")
            job = jobs[len(results)]
            data = job["payload"].encode("utf-8")
            _need(all(frame[k] == job[k] for k in ("job_id", "lease_id")) and frame["replayed"] is (job["job_id"] in answered)
                  and type(frame["size_bytes"]) is int and len(data) == frame["size_bytes"]
                  and hashlib.sha256(data).hexdigest() == frame["sha256"], "result differs from issued job")
            results.append(frame)
            answered.add(job["job_id"])
        elif kind == "STOP" and direction == DOWN:
            _target(frame, ready, kind, set())
            _need(stop is None, "repeated STOP")
            stop = frame
        elif kind == "STOPPED" and direction == UP:
            _target(frame, ready, kind, {"completed"})
            _need(stop is not None and len(results) == len(jobs) and type(frame["completed"]) is int
                  and frame["completed"] == len(answered), "STOPPED does not close all jobs")
            stopped = frame
        else:
            raise ValueError("unexpected worker message type/direction: " + str(kind))
    _need(beats, "missing guest heartbeat")
    _need(stopped is not None or allow_loss, "missing terminal STOP/STOPPED exchange")
    return {"hello": hello, "ready": ready, "heartbeats": beats, "jobs": jobs, "results": results,
            "stop": stop, "stopped": stopped}


def inspect_worker_wire(pcap: Path, guest_mac: str, *, allow_loss: bool = False) -> dict:
    """Require a complete application exchange by default. Report transport closure separately."""
    _need(type(allow_loss) is bool, "expected a boolean loss policy")
    mac = mac_bytes(guest_mac)
    streams = {UP: _Stream(), DOWN: _Stream()}
    port = reset = handshake = None
    segments = transferred = 0
    digest = hashlib.sha256()
    with Path(pcap).open("rb") as stream:
        for packet, frame in enumerate(_frames(stream, digest), 1):
            tcp = _tcp(frame, mac)
            if tcp is None:
                continue
            direction, source_port, seq, ack, flags, payload = tcp
            sender = streams[direction]
            peer = streams[DOWN if direction == UP else UP]
            syn, acked, fin, rst = (bool(flags & flag) for flag in (2, 16, 1, 4))
            segments += 1
            transferred += len(payload)
            _need(segments <= 200000 and transferred <= 8 * MAX_STREAM, "worker TCP capture exceeds bounds")
            _need(source_port and port in (None, source_port), "multiple worker TCP connections")
            if port is None:
                _need(direction == UP and syn and not acked, "capture missing initial guest SYN")
                port = source_port
            if syn:
                _need(not fin and not rst and not payload and acked == (direction == DOWN)
                      and sender.isn in (None, seq), "ambiguous TCP handshake or connection reuse")
                if acked:
                    _need(peer.offset(ack) == 0, "incorrect SYN/ACK")
                sender.isn = seq
                continue
            _need(sender.isn is not None and peer.isn is not None, "incomplete TCP handshake")
            if acked:
                ack_offset = peer.offset(ack)
                peer.acked = max(peer.acked, ack_offset)
                if handshake is None:
                    _need(direction == UP and ack_offset == 0 and sender.offset(seq) == 0, "missing handshake ACK")
                    handshake = packet
            _need(handshake is not None and (acked or rst), "TCP data outside established connection")
            if rst:
                _need(not payload and not fin, "ambiguous TCP reset")
                if reset is None:
                    reset = packet
            elif payload or fin:
                _need(reset is None, "new TCP data after reset")
                sender.add(seq, payload, fin, packet)
    _need(handshake is not None, "worker TCP handshake missing")
    timeline = [{"direction": direction, "packet": packet, "frame": msg, "type": msg.get("type")}
                for direction, sender in streams.items() for packet, msg in sender.messages()]
    timeline.sort(key=lambda row: row["packet"])
    result = _protocol(timeline, allow_loss)
    result.update(pcap_sha256=digest.hexdigest(), timeline=timeline, session={
        "nonce": result["hello"]["session"], "guest_mac": mac.hex(":"), "guest_ip": "10.0.2.15",
        "guest_port": port, "host_ip": "10.0.2.100", "host_port": SERVICE_PORT, "segments": segments,
        "handshake_ack_packet": handshake, "guest_fin_packet": streams[UP].fin_packet,
        "host_fin_packet": streams[DOWN].fin_packet, "rst_packet": reset,
        "both_fins_acknowledged": reset is None and all(s.fin is not None and s.acked == s.fin + 1 for s in streams.values()),
    })
    return result
