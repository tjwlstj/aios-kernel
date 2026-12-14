#!/usr/bin/env python3
"""Cold-boot the local Linux-hosted AIOS console on a diskless, offline QEMU."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/hosted"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from qemu_image_recovery import finish_owned_guest, start_owned_guest
from verify_console import TASK_SOURCES
from lib import framework_room as room

SMOKE = ("about", "status", "hardware cpu", "hardware memory",
         "service start", "service status", "service stop", "exit")
START = "AIOS_FRAMEWORK_START uid=1000 gid=1000"
EXIT = "AIOS_FRAMEWORK_EXIT code=0"
POWER = rb"(?m)^(?:\[\s*\d+\.\d+\]\s*)?reboot: Power down\r*\n"
PROMPT = rb"(?m)^aios> "
FATAL = re.compile(r"(?im)^(?:\[\s*\d+\.\d+\]\s*)?(?:Kernel panic\b|Oops:|BUG:|"
                   r"Traceback \(most recent call last\):|AIOS session failed:|AIOS Console could not start:|"
                   r"AIOS Console artifact error:|AIOS_FRAMEWORK_(?:ERROR|FAIL)\b|"
                   r"qemu-system-[^:\n]+: (?:error:|terminating on signal))")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def check_inputs(image, iso, *, room_profile=False):
    manifest_path = image / "framework.json"
    manifest = json.loads(manifest_path.read_bytes())
    check(manifest.get("schema") == "aios-hosted-framework-v1" and
          type(manifest.get("schema_version")) is int and manifest["schema_version"] == 1,
          "unknown framework image schema")
    hashes = {"framework.json": digest(manifest_path)}
    for filename, key in (("vmlinuz", "kernel_sha256"), ("initramfs.cpio.gz", "initramfs_sha256")):
        hashes[filename] = digest(image / filename)
        check(hashes[filename] == manifest[key], f"image hash mismatch: {filename}")
    sources = manifest["source_sha256"]
    check(isinstance(sources, dict) and set(sources) == set(TASK_SOURCES), "framework source set mismatch")
    for name in TASK_SOURCES:
        check(digest(ROOT / "hosted/linux" / name) == sources[name], f"current source hash mismatch: {name}")
    if room_profile:
        check(manifest.get("profile") == "room-volume-v1", "a room-volume-v1 image is required")
        extras = manifest.get("room_source_sha256", {})
        check(set(extras) == room.ROOM_FILES and all(digest(ROOT / "hosted/linux" / name) == extras[name]
              for name in room.ROOM_FILES), "room console source mismatch")
    else:
        check("profile" not in manifest, "volume profile requires an explicit managed volume or refusal test")
    if iso:
        sidecar = Path(str(iso) + ".json")
        record = json.loads(sidecar.read_bytes())
        hashes["iso"] = digest(iso)
        hashes["iso_sidecar"] = digest(sidecar)
        check(record.get("iso_sha256") == hashes["iso"] and
              record.get("framework_manifest_sha256") == hashes["framework.json"] and all(
            record.get(key) == manifest[key] for key in ("kernel_sha256", "initramfs_sha256")),
            "ISO or its recorded boot inputs differ")
    return hashes, sources


def qemu_argv(qemu, image, iso):
    args = [str(qemu), "-machine", "q35", "-accel", "tcg", "-m", "512M", "-smp", "2",
            "-nodefaults", "-display", "none", "-monitor", "none", "-nic", "none",
            "-serial", "stdio", "-no-reboot", "-device", "qemu-xhci"]
    if iso:
        return args + ["-boot", "d", "-cdrom", str(iso)]
    return args + ["-kernel", str(image / "vmlinuz"), "-initrd", str(image / "initramfs.cpio.gz"),
                   "-append", "console=ttyS0,115200 rdinit=/init loglevel=6 panic=-1"]


def lines(data):
    return data.decode("utf-8", "replace").replace("\r", "").split("\n")


def read_window(guest, marker, timeout):
    match, base = guest.wait(marker, timeout)
    return bytes(guest.transcript[base:base + match.start()])


def response_lines(data, command):
    rows = lines(data)
    check(rows and rows.pop(0) == command, "guest did not echo the issued command")
    while rows and rows[-1] == "":
        rows.pop()
    return rows


def smoke_answer(command, rows, state):
    if command == "about":
        check(rows == [
            "AIOS owns its management model: Room -> Cell -> Node -> NodeBit.",
            "This console uses the Linux kernel and its drivers through userspace interfaces.",
            "The native AIOS kernel remains a separate implementation.",
            "Use backend to manage the separate model process; MAIN has its own lifecycle.",
            "Use agent and room for explicit hosted AI service bindings.",
            "Use cell to activate or deactivate Cell 1's management state.",
            "Use resources for explicit MAIN/backend observation; Linux system pressure is unattributed.",
            "Kernel resource actions remain unsupported. Model answers are text only."],
            "incorrect about response")
    elif command == "status":
        check(rows == ["AIOS session: running; startup: READY; completed commands: 1",
                       "Hardware visibility: Linux guest/host view; snapshot taken at startup."],
              "session is not READY or status is out of order")
    elif command == "hardware cpu":
        check(len(rows) == 2 and rows[0] == "CPU [observed] - startup snapshot" and
              re.fullmatch(r"  Logical CPUs: 2; model: .+", rows[1]) and not rows[1].endswith("unavailable"),
              "unexpected guest CPU inventory")
    elif command == "hardware memory":
        check(len(rows) == 3 and rows[0] == "MEMORY [observed] - startup snapshot", "missing guest RAM")
        values = []
        for label, row in zip(("Linux usable RAM", "Available estimate"), rows[1:]):
            match = re.fullmatch(r"  " + label + r": (\d+\.\d{2}) MiB", row)
            check(match, "invalid guest RAM measure")
            values.append(float(match[1]))
        check(0 < values[1] <= values[0] <= 512, "guest RAM out of range")
    elif command.startswith("service "):
        expected = "STOPPED" if command == "service stop" else "RUNNING"
        check(len(rows) == 2 and re.fullmatch(
            r"  Observations: \d+; identity: source-only / UNBOUND\.", rows[1]), "service observation missing")
        match = re.fullmatch(r"AIOS console service: " + expected + r"; generation 1; instance ([0-9a-f]{8})", rows[0])
        check(match, "unexpected service lifecycle state")
        if command == "service start":
            state["service_instance"] = match[1]
        else:
            check(match[1] == state.get("service_instance"), "service instance changed")
    elif command == "exit":
        check(rows == ["AIOS session closed."], "guest did not close the console on exit")


def check_serial(raw):
    text = "\n".join(lines(raw))
    fatal = FATAL.search(text)
    check(not fatal, "fatal serial record: " + (fatal.group() if fatal else ""))
    start = re.findall(r"(?m)^AIOS_FRAMEWORK_START[^\n]*$", text)
    stop = re.findall(r"(?m)^AIOS_FRAMEWORK_EXIT[^\n]*$", text)
    check(start == [START] and stop == [EXIT], "missing, duplicate or invalid framework start/exit")
    powers = list(re.finditer(POWER, text.encode()))
    check(len(powers) == 1 and text.index(START) < text.index(EXIT) and
          text.encode().index(EXIT.encode()) < powers[0].start(), "invalid guest power-off sequence")
    after_exit = text.split("\n" + EXIT + "\n", 1)[1]
    check(not re.search(r"(?im)^(?:\[\s*\d+\.\d+\]\s*)?(?:error\b|failed\b|fatal\b|.*: (?:error|failed|fatal)\b)",
                        after_exit), "guest reported an error during shutdown")
    check(not text.encode()[powers[0].end():].strip(), "unexpected serial output after power down")


def drive(guest, interactive, events, *, fs_uuid=None, proof=None, unapproved=None):
    boot = read_window(guest, PROMPT, 120)
    boot_text = lines(boot)
    check(START in boot_text and any(re.fullmatch(r"  Startup READY \| 2 CPUs \| RAM \d+\.\d{2} MiB", row)
                                     for row in boot_text[boot_text.index(START) + 1:]),
          "guest did not reach the framework UID and READY prompt")
    if interactive:
        print("\n".join(boot_text), end="", flush=True)
    if fs_uuid:
        linux_boot = room.mounted_boot_id(boot_text, fs_uuid)
        unmount = f"{room.UNMOUNT} uuid={fs_uuid} boot_id={linux_boot}"
    if proof:
        fixture, phase, ids = proof
        if unapproved is None:
            commands = room.commands(fixture, phase)
        else:
            from lib import framework_powercut as powercut
            commands = powercut.commands(fixture, phase, unapproved)
    state = {}
    while True:
        if interactive:
            try:
                command = input("aios> ")
            except EOFError:
                command = "exit"
        elif proof:
            command = commands[len(events)]
        else:
            command = SMOKE[len(events)]
        check(len(command) <= 512 and not any(ord(ch) < 32 or ord(ch) == 127 for ch in command),
              "unsupported console input")
        leaving = command.strip().lower() == "exit"
        if not interactive:
            check(len(guest.transcript) == guest.cursor and guest.chunks.empty(),
                  "unsolicited serial bytes before the next command")
        event = {"command": command, "response": None}
        events.append(event)
        guest.send(command)
        marker = rb"(?m)^" + EXIT.encode() + rb"\r*\n" if leaving else PROMPT
        data = read_window(guest, marker, 60)
        received_ns = time.monotonic_ns()
        rows = response_lines(data, command)
        event["response"] = rows
        if interactive:
            print("\n".join(rows), flush=True)
        if leaving and fs_uuid:
            rows = room.closed_rows(rows, unmount)
        if unapproved is not None:
            powercut.check_answer(fixture, phase, len(events) - 1, rows, ids, unapproved)
            if phase == 1 and len(events) == len(commands):
                check(not leaving and len(guest.transcript) == guest.cursor and guest.chunks.empty(),
                      "power cut must follow the complete proposal and next idle prompt")
                return {"prompt_ns": received_ns, "serial_bytes_at_prompt": guest.cursor}
        elif proof:
            room.check_answer(fixture, phase, len(events) - 1, rows, ids)
        elif not interactive or leaving:
            smoke_answer("exit" if leaving else command, rows, state)
        if leaving:
            break
    read_window(guest, POWER, 45)
    guest.process.wait(timeout=20)


def cut_owned_guest(guest, vm, prompt):
    process = guest.process
    poll_before = process.poll()
    check(poll_before is None and process.pid == vm["pid"], "owned QEMU already exited before the power cut")
    cut = {**prompt, "pid": process.pid, "method": "Popen.kill", "poll_before": poll_before,
           "kill_requested_ns": time.monotonic_ns()}
    process.kill()
    vm["host_killed"] = True
    cut["process_exit_code"] = process.wait(timeout=15)
    cut["exited_ns"] = time.monotonic_ns()
    check(cut["process_exit_code"] != 0, "cut QEMU reported a normal exit")
    return cut


def observe_superblock(raw, path, fs_uuid):
    # Only called before launch or after the owned QEMU and its reader have stopped.
    from image_filesystem import superblock

    with raw.open("rb") as stream:
        stream.seek(1024)
        data = stream.read(1024)
    fields = superblock(data)
    check(data[120:136] == room.MEDIA_SERIAL.encode().ljust(16, b"\0") and fields["uuid"] == fs_uuid,
          "unexpected filesystem in power-cut observation")
    path.write_bytes(data)
    return {"file": path.name, "sha256": fields["superblock_sha256"], "fs_uuid": fs_uuid,
            "label": room.MEDIA_SERIAL, "feature_incompat": fields["s_feature_incompat"],
            "needs_recovery": fields["needs_recovery"]}


def check_missing(raw):
    text = "\n".join(lines(raw))
    rows = text.split("\n")
    errors = [r for r in rows if r.startswith("AIOS_ROOM_VOLUME_ERROR")]
    exits = [r for r in rows if r.startswith("AIOS_FRAMEWORK_EXIT")]
    powers = list(re.finditer(POWER, text.encode()))
    check(errors == ["AIOS_ROOM_VOLUME_ERROR reason=missing-device"] and len(exits) == 1 and
          re.fullmatch(r"AIOS_FRAMEWORK_EXIT code=[1-9][0-9]{0,2}", exits[0]) and
          int(exits[0].split("=")[1]) <= 255 and len(powers) == 1 and
          rows.index(errors[0]) < rows.index(exits[0]) and text.encode().index(exits[0].encode()) < powers[0].start()
          and not text.encode()[powers[0].end():].strip(), "guest did not cleanly refuse the missing room volume")
    check(not FATAL.search(text) and not any(r.startswith(("AIOS_FRAMEWORK_START", room.MOUNT, room.UNMOUNT,
          "aios> ", "  Startup READY", "CHESI_ROOM ")) for r in rows), "refusal entered the console or failed fatally")


def run(image, out, qemu, iso=None, interactive=False, *, volume=None, proof=None, expect_missing=False,
        unapproved=None):
    if volume:
        from framework_room_volume import create_private_directory
        create_private_directory(out)
    else:
        out.mkdir(parents=True, exist_ok=False)
    mode = "expected-missing-volume" if expect_missing else "room-proof" if proof else "interactive" if interactive else "smoke"
    power_cut = unapproved is not None and proof[1] == 1
    verdict = {"outcome": "FAIL", "mode": "room-power-cut" if unapproved is not None else mode}
    events = []
    vm = {"host_killed": False, "runner_error": None, "process_exit_code": None}
    guest = None
    cut = None
    try:
        hashes, sources = check_inputs(image, iso, room_profile=bool(volume) or expect_missing)
        qemu = shutil.which(str(qemu))
        check(qemu, "QEMU executable not found")
        qemu = Path(qemu).resolve()
        argv = qemu_argv(qemu, image, iso)
        launch = {"argv": argv, "image": str(image), "sha256": hashes, "source_sha256": sources,
                  "qemu_sha256": digest(qemu), "iso": str(iso) if iso else None}
        if volume:
            raw, fs_uuid = volume
            argv.extend(room.volume_args(raw))
            launch.update(room_volume=str(raw), volume_fs_uuid=fs_uuid)
            media = {"before": digest(raw)}
            if unapproved is not None:
                media["ext4_before"] = observe_superblock(raw, out / "superblock-before.bin", fs_uuid)
        if volume or expect_missing:
            launch["room_source_sha256"] = json.loads((image / "framework.json").read_bytes())["room_source_sha256"]
        save(out / "launch.json", launch)
        try:
            vm["started_ns"] = time.monotonic_ns()
            guest = start_owned_guest(argv, out / "serial.log", vm)
            vm["pid"] = guest.process.pid
            if expect_missing:
                read_window(guest, POWER, 120)
                guest.process.wait(timeout=20)
            else:
                prompt = drive(guest, interactive, events, fs_uuid=volume[1] if volume else None, proof=proof,
                               unapproved=unapproved)
                if power_cut:
                    cut = cut_owned_guest(guest, vm, prompt)
                    save(out / "cut.json", cut)
        finally:
            if guest is not None:
                finish_owned_guest(guest, vm)
            vm["finished_ns"] = time.monotonic_ns()
            if volume and guest is not None and not guest.reader.is_alive() and guest.process.poll() is not None:
                media["after"] = digest(raw)
                if unapproved is not None:
                    media["ext4_after"] = observe_superblock(raw, out / "superblock-after.bin", fs_uuid)
                if cut:
                    archive = out / "cut-room.raw"
                    shutil.copyfile(raw, archive)
                    media["cut_image"] = {"file": archive.name, "bytes": archive.stat().st_size,
                                          "sha256": digest(archive)}
                    check(media["cut_image"]["bytes"] == 32 * 1024**2 and
                          media["cut_image"]["sha256"] == media["after"], "cut-state disk archive mismatch")
                save(out / "media.json", media)
        serial = (out / "serial.log").read_bytes()
        if power_cut:
            check(cut and vm["host_killed"] and not vm["runner_error"] and
                  vm["process_exit_code"] == cut["process_exit_code"] != 0, "owned QEMU cut incomplete")
            check(len(serial) == cut["serial_bytes_at_prompt"] and serial.endswith(b"aios> ") and
                  not FATAL.search("\n".join(lines(serial))) and not re.search(POWER, serial) and
                  not any(s in serial for s in (b"AIOS_FRAMEWORK_EXIT", room.UNMOUNT.encode(), b"AIOS session closed.")),
                  "serial does not end at the live unapproved proposal prompt")
        else:
            check(not vm["host_killed"] and not vm["runner_error"] and vm["process_exit_code"] == 0,
                  "QEMU did not exit cleanly")
            (check_missing if expect_missing else check_serial)(serial)
        verdict["outcome"] = "PASS"
    except (Exception, KeyboardInterrupt) as exc:
        verdict["reason"] = f"{type(exc).__name__}: {exc}"
    finally:
        save(out / "exchanges.json", events)
        save(out / "process.json", vm)
        for name in ("launch.json", "serial.log", "exchanges.json", "process.json", "media.json",
                     "cut.json", "cut-room.raw", "superblock-before.bin", "superblock-after.bin"):
            if (out / name).is_file():
                verdict.setdefault("sha256", {})[name] = digest(out / name)
        save(out / "verdict.json", verdict)
    return verdict


def run_managed(image, out, qemu, iso, raw, *, interactive, power_cut=False):
    from framework_room_volume import create_private_directory, inspect_volume
    from image_host_lock import image_lock

    # Validate the spelling first. Resolving a link/reparse point would hide it
    # from the volume validator. Afterwards both callers use the canonical path.
    raw = raw.absolute()
    result = {"outcome": "FAIL", "mode": "interactive-room" if interactive else "two-cold-boots"}
    if power_cut:
        from lib import framework_powercut as powercut
        result["mode"] = "room-power-cut"
    try:
        inspect_volume(raw)
    except (OSError, ValueError) as exc:
        out = out or ROOT / "build/framework-sessions" / str(uuid4())
        create_private_directory(out)
        result["reason"] = f"{type(exc).__name__}: {exc}"
        save(out / "verdict.json", result)
        return out, result
    raw = raw.resolve()
    out = out or raw.parent / "sessions" / str(uuid4())
    create_private_directory(out)
    try:
        with image_lock(raw.parent, root=raw.parent):
            snapshot = inspect_volume(raw)
            save(out / "volume.json", snapshot)
            if not interactive:
                check(digest(raw) == snapshot["initial_sha256"], "proof requires a fresh unused managed volume")
                shutil.copyfile(image / "framework.json", out / "framework-input.json")
                shutil.copyfile(Path(str(iso) + ".json"), out / "iso-input.json")
            volume = (raw, snapshot["fs_uuid"])
            if interactive:
                result = run(image, out / "boot-1", qemu, iso, interactive=True, volume=volume)
                result = {**result, "mode": "interactive-room"}
            else:
                fixture, ids = room.make_fixture(), {}
                save(out / "fixture.json", fixture)
                unapproved = None
                if power_cut:
                    unapproved = powercut.make_unapproved()
                    save(out / "unapproved.json", unapproved)
                for phase in (1, 2):
                    child = run(image, out / f"boot-{phase}", qemu, iso, volume=volume,
                                proof=(fixture, phase, ids), unapproved=unapproved)
                    check(child["outcome"] == "PASS", f"boot {phase}: {child.get('reason')}")
                result.update((powercut if power_cut else room).verify(out, check_serial))
    except (Exception, KeyboardInterrupt) as exc:
        result["reason"] = f"{type(exc).__name__}: {exc}"
    save(out / "verdict.json", result)
    return out, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--out", type=Path, help="fresh evidence directory (default: unique build/framework-sessions subdirectory)")
    parser.add_argument("--iso", type=Path)
    parser.add_argument("--qemu", default=shutil.which("qemu-system-x86_64") or (
        r"C:\Program Files\qemu\qemu-system-x86_64.exe" if sys.platform == "win32" else "qemu-system-x86_64"))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--interactive", action="store_true")
    modes.add_argument("--prove-room", action="store_true", help="write two approved synthetic records, then cold boot again")
    modes.add_argument("--prove-room-power-cut", action="store_true",
                       help="cut one owned QEMU after an unapproved proposal and recover the same synthetic disk")
    modes.add_argument("--expect-missing-room-volume", action="store_true", help="positive guest refusal test; attach no data disk")
    modes.add_argument("--verify-room", type=Path, help="read-only replay of a completed two-boot evidence directory")
    modes.add_argument("--verify-room-power-cut", type=Path, help="read-only replay of the two-boot power-cut proof")
    parser.add_argument("--room-volume", type=Path, help="owned managed room.raw; interactive commands are saved in private evidence")
    args = parser.parse_args()
    if args.verify_room or args.verify_room_power_cut:
        if any((args.image, args.iso, args.room_volume, args.out)):
            parser.error("a replay takes only the existing two-boot evidence directory")
        try:
            if args.verify_room_power_cut:
                from lib import framework_powercut
                result = framework_powercut.verify(args.verify_room_power_cut, check_serial)
            else:
                result = room.verify(args.verify_room, check_serial)
        except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
            result = {"outcome": "FAIL", "reason": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(result, ensure_ascii=False))
        return int(result["outcome"] != "PASS")
    if not args.image:
        parser.error("--image is required to launch")
    proving = args.prove_room or args.prove_room_power_cut
    if proving and not args.room_volume or args.room_volume and not (proving or args.interactive):
        parser.error("Room proof requires --room-volume; a volume requires --interactive or a Room proof")
    if (args.room_volume or args.expect_missing_room_volume) and not args.iso:
        parser.error("the persistent-room BIOS lanes require --iso")
    try:
        out = args.out.absolute() if args.out else None
        iso = args.iso.resolve() if args.iso else None
        if args.room_volume:
            out, result = run_managed(args.image.resolve(), out, args.qemu, iso, args.room_volume,
                                      interactive=args.interactive, power_cut=args.prove_room_power_cut)
        else:
            out = out or ROOT / "build/framework-sessions" / str(uuid4())
            print(f"Framework evidence: {out}", flush=True)
            result = run(args.image.resolve(), out, args.qemu, iso, args.interactive,
                         expect_missing=args.expect_missing_room_volume)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    if args.room_volume:
        print(f"Private framework evidence: {out}", flush=True)
    print(json.dumps(result, ensure_ascii=False))
    return int(result["outcome"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
