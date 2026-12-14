"""Replay an owned-QEMU process interruption after an acknowledged, unapproved proposal."""
import json
from pathlib import Path
import re
from uuid import uuid4

from . import framework_room as room

PENDING_PREFIXES = {
    "text": "승인 대기 중인 별자리 지도를 접어 두기",
    "source": "아직 승인하지 않은 관측 메모",
}
RECOVERY_COMMANDS = ("chesi status", "chesi cancel", "chesi recall", "exit")
CUT_METHOD = "Popen.kill"


def make_unapproved():
    return {key: prefix + " · " + uuid4().hex for key, prefix in PENDING_PREFIXES.items()}


def check_unapproved(fixture, proposal):
    room.validate_fixture(fixture)
    room.require(isinstance(proposal, dict) and proposal.keys() == PENDING_PREFIXES.keys() and
                 all(isinstance(proposal[key], str) and re.fullmatch(re.escape(prefix + " · ") + "[0-9a-f]{32}", proposal[key])
                     for key, prefix in PENDING_PREFIXES.items()), "invalid unapproved fixture")
    sentinels = [v[-32:] for v in [*fixture.values(), *proposal.values()]]
    room.require(len(sentinels) == len(set(sentinels)), "pending and approved sentinels must be independent")


def commands(fixture, phase, unapproved):
    check_unapproved(fixture, unapproved)
    if phase == 2:
        return RECOVERY_COMMANDS
    room.require(phase == 1, "invalid power-cut phase")
    encoded = json.dumps({k: unapproved[k] for k in ("text", "source")}, ensure_ascii=False, separators=(",", ":"))
    return (*room.commands(fixture, 1)[:-1], "chesi task " + encoded)


def check_answer(fixture, phase, slot, rows, ids, unapproved):
    expected = commands(fixture, phase, unapproved)
    room.require(type(slot) is int and 0 <= slot < len(expected), "invalid command slot")
    if phase == 1 and slot < len(expected) - 1:
        return room.check_answer(fixture, 1, slot, rows, ids)
    if phase == 2 and slot != 1:
        return room.check_answer(fixture, 2, slot if slot == 0 else slot - 1, rows, ids)
    room.require(len(rows) == 1 and rows[0].startswith("CHESI_ROOM "), "missing single owner-command response")
    record = room.unique_json(rows[0][len("CHESI_ROOM "):])
    if phase == 1:
        room.require(record == {"state":"approval-required","operation":"task","expected_revision":2,"proposal":unapproved}
                     and type(record["expected_revision"]) is int, "distinct unapproved task was not staged at revision 2")
    else:
        room.require(record == {"state":"error","error":"nothing-to-approve"}, "the abandoned proposal survived the power cut")


def artifact(folder, name, limit=1024 * 1024):
    path = folder / name
    room.require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit, "invalid evidence file " + name)
    return path.read_bytes()


def record(folder, name):
    return room.unique_json(artifact(folder, name).decode("utf-8"))


def is_hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def image_inputs(root):
    from verify_console import TASK_SOURCES

    disk = record(root, "volume.json")
    room.require(disk["schema"] == "aios-room-volume-v1" and disk["size_bytes"] == 32 * 1024**2 and
                 disk["serial"] == disk["label"] == room.MEDIA_SERIAL and room.canonical_uuid(disk["fs_uuid"]) and
                 is_hash(disk["initial_sha256"]), "unexpected managed volume")
    manifest_data = artifact(root, "framework-input.json")
    iso_data = artifact(root, "iso-input.json")
    manifest = room.unique_json(manifest_data.decode())
    iso = room.unique_json(iso_data.decode())
    pins = {"framework.json":room.sha(manifest_data), "iso_sidecar":room.sha(iso_data), "iso":iso["iso_sha256"],
            "vmlinuz":manifest["kernel_sha256"], "initramfs.cpio.gz":manifest["initramfs_sha256"]}
    room.require(manifest["schema"] == "aios-hosted-framework-v1" and type(manifest["schema_version"]) is int and
                 manifest["schema_version"] == 1 and manifest["profile"] == "room-volume-v1" and
                 set(manifest["room_source_sha256"]) == room.ROOM_FILES and set(manifest["source_sha256"]) == set(TASK_SOURCES)
                 and all(is_hash(digest) for digest in (*pins.values(), *manifest["room_source_sha256"].values(),
                                                     *manifest["source_sha256"].values()))
                 and iso["framework_manifest_sha256"] == pins["framework.json"] and
                 all(iso[k] == manifest[k] for k in ("kernel_sha256","initramfs_sha256")), "unbound BIOS image")
    return disk, manifest, pins


