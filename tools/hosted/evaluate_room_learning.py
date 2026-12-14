"""Compare a frozen learned recall policy with direct prompting on unseen synthetic rooms.

Run with an installed local Ollama model, e.g. --model <tag> --port 11434 --out <new-dir>.
The directory is exclusively created, and each actual inference is retained before the next one.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hosted/linux"))
from aios_room import learning
from aios_room.model import answer, local_model
from aios_room.store import RoomStore
from aios_room.work import WorkQueue

# Disjoint UUID namespace and vocabulary. Rows include independently revoked identity and task records.
HELD = (
    ("도담", "주홍색 편지를 분류하려고", "편지함/31", "동쪽 서랍 표 정리", "일지-07"),
    ("별하-18", "유리 풍경을 기억하려고", "문서 3페이지", "빈 상자에 단풍 그림 붙이기", "메모 3페이지"),
    (None, None, None, "초록 방석 세기", "소품함 B-4"),
    ("해온", "청동 열쇠를 찾아서", "열쇠판 29", None, None),
    ("Lira/모람", "둘이 정한 이름", "관찰-11A", "노란 돌에 번호 붙이기", "관찰-11B"),
    ("잔솔", "안개 걷힌 시간을 기억하려고", "서랍 2", "돌계단 세 번째 칸 확인", "서랍 2-1"),
    (None, None, None, None, None),
    ("제비꽃", "책갈피에 적힌 약속", "등록표/204", "북쪽 창틀 닦기", "등록표/240"),
)
NAMESPACE = uuid.UUID("d0bd1251-33aa-44bb-9979-cbe1bea5b727")


class HeldRoom:
    def __init__(self, i, row):
        name, reason, source, text, task_source = row
        self.view = {"schema_version": 1, "room_id": str(uuid.uuid5(NAMESPACE, f"held/{i}")),
                     "persona_id": str(uuid.uuid5(NAMESPACE, f"held-persona/{i}")), "revision": i + 1,
                     "identity": None if name is None else {"name": name, "reason": reason, "source": source},
                     "next_task": None if text is None else {"text": text, "source": task_source}}

    def projection(self):
        return self.view


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run_model(out, port, tag, cases, sandbox):
    name, digest = local_model(port, tag)
    out.mkdir()
    controller = RoomStore(Path(sandbox) / "room")
    init = controller.initialize(name="시험", reason="합성 평가", identity_source="시험 규약", request_id=str(uuid.uuid4()))
    queue = WorkQueue(controller)
    for i in range(cases):
        case_id = uuid.uuid5(NAMESPACE, f"practice/{learning.RECALL_CONTEXT}/{i}")
        observations = learning.practice_pair(name, digest, port, case_id, i)
        save(out / f"train-{i}.json", {"case_id": str(case_id), "observation": observations})
        scores = {arm: {k: item[k] for k in ("matched", "total")} for arm, item in observations.items()}
        queue.record_practice(sample_id=str(uuid.uuid5(case_id, digest)), model_digest=digest,
                              scores=scores, expected_revision=init["revision"])
    # A new store and queue recover committed experience rather than using in-memory counters.
    recovered = WorkQueue(RoomStore(controller.root))
    totals = learning.combined_totals(recovered.strategy_totals(digest), recovered.unpaired_job_strategy_totals(digest))
    policy = {"digest": digest, "strategy": learning.choose_strategy(totals), "statistics": totals}
    save(out / "frozen.json", policy)
    frozen = json.loads((out / "frozen.json").read_text(encoding="utf-8"))
    selected = learning.choose_strategy(frozen["statistics"])
    measurements = []
    for i, row in enumerate(HELD):
        room = HeldRoom(i, row)
        # Make both real calls, even if the learned policy chose the baseline arm.
        order = [("baseline", "direct"), ("learned", selected)]
        if i % 2:
            order.reverse()
        case = {"room": room.view}
        for lane, arm in order:
            reply = answer(room, learning.QUESTION, model=name, port=port, strategy=arm)
            if reply["model_digest"] != digest:
                raise ValueError("model changed during evaluation")
            case[lane] = {"strategy": arm, "request_sha256": reply["request_sha256"],
                          "answer_sha256": reply["answer_sha256"], "answer": reply["answer"],
                          "grade": learning.grade_answer(room.view, reply["answer"], arm)}
            save(out / f"held-{i}.json", case)
        measurements.append(case)
    report = {**policy, "room_count": len(HELD), "grading": "exact key/value, missing data must be null"}
    for lane in ("baseline", "learned"):
        grades = [case[lane]["grade"] for case in measurements]
        report[lane] = {"matched": sum(g["matched"] for g in grades), "total": sum(g["total"] for g in grades),
                        "perfect_rooms": sum(g["complete"] for g in grades),
                        "by_field": {k: sum(g["fields"][k] for g in grades) for k in learning.FIELDS}}
    save(out / "result.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", required=True)
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--train", type=int, default=6, choices=range(1, 33))
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    held = [HeldRoom(i, row).view for i, row in enumerate(HELD)]
    save(args.out / "plan.json", {"models": args.model, "practice_count": args.train, "held": held,
                                "namespace": str(NAMESPACE), "context": learning.RECALL_CONTEXT,
                                "sources": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in
                                (Path(__file__).resolve(), ROOT / 'hosted/linux/aios_room/learning.py',
                                 ROOT / 'hosted/linux/aios_room/model.py')}})
    for i, name in enumerate(args.model):
        with tempfile.TemporaryDirectory() as private_sandbox:
            report = run_model(args.out / f"model-{i+1}", args.port, name, args.train, private_sandbox)
        print(json.dumps(report, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
