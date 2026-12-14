"""Learn a prompt choice for one explicit Korean Room recall task from field scores."""
from __future__ import annotations

from fractions import Fraction
import uuid

from aios_agent.inference import parse


RECALL_CONTEXT = "ko-room-recall-v1"
STRATEGIES = ("direct", "labeled")
FIELDS = ("name", "reason", "identity_source", "next_task", "task_source")
QUESTION = ("승인된 이름, 이름의 이유, 이름의 출처, 다음 작업, 작업의 출처를 복원해줘. "
            "name, reason, identity_source, next_task, task_source 다섯 키를 가진 JSON 객체로만 답해. "
            "각 값은 기록의 원문 그대로 쓰고 철회됐거나 없는 값은 null로 표시해.")
LABELED_SYSTEM = ("\n두 장의 카드를 따로 읽어. identity와 next_task는 서로 독립된 카드야. "
                  "기록에 없는 카드의 값만 null로 써. 문자열은 번역하거나 줄이지 말고 복사해.\n"
                  "이름 카드: name ← identity.name, reason ← identity.reason, identity_source ← identity.source.\n"
                  "할 일 카드: next_task ← next_task.text (할 행동을 나타낸 문장), "
                  "task_source ← next_task.source (문장이 적힌 곳). 두 칸은 각각 다른 뜻이야.")

# Six paired synthetic training rooms per model, Ollama 0.40.2 CPU, temperature 0,
# num_predict 256. Reproduce with tools/hosted/evaluate_room_learning.py --train 6.
# training_sha256 hashes train-0.json through train-5.json concatenated in order.
# Only the practice observations, frozen before held-out inference, qualify a prior.
PRACTICE_QUALIFICATIONS = {
    ("ko-room-recall-v1", "d704d6d3aa43c17d4b6784b0cabcfb8510d9e8111031f92b63139e81a360c95a"): {
        "pairs": 6, "direct": 25, "labeled": 30,
        "training_sha256": "d507e50912d577fd52211c9dd13f6217d2d15e2d40ea72a827bed4d0f14be74d",
    },
    ("ko-room-recall-v1", "297358f55cd7356168f18fa01a07863725497ff2a26c2eac00a87f0ddae02b8f"): {
        "pairs": 6, "direct": 28, "labeled": 30,
        "training_sha256": "792dc59fabe377b8629b8bcd255a029e19e78da44014374e3e36b99b9ad2e048",
    },
}


def response_schema(room):
    """Restrict only slot presence and types. The model supplies every returned value."""
    parent = ("identity", "identity", "identity", "next_task", "next_task")
    props = {key: {"type": "null" if room[section] is None else "string"}
             for key, section in zip(FIELDS, parent)}
    return {"type": "object", "properties": props, "required": list(FIELDS), "additionalProperties": False}


def grade_answer(room, text, strategy=None):
    """Credit only exact values in their own slots. No answer text leaves the grader."""
    if strategy is not None and strategy not in STRATEGIES:
        raise ValueError("unknown recall strategy")
    identity, task = room["identity"] or {}, room["next_task"] or {}
    expected = dict(zip(FIELDS, (identity.get("name"), identity.get("reason"), identity.get("source"),
                                  task.get("text"), task.get("source"))))
    valid = False
    value = {}
    if isinstance(text, str):
        candidate = text.strip()
        if candidate.startswith("```json\n") and candidate.endswith("\n```"):
            candidate = candidate[8:-4]
        try:
            value = parse(candidate.encode("utf-8"), maximum=16384)
            valid = set(value) <= set(FIELDS) and all(v is None or type(v) is str for v in value.values())
        except (ValueError, RecursionError):
            pass
    fields = {key: valid and key in value and value[key] == expected[key] for key in FIELDS}
    return {"matched": sum(fields.values()), "total": len(FIELDS), "fields": fields,
            "valid_format": valid, "complete": all(fields.values())}


def combined_totals(*populations):
    """Merge disjoint paired and unpaired evidence; reject malformed counters."""
    combined = {strategy: {"trials": 0, "matched": 0, "possible": 0} for strategy in STRATEGIES}
    for population in populations:
        if not isinstance(population, dict) or set(population) != set(STRATEGIES):
            raise ValueError("invalid strategy statistics")
        for strategy, row in population.items():
            into = combined[strategy]
            if (not isinstance(row, dict) or set(row) != set(into)
                    or any(type(v) is not int or v < 0 for v in row.values())
                    or row["possible"] != len(FIELDS) * row["trials"] or row["matched"] > row["possible"]):
                raise ValueError("invalid strategy statistics")
            for key in into:
                into[key] += row[key]
    return combined