def check_launch(launch, manifest, fs_uuid, pins):
    argv = launch["argv"]
    expected = [argv[0], "-machine", "q35", "-accel", "tcg", "-m", "512M", "-smp", "2", "-nodefaults", "-display", "none",
                "-monitor", "none", "-nic", "none", "-serial", "stdio", "-no-reboot", "-device", "qemu-xhci",
                "-boot", "d", "-cdrom", launch["iso"], *room.volume_args(launch["room_volume"])]
    room.require(argv == expected and isinstance(argv[0], str) and argv[0] and
                 re.split(r"[/\\]", launch["room_volume"])[-1] == "room.raw" and
                 launch["volume_fs_uuid"] == fs_uuid and launch["sha256"] == pins and is_hash(launch["qemu_sha256"]) and
                 all(launch[k] == manifest[k] for k in ("source_sha256", "room_source_sha256")), "unexpected QEMU launch")


def superblock(sub, when, media, disk):
    import struct
    from uuid import UUID

    filename = f"superblock-{when}.bin"
    block = artifact(sub, filename, 1024)
    room.require(len(block) == 1024, "incomplete ext4 superblock")
    magic, = struct.unpack_from("<H", block, 56)
    compat, flags = struct.unpack_from("<II", block, 92)
    blocks, = struct.unpack_from("<I", block, 4)
    shift, = struct.unpack_from("<I", block, 24)
    fs_uuid = str(UUID(bytes=block[104:120]))
    dirty = bool(flags & 4)
    room.require(magic == 0xef53 and compat & 4 and flags & 0x40 and shift <= 6 and blocks * (1024 << shift) == disk["size_bytes"]
                 and fs_uuid == disk["fs_uuid"] and block[120:136].rstrip(b"\0") == room.MEDIA_SERIAL.encode(),
                 "invalid ext4 journal, filesystem size or identity")
    observed = {"file":filename,"sha256":room.sha(block),"fs_uuid":fs_uuid,"label":room.MEDIA_SERIAL,
                "feature_incompat":flags,"needs_recovery":dirty}
    reported = media["ext4_" + when]
    room.require(type(reported.get("needs_recovery")) is bool and type(reported.get("feature_incompat")) is int and
                 all(reported.get(k) == v for k,v in observed.items()), "ext4 observation differs from superblock bytes")
    return block, dirty


def check_process(proc, phase, prior_end):
    ok_time = all(type(proc[k]) is int and proc[k] > 0 for k in ("pid","started_ns","finished_ns"))
    room.require(ok_time and proc["started_ns"] < proc["finished_ns"] and
                 (prior_end is None or proc["started_ns"] > prior_end), "overlapping or unordered QEMU processes")
    status = proc["process_exit_code"]
    expected_cut = phase == 1
    room.require(proc["runner_error"] is None and proc["host_killed"] is expected_cut and type(status) is int and
                 (status in (1,-9) if expected_cut else status == 0), "incorrect QEMU termination disposition")


