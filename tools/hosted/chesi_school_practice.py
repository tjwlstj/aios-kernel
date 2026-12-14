"""Run one dated Korean practice session with a local learner and a persistent teacher notebook."""
import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from itertools import combinations
from pathlib import Path
import sqlite3
import tempfile
import uuid


ROOT = Path(__file__).resolve().parents[2]
KST = timezone(timedelta(hours=9))
REVIEW_CARDS = (("D", 32), ("E", 32), ("F", 19))


@dataclass(frozen=True)
class Lesson:
    title: str
    note: str
    first: tuple
    transfer: tuple
    review: tuple


LESSONS = (
    Lesson("교정지의 두 위치", "같은 쪽수를 발견하면 그 수가 나온 두 교정지의 기호를 함께 적는다.",
           ("A는 41쪽, B는 26쪽, C는 26쪽이다. 같은 쪽수인 두 장의 기호를 알파벳순으로 붙여 써.", "BC"),
           ("P는 57쪽, Q는 68쪽, R은 57쪽이다. 같은 쪽수인 두 장의 기호를 알파벳순으로 붙여 써.", "PR"),
           (", ".join(f"{card}는 {page}쪽" for card, page in REVIEW_CARDS)
            + "이다. 같은 쪽수인 두 장의 기호를 알파벳순으로 붙여 써.", "DE")),
    Lesson("자정을 건너는 시간", "자정 전 남은 분과 자정 후 지난 분을 더한다.",
           ("밤 23시 50분에 출발해 다음 날 0시 15분에 도착했다. 걸린 시간을 분 단위 숫자로 써.", "25"),
           ("밤 23시 42분에 켠 등을 다음 날 0시 12분에 껐다. 켜 둔 분 수를 숫자로 써.", "30"),
           ("23시 55분부터 다음 날 0시 8분까지 몇 분인지 숫자로 써.", "13")),
    Lesson("눈금과 단위", "길이들을 더하기 전에 단위를 맞춘다. 1미터는 100센티미터다.",
           ("2미터 7센티미터 리본의 전체 길이를 센티미터 단위 숫자로 써.", "207"),
           ("1미터 9센티미터의 줄에 8센티미터를 이었다. 전체 센티미터 수를 써.", "117"),
           ("3미터 중 25센티미터를 잘랐다. 남은 센티미터 수를 써.", "275")),
    Lesson("정정 기록 읽기", "같은 대상의 승인된 정정은 원래 기록의 값을 대체한다. 질문의 기준 시각을 먼저 확인한다.",
           ("오전 승인표에는 15번, 오후 승인 정정표에는 17번이라 적혀 있다. 오후 정정 후 번호를 써.", "17"),
           ("9시에 파랑, 11시에 노랑으로 승인 정정했다. 10시 기준 색은 파랑, 노랑 중 무엇일까?", "파랑"),
           ("8시에 사과 6개로 승인하고 12시에 4개로 정정했다. 13시 기준 개수를 숫자로 써.", "4")),
    Lesson("빈칸을 남기는 판단", "값이 확인되지 않으면 빈칸으로 남긴다. 명시된 0은 확인된 값이다.",
           ("A의 무게 8g, B의 무게는 미측정이다. B의 값을 알면 숫자, 자료가 부족하면 미상이라고 써.", "미상"),
           ("봉투의 남은 표식이 0개라고 직접 확인했다. 개수를 알면 숫자, 모르면 미상이라고 써.", "0"),
           ("기록표의 물 온도 칸이 비어 있다. 온도를 알면 숫자, 모르면 미상이라고 써.", "미상")),
    Lesson("작업의 선후 관계", "먼저 필요한 일이 끝나야 다음 일을 시작할 수 있다.",
           ("A는 B 다음에, C는 A 다음에 한다. 세 기호를 수행 순서대로 붙여 써.", "BAC"),
           ("X는 Z 다음에, Y는 X 다음에 한다. 세 기호를 순서대로 붙여 써.", "ZXY"),
           ("L 다음에 N, N 다음에 M을 한다. 세 기호를 순서대로 붙여 써.", "LNM")),
    Lesson("한 조건씩 바꿔 보기", "원인을 비교하려면 관심 있는 조건 하나를 바꾸고 나머지 조건을 같게 둔다.",
           ("물 양의 영향을 비교한다. A는 빛과 물을 모두 바꾸고 B는 물만 바꾼다. 적합한 실험의 기호를 써.", "B"),
           ("휴식 시간의 영향을 비교한다. P는 같은 모델에서 휴식만, Q는 모델과 휴식을 모두 바꾼다. 적합한 기호를 써.", "P"),
           ("종이 종류에 따른 번짐을 비교한다. A는 종이만, B는 잉크도 바꾼다. 적합한 기호를 써.", "A")),
)


