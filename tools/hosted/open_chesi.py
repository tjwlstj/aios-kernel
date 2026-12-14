"""Open the native Chesi console with the owner's approved local room."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack, nullcontext
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hosted/linux"))
from aios_room import cli
from aios_room.model import _exchange, local_model
from aios_room.native import find_qemu
from aios_room.store import RoomError, RoomStore


def first_visit(store):
    try:
        return store.projection()
    except RoomError as exc:
        if str(exc) != "room-uninitialized":
            raise
    print("처음 여는 방이야. 저장할 이름과 그 이름을 고른 이유를 알려줘.")
    name = input("이름 [체시] > ").strip() or "체시"
    reason = input("이 이름을 고른 이유 > ").strip()
    source = input("이름과 이유의 출처 [소유자의 첫 실행 입력] > ").strip() or "소유자의 첫 실행 입력"
    if not reason:
        raise ValueError("이름을 고른 이유를 입력해 줘.")
    task = input("다음 작업 (없으면 Enter) > ").strip() or None
    task_source = None
    if task:
        task_source = input("작업의 출처 [소유자의 첫 실행 입력] > ").strip() or "소유자의 첫 실행 입력"
    print(f"이름  {name}\n이유  {reason}\n출처  {source}")
    if task:
        print(f"다음 작업  {task}\n작업 출처  {task_source}")
    if input("이 내용을 방에 보관하려면 ‘저장’을 입력해 줘 > ").strip() != "저장":
        raise ValueError("첫 실행을 취소했어.")
    return store.initialize(name=name, reason=reason, identity_source=source, next_task=task,
                            task_source=task_source, request_id=str(uuid.uuid4()))


def local_config():
    path = ROOT / "build/chesi-local.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    allowed = {"engine", "engine_sha256", "models_dir", "model", "model_digest"}
    if (type(data) is not dict or not set(data) <= allowed
            or not all(isinstance(value, str) and value for value in data.values())):
        raise ValueError("build/chesi-local.json의 로컬 경로·모델 설정을 확인해 줘.")
    return data


def local_paths(args, config):
    engine = args.ollama or config.get("engine") or shutil.which("ollama")
    if not engine and os.environ.get("LOCALAPPDATA"):
        engine = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama.exe"
    model_path = args.models_dir or config.get("models_dir") or os.environ.get("OLLAMA_MODELS")
    models = Path(model_path).expanduser() if model_path else Path.home() / ".ollama/models"
    if not engine or not Path(engine).is_file() or not models.is_dir():
        raise ValueError("로컬 Ollama와 설치된 모델이 필요해. --ollama 및 --models-dir를 지정하거나 "
                         "실행 중인 서버에 --existing-port 11434로 연결해 줘.")
    if not args.ollama and config.get("engine_sha256"):
        with Path(engine).open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != config["engine_sha256"]:
            raise ValueError("로컬 설정에 기록된 Ollama 실행 파일 해시가 바뀌었어.")
    return Path(engine).resolve(), models.resolve()


class _BasicLimits(ctypes.Structure):
    _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                ("flags", wintypes.DWORD), ("working_min", ctypes.c_size_t),
                ("working_max", ctypes.c_size_t), ("active_limit", wintypes.DWORD),
                ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("basic", _BasicLimits), ("io", ctypes.c_uint64 * 6),
                ("memory", ctypes.c_size_t * 4)]


class _Accounting(ctypes.Structure):
    _fields_ = [("times", ctypes.c_int64 * 4), ("page_faults", wintypes.DWORD),
                ("total", wintypes.DWORD), ("active", wintypes.DWORD), ("terminated", wintypes.DWORD)]


def _owns_listener(port, pid):
    """Match the selected loopback listener with the suspended-then-assigned server."""
    api = ctypes.windll.iphlpapi.GetExtendedTcpTable
    size = wintypes.DWORD()
    for attempt in range(3):
        table = ctypes.create_string_buffer(size.value) if size.value else None
        status = api(table, ctypes.byref(size), False, socket.AF_INET, 3, 0)
        if status == 122:  # ERROR_INSUFFICIENT_BUFFER
            continue
        if status or table is None:
            raise OSError("로컬 서버의 수신 소켓 소유자를 확인하지 못했어.")
        raw = table.raw
        for i in range(struct.unpack_from("<I", raw)[0]):
            _, address, local_port, _, _, owner = struct.unpack_from("<6I", raw, 4 + i * 24)
            if (owner == pid and socket.inet_ntoa(struct.pack("<I", address)) == "127.0.0.1"
                    and socket.ntohs(local_port & 0xffff) == port):
                return True
        return False
    raise OSError("로컬 서버의 수신 소켓을 확인하지 못했어.")


@contextmanager
def owned_engine(engine, models):
    """Assign the suspended server to a kill-on-close Windows job before it can spawn."""
    if os.name != "nt":
        raise ValueError("이 시스템에서는 실행 중인 Ollama의 --existing-port 를 지정해 줘.")
    import _winapi

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    job = wintypes.HANDLE(kernel.CreateJobObjectW(None, None))
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    process = thread = None
    assigned = False
    try:
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        with tempfile.TemporaryDirectory(prefix="chesi-model-home-") as temporary:
            # The parent releases the reserved port only for the server launch.
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
                reserved.bind(("127.0.0.1", 0))
                port = reserved.getsockname()[1]
            env = dict(os.environ)
            env.update(HOME=temporary, USERPROFILE=temporary, APPDATA=temporary, LOCALAPPDATA=temporary,
                       OLLAMA_HOST=f"127.0.0.1:{port}", OLLAMA_MODELS=str(models),
                       OLLAMA_NO_CLOUD="1", OLLAMA_KEEP_ALIVE="0", OLLAMA_NUM_PARALLEL="1")
            command = subprocess.list2cmdline([str(engine), "serve"])
            process, thread, pid, _ = _winapi.CreateProcess(
                str(engine), command, None, None, False, subprocess.CREATE_NO_WINDOW | 4,
                env, temporary, subprocess.STARTUPINFO())  # CREATE_SUSPENDED
            try:
                if not kernel.AssignProcessToJobObject(job, wintypes.HANDLE(process)):
                    raise ctypes.WinError(ctypes.get_last_error())
                assigned = True
                if kernel.ResumeThread(wintypes.HANDLE(thread)) == -1:
                    raise ctypes.WinError(ctypes.get_last_error())
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if _winapi.GetExitCodeProcess(process) != 259:
                        raise RuntimeError("전용 Ollama 서버가 준비되기 전에 종료됐어.")
                    if _owns_listener(port, pid):
                        print(f"전용 로컬 모델 서버  127.0.0.1:{port}  PID {pid}", flush=True)
                        yield port
                        break
                    time.sleep(0.15)
                else:
                    raise TimeoutError("전용 Ollama 서버를 시작하지 못했어.")
            finally:
                if assigned:
                    if not kernel.TerminateJobObject(job, 0):
                        raise ctypes.WinError(ctypes.get_last_error())
                else:
                    _winapi.TerminateProcess(process, 1)
                if _winapi.WaitForSingleObject(process, 10000) != 0:
                    raise TimeoutError("전용 모델 서버의 종료를 확인하지 못했어.")
                if assigned:
                    counts = _Accounting()
                    deadline = time.monotonic() + 10
                    while True:
                        if not kernel.QueryInformationJobObject(job, 1, ctypes.byref(counts),
                                                                 ctypes.sizeof(counts), None):
                            raise ctypes.WinError(ctypes.get_last_error())
                        if counts.active == 0:
                            print("전용 모델 서버와 작업 프로세스를 모두 닫았어.", flush=True)
                            break
                        if time.monotonic() >= deadline:
                            raise TimeoutError("전용 모델 작업 프로세스가 남아 있어.")
                        time.sleep(0.05)
    finally:
        kernel.CloseHandle(job)
        for handle in (thread, process):
            if handle is not None:
                _winapi.CloseHandle(handle)


def choose_model(port, requested, *, interactive=True):
    if requested:
        return local_model(port, requested)
    rows = _exchange(port, "GET", "/api/tags").get("models", [])
    names = [row["name"] for row in rows if isinstance(row, dict) and isinstance(row.get("name"), str)]
    if not names:
        raise ValueError("이 Ollama 서버에 설치된 모델이 없어.")
    if "qwen3:1.7b" in names:
        selection = "qwen3:1.7b"
    elif len(names) == 1:
        selection = names[0]
    elif not interactive:
        raise ValueError("자율 실행에는 --model로 설치된 모델 하나를 지정해 줘.")
    else:
        print("사용할 로컬 모델을 골라 줘.")
        for index, name in enumerate(names, 1):
            print(f"  {index}. {name}")
        index = input("모델 번호 > ").strip()
        if not index.isascii() or not index.isdigit() or not 1 <= int(index) <= len(names):
            raise ValueError("목록의 모델 번호를 입력해 줘.")
        selection = names[int(index) - 1]
    return local_model(port, selection)


@contextmanager
def selected_engine(args):
    config = {} if args.existing_port is not None else local_config()
    service = (nullcontext(args.existing_port) if args.existing_port is not None
               else owned_engine(*local_paths(args, config)))
    with service as port:
        use_default = not args.model and not args.models_dir
        name, digest = choose_model(port, args.model or (config.get("model") if use_default else None),
                                    interactive=not args.auto)
        if use_default and config.get("model_digest") and digest != config["model_digest"]:
            raise ValueError("설정한 로컬 모델의 해시가 바뀌었어.")
        print(f"로컬 모델  {name}", flush=True)
        yield name, port


def open_worker(args, store):
    from aios_room.autonomy import run_worker
    from aios_room.work import WorkQueue
    if sys.stdin.isatty():
        view = first_visit(store)
    else:
        try:
            view = store.projection()
        except RoomError as exc:
            if str(exc) != "room-uninitialized":
                raise
            raise ValueError("먼저 OPEN_CHESI.cmd에서 개인 방을 초기화해 줘.") from exc
    print(f"승인된 방을 열게.  {args.room_dir}  (수정 {view['revision']})", flush=True)
    with ExitStack() as resources:
        engine = None

        def get_model():
            nonlocal engine
            if engine is None:
                engine = resources.enter_context(selected_engine(args))
            return engine

        if args.cycle:
            from aios_room.cycles import run_cycles
            settings = cli.cycle_settings(args)
            if settings["events"] is None:
                settings["events"] = store.root / ("cycle-" + str(uuid.uuid4()) + ".jsonl")
            print("행동 관찰 일지  " + str(settings["events"]), flush=True)
            result = run_cycles(store, model_provider=get_model, on_event=cli.cycle_event, **settings)
        else:
            result = run_worker(store, iso=args.iso, qemu=args.qemu, max_jobs=args.max_jobs,
                                watch_seconds=args.watch_seconds, serial_log=args.serial_log,
                                on_event=cli._worker_event, model_provider=get_model)
    cli._emit(result)
    cli._display_work(WorkQueue(store))
    if args.cycle:
        return 2 if result["imperfect_actions"] else 0
    return cli.worker_exit(result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room-dir", type=Path, default=cli.default_room())
    parser.add_argument("--model")
    parser.add_argument("--ollama", type=Path)
    parser.add_argument("--models-dir", type=Path)
    parser.add_argument("--existing-port", type=int, help="이미 실행 중인 로컬 Ollama 포트")
    parser.add_argument("--iso", type=Path, default=cli.DEFAULT_ISO)
    parser.add_argument("--qemu", type=Path)
    parser.add_argument("--serial-log", type=Path, help="요청한 경우에만 새 파일에 커널 원문 보존")
    parser.add_argument("--auto", action="store_true", help="방의 자율 작업을 처리하고 종료")
    parser.add_argument("--cycle", action="store_true", help="활동과 기억 정리 사이에 행동 가중치를 평가")
    cli.cycle_options(parser)
    parser.add_argument("--watch-seconds", type=int, default=0, help="자율 모드에서 새 작업을 지켜볼 시간")
    parser.add_argument("--max-jobs", type=int, default=12, help="한 번에 시도할 작업 수")
    args = parser.parse_args(argv)
    if args.cycle:
        args.auto = True
    if (not 0 <= args.watch_seconds <= 86400 or not 1 <= args.max_jobs <= 1000
            or not args.auto and (args.watch_seconds or args.max_jobs != 12)):
        parser.error("--auto에서 --watch-seconds 0..86400, --max-jobs 1..1000을 사용할 수 있어.")
    if args.existing_port is not None and (not 1 <= args.existing_port <= 65535
                                           or args.ollama is not None or args.models_dir is not None):
        parser.error("--existing-port는 1~65535이며 --ollama, --models-dir와 함께 쓸 수 없어.")
    try:
        store = RoomStore(args.room_dir)
        if args.auto:
            return open_worker(args, store)
        if not args.iso.is_file():
            raise ValueError(f"AIOS 커널 ISO를 찾을 수 없어. --iso 경로를 확인해 줘. {args.iso}")
        qemu = args.qemu or find_qemu()
        with selected_engine(args) as (selected, port):
            view = first_visit(store)
            print(f"승인된 방을 열게.  {args.room_dir}  (수정 {view['revision']})", flush=True)
            command = ["--room-dir", str(args.room_dir), "native", "--model", selected,
                       "--port", str(port), "--iso", str(args.iso), "--qemu", str(qemu)]
            if args.serial_log:
                command.extend(["--serial-log", str(args.serial_log)])
            return cli.main(command)
    except (EOFError, KeyboardInterrupt):
        print("\n체시의 방을 닫았어.")
        return 130
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"체시의 방 | {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