def check_cut(proc, cut, serial):
    room.require(cut["method"] == CUT_METHOD and cut["poll_before"] is None and
                 type(cut["pid"]) is int and cut["pid"] == proc["pid"] and
                 type(cut["process_exit_code"]) is int and cut["process_exit_code"] == proc["process_exit_code"] and
                 all(type(cut[k]) is int for k in ("prompt_ns","kill_requested_ns","exited_ns","serial_bytes_at_prompt")) and
                 proc["started_ns"] < cut["prompt_ns"] <= cut["kill_requested_ns"] <= cut["exited_ns"] <= proc["finished_ns"]
                 and cut["serial_bytes_at_prompt"] == len(serial) and serial.endswith(b"\naios> "),
                 "missing owned process kill at the final live prompt")


def replay_serial(raw, fixture, phase, unapproved, ids, fs_uuid, check_serial):
    text = raw.decode("utf-8", "strict").replace("\r", "")
    rows = text.split("\n")
    room.require([r for r in rows if r.startswith("AIOS_FRAMEWORK_START")] == [room.START] and
                 not any(r.startswith("AIOS_ROOM_VOLUME_ERROR") for r in rows),
                 "unexpected guest entry or volume error")
    boot_id = room.mounted_boot_id(rows, fs_uuid)
    if phase == 1:
        bad_line = re.compile(r"^(?:\[\s*\d+\.\d+\]\s*)?(?:Kernel panic\b|BUG:|Oops:|Traceback \(most recent call last\):"
                              r"|AIOS session (?:failed:|closed\.)|AIOS_FRAMEWORK_(?:EXIT|ERROR|FAIL)|AIOS_ROOM_VOLUME_UNMOUNTED"
                              r"|reboot: (?:Power down|Restarting system)|EXT4-fs \([^)]+\): unmounting filesystem)")
        room.require(not any(bad_line.match(row) for row in rows) and raw.endswith(b"\naios> "),
                     "first guest exited, unmounted or failed before the recorded interruption")
    else:
        check_serial(raw)
    chunks = re.split(r"(?m)^aios> ", text)
    expected = commands(fixture, phase, unapproved)
    room.require(len(chunks) == len(expected) + (2 if phase == 1 else 1) and
                 (phase != 1 or chunks[-1] == "") and room.START in chunks[0].splitlines() and
                 re.search(r"(?m)^  Startup READY \| 2 CPUs \| RAM \d+\.\d{2} MiB$", chunks[0]),
                 "incomplete prompt/command sequence")
    unmount = f"{room.UNMOUNT} uuid={fs_uuid} boot_id={boot_id}"
    if phase == 2:
        room.require([r for r in rows if r.startswith(room.UNMOUNT)] == [unmount] and
                     rows.index(unmount) < rows.index(room.EXIT), "second guest did not unmount the recovered volume")
        room.require(all(value not in text for value in unapproved.values()), "unapproved proposal leaked into recovery")
    observed = []
    for slot, (command, chunk) in enumerate(zip(expected, chunks[1:])):
        echo, newline, response = chunk.partition("\n")
        room.require(newline and echo == command, "unexpected guest input or supplied recovery fact")
        if command == "exit":
            response = response.split("\n" + room.EXIT + "\n", 1)[0]
        answer = response.rstrip("\n").split("\n")
        validated = room.closed_rows(answer, unmount) if command == "exit" else answer
        check_answer(fixture, phase, slot, validated, ids, unapproved)
        observed.append({"command":command,"response":answer})
    pre_mount = chunks[0].split(room.MOUNT + " uuid=", 1)[0]
    confirmation = re.search(r"(?m)^(?:\[\s*\d+\.\d+\]\s*)?EXT4-fs \(vda\): recovery complete[.]?$", pre_mount)
    return boot_id, observed, bool(confirmation)