def load_course(root):
    return date.fromisoformat((root / "start-date.txt").read_text(encoding="utf-8").strip())


def status(root, today):
    start = load_course(root)
    rows = []
    for i, lesson in enumerate(LESSONS, 1):
        planned = start + timedelta(days=i-1)
        folder = root / f"day-{i:02d}"
        receipt = folder / "practice.json"
        prefix = f"explore-{i:02d}"
        play = None
        for directory in [root / prefix, *sorted(root.glob(prefix + "-retry-*"))]:
            report = directory / "result.json"
            if report.is_file():
                result = json.loads(report.read_bytes())
                if (result.get("selected") and result.get("model_digest") and (directory / "free-time.json").is_file()
                        and (i not in (1, 4, 7) or isinstance(result.get("lesson_pass"), bool)
                             and (directory / "lesson.json").is_file())):
                    play = directory.name
                    break
        rows.append({"day": i, "date": str(planned), "title": lesson.title,
                     "due": planned <= today <= start + timedelta(days=len(LESSONS)-1),
                     "practice": receipt.is_file(), "exploration": play is not None,
                     "exploration_folder": play, "web_day": i in (1, 4, 7)})
    return {"start": str(start), "end": str(start + timedelta(days=len(LESSONS)-1)), "today": str(today),
            "days": rows}


@contextmanager
def day_lock(folder):
    # SQLite releases the lock even when a model process or its caller is killed.
    with closing(sqlite3.connect(folder / "session.lock.sqlite", timeout=2)) as db:
        db.execute("BEGIN IMMEDIATE")
        yield


def publish(path, record):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
        name = f.name
    Path(name).replace(path)


def run(root, day, today):
    from chesi_school_explore import chat, school_engine
    start = load_course(root)
    if not 1 <= day <= len(LESSONS) or not start + timedelta(days=day-1) <= today <= start + timedelta(days=len(LESSONS)-1):
        raise ValueError("해당 회차의 교육 기간을 확인해 줘.")
    lesson = LESSONS[day-1]
    folder = root / f"day-{day:02d}"
    folder.mkdir(exist_ok=True)
    path = folder / "practice.json"
    with day_lock(folder):
        if path.exists():
            return json.loads(path.read_bytes())
        previous = sorted(p for p in root.glob("day-*/practice.json") if p.parent.name < folder.name)
        prior = json.loads(previous[-1].read_bytes()) if previous else None
        attempt = folder / ("attempt-" + str(uuid.uuid4())[:12])
        attempt.mkdir()
        trials = {}
        schema = {"type": "object", "properties": {"answer": {"type": "string"}},
                  "required": ["answer"], "additionalProperties": False}
        with school_engine() as (name, port, digest):
            def ask(label, item, hint="", learner_comparisons=None):
                question, expected = item
                prompt = (("교사 수첩에서 꺼낸 풀이 원칙: " + hint + "\n") if hint else "") + question
                if learner_comparisons is not None:
                    prompt += "\n조금 전 네가 각 쌍에 대해 쓴 답이야. 이 답들을 살펴보고 마지막 답을 골라 줘.\n"
                    prompt += json.dumps(learner_comparisons, ensure_ascii=False)
                reply = chat(attempt, label, model=name, port=port, model_digest=digest,
                             system="너는 체시야. 짧은 연습 문제를 풀고 answer에 요청한 답만 써.",
                             prompt=prompt, schema=schema)
                answer = reply["answer"].strip()
                trials[label] = {"question": question, "answer": answer, "expected": expected,
                                 "matched": answer == expected, "note_shown": bool(hint)}
                if learner_comparisons is not None:
                    trials[label]["learner_comparisons"] = learner_comparisons
            if prior:
                earlier = LESSONS[prior["day"]-1]
                ask("review", earlier.review)
                last_review = "review"
                if prior["day"] == 1:
                    own_answers = {}
                    for (left, left_page), (right, right_page) in combinations(REVIEW_CARDS, 2):
                        pair = left + right
                        label = "pair-" + pair
                        ask(label, (f"{left}는 {left_page}쪽이고 {right}는 {right_page}쪽이야. "
                                    "두 쪽수를 비교해서 ‘같다’ 또는 ‘다르다’로 답해.",
                                    "같다" if left_page == right_page else "다르다"))
                        own_answers[pair] = trials[label]["answer"]
                    last_review = "review-after-pairs"
                    ask(last_review, earlier.review, learner_comparisons=own_answers)
                if not trials[last_review]["matched"]:
                    ask("review-with-note", earlier.review, prior["teacher_note"])
            ask("first", lesson.first)
            ask("transfer", lesson.transfer, lesson.note)
            if not trials["transfer"]["matched"]:
                ask("correction", lesson.transfer,
                    f"{lesson.note} 교사가 확인한 앞 문제의 답은 {lesson.first[1]}이다. 새 문제를 다시 풀어 봐.")
        result = {"day": day, "title": lesson.title, "finished_at": datetime.now(KST).isoformat(),
                  "model": name, "model_digest": digest, "evidence": attempt.name, "trials": trials,
                  "previous_practice_day": prior["day"] if prior else None, "teacher_note": lesson.note}
        publish(path, result)
        return result


