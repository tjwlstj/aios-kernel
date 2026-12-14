"""Exercise abrupt owned-QEMU death against a recovered Room without launching a VM."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from uuid import UUID

if __package__:  # unittest discover -t tools/testkit imports tests as a package.
    from .test_framework_room import Evidence, boot, room
else:
    from test_framework_room import Evidence, boot, room
from lib import framework_powercut as cut


def write_disk_state(folder, filename, fs_uuid, dirty):
    data = bytearray(1024)
    struct.pack_into("<I", data, 4, 32768)
    struct.pack_into("<I", data, 24, 0)
    struct.pack_into("<H", data, 56, 0xef53)
    flags = 0x40 | (4 if dirty else 0)
    struct.pack_into("<II", data, 92, 4, flags)
    data[104:120] = UUID(fs_uuid).bytes
    data[120:136] = room.MEDIA_SERIAL.encode().ljust(16,b"\0")
    (folder / filename).write_bytes(data)
    return {"file":filename,"sha256":room.sha(data),"feature_incompat":flags,"needs_recovery":dirty,
            "fs_uuid":fs_uuid,"label":room.MEDIA_SERIAL}


def power_evidence(root):
    e = Evidence(root)
    fixture = room.read(root,"fixture.json")
    pending = cut.make_unapproved()
    boot.save(root / "unapproved.json", pending)
    first, second = root / "boot-1", root / "boot-2"
    submit = cut.commands(fixture,1,pending)[-1]
    staged = "CHESI_ROOM " + json.dumps({"state":"approval-required","operation":"task","expected_revision":2,
                                        "proposal":pending},ensure_ascii=False)
    serial = (first / "serial.log").read_bytes().split(b"aios> exit\r\n", 1)[0]
    serial += ("aios> " + submit + "\r\n" + staged + "\r\naios> ").encode()
    (first / "serial.log").write_bytes(serial)
    boot.save(first/"exchanges.json",room.read(first,"exchanges.json")[:-1]+[{"command":submit,"response":[staged]}])
    process = room.read(first,"process.json")
    process.update(host_killed=True,process_exit_code=-9)
    boot.save(first/"process.json",process)
    boot.save(first/"cut.json",{"pid":process["pid"],"method":"Popen.kill","poll_before":None,"process_exit_code":-9,
                                 "prompt_ns":12,"kill_requested_ns":13,"exited_ns":14,"serial_bytes_at_prompt":len(serial)})
    no_pending = 'CHESI_ROOM {"state":"error","error":"nothing-to-approve"}'
    exchanges = room.read(second,"exchanges.json")
    exchanges.insert(1,{"command":"chesi cancel","response":[no_pending]})
    boot.save(second/"exchanges.json",exchanges)
    raw = (second/"serial.log").read_bytes().replace(b"aios> chesi recall\r\n",
            ("aios> chesi cancel\r\n"+no_pending+"\r\naios> chesi recall\r\n").encode())
    (second/"serial.log").write_bytes(raw)
    previous = e.disk["initial_sha256"]
    for phase,sub in enumerate((first, second),1):
        before = write_disk_state(sub,"superblock-before.bin",e.fs,phase == 2)
        after = write_disk_state(sub,"superblock-after.bin",e.fs,phase == 1)
        media = {"before":previous,"ext4_before":before,"ext4_after":after}
        if phase == 1:
            disk = sub/"cut-room.raw"
            with disk.open("wb") as out:
                out.truncate(e.disk["size_bytes"])
                out.seek(1024)
                out.write((sub/"superblock-after.bin").read_bytes())
            previous = boot.digest(disk)
            media["cut_image"] = {"file":disk.name,"bytes":disk.stat().st_size,"sha256":previous}
        else:
            previous = "b"*64
        media["after"] = previous
        boot.save(sub/"media.json",media)
    return e


class PowerCutTest(unittest.TestCase):
    def test_replays_cut_and_refuses_manifest_only_fake_media(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            evidence = power_evidence(root)
            result = cut.verify(root,boot.check_serial)
            self.assertEqual(result["boot_ids"],evidence.boots)
            self.assertEqual(result["needs_recovery"],[False,True,True,False])
            self.assertEqual(result["recovery_input"],["chesi status","chesi cancel","chesi recall","exit"])
            disk = root/"boot-1/cut-room.raw"
            with disk.open("r+b") as stream:
                stream.seek(5000)
                stream.write(b"!")  # header and both retained superblock files still match
            with self.assertRaisesRegex(ValueError,"raw disk copy"):
                cut.verify(root,boot.check_serial)

    def test_clean_unmount_echo_missing_prompt_and_spurious_approval_fail(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            power_evidence(root)
            path = root/"boot-1/serial.log"
            before = path.read_bytes()
            for changed in (before[:-1], before.replace(b"AIOS_FRAMEWORK_START",
                            b"AIOS_FRAMEWORK_EXIT code=0\r\nAIOS_FRAMEWORK_START"),
                            before.replace(b"aios> chesi approve",b"aios> chesi recall",1),
                            before.replace(b"approval-required",b"saved"),
                            before.replace(b"AIOS_FRAMEWORK_START",b"AIOS_ROOM_VOLUME_UNMOUNTED\r\nAIOS_FRAMEWORK_START")):
                with self.subTest(first=changed[-50:]):
                    path.write_bytes(changed)
                    with self.assertRaises(ValueError):
                        cut.verify(root,boot.check_serial)
            path.write_bytes(before)
            path = root/"boot-2/serial.log"
            before = path.read_bytes()
            for changed in (before.replace(b"nothing-to-approve",b"cancelled"),before.replace(b"aios> chesi recall",b"aios> chesi task hi"),
                            before.replace(b'"revision": 2', b'"revision": 3')):
                path.write_bytes(changed)
                with self.assertRaises(ValueError):
                    cut.verify(root,boot.check_serial)

    def test_kill_must_target_recorded_live_process_after_acknowledgement(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            power_evidence(root)
            path = root/"boot-1/cut.json"
            receipt = room.read(path.parent,path.name)
            for field, value in (("pid",9999),("poll_before",0),("method","terminate"),("process_exit_code",0),
                                 ("serial_bytes_at_prompt",1),("prompt_ns",14),("exited_ns",16)):
                with self.subTest(field=field):
                    boot.save(path,{**receipt,field:value})
                    with self.assertRaisesRegex(ValueError,"owned process kill"):
                        cut.verify(root,boot.check_serial)
            boot.save(path,receipt)
            path = root / "boot-2/process.json"
            proc = room.read(path.parent,path.name)
            boot.save(path,{**proc,"started_ns":14})
            with self.assertRaisesRegex(ValueError,"overlapping"):
                cut.verify(root,boot.check_serial)

    def test_second_guest_storage_failure_cannot_count_as_recovery(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            power_evidence(root)
            sub = root / "boot-2"
            proc = room.read(sub,"process.json")
            boot.save(sub/"process.json",{**proc,"host_killed":True,"process_exit_code":1})
            log = (sub/"serial.log").read_bytes().split(b"aios> chesi status",1)[0]
            (sub/"serial.log").write_bytes(log + b'aios> chesi status\r\nCHESI_ROOM {"state":"error","error":"room-storage-unavailable"}\r\naios> ')
            with self.assertRaisesRegex(ValueError,"room-storage-unavailable"):
                cut.verify(root,boot.check_serial)

    def test_claimed_dirty_bit_must_match_raw_bytes_and_next_boot(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            power_evidence(root)
            sub=root/"boot-1"
            media=room.read(sub,"media.json")
            media["ext4_after"]["needs_recovery"]=False
            boot.save(sub/"media.json",media)
            with self.assertRaisesRegex(ValueError,"superblock bytes"):
                cut.verify(root,boot.check_serial)
            media["ext4_after"] = write_disk_state(sub,"superblock-after.bin",media["ext4_after"]["fs_uuid"],False)
            boot.save(sub/"media.json",media)
            with self.assertRaisesRegex(ValueError,"recovery required"):
                cut.verify(root,boot.check_serial)


if __name__ == "__main__":
    unittest.main()
