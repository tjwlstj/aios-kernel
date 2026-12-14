"""Run the Room axis experiment before the normal diskless framework smoke."""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import re
import shutil
import stat
import sys
import time


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASIC = ROOT / "build/aios-framework/basic"
IMAGE = BASIC / "image"
ISO = BASIC / "bios/aios-framework.iso"
BENCH = HERE / "bench.py"
sys.path.insert(0, str(ROOT / "tools/testkit"))
fw = importlib.import_module("framework-boot")
from build_framework_image import cpio, init_script


def overlay(base, program, init_hash):
    init = init_script()
    hook = b'os.execv("/usr/bin/python3",'
    fw.check(hashlib.sha256(init).hexdigest() == init_hash and init.count(hook) == 1,
             "base init or unprivileged console hook differs")
    experiment = b'''import runpy, sys
sys.path.insert(0, "/opt/aios")
runpy.run_path("/bench.py", run_name="__main__")
sys.stdout.flush()
'''
    extra = cpio({"axis-init": (stat.S_IFREG | 0o755, init.replace(hook, experiment + hook)),
                  "bench.py": (stat.S_IFREG | 0o644, program)})
    # Keep the original compressed archive byte-for-byte as the first member.
    return base + bytes(-len(base) % 4) + extra


def distinct(pairs):
    result = dict(pairs)
    fw.check(len(result) == len(pairs), "duplicate JSON key")
    return result


def result_from_serial(raw):
    fw.check_serial(raw)
    rows = [line.rstrip(b"\r") for line in raw.split(b"\n")]
    marker = b"ROOM_AXIS_JSON "
    hits = [i for i, line in enumerate(rows) if b"ROOM_AXIS_JSON" in line]
    fw.check(len(hits) == 1 and rows[hits[0]].startswith(marker), "expected one axis record")
    banner = next(i for i, line in enumerate(rows) if line.startswith(b"  AIOS Console "))
    fw.check(rows.index(fw.START.encode()) < hits[0] < banner < rows.index(b"aios> about"),
             "axis result outside unprivileged pre-console interval")
    fw.check(not re.search(rb"(?im)^\s*(?:\[\s*[\d.]+\]\s*)?(?:FAIL|FATAL|Exception)\b", raw),
             "failure in guest output")
    data = json.loads(rows[hits[0]][len(marker):].decode("utf-8"), object_pairs_hook=distinct)
    fw.check(isinstance(data, dict), "axis result must be an object")
    json.dumps(data, allow_nan=False)
    return data


def run(out, qemu):
    out.mkdir(parents=True, exist_ok=False)
    verdict = {"outcome": "FAIL", "mode": "research-axis-direct-boot"}
    events = []
    vm = {"host_killed": False, "runner_error": None, "process_exit_code": None}
    try:
        hashes, sources = fw.check_inputs(IMAGE, ISO)
        manifest = json.loads((IMAGE / "framework.json").read_bytes())
        qemu = Path(qemu).resolve(strict=True)
        initrd = out / "trial.initrd"
        base = (IMAGE / "initramfs.cpio.gz").read_bytes()
        fw.check(hashlib.sha256(base).hexdigest() == hashes["initramfs.cpio.gz"], "base changed")
        program = BENCH.read_bytes()
        initrd.write_bytes(overlay(base, program, manifest["init_sha256"]))
        argv = fw.qemu_argv(qemu, IMAGE, None)
        argv[argv.index("-initrd") + 1] = str(initrd)
        argv[-1] = argv[-1].replace("rdinit=/init ", "rdinit=/axis-init ")
        fw.check("rdinit=/axis-init " in argv[-1], "unexpected framework arguments")
        bench_hash = hashlib.sha256(program).hexdigest()
        fw.save(out / "launch.json", {"argv": argv, "image": str(IMAGE), "verified_iso": str(ISO),
                 "sha256": hashes, "source_sha256": sources, "qemu_sha256": fw.digest(qemu),
                 "bench_sha256": bench_hash, "runner_sha256": fw.digest(Path(__file__)),
                 "initrd_sha256": fw.digest(initrd)})
        vm["started_ns"] = time.monotonic_ns()
        guest = fw.start_owned_guest(argv, out / "serial.log", vm)
        try:
            vm["pid"] = guest.process.pid
            fw.drive(guest, False, events)
        finally:
            fw.finish_owned_guest(guest, vm)
            vm["finished_ns"] = time.monotonic_ns()
        fw.check(not vm["host_killed"] and not vm["runner_error"] and vm["process_exit_code"] == 0,
                 "QEMU did not exit cleanly")
        fw.check(tuple(row["command"] for row in events) == fw.SMOKE, "incomplete smoke")
        data = result_from_serial((out / "serial.log").read_bytes())
        fw.check(fw.digest(BENCH) == bench_hash, "benchmark changed during run")
        sys.path.insert(0, str(HERE))
        import bench
        bench.validate(data, guest=True)
        fw.save(out / "result.json", data)
        verdict["outcome"] = "PASS"
    except (Exception, KeyboardInterrupt) as exc:
        verdict["reason"] = f"{type(exc).__name__}: {exc}"
    finally:
        fw.save(out / "exchanges.json", events)
        fw.save(out / "process.json", vm)
        verdict["sha256"] = {name: fw.digest(out / name) for name in
                             ("launch.json", "serial.log", "exchanges.json", "process.json", "result.json")
                             if (out / name).is_file()}
        fw.save(out / "verdict.json", verdict)
    return verdict


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--qemu", type=Path, default=shutil.which("qemu-system-x86_64") or
                        "C:/Program Files/qemu/qemu-system-x86_64.exe")
    args = parser.parse_args()
    outcome = run(args.out.resolve(), args.qemu)
    print(json.dumps(outcome))
    raise SystemExit(int(outcome["outcome"] != "PASS"))