def journal(root, today):
    course = status(root, today)
    lines = ["# 체시의 일주일 수업일지", "", f"{course['start']} ~ {course['end']} · 한국 시간", ""]
    for row in course["days"]:
        if not (row["practice"] or row["exploration"]):
            continue
        day_folder = f"day-{row['day']:02d}"
        lines.extend([f"## {row['date']} · {row['title']}", ""])
        if row["practice"]:
            practice = json.loads((root / day_folder / "practice.json").read_bytes())
            labels = {"review": "앞선 수업 복습", "review-with-note": "수첩과 함께 복습",
                      "review-after-pairs": "세 쌍에 대해 자신이 쓴 답을 보고 낸 답",
                      "first": "첫 문제", "transfer": "풀이 원칙을 본 뒤 새 문제", "correction": "교정 후 재시도"}
            for key, trial in practice["trials"].items():
                label = f"두 쪽수 비교 {key[5:]}" if key.startswith("pair-") else labels[key]
                lines.append(f"- {label} · 답안 표기 {'일치' if trial['matched'] else '불일치'}")
            lines.extend(["", f"[교사 수첩과 체시의 각 답]({day_folder}/practice.json)", ""])
            if (root / day_folder / "교사관찰.md").is_file():
                lines.extend([f"[답의 의미와 보충 문제 관찰]({day_folder}/교사관찰.md)", ""])
        if row["exploration"]:
            folder = row["exploration_folder"]
            play = json.loads((root / folder / "free-time.json").read_bytes())
            lines.extend([f"자유시간에 고른 활동은 {play['model_choice']['choice']}였다. "
                          f"체시가 붙인 제목은 『{play['model_creation']['title']}』.", "",
                          f"[체시의 자유시간 원문]({folder}/free-time.json)", ""])
            if (root / folder / "자유시간.md").is_file():
                lines.extend([f"[이어서 쓴 장면]({folder}/자유시간.md)", ""])
            if (root / folder / "source-recall-unaided.json").is_file():
                lines.extend([f"[전날 자료 없이 회상한 답]({folder}/source-recall-unaided.json)", ""])
            if (root / folder / "lesson.json").is_file():
                source = json.loads((root / folder / "lesson.json").read_bytes())
                marks = source["observations"][0]["matched"]
                lines.extend([f"인터넷 자료를 보며 첫 시도에 답과 근거 {sum(marks.values())}/{len(marks)}개 일치. "
                              f"[{source['teacher_publisher']} 원문]({source['source_url']})", ""])
            if row["day"] == 1 and (root / folder / "NASA-moon-phases-preview.gif").is_file():
                lines.extend([f"[NASA 달 애니메이션 미리보기]({folder}/NASA-moon-phases-preview.gif) · "
                              "[NASA의 2026년 시간별 달 시각화](https://svs.gsfc.nasa.gov/5587/)", ""])
        if row["day"] == 1 and (root / "lesson-01/sample.md").is_file():
            lines.extend(["[방을 닫았다 다시 연 교정지 실험](lesson-01/sample.md)", ""])
            if (root / "lesson-01/corrective/receipt.json").is_file():
                lines.extend(["[풀이법을 배운 뒤 다른 교정지에 낸 답](lesson-01/corrective/receipt.json)", ""])
    path = root / "수업일지.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return {"journal": str(path), "days_with_entries": sum(r["practice"] or r["exploration"] for r in course["days"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "status", "run", "journal"])
    parser.add_argument("--root", type=Path, default=ROOT / "build/chesi-school")
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--day", type=int, choices=range(1, 8))
    args = parser.parse_args()
    today = datetime.now(KST).date()
    if args.action == "init":
        start = args.start or today
        args.root.mkdir(parents=True, exist_ok=True)
        path = args.root / "start-date.txt"
        try:
            with path.open("x", encoding="utf-8") as f:
                f.write(str(start) + "\n")
        except FileExistsError:
            if load_course(args.root) != start:
                parser.error("이 교육 폴더에는 이미 다른 시작일이 있어.")
    if args.action == "run" and args.day is None:
        parser.error("run에는 --day가 필요해.")
    if args.action == "run":
        result = run(args.root, args.day, today)
    elif args.action == "journal":
        result = journal(args.root, today)
    else:
        result = status(args.root, today)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