def verify(folder, check_serial):
    """Replay the cut and subsequent recovery without reading or changing the owner's live volume."""
    root = Path(folder)
    fixture = record(root, "fixture.json")
    proposal = record(root, "unapproved.json")
    check_unapproved(fixture, proposal)
    disk, manifest, pins = image_inputs(root)
    ids, boots, pids = {}, [], []
    previous_disk = disk["initial_sha256"]
    prior_end = first_launch = cut_block = None
    integrity = {}
    for phase in (1,2):
        sub = root / f"boot-{phase}"
        room.require(sub.is_dir() and not sub.is_symlink(), "invalid boot evidence directory")
        serial = artifact(sub, "serial.log", 32 * 1024**2)
        proc, launch, media = (record(sub, file) for file in ("process.json","launch.json","media.json"))
        if phase == 2 and (proc["host_killed"] or proc["process_exit_code"] != 0):
            for row in serial.splitlines():
                if row.startswith(b"CHESI_ROOM "):
                    reply = room.unique_json(row[len(b"CHESI_ROOM "):].decode("utf-8"))
                    if isinstance(reply, dict) and reply.get("state") == "error" and reply.get("error") != "nothing-to-approve":
                        error = reply.get("error")
                        if isinstance(error, str) and re.fullmatch(r"[a-z][a-z0-9-]{1,79}", error):
                            raise ValueError(f"second QEMU failed recovery ({error})")
        check_process(proc, phase, prior_end)
        check_launch(launch, manifest, disk["fs_uuid"], pins)
        room.require(is_hash(media["after"]) and media["before"] == previous_disk and media["after"] != media["before"],
                     "broken raw disk hash chain")
        before, initially_dirty = superblock(sub, "before", media, disk)
        after, finally_dirty = superblock(sub, "after", media, disk)
        room.require(initially_dirty is (phase == 2) and finally_dirty is (phase == 1),
                     "disk does not show clean -> recovery required -> clean")
        boot_id, exchanges, recovery_named = replay_serial(serial, fixture, phase, proposal, ids, disk["fs_uuid"], check_serial)
        room.require(exchanges == record(sub, "exchanges.json"), "host and guest command receipts disagree")
        boots.append(boot_id)
        pids.append(proc["pid"])
        evidence = {file:room.sha(artifact(sub,file)) for file in ("process.json","launch.json","media.json","exchanges.json")}
        evidence["serial.log"] = room.sha(serial)
        evidence["superblock-before.bin"] = room.sha(before)
        evidence["superblock-after.bin"] = room.sha(after)
        if phase == 1:
            cut = record(sub, "cut.json")
            check_cut(proc, cut, serial)
            capture = artifact(sub, "cut-room.raw", disk["size_bytes"])
            cut_sha = room.sha(capture)
            room.require(len(capture) == disk["size_bytes"] and capture[1024:2048] == after and cut_sha == media["after"] and
                         media["cut_image"] == {"file":"cut-room.raw","bytes":len(capture),"sha256":cut_sha},
                         "interrupted raw disk copy differs from the post-kill medium")
            evidence.update({"cut.json":room.sha(artifact(sub,"cut.json")),"cut-room.raw":cut_sha})
            first_launch, cut_block = launch, after
        else:
            room.require(launch == first_launch and before == cut_block and not (sub / "cut.json").exists(),
                         "recovery did not start from the interrupted QEMU/disk configuration")
        previous_disk, prior_end = media["after"], proc["finished_ns"]
        integrity[sub.name] = evidence
    room.require(boots[0] != boots[1] and pids[0] != pids[1], "recovery reused the old Linux boot or QEMU process")
    integrity["inputs"] = {key:room.sha(artifact(root,key)) for key in
                           ("fixture.json","unapproved.json","volume.json","framework-input.json","iso-input.json")}
    return {"outcome":"PASS","mode":"room-power-cut","fs_uuid":disk["fs_uuid"],**ids,"qemu_pids":pids,"boot_ids":boots,
            "restored_revision":2,"pending_proposal_after_reboot":False,"initial_sha256":disk["initial_sha256"],
            "cut_sha256":cut_sha,"final_sha256":previous_disk,"needs_recovery":[False,True,True,False],
            "kernel_reported_ext4_recovery":recovery_named,"recovery_input":list(RECOVERY_COMMANDS),"evidence_sha256":integrity}
