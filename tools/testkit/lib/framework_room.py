"""Replay the synthetic two-boot Room experiment from raw guest serial and host launches."""
import hashlib
import json
from pathlib import Path
import re
from uuid import UUID, uuid4

ROOM_FILES = {"aios_console/room_console.py", "aios_room/__init__.py", "aios_room/store.py"}
START = "AIOS_FRAMEWORK_START uid=1000 gid=1000"
EXIT = "AIOS_FRAMEWORK_EXIT code=0"
MEDIA_SERIAL = "AIOS_ROOM_DATA"
MOUNT = "AIOS_ROOM_VOLUME_MOUNTED"
UNMOUNT = "AIOS_ROOM_VOLUME_UNMOUNTED"
KOREAN_FIELDS = {
    "name": "별솔 체시",
    "reason": "다음 부팅에서도 이 방의 약속을 기억하려고",
    "identity_source": "소유자가 직접 남긴 이름 쪽지",
    "task": "창가에서 본 별을 수첩에 그리기",
    "task_source": "소유자가 승인한 관찰 계획",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(folder, name):
    return json.loads((folder / name).read_bytes())


def unique_json(line):
    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), "duplicate room JSON field")
        return result
    return json.loads(line, object_pairs_hook=pairs)


def canonical_uuid(value):
    try:
        return str(UUID(value)) == value and UUID(value).int != 0
    except (AttributeError, ValueError, TypeError):
        return False


def make_fixture():
    # Independent random values make accidental matches to previous runs conspicuous.
    return {key: prefix + " · " + uuid4().hex for key, prefix in KOREAN_FIELDS.items()}


def validate_fixture(fixture):
    require(isinstance(fixture, dict) and set(fixture) == set(KOREAN_FIELDS)
            and all(isinstance(value, str) for value in fixture.values()), "invalid synthetic room fixture")
    legacy = all(re.fullmatch(key + r"-[0-9a-f]{32}", value) for key, value in fixture.items())
    korean = all(re.fullmatch(re.escape(KOREAN_FIELDS[key] + " · ") + r"[0-9a-f]{32}", value)
                 for key, value in fixture.items())
    require(legacy or (korean and len({value[-32:] for value in fixture.values()}) == len(fixture)),
            "invalid synthetic room fixture")


def commands(fixture, phase):
    if phase == 2:
        return ("chesi status", "chesi recall", "exit")
    require(phase == 1, "invalid room proof phase")
    identity = {"name": fixture["name"], "reason": fixture["reason"], "source": fixture["identity_source"]}
    task = {"text": fixture["task"], "source": fixture["task_source"]}
    return ("chesi status", "chesi remember " + json.dumps(identity, separators=(",", ":"), ensure_ascii=False),
            "chesi recall", "chesi approve", "chesi task " + json.dumps(task, separators=(",", ":"), ensure_ascii=False),
            "chesi recall", "chesi approve", "chesi recall", "exit")


def check_answer(fixture, phase, slot, rows, ids):
    if slot == len(commands(fixture, phase)) - 1:
        require(rows == ["AIOS session closed."], "room proof did not close the console")
        return
    require(len(rows) == 1 and rows[0].startswith("CHESI_ROOM "), "missing single guest room record")
    record = unique_json(rows[0][len("CHESI_ROOM "):])
    empty = {"state": "empty", "revision": 0, "room_id": None, "persona_id": None}
    if phase == 1 and slot == 0:
        expected = empty
    elif phase == 1 and slot in (1, 4):
        expected = {"state": "approval-required", "operation": "remember" if slot == 1 else "task",
                    "expected_revision": 0 if slot == 1 else 1,
                    "proposal": json.loads(commands(fixture, phase)[slot].split(" ", 2)[2])}
    elif phase == 1 and slot == 2:
        expected = {**empty, "identity": None, "next_task": None}
    else:
        if not ids:
            ids.update({k: record.get(k) for k in ("room_id", "persona_id")})
            require(all(canonical_uuid(v) for v in ids.values()) and ids["room_id"] != ids["persona_id"],
                    "invalid stable room/persona UUIDs")
        if phase == 1 and slot in (3, 6):
            expected = {"state": "saved", **ids, "operation": "remember" if slot == 3 else "task",
                        "revision": 1 if slot == 3 else 2}
        else:
            revision = 1 if phase == 1 and slot == 5 else 2
            expected = {"state": "ready", "revision": revision, **ids}
            if not (phase == 2 and slot == 0):
                expected.update(schema_version=1, identity={"name": fixture["name"], "reason": fixture["reason"],
                                "source": fixture["identity_source"]}, next_task=None if revision == 1 else
                                {"text": fixture["task"], "source": fixture["task_source"]})
    require(type(record) is dict and type(record.get("revision", record.get("expected_revision"))) is int
            and record == expected, f"unexpected room reply in boot {phase} at command {slot + 1}: {record}")


