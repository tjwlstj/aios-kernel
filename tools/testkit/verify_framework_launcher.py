"""Read-only replay of the packaged Windows entry points against a staged synthetic Room."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("framework_entry_boot", HERE / "framework-boot.py")
boot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boot)
room = boot.room
LABELS = ("basic", "room-write", "room-read")
BASE_CMD = "OPEN_AIOS_VM.cmd"
ROOM_CMD = "OPEN_AIOS_ROOM_VM.cmd"


def read(path):
    return room.unique_json(path.read_text(encoding="utf-8-sig"))


def same_path(observed, expected, cwd):
    # Only compare the captured strings. Never open an arbitrary path obtained from a trace.
    return os.path.normcase(os.path.abspath(os.path.join(cwd, observed))) == os.path.normcase(os.path.abspath(expected))


def executable(arg):
    return re.split(r"[/\\]", arg)[-1].lower()


def cmd_contract(argv, entry_name, out, stage):
    boot.check(len(argv) >= 4 and executable(argv[0]) in ("cmd","cmd.exe") and
               [arg.lower() for arg in argv[1:3]] == ["/d","/c"], "batch file did not enter through cmd /d /c")
    tail = argv[3:]
    if len(tail) == 1:
        # One /c payload is also a normal capture; the supported grammar is one batch and --out <path>.
        tail = [word.strip('"') for word in shlex.split(tail[0], posix=False)]
    boot.check(len(tail) == 3 and not any(re.search(r"[\r\n&|<>%^!]", arg) for arg in tail)
               and same_path(tail[0], stage / entry_name, stage) and tail[1] == "--out"
               and same_path(tail[2], out, stage), "wrong batch entry, override, or output path")


def process_tree(entry, proc, launch, stage, entry_name, out, image, iso, volume):
    rows = entry["processes"]
    by_pid = {row["pid"]:row for row in rows}
    boot.check(len(by_pid) == len(rows) and proc["pid"] in by_pid and entry["pid"] in by_pid and
               all(type(row["pid"]) is int and row["pid"] > 0 and type(row["ppid"]) is int
                   and isinstance(row["argv"],list) and row["argv"] and all(isinstance(a,str) for a in row["argv"])
                   for row in rows), "missing OS process snapshot")
    leaf = by_pid[proc["pid"]]
    boot.check(leaf["argv"][1:] == launch["argv"][1:] and
               same_path(leaf["argv"][0], launch["argv"][0], stage)
               and executable(leaf["argv"][0]) == "qemu-system-x86_64.exe", "observed QEMU arguments differ from launch")
    visited = {leaf["pid"]}
    current = leaf
    interpreters = []
    while current["pid"] != entry["pid"]:
        parent = current["ppid"]
        boot.check(parent in by_pid and parent not in visited, "QEMU is not a child of this batch process")
        visited.add(parent)
        current = by_pid[parent]
        if parent != entry["pid"]:
            interpreters.append(current)
    cmd_contract(current["argv"], entry_name, out, stage)
    boot.check(interpreters, "no delegated Python runner in OS process chain")
    script = stage / "tools/testkit/framework-boot.py"
    expected = [("--image",image),("--iso",iso),("--interactive",None)]
    if volume is not None:
        expected.append(("--room-volume",volume))
    expected.append(("--out",out))
    runners = []
    for interpreter in interpreters:
        args = interpreter["argv"]
        binary = executable(args[0])
        boot.check(binary in ("py.exe","python.exe","python3.exe","pymanager.exe","py","python","python3"),
                   "unrecognized intermediary in the batch-to-QEMU process chain")
        indexes = [i for i,arg in enumerate(args) if i > 0 and same_path(arg, script, stage)]
        if not indexes:
            continue
        boot.check(len(indexes) == 1 and args[1:indexes[0]] in (["-3","-B","-X","utf8"],["-B","-X","utf8"]),
                   "unexpected interpreter bootstrap")
        rest = args[indexes[0] + 1:]
        pos = 0
        for flag, path in expected:
            boot.check(pos < len(rest) and rest[pos] == flag, "delegated runner mode/flags differ")
            pos += 1
            if path is not None:
                boot.check(pos < len(rest) and same_path(rest[pos],path,stage), f"wrong delegated path for {flag}")
                pos += 1
        boot.check(pos == len(rest), "unexpected delegated runner option")
        runners.append(interpreter["pid"])
    boot.check(runners and interpreters[0]["pid"] in runners, "actual QEMU parent did not run framework-boot.py")
    return [entry["pid"], *[p["pid"] for p in reversed(interpreters)], proc["pid"]]


def entry_io(directory, entry, expected, stage, name):
    streams = {k:(directory/file).read_bytes() for k,file in (("stdin","stdin.txt"),("stdout","stdout.log"),("stderr","stderr.log"))}
    boot.check(all(entry[key + "_sha256"] == room.sha(data) for key,data in streams.items()), "launcher standard-stream hash mismatch")
    data = streams["stdin"].decode("utf-8").replace("\r\n","\n")
    lines = data.removesuffix("\n").split("\n")
    boot.check(lines == list(expected), "actual standard input does not match the registered commands")
    boot.check(entry["entry"] == name and same_path(entry["cwd"],stage,stage) and
               type(entry["pid"]) is int and entry["pid"] > 0 and type(entry["exit_code"]) is int
               and entry["exit_code"] == 0, "unexpected launcher identity, working directory or exit")
    cmd_contract(entry["argv"],name,directory / "guest",stage)
    return streams["stdout"].decode("utf-8").replace("\r\n","\n")


def serial_actions(raw, expected, fixture, phase, ids, fs_uuid):
    boot.check_serial(raw)
    text = raw.decode("utf-8").replace("\r","")
    chunks = re.split(r"(?m)^aios> ",text)
    pre = chunks[0]
    boot.check("Booting \u0060AIOS Console'" in pre and
               "Kernel command line: BOOT_IMAGE=/boot/vmlinuz" in pre and boot.START in pre.splitlines() and
               re.search(r"(?m)^  Startup READY \| 2 CPUs \| RAM \d+\.\d{2} MiB$",pre), "missing interactive BIOS cold boot")
    boot.check(len(chunks) == len(expected) + 1,
               f"guest consumed {len(chunks)-1} of {len(expected)} expected commands")
    session = None
    if phase:
        session = room.mounted_boot_id(pre.split("\n"),fs_uuid)
        unmount = f"{room.UNMOUNT} uuid={fs_uuid} boot_id={session}"
        boot.check([r for r in text.split("\n") if r.startswith(room.UNMOUNT)] == [unmount] and
                   text.index(unmount) < text.index(room.EXIT) and "AIOS_ROOM_VOLUME_ERROR" not in text,
                   "missing orderly managed-volume release")
    else:
        boot.check(not any(row.startswith("AIOS_ROOM_VOLUME_") for row in text.splitlines()), "basic profile opened a room volume")
    observed, state = [],{}
    for i,(cmd, chunk) in enumerate(zip(expected,chunks[1:])):
        if cmd == "exit":
            chunk = chunk.split("\n" + room.EXIT + "\n", 1)[0]
        rows = boot.response_lines(chunk.encode(), cmd)
        if phase:
            room.check_answer(fixture,phase,i,room.closed_rows(rows,unmount) if cmd == "exit" else rows,ids)
        else:
            boot.smoke_answer(cmd,rows,state)
        observed.append({"command":cmd,"response":rows})
    return observed,session


def verify(root):
    from framework_room_volume import inspect_volume, local_path
    root = Path(root).resolve()
    stage = root / "staged"
    fixture = read(root / "fixture.json")
    room.validate_fixture(fixture)
    volume = stage / "build/aios-framework-room/my-room/room.raw"
    local_path(volume)  # reject Windows reparse points or remote host volumes before any read
    disk = inspect_volume(volume)
    staged_files = read(root / "stage-files.json")
    releases = ("build/aios-framework/basic/", "build/aios-framework-room/durable/")
    release_files = {prefix + file for prefix in releases for file in
                     ("image/framework.json","image/initramfs.cpio.gz","image/vmlinuz","bios/aios-framework.iso","bios/aios-framework.iso.json")}
    boot.check(release_files | {BASE_CMD,ROOM_CMD,"tools/testkit/framework-boot.py"} <= staged_files.keys(),
               "missing staged launcher or boot media provenance")
    for rel, sha in staged_files.items():
        src = Path(rel)
        safe = (rel in release_files or rel in (BASE_CMD,ROOM_CMD) or
                rel.startswith(("tools/hosted/","tools/testkit/","hosted/linux/")) and src.suffix == ".py")
        boot.check(safe and src.as_posix() == rel and not src.is_absolute() and ".." not in src.parts and
                   re.fullmatch(r"[0-9a-f]{64}",sha) and (stage/src).resolve().is_relative_to(stage) and
                   boot.digest(stage / src) == sha, "incorrect staged package file")
        if rel in release_files:
            boot.check(boot.digest(ROOT/src) == sha, "staged boot media differs from released checkout")
    scripts = {}
    for relative in (BASE_CMD,ROOM_CMD,"tools/testkit/framework-boot.py"):
        scripts[relative] = boot.digest(stage / relative)
    reports,ids,sessions,pids = {},{},[],[]
    prior_end,prior_sha = 0,disk["initial_sha256"]
    qemu = Path(shutil.which("qemu-system-x86_64") or r"C:\Program Files\qemu\qemu-system-x86_64.exe").resolve()
    qemu_sha = boot.digest(qemu)
    for label in LABELS:
        phase = LABELS.index(label)
        name = ROOM_CMD if phase else BASE_CMD
        release = Path("build/aios-framework-room/durable" if phase else "build/aios-framework/basic")
        image = stage / release / "image"
        iso = stage / release / "bios/aios-framework.iso"
        expected_pins,sources = boot.check_inputs(image,iso,room_profile=bool(phase))
        directory = root / label
        out = directory / "guest"
        guest = out / "boot-1" if phase else out
        entry = read(directory / "entry.json")
        expected = room.commands(fixture,phase) if phase else boot.SMOKE
        stdout = entry_io(directory,entry,expected,stage,name)
        proc,launch = read(guest/"process.json"),read(guest/"launch.json")
        boot.check(proc["host_killed"] is False and proc["runner_error"] is None and type(proc["process_exit_code"]) is int and
                   proc["process_exit_code"] == 0 and all(type(x) is int for x in
                   (entry["started_ns"],entry["finished_ns"],proc["started_ns"],proc["finished_ns"])) and
                   prior_end <= entry["started_ns"] <= proc["started_ns"] < proc["finished_ns"] <= entry["finished_ns"],
                   "launcher/guest clocks, order or termination differ")
        prior_end = entry["finished_ns"]
        wanted = boot.qemu_argv(launch["argv"][0],image,iso)
        if phase:
            wanted += room.volume_args(volume)
        boot.check(launch["argv"] == wanted and same_path(launch["argv"][0],qemu,stage) and
                   launch["qemu_sha256"] == qemu_sha and launch["sha256"] == expected_pins and
                   launch["source_sha256"] == sources and same_path(launch["image"],image,stage) and
                   same_path(launch["iso"],iso,stage), "QEMU launched a different image, device or profile")
        if phase:
            profile = read(image/"framework.json")
            boot.check(same_path(launch["room_volume"],volume,stage) and launch["volume_fs_uuid"] == disk["fs_uuid"]
                       and launch["room_source_sha256"] == profile["room_source_sha256"], "wrong room path or identity")
        else:
            boot.check("room_volume" not in launch and "-drive" not in launch["argv"], "unrequested device on basic entry")
        chain = process_tree(entry,proc,launch,stage,name,out,image,iso,volume if phase else None)
        pids.append(proc["pid"])
        exchanges,boot_id = serial_actions((guest/"serial.log").read_bytes(),expected,fixture,phase,ids,disk["fs_uuid"])
        boot.check(read(guest/"exchanges.json") == exchanges, "guest serial and exchange log differ")
        if phase:
            media = read(guest/"media.json")
            boot.check(media["before"] == prior_sha and re.fullmatch("[a-f0-9]{64}",media["after"]) and
                       (phase != 1 or media["after"] != prior_sha), "room volume write/read continuity broke")
            prior_sha = media["after"]
            sessions.append(boot_id)
        verdict = read(guest/"verdict.json")
        required = {"serial.log","exchanges.json","launch.json","process.json"} | ({"media.json"} if phase else set())
        boot.check(verdict["mode"] == "interactive" and verdict["outcome"] == "PASS" and
                   set(verdict["sha256"]) == required and all(boot.digest(guest/k) == verdict["sha256"][k] for k in required),
                   "invalid interactive guest receipt")
        wrapper = read(out/"verdict.json")
        boot.check(wrapper == {**verdict,"mode":"interactive-room" if phase else "interactive"}
                   and json.loads(stdout.rstrip().split("\n")[-1]) == wrapper, "wrapper did not emit the verified terminal result")
        cursor = 0
        for exchange in exchanges:
            visible = "aios> " + "\n".join(exchange["response"]) + "\n"
            position = stdout.find(visible,cursor)
            boot.check(position >= cursor,"launcher stdout lacks ordered guest response")
            cursor = position + len(visible)
        reports[label] = {"entry":name,"process_chain":chain,"guest_boot_id":boot_id,"commands":list(expected),
                          "iso_sha256":expected_pins["iso"],"serial_sha256":verdict["sha256"]["serial.log"],
                          "entry_sha256":boot.digest(directory/"entry.json"),"stdin_sha256":entry["stdin_sha256"],
                          "stdout_sha256":entry["stdout_sha256"],"stderr_sha256":entry["stderr_sha256"]}
    boot.check(len(set(pids)) == 3 and len(set(sessions)) == 2 and boot.digest(volume) == prior_sha,
               "did not observe fresh VM processes, two Room boots and the final managed disk")
    for relative, staged_sha in scripts.items():
        boot.check(staged_sha == boot.digest(ROOT / relative),"staged entry or runner differs from the checkout: " + relative)
    return {"outcome":"PASS","scope":"Windows CMD entry with scripted stdin","scripts_sha256":scripts,
            "qemu_sha256":qemu_sha,"stage_manifest_sha256":boot.digest(root/"stage-files.json"),"entries":reports,
            "room_volume_uuid":disk["fs_uuid"],**ids,"revision":2,"initial_room_sha256":disk["initial_sha256"],"final_room_sha256":prior_sha}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence",type=Path)
    args=parser.parse_args()
    try:
        result=verify(args.evidence)
    except (OSError,ValueError,KeyError,IndexError,TypeError) as exc:
        result={"outcome":"FAIL","reason":f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result,ensure_ascii=False))
    return int(result["outcome"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