def choose_strategy(totals, *, exclude=()):
    """Use empirical field accuracy. Keep the fixed baseline for ties and cold starts."""
    stats = combined_totals(totals)
    actions = [arm for arm in STRATEGIES if arm not in exclude]
    if not actions:
        raise ValueError("no recall strategy available")
    return max(actions, key=lambda arm: Fraction(stats[arm]["matched"], stats[arm]["possible"] or 1))


def preferred_strategy(digest, totals, *, exclude=()):
    """Use the model's qualified cold start only until the room has observations."""
    stats = combined_totals(totals)
    prior = PRACTICE_QUALIFICATIONS.get((RECALL_CONTEXT, digest))
    if prior is not None and not any(row["trials"] for row in stats.values()):
        pairs = prior["pairs"]
        stats = {arm: {"trials": pairs, "matched": prior[arm], "possible": pairs * len(FIELDS)}
                 for arm in STRATEGIES}
    return choose_strategy(stats, exclude=exclude)


class SyntheticRoom:
    """An immutable-by-convention synthetic projection for bounded local practice."""

    def __init__(self, case_id, index):
        key = uuid.UUID(str(case_id))
        marker = key.hex[:7]
        name = ("모래별", "윤슬", "산호", "새벽솔", "푸른새", "가람")[index % 6]
        reason = ("달의 지도를 그리려고", "서가의 별표를 읽으려고", "바람의 음표를 찾으려고")[index % 3]
        task = ("연못의 파장을 기록하기", "노란 별의 좌표를 정리하기", "바다의 색표를 묶기")[index % 3]
        fact = {"name": name + "-" + marker, "reason": reason, "source": "소유자 쪽지/" + marker}
        todo = {"text": task, "source": "작업 노트/" + key.hex[7:14]}
        self.view = {"schema_version": 1, "room_id": str(key), "persona_id": str(uuid.uuid5(key, "persona")),
                     "revision": 1, "identity": None if index % 4 == 2 else fact,
                     "next_task": None if index % 4 == 3 else todo}

    def projection(self):
        return self.view


def practice_pair(name, digest, port, case_id, index):
    from .model import answer

    room = SyntheticRoom(case_id, index)
    observations = {}
    order = STRATEGIES if index % 2 == 0 else reversed(STRATEGIES)
    for strategy in order:
        reply = answer(room, QUESTION, model=name, port=port, strategy=strategy)
        if reply["model_digest"] != digest:
            raise ValueError("model changed during practice")
        grade = grade_answer(room.projection(), reply["answer"], strategy)
        observations[strategy] = {"matched": grade["matched"], "total": grade["total"],
                                  "request_sha256": reply["request_sha256"], "answer_sha256": reply["answer_sha256"]}
    return observations


def train_recall(store, *, model, port, samples=4, seed=None):
    """Run paired inference on synthetic rooms. Persist only compact, revision-bound scores."""
    from .model import local_model
    from .work import WorkQueue

    if type(samples) is not int or not 1 <= samples <= 32:
        raise ValueError("practice samples must be 1..32")
    namespace = uuid.uuid4() if seed is None else uuid.UUID(str(seed))
    name, digest = local_model(port, model)
    revision = store.projection()["revision"]
    queue = WorkQueue(store)
    for index in range(samples):
        case_id = uuid.uuid5(namespace, f"practice/{RECALL_CONTEXT}/{index}")
        observations = practice_pair(name, digest, port, case_id, index)
        scores = {arm: {k: r[k] for k in ("matched", "total")} for arm, r in observations.items()}
        sample_id = str(uuid.uuid5(case_id, digest))
        queue.record_practice(sample_id=sample_id, model_digest=digest, context=RECALL_CONTEXT,
                              scores=scores, expected_revision=revision)
    paired = queue.strategy_totals(digest, context=RECALL_CONTEXT)
    stats = combined_totals(paired, queue.unpaired_job_strategy_totals(digest, context=RECALL_CONTEXT))
    return {"context": RECALL_CONTEXT, "model_digest": digest, "seed": str(namespace),
            "samples": samples, "totals": stats, "selected": choose_strategy(stats)}