def mounted_boot_id(raw_lines, fs_uuid):
    mounts = [row for row in raw_lines if row.startswith(MOUNT)]
    require(canonical_uuid(fs_uuid) and len(mounts) == 1, "missing or duplicate room mount")
    found = re.fullmatch(MOUNT + " uuid=" + re.escape(fs_uuid) + r" boot_id=([0-9a-f-]{36}) path=/mnt/aios-room/room", mounts[0])
    require(found and canonical_uuid(found[1]) and raw_lines.index(mounts[0]) < raw_lines.index(START),
            "wrong volume or Linux boot identity/order")
    return found[1]


def closed_rows(rows, unmount):
    require(rows and rows[0] == "AIOS session closed." and rows.count(unmount) == 1 and
            all(r == unmount or re.fullmatch(r"\[\s*\d+\.\d+\] EXT4-fs \([^)]+\): unmounting filesystem .*", r)
                for r in rows[1:]), "guest did not unmount the expected room after closing the console")
    return rows[:1]


def volume_args(raw):
    # Double commas are QEMU's escaping convention in a -drive option.
    return ["-drive", "file=" + str(raw).replace(",", ",,") + ",format=raw,if=none,id=room",
            "-device", "virtio-blk-pci,drive=room,serial=" + MEDIA_SERIAL]


