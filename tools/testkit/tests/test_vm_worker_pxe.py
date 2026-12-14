import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path

from lib.vm_worker_pxe import verify_pxe


MAC = bytes.fromhex("525400123456")
ROUTER = bytes.fromhex("52550a000202")
IP = bytes([10, 0, 2, 15])
SERVER = bytes([10, 0, 2, 2])
FILES = ("boot.ipxe", "vmlinuz", "initrd.gz")


def frame(src, dst, payload, *, mac=MAC, peer=SERVER):
    reply = src == 67
    ethernet = (mac + ROUTER if reply else ROUTER + mac) + b"\x08\x00"
    length = len(payload) + 8
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + length, 0, 0, 64, 17, 0,
                     SERVER if reply else IP, IP if reply else peer)
    return ethernet + ip + struct.pack("!HHHH", src, dst, length, 0) + payload


def dhcp(kind, *, xid=b"test", filename=b"", option=b"", mac=MAC):
    response = kind in (2, 5)
    packet = bytearray(240)
    packet[:3] = bytes([2 if response else 1, 1, 6])
    packet[4:8], packet[28:34] = xid, mac
    if response:
        packet[16:20], packet[20:24] = IP, SERVER
    packet[108:108 + len(filename)] = filename
    packet[236:] = b"\x63\x82\x53\x63\x35\x01" + bytes([kind])
    if option:
        packet.extend(bytes([67, len(option)]) + option)
    packet.append(255)
    return frame(67 if response else 68, 68 if response else 67, packet, mac=mac)


def rrq(name, **kw):
    return frame(2001, 69, b"\x00\x01" + name.encode() + b"\x00octet\x00blksize\x001420\x00", **kw)


def dump(frames, endian="<"):
    header = struct.pack(endian + "IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1)
    return header + b"".join(struct.pack(endian + "IIII", 1, 0, len(f), len(f)) + f for f in frames)


class WorkerPxeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pcap = Path(tmp.name) / "wire.pcap"
        self.start = [dhcp(1), dhcp(2, filename=b"boot.ipxe"), dhcp(3), dhcp(5)]
        self.files = [rrq(name) for name in FILES]

    def test_bound_exchange_in_both_byte_orders(self):
        for endian in ("<", ">"):
            raw = dump(self.start + [rrq("/boot.ipxe"), *self.files[1:]], endian)
            self.pcap.write_bytes(raw)
            result = verify_pxe(self.pcap, FILES)
            self.assertEqual(json.loads(json.dumps(result)), result)
            self.assertEqual(result["pcap_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(result["tftp_rrqs"], dict(zip(FILES, (5, 6, 7))))
            self.assertEqual(result["dhcp"]["offer"], 2)

    def test_filename_delivered_on_ack_option(self):
        self.pcap.write_bytes(dump([dhcp(1), dhcp(3), dhcp(5, option=b"boot.ipxe")] + self.files))
        self.assertEqual(verify_pxe(self.pcap, FILES)["dhcp"]["ack"], 3)

    def test_second_guest_cannot_use_the_first_guests_packets(self):
        second = bytes.fromhex("5254001234ab")
        start = [dhcp(1, mac=second), dhcp(3, mac=second), dhcp(5, option=b"boot.ipxe", mac=second)]
        files = [rrq(name, mac=second) for name in FILES]
        self.pcap.write_bytes(dump(start + files))
        result = verify_pxe(self.pcap, FILES, guest_mac=second.hex(":").upper())
        self.assertEqual(result["guest_mac"], second.hex(":"))
        with self.assertRaises(ValueError):
            verify_pxe(self.pcap, FILES)

        self.pcap.write_bytes(dump(self.start + self.files + start + files[:-1]))
        self.assertEqual(verify_pxe(self.pcap, FILES)["guest_mac"], MAC.hex(":"))
        with self.assertRaisesRegex(ValueError, "initrd.gz"):
            verify_pxe(self.pcap, FILES, guest_mac=second.hex(":"))

    def test_missing_misattributed_and_out_of_order_evidence(self):
        cases = [
            self.start[1:] + self.files,
            self.start[:2] + self.start[3:] + self.files,
            self.start[:3] + [dhcp(5, xid=b"else")] + self.files,
            self.start[:3] + [dhcp(5, filename=b"wrong", option=b"boot.ipxe")] + self.files,
            self.start[:3] + [self.start[3][:6] + b"\x52\x54\x4c\x03\x07\x90" + self.start[3][12:]] + self.files,
            self.start[:3] + [self.start[3][:6] + MAC + self.start[3][12:]] + self.files,
            self.start + self.files[:2],
            self.files + self.start,
            self.start + [self.files[1], self.files[0], self.files[2]],
            self.start + self.files[:2] + [rrq("initrd.gz", mac=ROUTER)],
            self.start + self.files[:2] + [rrq("initrd.gz", peer=IP)],
        ]
        for index, frames in enumerate(cases):
            with self.subTest(index=index):
                self.pcap.write_bytes(dump(frames))
                with self.assertRaises(ValueError):
                    verify_pxe(self.pcap, FILES)

    def test_truncated_trailing_frame_and_non_pcap_reject(self):
        good = dump(self.start + self.files)
        for raw in (b"", good + b"\x00", good[:-1]):
            self.pcap.write_bytes(raw)
            with self.assertRaises(ValueError):
                verify_pxe(self.pcap, FILES)
