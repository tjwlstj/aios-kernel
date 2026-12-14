"""Owner-facing Room operations and local-model/native kernel sessions."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import uuid

from .model import answer
from .native import NativeRoom, TurnCancelled
from .store import RoomError, RoomStore


DEFAULT_ISO = Path(__file__).resolve().parents[3] / "kernel/build/aios-kernel.iso"


def default_room():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return base / "AIOS" / "chesi"


def cycle_options(parser):
    parser.add_argument("--rounds", type=int, help="활동과 기억 정리를 반복할 횟수 (기본 2)")
    parser.add_argument("--active-steps", type=int, help="한 활동 구간의 행동 수 (기본 2)")
    parser.add_argument("--rest-seconds", type=float, help="기억 정리 전 쉬는 시간 (기본 3초)")
    parser.add_argument("--weights", choices=("base", "fixed", "adaptive"), help="기본 adaptive")
    parser.add_argument("--memory", choices=("on", "off"), help="기본 on")
    parser.add_argument("--policy-python", type=Path, help="PyTorch가 설치된 Python")
    parser.add_argument("--policy-base", type=Path, help="로컬 Qwen 원본 가중치 디렉터리")
    parser.add_argument("--policy-dir", type=Path, help="후보 어댑터 보관 디렉터리")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--adapter", help="시작 어댑터의 SHA-256")
    parser.add_argument("--run-id", help="앞선 순환을 이어갈 때 같은 UUID 사용")
    parser.add_argument("--max-actions", type=int, help="현재 호출에서 수행할 행동 수 제한")
    parser.add_argument("--events", type=Path, help="행동·정리·학습 관측 기록을 쓸 새 JSONL 파일")


def cycle_settings(args):
    path = DEFAULT_ISO.parents[2] / "build/chesi-cycle-local.json"
    config = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    settings = {key: getattr(args, key) for key in ("rounds", "active_steps", "rest_seconds", "memory",
                "weights", "device", "adapter", "run_id", "max_actions", "events", "serial_log", "iso", "qemu")}
    defaults = {"rounds": 2, "active_steps": 2, "rest_seconds": 3.0, "memory": "on", "weights": "adaptive"}
    settings["resume_defaults"] = [key for key in (*defaults, "adapter") if settings[key] is None]
    for key in defaults:
        if settings[key] is None:
            settings[key] = defaults[key]
    for key in ("policy_python", "policy_base", "policy_dir"):
        value = getattr(args, key) or config.get(key)
        if not value:
            raise ValueError("로컬 학습 환경 경로를 지정해 줘. --" + key.replace("_", "-"))
        settings[key] = value
    if args.weights == "fixed" and settings["adapter"] is None:
        settings["adapter"] = config.get("qualified_adapter")
    return settings


def _parser():
    parser = argparse.ArgumentParser(description="체시의 로컬 Room 관리와 독자 커널 대화")
    parser.add_argument("--room-dir", type=Path, default=default_room(), help="소유자 전용 로컬 Room 폴더")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("recall", help="승인된 이름·이유·출처·다음 작업 보기")
    init = sub.add_parser("init", help="새 방에 이름과 이유를 승인해 저장")
    edit = sub.add_parser("update", help="지정한 버전의 승인 내용 변경")
    revoke = sub.add_parser("revoke", help="승인 철회")
    export = sub.add_parser("export", help="독자 커널용 읽기 전용 기억 사본 만들기")
    export.add_argument("--expected-revision", type=int, required=True)
    export.add_argument("--output", type=Path, required=True)
    archived = sub.add_parser("native-recall", help="모델과 저장 서비스 없이 독자 커널에서 사본 열기")
    archived.add_argument("--cartridge", type=Path, required=True)
    scan = sub.add_parser("native-check", help="개인 방·모델 없이 커널을 부팅해 실행 코드 자율 점검")
    for command in (init, edit):
        command.add_argument("--name", required=command is init)
        command.add_argument("--reason", required=command is init)
        command.add_argument("--identity-source", required=command is init)
        command.add_argument("--next-task")
        command.add_argument("--task-source")
        command.add_argument("--private-memo-stdin", action="store_true",
                             help="모델에 전달하지 않을 메모를 표준 입력에서 읽기")
    for command in (edit, revoke):
        command.add_argument("--expected-revision", type=int, required=True)
    for command in (init, edit, revoke):
        command.add_argument("--request-id", help="재전송 시 최초 요청의 UUID")
    revoke.add_argument("field", choices=("identity", "task", "private_memo"))
    ask = sub.add_parser("ask", help="승인된 Room 문맥으로 로컬 모델에 질문")
    native = sub.add_parser("native", help="AIOS 독자 커널을 부팅해 체시와 대화")
    work = sub.add_parser("work", help="자율 작업·학습·일지")
    jobs = work.add_subparsers(dest="operation", required=True)
    jobs.add_parser("list", help="최근 작업과 처리 상태")
    add = jobs.add_parser("add", help="작업을 대기열에 추가")
    add.add_argument("kind", choices=("health", "recall", "brief"))
    add.add_argument("--request-id", help="재전송 시 동일한 요청 UUID")
    for op in ("show", "stop"):
        jobs.add_parser(op).add_argument("job_id")
    worker = jobs.add_parser("run", help="승인된 방의 작업을 스스로 찾아 처리")
    worker.add_argument("--watch-seconds", type=int, default=0, metavar="0..86400")
    worker.add_argument("--max-jobs", type=int, default=12, metavar="1..1000")
    cycle = jobs.add_parser("cycle", help="실제 가중치로 행동하고 기억을 정리하는 순환 실행")
    cycle_options(cycle)
    for action in ("cycle-status", "cycle-stop"):
        jobs.add_parser(action).add_argument("--run-id", help="순환 UUID")
    train = jobs.add_parser("learn", help="합성 연습 문제로 두 응답 전략을 비교해 학습")
    train.add_argument("--samples", type=int, default=2)
    policy = jobs.add_parser("policy", help="현재 모델의 복원 전략과 이 방에서 측정한 점수")
    for command in (worker, train, policy, cycle):
        command.add_argument("--model", required=True)
        command.add_argument("--port", type=int, default=11434)
    for command in (ask, native):
        command.add_argument("--model", required=True, help="로컬 Ollama에 설치된 모델 이름")
        command.add_argument("--port", type=int, default=11434)
        command.add_argument("question", nargs=None if command is ask else "?")
    for command in (native, archived, worker, scan, cycle):
        command.add_argument("--iso", type=Path, default=DEFAULT_ISO)
        command.add_argument("--qemu", type=Path)
        command.add_argument("--serial-log", type=Path, help="질문과 응답이 포함될 수 있는 새 직렬 로그 파일")
    return parser


def _emit(value):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2))


def _display_records(room):
    identity, task = room["identity"], room["next_task"]
    # JSON quoting keeps each source visibly attached to its record.
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    print(f"승인된 이름  {quote(identity['name'])} · 이유 {quote(identity['reason'])} · 출처 {quote(identity['source'])}"
          if identity else "승인된 이름 기록이 없어.")
    print(f"다음 작업  {quote(task['text'])} · 출처 {quote(task['source'])}" if task else "등록된 다음 작업이 없어.")


_KINDS_KO = {"health": "커널 점검", "recall": "기억 복원 시험", "brief": "다음 작업 초안"}
_STATES_KO = {"pending": "대기", "running": "진행 중", "failed": "실패", "completed": "처리됨", "stopped": "중지"}


def cycle_event(row):
    event = row["event"]
    if event == "decision":
        message = f"{row['round']}회차 · {row['slot']}번째 행동  {_KINDS_KO[row['action']]}"
    elif event == "rest":
        message = f"{row['round']}회차 활동을 멈추고 기억 {row['raw_count']}건을 정리할 시간이야."
    elif event == "consolidated":
        message = f"이번 활동을 합쳐 지금까지 행동 {row['compacted_count']}건을 요약했어."
    elif event == "update":
        message = "후보 가중치를 채택했어." if row["published"]["promoted"] else "검증 결과에 따라 기존 가중치를 유지했어."
    else:
        return
    print(message, flush=True)


def _worker_event(event):
    if event["event"] == "idle":
        if event.get("cycle_owned"):
            message = "소유자가 시작한 순환이 이 방의 작업을 맡고 있어."
        else:
            message = "다른 실행기가 작업 중이야." if event["running"] else "지금 처리할 작업이 없어."
    else:
        label = _KINDS_KO[event["kind"]]
        if event["event"] == "started":
            message = f"{label} 시작  {event['job_id']}"
        else:
            state = _STATES_KO[event["state"]]
            score = f" · {event['matched']}/{event['total']}개 일치" if "matched" in event else ""
            message = f"{label} {state}{score}"
    print(message, file=sys.stderr, flush=True)


def _display_work(queue):
    rows = queue.jobs(limit=12)
    if not rows:
        print("이 방에서 처리한 자율 작업이 아직 없어.")
    for row in rows:
        job = queue.get(row["job_id"])
        print(f"{_KINDS_KO[job['kind']]} · {_STATES_KO[job['state']]} · 방 버전 {job['revision']}")
        result = job.get("result") or {}
        if result.get("schema") == "room-brief-v1":
            print("  승인된 작업 출처 " + json.dumps(result["source"], ensure_ascii=False))
            for step in result["steps"]:
                print("  · " + step)
        elif result.get("schema") == "room-recall-v1":
            print(f"  승인된 항목·빈 항목 대조 {result['matched']}/{result['total']}")
        elif "crc32" in result:
            print(f"  커널 코드 {result['bytes']:,}바이트를 두 번 읽었어. CRC32 {result['crc32']:08x}")
        elif job.get("reason"):
            print("  " + job["reason"])


def _policy(queue, model, port):
    from . import learning
    from .model import local_model
    name, digest = local_model(port, model)
    measured = learning.combined_totals(queue.strategy_totals(digest), queue.unpaired_job_strategy_totals(digest))
    return {"model": name, "model_digest": digest, "context": learning.RECALL_CONTEXT,
            "selected": learning.preferred_strategy(digest, measured), "room_measurements": measured}


def _work(store, args):
    from .autonomy import run_worker
    from .learning import train_recall
    from .work import WorkQueue
    queue = WorkQueue(store)
    if args.operation in ("cycle-status", "cycle-stop"):
        from .consolidation import RoomCycle
        cycle = RoomCycle(queue)
        if args.operation == "cycle-stop":
            return cycle.stop(expected_revision=store.projection()["revision"], run_id=args.run_id)
        return cycle.status(args.run_id)
    if args.operation == "cycle":
        from .cycles import run_cycles
        return run_cycles(store, model=args.model, port=args.port, **cycle_settings(args))
    if args.operation == "add":
        return queue.enqueue(args.kind, request_id=args.request_id or str(uuid.uuid4()))
    if args.operation == "show":
        return queue.get(args.job_id)
    if args.operation == "stop":
        return queue.stop(args.job_id)
    if args.operation == "list":
        return queue.jobs()
    if args.operation == "learn":
        return train_recall(store, model=args.model, port=args.port, samples=args.samples)
    if args.operation == "policy":
        return _policy(queue, args.model, args.port)
    return run_worker(store, iso=args.iso, qemu=args.qemu, model=args.model, port=args.port,
                      max_jobs=args.max_jobs, watch_seconds=args.watch_seconds,
                      serial_log=args.serial_log, on_event=_worker_event)


def _owner_edit(store, action):
    revision = store.projection()["revision"]
    if action == "/철회":
        field = {"이름": "identity", "작업": "task", "메모": "private_memo"}.get(
            input("철회할 항목 (이름/작업/메모)> ").strip())
        if not field:
            print("항목을 선택하지 않아 취소했어.")
            return
        changes = {}
    elif action == "/작업":
        changes = {"next_task": input("다음 작업> "), "task_source": input("작업의 출처> ")}
    else:
        changes = {"name": input("이름> "), "reason": input("그 이름을 쓰는 이유> "),
                   "identity_source": input("이 결정의 출처> ")}
    if input(f"Room 버전 {revision}에 반영하려면 ‘승인’을 입력해 줘> ").strip() != "승인":
        print("취소했어.")
        return
    args = {"expected_revision": revision, "request_id": str(uuid.uuid4())}
    updated = store.revoke(field, **args) if action == "/철회" else store.update(**changes, **args)
    print(f"Room 버전 {updated['revision']}에 반영했어.")


def _run(args):
    if args.action == "native-check":
        from .autonomy import inspect_kernel
        with NativeRoom(args.iso, args.qemu, args.serial_log) as native:
            return inspect_kernel(native)
    if args.action == "native-recall":
        from .cartridge import expected_native_records
        expected = expected_native_records(args.cartridge)
        with NativeRoom(args.iso, args.qemu, args.serial_log, cartridge=args.cartridge) as native:
            rows = [line for line in native.command("chesi recall") if line.startswith("[CHESI] ")]
            if rows != expected:
                raise ValueError("native output does not match the archived snapshot")
            return {"authority": "none", "native_records": rows}
    store = RoomStore(args.room_dir)
    if args.action == "work":
        return _work(store, args)
    if args.action == "recall":
        return store.projection()
    if args.action == "export":
        from .cartridge import export
        return export(store, args.expected_revision, args.output)
    if args.action in ("init", "update", "revoke"):
        request_id = str(uuid.uuid4()) if args.request_id is None else args.request_id
        if args.action == "revoke":
            return store.revoke(args.field, expected_revision=args.expected_revision, request_id=request_id)
        fields = {name: getattr(args, name) for name in
                  ("name", "reason", "identity_source", "next_task", "task_source")}
        if args.private_memo_stdin:
            raw = sys.stdin.buffer.read(8193)
            if len(raw) > 8192:
                raise ValueError("private memo too large")
            fields["private_memo"] = raw.decode("utf-8")
        if args.action == "init":
            return store.initialize(**fields, request_id=request_id)
        return store.update(**fields, expected_revision=args.expected_revision, request_id=request_id)
    if args.action == "ask":
        return answer(store, args.question, model=args.model, port=args.port)
    store.projection()  # Check the owner room before allocating the VM.
    with NativeRoom(args.iso, args.qemu, args.serial_log) as native:
        if args.question is not None:
            return native.ask(store, args.question, model=args.model, port=args.port)
        print(native.record)
        print("체시의 방이 열렸어. /기억 · /작업 · /이름 · /철회 · /자율 · /학습 · /학습상태 · /일지 · /종료")
        while True:
            try:
                question = input("체시> ").strip()
            except EOFError:
                return
            if question == "/종료":
                return
            if question == "/기억":
                _display_records(store.projection())
            elif question in ("/자율", "/학습", "/학습상태", "/일지"):
                from .work import WorkQueue
                if question == "/일지":
                    _display_work(WorkQueue(store))
                elif question == "/학습상태":
                    _emit(_policy(WorkQueue(store), args.model, args.port))
                elif question == "/학습":
                    from .learning import train_recall
                    _emit(train_recall(store, model=args.model, port=args.port, samples=2))
                else:
                    from .autonomy import run_worker
                    _emit(run_worker(store, iso=args.iso, qemu=args.qemu, model=args.model,
                                     port=args.port, on_event=_worker_event))
                    _display_work(WorkQueue(store))
            elif question in ("/이름", "/작업", "/철회"):
                try:
                    _owner_edit(store, question)
                except RoomError as exc:
                    print(f"변경을 저장하지 못했어. {exc}", file=sys.stderr)
                except EOFError:
                    return
            elif question:
                try:
                    reply = native.ask(store, question, model=args.model, port=args.port)
                    print(reply["answer"])
                except TurnCancelled as exc:
                    print(f"이번 질문을 닫았어. {exc}", file=sys.stderr)


def worker_exit(result):
    return 2 if result["failed_jobs"] or result["partial_recalls"] or result["unclean_exits"] else 0


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        result = _run(args)
        if result is not None:
            _emit(result)
        if args.action == "work" and args.operation == "run":
            return worker_exit(result)
        if args.action == "work" and args.operation == "cycle" and result["imperfect_actions"]:
            return 2
        return 0
    except (ValueError, OSError) as exc:
        print(f"체시의 방 | {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