def verify(folder, check_serial):
    folder = Path(folder)
    fixture = read(folder, "fixture.json")
    validate_fixture(fixture)
    disk = read(folder, "volume.json")
    manifest_bytes = (folder / "framework-input.json").read_bytes()
    sidecar_bytes = (folder / "iso-input.json").read_bytes()
    manifest, sidecar = json.loads(manifest_bytes), json.loads(sidecar_bytes)
    require(manifest.get("profile") == "room-volume-v1" and manifest.get("schema") == "aios-hosted-framework-v1"
            and type(manifest.get("schema_version")) is int and manifest["schema_version"] == 1, "wrong image profile")
    pins = {"framework.json": sha(manifest_bytes), "iso_sidecar": sha(sidecar_bytes), "iso": sidecar["iso_sha256"],
            "initramfs.cpio.gz": manifest["initramfs_sha256"], "vmlinuz": manifest["kernel_sha256"]}
    require(sidecar["framework_manifest_sha256"] == pins["framework.json"] and
            all(sidecar[k] == manifest[k] for k in ("kernel_sha256", "initramfs_sha256")), "ISO sidecar/input mismatch")
    fs_uuid = disk["fs_uuid"]
    require(disk["serial"] == disk["label"] == MEDIA_SERIAL and disk["schema"] == "aios-room-volume-v1"
            and disk["size_bytes"] == 33554432 and canonical_uuid(fs_uuid), "invalid managed volume evidence")
    require(re.fullmatch(r"[a-f0-9]{64}", disk["initial_sha256"]), "missing initial volume digest")
    ids, boots, pids = {}, [], []
    previous_digest = disk["initial_sha256"]
    previous_end = None
    first_launch = None
    for phase in (1, 2):
        sub = folder / f"boot-{phase}"
        proc = read(sub, "process.json")
        require(proc["host_killed"] is False and proc["runner_error"] is None and proc["process_exit_code"] == 0
                and type(proc["pid"]) is int and proc["pid"] > 0, "unclean QEMU process")
        require(type(proc["started_ns"]) is int and type(proc["finished_ns"]) is int
                and proc["started_ns"] < proc["finished_ns"] and
                (previous_end is None or previous_end <= proc["started_ns"]), "overlapping or unordered cold boots")
        previous_end = proc["finished_ns"]
        pids.append(proc["pid"])
        launch = read(sub, "launch.json")
        argv = launch["argv"]
        expected_argv = [argv[0], "-machine", "q35", "-accel", "tcg", "-m", "512M", "-smp", "2",
                         "-nodefaults", "-display", "none", "-monitor", "none", "-nic", "none", "-serial", "stdio",
                         "-no-reboot", "-device", "qemu-xhci", "-boot", "d", "-cdrom", launch["iso"],
                         *volume_args(launch["room_volume"])]
        require(argv == expected_argv and launch["volume_fs_uuid"] == fs_uuid and launch["sha256"] == pins and
                launch["source_sha256"] == manifest["source_sha256"] and
                launch["room_source_sha256"] == manifest["room_source_sha256"] and
                set(launch["room_source_sha256"]) == ROOM_FILES and
                all(re.fullmatch(r"[a-f0-9]{64}", h) for h in [launch["qemu_sha256"], *launch["room_source_sha256"].values(),
                    *launch["source_sha256"].values(), *launch["sha256"].values()]) and
                set(launch["sha256"]) == {"framework.json", "vmlinuz", "initramfs.cpio.gz", "iso", "iso_sidecar"},
                "invalid pinned BIOS boot launch")
        if phase == 1:
            first_launch = launch
        else:
            require(launch == first_launch, "cold boots used different launch inputs")
        media = read(sub, "media.json")
        require(media["before"] == previous_digest and re.fullmatch(r"[0-9a-f]{64}", media["after"]),
                "broken managed disk hash continuity")
        if phase == 1:
            require(media["after"] != previous_digest, "first boot did not change the managed disk")
        previous_digest = media["after"]
        raw = (sub / "serial.log").read_bytes()
        check_serial(raw)
        text = raw.decode("utf-8", "strict").replace("\r", "")
        rows = text.split("\n")
        boot_id = mounted_boot_id(rows, fs_uuid)
        boots.append(boot_id)
        unmount = f"{UNMOUNT} uuid={fs_uuid} boot_id={boot_id}"
        require([row for row in rows if row.startswith(UNMOUNT)] == [unmount] and rows.index(unmount) < rows.index(EXIT)
                and not any(row.startswith("AIOS_ROOM_VOLUME_ERROR") for row in rows), "bad room unmount")
        chunks = re.split(r"(?m)^aios> ", text)
        expected = commands(fixture, phase)
        require(len(chunks) == len(expected) + 1 and START in chunks[0].splitlines() and
                re.search(r"(?m)^  Startup READY \| 2 CPUs \| RAM \d+\.\d{2} MiB$", chunks[0]), "wrong command count or console not ready")
        observed = []
        for slot, (command, window) in enumerate(zip(expected, chunks[1:])):
            echo, separator, reply = window.partition("\n")
            require(separator and echo == command, "unexpected guest input; recovery must not receive stored facts")
            if command == "exit":
                reply = reply.split("\n" + EXIT + "\n", 1)[0]
            answers = reply.rstrip("\n").split("\n")
            normalized = closed_rows(answers, unmount) if command == "exit" else answers
            check_answer(fixture, phase, slot, normalized, ids)
            observed.append({"command": echo, "response": answers})
        require(read(sub, "exchanges.json") == observed, "host exchange log differs from guest serial")
    require(boots[0] != boots[1] and pids[0] != pids[1], "cold boots reused a Linux boot ID or QEMU process ID")
    return {"outcome": "PASS", "fs_uuid": fs_uuid, **ids, "boot_ids": boots, "qemu_pids": pids,
            "restored_revision": 2, "readback_input": list(commands(fixture, 2)), "initial_sha256": disk["initial_sha256"],
            "final_sha256": previous_digest}
