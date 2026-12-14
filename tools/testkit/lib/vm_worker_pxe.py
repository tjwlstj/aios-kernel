"""Read DHCP and TFTP request evidence from a single QEMU Ethernet filter-dump."""

import hashlib
import re
import struct
from pathlib import Path


DEFAULT_GUEST_MAC = "52:54:00:12:34:56"
BROADCAST = b"\xff" * 6
MAGIC = {bytes.fromhex(value): order for value, order in (
    ("d4c3b2a1", "<"), ("a1b2c3d4", ">"), ("4d3cb2a1", "<"), ("a1b23c4d", ">"))}


def mac_bytes(address: str) -> bytes:
    if not isinstance(address, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", address):
        raise ValueError("expected a colon-separated Ethernet address")
    return bytes.fromhex(address.replace(":", ""))


def _frames(stream, digest):
    header = stream.read(24)
    order = MAGIC.get(header[:4])
    if len(header) != 24 or order is None:
        raise ValueError("expected a classic pcap global header")
    major, minor, _, _, snaplen, link = struct.unpack(order + "HHIIII", header[4:])
    if (major, minor, link) != (2, 4, 1) or not 1 <= snaplen <= 16 * 1024 * 1024:
        raise ValueError("expected Ethernet pcap 2.4 with bounded snaplen")
    digest.update(header)
    while record := stream.read(16):
        if len(record) != 16:
            raise ValueError("truncated pcap record header")
        captured, original = struct.unpack_from(order + "II", record, 8)
        if not 0 < captured <= min(original, snaplen):
            raise ValueError("invalid pcap record lengths")
        frame = stream.read(captured)
        if len(frame) != captured:
            raise ValueError("truncated pcap record data")
        digest.update(record)
        digest.update(frame)
        yield frame


def _udp(frame):
    if len(frame) < 42 or frame[12:14] != b"\x08\x00" or frame[14] >> 4 != 4 or frame[23] != 17:
        return None
    ihl = (frame[14] & 15) * 4
    total, _, fragment = struct.unpack_from("!HHH", frame, 16)
    if fragment & 0x3fff or ihl < 20 or total < ihl + 8 or len(frame) < 14 + total:
        return None
    start = 14 + ihl
    src, dst, length = struct.unpack_from("!HHH", frame, start)
    if length != total - ihl:
        return None
    return src, dst, frame[start + 8:start + length]


def _dhcp(data, mac):
    if (len(data) < 241 or data[1:3] != b"\x01\x06" or data[28:34] != mac
            or data[236:240] != b"\x63\x82\x53\x63"):
        return None
    options = {}
    pos = 240
    while pos < len(data):
        option = data[pos]
        pos += 1
        if option == 255:
            break
        if option == 0:
            continue
        if pos == len(data) or pos + 1 + data[pos] > len(data):
            raise ValueError("truncated DHCP option for guest")
        size = data[pos]
        if option in (53, 67):
            if option in options:
                raise ValueError("duplicate DHCP boot evidence")
            options[option] = data[pos + 1:pos + 1 + size]
        pos += 1 + size
    else:
        raise ValueError("missing DHCP end option for guest")
    names = {value.rstrip(b"\0").removeprefix(b"/") for value in
             (data[108:236], options.get(67, b"")) if value.rstrip(b"\0")}
    return data[4:8], options.get(53), names


def _read_name(payload):
    if payload[:2] != b"\x00\x01" or not payload.endswith(b"\0"):
        return None
    parts = payload[2:-1].split(b"\0")
    if len(parts) < 2 or len(parts) % 2 or parts[1].lower() != b"octet" or not all(parts):
        return None
    return parts[0].removeprefix(b"/")


def verify_pxe(pcap: Path, required_files: tuple[str, ...], *, guest_mac: str = DEFAULT_GUEST_MAC) -> dict:
    """Verify guest DHCP discover/request/reply and RRQs, without attesting TFTP contents."""
    mac = mac_bytes(guest_mac)
    if not required_files or len(set(required_files)) != len(required_files):
        raise ValueError("expected a nonempty set of unique TFTP filenames")
    filenames = {name.encode("ascii"): name for name in ("boot.ipxe", *required_files)}
    sessions = {}
    ack = None
    requests = {}
    digest = hashlib.sha256()
    packets = 0
    with Path(pcap).open("rb") as stream:
        for packets, frame in enumerate(_frames(stream, digest), 1):
            udp = _udp(frame)
            if udp is None:
                continue
            src, dst, payload = udp
            if (src, dst) in ((68, 67), (67, 68)):
                client = src == 68
                if ((client and frame[6:12] != mac)
                        or (not client and (frame[:6] not in (mac, BROADCAST) or frame[6:12] == mac))
                        or payload[:1] != (b"\x01" if client else b"\x02")):
                    continue
                record = _dhcp(payload, mac)
                if record is None:
                    continue
                xid, kind, names = record
                if client and kind == b"\x01":
                    sessions.setdefault(xid, {"discover": packets})
                session = sessions.get(xid)
                if session is None:
                    continue
                if not client and kind == b"\x02" and names == {b"boot.ipxe"}:
                    session["offer"] = packets
                    session["offer_origin"] = (frame[6:12], frame[26:30])
                if client and kind == b"\x03":
                    session["request"] = packets
                if (not client and kind == b"\x05" and "request" in session
                        and (names == {b"boot.ipxe"} or
                             (not names and session.get("offer_origin") == (frame[6:12], frame[26:30])))):
                    if ack is None or not requests:
                        server = payload[20:24] if any(payload[20:24]) else frame[26:30]
                        events = {key: session[key] for key in ("discover", "offer", "request") if key in session}
                        ack = (xid, {**events, "ack": packets}, payload[16:20], server)
            elif dst == 69 and frame[6:12] == mac and ack is not None:
                if (frame[26:30], frame[30:34]) != ack[2:]:
                    continue
                name = filenames.get(_read_name(payload))
                if name and (name == "boot.ipxe" or "boot.ipxe" in requests):
                    requests.setdefault(name, packets)
    if ack is None:
        raise ValueError("missing guest DHCP discover, request or matching bootfile reply")
    missing = [name for name in filenames.values() if name not in requests]
    if missing:
        raise ValueError("missing guest TFTP read request: " + ", ".join(missing))
    return {"guest_mac": mac.hex(":"), "dhcp": {"transaction_id": ack[0].hex(), "bootfile": "boot.ipxe",
            **ack[1]}, "tftp_rrqs": requests, "packets": packets, "pcap_sha256": digest.hexdigest()}
