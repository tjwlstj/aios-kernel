"""Direct-boot a synthetic MAIN experiment and replay its local evidence.

The caller pins the expected program bytes and grades the returned JSON. A
successful boot verdict only covers transport, execution and console smoke.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import time


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "room_axis/run_vm.py"
spec = importlib.util.spec_from_file_location("_main_lab_axis_runner", SOURCE)
axis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(axis)
fw = axis.fw
MODE = "research-main-lab-direct-boot-v1"
FILES = ("program.py", "trial.initrd", "launch.json", "serial.log", "exchanges.json",
         "process.json", "result.json")


def _loads(text):
    value = json.loads(text, object_pairs_hook=axis.distinct)
    json.dumps(value, allow_nan=False)
    return value


def _launch(out, program):
    """Reconstruct every path locally. Never resolve a filename from a receipt."""
    image, iso = axis.IMAGE, axis.ISO
    hashes, sources = fw.check_inputs(image, iso)
    base = (image / "initramfs.cpio.gz").read_bytes()
    fw.check(hashlib.sha256(base).hexdigest() == hashes["initramfs.cpio.gz"], "base changed")
    manifest = _loads((image / "framework.json").read_bytes())
    trial = axis.overlay(base, program, manifest["init_sha256"])
    qemu = Path(shutil.which("qemu-system-x86_64") or
                "C:/Program Files/qemu/qemu-system-x86_64.exe").resolve(strict=True)
    argv = fw.qemu_argv(qemu, image, None)
    argv[argv.index("-initrd") + 1] = str(out / "trial.initrd")
    argv[-1] = argv[-1].replace("rdinit=/init ", "rdinit=/axis-init ")
    fw.check("rdinit=/axis-init " in argv[-1] and argv[argv.index("-nic")+1] == "none"
             and not {"-drive", "-netdev", "-cdrom"} & set(argv), "expected diskless offline boot")
    tools = (HERE / "vm.py", SOURCE, Path(fw.__file__),
             *(axis.ROOT / "tools/hosted" / name for name in (
                 "build_framework_image.py", "build_vm_worker_image.py", "qemu_image_recovery.py",
                 "qemu_console.py")))
    return {"argv": argv, "image": str(image), "verified_iso": str(iso),
            "sha256": hashes, "source_sha256": sources, "qemu_sha256": fw.digest(qemu),
            "tools_sha256": {path.relative_to(axis.ROOT).as_posix(): fw.digest(path) for path in tools},
            "program_sha256": hashlib.sha256(program).hexdigest(),
            "initrd_sha256": hashlib.sha256(trial).hexdigest()}, trial


def _serial(raw, events, cmdline):
    fw.check_serial(raw)
    serial = re.sub(r"\r+\n", "\n", raw.decode("utf-8"))
    fw.check("\r" not in serial and not re.search(
        r"(?im)^\s*(?:\[\s*[\d.]+\]\s*)?(?:FAIL|FATAL|Exception|AIOS_ROOM_VOLUME_\w+)\b", serial),
        "invalid guest output")
    pre, *chunks = re.split(r"(?m)^aios> ", serial)
    fw.check(len(chunks) == len(fw.SMOKE) == 8, "unexpected console prompt count")
    rows = pre.split("\n")
    markers = [i for i, row in enumerate(rows) if row.startswith("MAIN_LAB_JSON ")]
    fw.check(len(markers) == 1 and len(re.findall(r"(?m)^[ \t]*MAIN_LAB_JSON", serial)) == 1,
             "expected a single MAIN_LAB_JSON record before the console")
    banner = [i for i, row in enumerate(rows) if row.startswith("  AIOS Console ")]
    ready = [i for i, row in enumerate(rows)
             if re.fullmatch(r"  Startup READY \| 2 CPUs \| RAM \d+\.\d{2} MiB", row)]
    kernel = [i for i, row in enumerate(rows)
              if re.fullmatch(r"\[\s*[\d.]+\] Kernel command line: " + re.escape(cmdline), row)]
    fw.check(len(banner) == len(ready) == len(kernel) == 1 and
             kernel[0] < rows.index(fw.START) < markers[0] < banner[0] < ready[0],
             "incorrect cold boot, result or console ordering")
    data = _loads(rows[markers[0]].removeprefix("MAIN_LAB_JSON "))
    fw.check(isinstance(data, dict), "expected MAIN object")
    state, observed = {}, []
    for command, chunk in zip(fw.SMOKE, chunks):
        if command == "exit":
            chunk, sep, _ = chunk.partition("\n" + fw.EXIT + "\n")
            fw.check(sep, "exit acknowledgement missing")
        response = fw.response_lines(chunk.encode("utf-8"), command)
        fw.smoke_answer(command, response, state)
        observed.append({"command": command, "response": response})
    fw.check(observed == events, "recorded exchanges differ from guest")
    return data


def _verify(out):
    read = lambda name: _loads((out / name).read_bytes())
    launch, trial = _launch(out, (out / "program.py").read_bytes())
    fw.check(launch == read("launch.json") and fw.digest(out / "trial.initrd") == launch["initrd_sha256"],
             "boot paths, sources, program or overlay changed")
    process = read("process.json")
    fw.check(process["host_killed"] is False and process["runner_error"] is None and
             type(process["process_exit_code"]) is int and process["process_exit_code"] == 0 and
             all(type(process[k]) is int and process[k] > 0 for k in ("started_ns", "finished_ns", "pid"))
             and process["finished_ns"] > process["started_ns"], "incomplete QEMU process")
    return _serial((out / "serial.log").read_bytes(), read("exchanges.json"), launch["argv"][-1])


def _hashes(out):
    return {name: fw.digest(out / name) for name in FILES if (out / name).is_file()}


def replay(out: Path) -> dict:
    """Check an existing run at its original location. No guest code is evaluated."""
    out = out.resolve(strict=True)
    for name in (*FILES, "verdict.json"):
        path = out / name
        fw.check(path.resolve(strict=True) == path and path.is_file(), "invalid evidence path")
    verdict = _loads((out / "verdict.json").read_bytes())
    fw.check(verdict == {"mode": MODE, "outcome": "PASS", "sha256": _hashes(out)},
             "invalid verdict or evidence hashes")
    data = _verify(out)
    result = _loads((out / "result.json").read_bytes())
    fw.check(json.dumps(result, sort_keys=True) == json.dumps(data, sort_keys=True),
             "result differs from guest JSON")
    return data


def run(out: Path, program: bytes) -> dict:
    """Use a new evidence directory, a verified immutable base and no Room disk."""
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    verdict = {"mode": MODE, "outcome": "FAIL"}
    events = []
    vm = {"host_killed": False, "runner_error": None, "process_exit_code": None}
    try:
        fw.check(isinstance(program, bytes) and program, "missing guest program")
        (out / "program.py").write_bytes(program)
        launch, trial = _launch(out, program)
        (out / "trial.initrd").write_bytes(trial)
        fw.save(out / "launch.json", launch)
        vm["started_ns"] = time.monotonic_ns()
        guest = None
        try:
            guest = fw.start_owned_guest(launch["argv"], out / "serial.log", vm)
            vm["pid"] = guest.process.pid
            fw.drive(guest, False, events)
        finally:
            if guest is not None:
                fw.finish_owned_guest(guest, vm)
            vm["finished_ns"] = time.monotonic_ns()
            fw.save(out / "process.json", vm)
            fw.save(out / "exchanges.json", events)
        fw.check((out / "program.py").read_bytes() == program, "program changed during execution")
        data = _verify(out)
        fw.save(out / "result.json", data)
        verdict["outcome"] = "PASS"
        return data
    except (Exception, KeyboardInterrupt) as exc:
        verdict["reason"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        verdict["sha256"] = _hashes(out)
        fw.save(out / "verdict.json", verdict)
