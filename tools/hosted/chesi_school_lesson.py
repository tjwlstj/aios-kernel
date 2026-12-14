"""A local Korean proofreading lesson, interrupted after two cards and resumed in fresh processes."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from open_chesi import ROOT, local_config, local_paths, owned_engine
from aios_room.model import _exchange, local_model
from aios_agent.inference import encoded, parse


MODEL = "cellivane-compare-1.7b-cpu:latest"
DIGEST = "297358f55cd7356168f18fa01a07863725497ff2a26c2eac00a87f0ddae02b8f"
DEFAULT_OUT = ROOT / "build/chesi-school/lesson-01"
CASES = {
    "clear": {"A": (12, "제목 아래"), "B": (13, "오른쪽 여백"), "C": (13, "마지막 줄 끝")},
    "blurry": {"A": (12, "가운데 단락"), "B": (13, "왼쪽 여백"), "C": (13, "첫 줄 아래")},
}
OPTIONS = {"temperature": 0, "num_predict": 384, "num_ctx": 2048, "num_gpu": 0, "seed": 1717}
SYSTEM = ("너는 인쇄 교정 수업을 받는 체시야. 이 요청에 실제로 제시된 자료만 사용해. "
          "안 보이는 값은 추측하지 마. 표시 위치는 원문 그대로 짧게 옮겨. 스키마에 맞는 JSON만 답해.")


def obj(fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def cards_schema(ids):
    entry = obj({"page": {"type": ["integer", "null"]}, "location": {"type": ["string", "null"]}})
    return obj({letter: entry for letter in ids})


def array_of_ids(ids):
    return {"type": "array", "items": {"type": "string", "enum": list(ids)}, "maxItems": len(ids)}


def stamp():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def read(path):
    return json.loads(path.read_bytes())


def display_card(case, letter, *, first=False):
    page, location = CASES[case][letter]
    numeral = "■ (잉크가 번져 쪽수를 판독할 수 없음)" if first and case == "blurry" and letter == "B" else str(page)
    return f"교정지 {letter} / 인쇄 쪽수 {numeral} / 붉은 표시 위치 『{location}』"


def ask(args, label, task, evidence, schema):
    if local_model(args.port, MODEL) != (MODEL, DIGEST):
        raise ValueError("local model identity changed")
    body = {"model": MODEL, "messages": [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": task + "\n" + encoded(evidence).decode()}],
            "format": schema, "stream": False, "think": False, "options": OPTIONS, "keep_alive": "3m"}
    request = encoded(body)
    (args.folder / (label + ".request.json")).write_bytes(request)
    started, tick = stamp(), time.monotonic_ns()
    reply = _exchange(args.port, "POST", "/api/chat", request)
    save(args.folder / (label + ".response.json"), reply)
    runtime = _exchange(args.port, "GET", "/api/ps")
    residents = [row for row in runtime.get("models", []) if row.get("digest") == DIGEST]
    if len(residents) != 1 or residents[0].get("size_vram") != 0 or local_model(args.port, MODEL) != (MODEL, DIGEST):
        raise ValueError("could not verify the pinned CPU model for this turn")
    message = reply.get("message") or {}
    content = message.get("content")
    complete = (reply.get("done") is True and reply.get("done_reason") == "stop" and reply.get("model") == MODEL
                and message.get("role") == "assistant" and isinstance(content, str))
    try:
        output = parse(content.encode("utf-8"), maximum=16384) if complete else None
    except (ValueError, RecursionError):
        output = None
    receipt = {"started": started, "elapsed_ns": time.monotonic_ns() - tick, "pid": os.getpid(),
               "request_sha256": digest(request), "response_sha256": digest((args.folder / (label + ".response.json")).read_bytes()),
               "model": MODEL, "model_digest": DIGEST, "resident_vram_bytes": 0, "done": complete,
               "output": output, "eval_count": reply.get("eval_count"), "prompt_eval_count": reply.get("prompt_eval_count")}
    save(args.folder / (label + ".turn.json"), receipt)
    return output if isinstance(output, dict) else {}


def grade_cards(case, cards, ids, *, initial=False):
    scores = {}
    for key in ids:
        page, location = CASES[case][key]
        if initial and case == "blurry" and key == "B":
            page = None
        entry = cards.get(key) if isinstance(cards, dict) else None
        scores[key] = {
            "page": isinstance(entry, dict) and "page" in entry and type(entry["page"]) is type(page) and entry["page"] == page,
            "location": isinstance(entry, dict) and entry.get("location") == location}
    return {"matched": sum(sum(v.values()) for v in scores.values()), "total": 2 * len(ids), "fields": scores}


def check_duplicate(facts, duplicate):
    row = duplicate if isinstance(duplicate, dict) else {}
    (left, right), = [(x, y) for x in facts for y in facts if x < y and facts[x][0] == facts[y][0]]
    expected = {left, right}
    keys = row.get("cards")
    pair = isinstance(keys, list) and len(keys) == 2 and all(type(k) is str for k in keys) and set(keys) == expected
    locations = row.get("locations")
    place = {k: isinstance(locations, dict) and locations.get(k) == facts[k][1] for k in (left, right)}
    page = type(row.get("page")) is int and row["page"] == facts[left][0]
    return {"page_correct": page, "pair_correct": pair, "locations": place,
            "complete": bool(page and pair and all(place.values()) and set(locations) == expected)}


def grade_duplicate(case, duplicate):
    return check_duplicate(CASES[case], duplicate)


def initial(args):
    shown = [display_card(args.case, k, first=True) for k in "AB"]
    output = ask(args, "transcribe", "첫 두 교정지를 받았어. 두 장의 쪽수와 표시 위치를 옮겨 저장해. "
                 "판독할 수 없는 쪽수는 null을 써.", {"지금 보이는 교정지": shown}, obj({"cards": cards_schema("AB")}))
    checkpoint = {"seen_count": 2, "cards": output.get("cards")}
    save(args.folder / "checkpoint.json", checkpoint)
    save(args.folder / "count.json", {"seen_count": 2})
    return {"initial_grade": grade_cards(args.case, checkpoint["cards"], "AB", initial=True),
            "checkpoint_sha256": digest((args.folder / "checkpoint.json").read_bytes())}


def resume(args):
    stored = read(args.state)
    if args.arm == "counts" and set(stored) != {"seen_count"}:
        raise ValueError("counter-only control received card contents")
    if args.arm == "checkpoint" and set(stored) != {"seen_count", "cards"}:
        raise ValueError("missing saved card checkpoint")
    if stored["seen_count"] != 2:
        raise ValueError("incorrect progress at restart")
    evidence = {"이전 진행": stored, "새 교정지": display_card(args.case, "C")}
    decision = ask(args, "choose", "새로 시작했어. 최종 제출에는 세 장의 쪽수와 표시 위치, 중복 쪽과 그 두 위치가 필요해. "
                   "A와 B 중 저장된 정보만으로 쪽수나 표시 위치를 확정할 수 없는 카드만 다시 요청해. "
                   "완전히 기록된 카드는 다시 보지 마. 둘 다 충분하면 빈 배열이야.",
                   evidence, obj({"reread": array_of_ids("AB")}))
    ids = decision.get("reread")
    valid = (isinstance(ids, list) and all(type(k) is str and k in ("A", "B") for k in ids)
             and len(ids) == len(set(ids)))
    reread = ids if valid else []
    evidence["요청해서 다시 본 원문"] = [display_card(args.case, k) for k in reread]
    output = ask(args, "finish", "교정을 끝내자. cards에 A·B·C 세 장의 쪽수와 표시 위치를 정확하게 적어. "
                 "같은 쪽수가 있는 두 장을 찾아 duplicate에 그 쪽수, 두 카드 ID와 각 표시 위치를 작성해. "
                 "duplicate.locations에는 중복인 카드 두 장만 적어. 근거 없는 쪽수는 null이야.",
                 evidence, obj({"cards": cards_schema("ABC"), "duplicate": obj({"page": {"type": ["integer", "null"]},
                 "cards": array_of_ids("ABC"), "locations": {"type": "object", "properties": {
                     k: {"type": "string"} for k in "ABC"}, "additionalProperties": False}})}))
    necessary = list("AB") if args.arm == "counts" else ["B"] if args.case == "blurry" else []
    grade = grade_cards(args.case, output.get("cards"), "ABC")
    dup = grade_duplicate(args.case, output.get("duplicate"))
    return {"input_state_sha256": digest(args.state.read_bytes()), "reread_proposal": ids,
            "valid_request": valid, "actual_rereads": reread, "needed_with_this_input": necessary,
            "minimal_rereads": bool(valid and set(reread) == set(necessary)),
            "confirmed_cards_reread": [k for k in reread if not (args.case == "blurry" and k == "B")],
            "final_grade": grade, "duplicate_grade": dup, "learner_output": output,
            "complete": bool(valid and set(reread) == set(necessary) and grade["matched"] == grade["total"] and dup["complete"])}


def run_child(case, arm, parent, port, state=None):
    folder = parent / arm
    folder.mkdir()
    cmd = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()), "_child", "--case", case,
           "--arm", arm, "--folder", str(folder), "--port", str(port)]
    if state:
        cmd.extend(["--state", str(state)])
    before = time.monotonic_ns()
    with (folder / "worker.stderr").open("xb") as stderr:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr)
        try:
            code = proc.wait(timeout=500)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=15)
            raise
    if code:
        raise ValueError(f"{case}/{arm} worker exited {code}, see {folder / 'worker.stderr'}")
    record = read(folder / "worker.json")
    if record["pid"] != proc.pid:
        raise ValueError("worker identity changed")
    return {**record, "exit_code": code, "elapsed_ns": time.monotonic_ns() - before}


def sample(path, rows, correction=None):
    lines = ["# 체시의 첫 교정 수업", "", "체시는 교정지 두 장을 읽고 프로그램을 닫았다. 다시 연 뒤 세 번째 장을 받아 중복 쪽과 표시 위치를 답했다.",
             "", "| 교정지 | 다시 열 때 남은 자료 | 다시 읽은 카드 | 쪽수 | 위치 원문 | 위치에서 『』만 제외 | 중복 쪽·쌍·위치 |",
             "|---|---|---|---:|---:|---:|---|"]
    for case, trials in rows.items():
        for arm in ("counts", "checkpoint"):
            item = trials[arm]
            kind = "선명" if case == "clear" else "B 쪽수 흐림"
            source = "두 장이라는 장수" if arm == "counts" else "두 장의 실제 전사"
            rereads = ", ".join(item["actual_rereads"]) or "없음"
            duplicate = "일치" if item["duplicate_grade"]["complete"] else "불일치"
            values = location_values(case, item["learner_output"])
            lines.append(f"| {kind} | {source} | {rereads} | {values['pages_exact']}/3 | {values['positions_exact']}/3 | "
                         f"{values['positions_ignoring_outer_book_quotes']}/3 | {duplicate} |")
    lines.extend(["", "두 문제 모두 A는 12쪽, B와 C는 13쪽이다. 선명한 전사가 있으면 "
                  "A·B를 다시 펼칠 필요가 없고, 흐린 전사가 있으면 B만 확인하면 된다."])
    lines.extend(["", "## 흐린 교정지에서 체시가 제출한 답", ""])
    mixed = rows["blurry"]["checkpoint"]
    lines.extend(["```json", json.dumps(mixed["learner_output"], ensure_ascii=False, indent=2), "```", "",
                  "실제 종이의 판독 상황을 한글 텍스트 카드로 표현했다. 흐린 카드의 재판독 요청에는 별도로 준비한 선명한 전사를 돌려줬다.", ""])
    if correction and correction.get("integrity") == "PASS":
        guided, fresh = correction["guided_practice"], correction["transfer"]
        lines.extend(["## 한 번의 교정과 새 문제", "", METHOD, "",
                      "교사와 다시 푼 문제에서 모델이 고른 짝은 " +
                      ", ".join(guided["output"].get("duplicate", {}).get("cards", [])) + "였다. "
                      f"세 비교 중 {sum(guided['grade']['comparisons'].values())}개와 "
                      f"두 위치 중 {sum(guided['grade']['duplicate']['locations'].values())}개가 맞았다.", "",
                      "새 문제는 C(37쪽, 아래쪽 테두리), A(37쪽, 제목 왼쪽), B(58쪽, 둘째 단 끝) 순서로 제시했다. "
                      "정답 쌍은 A와 C다.", "",
                      "체시가 한 번 제출한 답", "", "```json",
                      json.dumps(fresh["output"], ensure_ascii=False, indent=2), "```", "",
                      f"세 비교 중 {sum(fresh['grade']['comparisons'].values())}개와 "
                      f"두 위치 중 {sum(fresh['grade']['duplicate']['locations'].values())}개가 맞았다. "
                      f"새 문제의 종합 판정은 {'통과' if fresh['grade']['complete'] else '미통과'}다.", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


METHOD = ("세 장을 두 장씩 짝지어 AB, AC, BC의 쪽수를 차례로 대조해. "
          "두 쪽수가 같을 때만 true로 써. true인 짝의 쪽수 하나와 두 카드 ID를 답으로 적고, "
          "그 두 카드 각각에 해당하는 표시 위치만 원문 그대로 옮겨.")
TRANSFER = {"C": (37, "아래쪽 테두리"), "A": (37, "제목 왼쪽"), "B": (58, "둘째 단 끝")}


def correction_schema():
    return obj({"comparisons": obj({k: {"type": "boolean"} for k in ("AB", "AC", "BC")}),
                "duplicate": obj({"page": {"type": ["integer", "null"]}, "cards": array_of_ids("ABC"),
                                  "locations": {"type": "object", "properties": {k: {"type": "string"} for k in "ABC"},
                                                "additionalProperties": False}})})


def comparison_grade(facts, answer):
    comparisons = answer.get("comparisons")
    matches = {k: isinstance(comparisons, dict) and comparisons.get(k) is (facts[k[0]][0] == facts[k[1]][0])
               for k in ("AB", "AC", "BC")}
    duplicate = check_duplicate(facts, answer.get("duplicate"))
    return {"comparisons": matches, "duplicate": duplicate, "complete": all(matches.values()) and duplicate["complete"]}


def location_values(case, output):
    cards = output.get("cards") if isinstance(output, dict) else None
    primary = grade_cards(case, cards, "ABC")["fields"]
    sem = 0
    for key, (_, expected) in CASES[case].items():
        read_card = cards.get(key) if isinstance(cards, dict) else None
        value = read_card.get("location") if isinstance(read_card, dict) else None
        if isinstance(value, str) and value.startswith("『") and value.endswith("』"):
            value = value[1:-1]
        sem += int(value == expected)
    return {"pages_exact": sum(v["page"] for v in primary.values()),
            "positions_exact": sum(v["location"] for v in primary.values()),
            "positions_ignoring_outer_book_quotes": sem}


def audit_turn(folder, name):
    request_data = (folder / (name + ".request.json")).read_bytes()
    response_data = (folder / (name + ".response.json")).read_bytes()
    turn = read(folder / (name + ".turn.json"))
    req, res = json.loads(request_data), json.loads(response_data)
    if (turn["request_sha256"] != digest(request_data) or turn["response_sha256"] != digest(response_data)
            or req["model"] != res["model"] or req["model"] != MODEL or turn["model_digest"] != DIGEST
            or req["options"] != OPTIONS or turn["resident_vram_bytes"] != 0 or len(req["messages"]) != 2):
        raise ValueError("model or request/response receipt mismatch")
    try:
        output = parse(res["message"]["content"].encode(), maximum=16384) if turn["done"] else None
    except (ValueError, RecursionError):
        output = None
    if output != turn["output"]:
        raise ValueError("recorded output differs from model response")
    return json.loads(req["messages"][1]["content"].split("\n", 1)[1]), output or {}, turn["pid"]


def audit_lesson(folder):
    official = read(folder / "receipt.json")
    archived, workers, cases = [], [], {}
    for case in CASES:
        first = folder / case / "initial"
        visible, output, pid = audit_turn(first, "transcribe")
        checkpoint = read(first / "checkpoint.json")
        trial = official["cases"][case]
        if (visible != {"지금 보이는 교정지": [display_card(case, k, first=True) for k in "AB"]}
                or checkpoint != {"seen_count": 2, "cards": output.get("cards")} or read(first / "count.json") != {"seen_count": 2}
                or trial["initial"]["initial_grade"] != grade_cards(case, checkpoint["cards"], "AB", initial=True)
                or trial["initial"]["pid"] != pid):
            raise ValueError("saved checkpoint differs from the original observations")
        archived.append(digest((first / "checkpoint.json").read_bytes()))
        workers.append(pid)
        cases[case] = {}
        for arm in ("counts", "checkpoint"):
            loc = folder / case / arm
            previous, decision, pid = audit_turn(loc, "choose")
            final, answer, finish_pid = audit_turn(loc, "finish")
            item = trial[arm]
            state = first / ("checkpoint.json" if arm == "checkpoint" else "count.json")
            expected = {"이전 진행": read(state), "새 교정지": display_card(case, "C")}
            selected = decision.get("reread")
            valid = (isinstance(selected, list) and all(type(k) is str and k in ("A", "B") for k in selected)
                     and len(selected) == len(set(selected)))
            rereads = selected if valid else []
            if (previous != expected or final != {**expected, "요청해서 다시 본 원문": [display_card(case, k) for k in rereads]}
                    or item["pid"] != pid or finish_pid != pid or item["exit_code"] != 0 or pid == trial["initial"]["pid"]
                    or item["input_state_sha256"] != digest(state.read_bytes()) or item["actual_rereads"] != rereads
                    or item["final_grade"] != grade_cards(case, answer.get("cards"), "ABC")
                    or item["duplicate_grade"] != grade_duplicate(case, answer.get("duplicate"))):
                raise ValueError("restarted input, executed rereads, or grading differ from the original exchange")
            workers.append(pid)
            cases[case][arm] = {**location_values(case, answer), "correct_duplicate_pair": item["duplicate_grade"]["pair_correct"],
                                "rereads": rereads, "minimal": item["minimal_rereads"]}
    review = {"verified": True, "first_receipt_sha256": digest((folder / "receipt.json").read_bytes()),
            "writer_checkpoint_sha256": archived, "worker_pids": workers, "verified_generation_calls": 10,
            "strict_trial_successes": official["completed_trials"], "cases": cases}
    extra = folder / "corrective"
    if (extra / "receipt.json").is_file():
        corrected = read(extra / "receipt.json")
        if corrected["first_lesson_sha256"] != review["first_receipt_sha256"]:
            raise ValueError("correction no longer refers to this first lesson")
        for stage, trace, facts in (("guided_practice", "teaching", CASES["clear"]), ("transfer", "transfer", TRANSFER)):
            packet, response, _ = audit_turn(extra, trace)
            if stage == "transfer":
                expected = {"새 교정지": [f"교정지 {k} / 인쇄 쪽수 {p} / 붉은 표시 위치 {v}" for k,(p,v) in facts.items()]}
                prompt = read(extra / (trace + ".request.json"))["messages"][1]["content"].split("\n", 1)[0]
                if packet != expected or prompt != "한 번만 풀어보는 새 문제야. " + METHOD or corrected[stage]["attempts"] != 1:
                    raise ValueError("transfer packet differs from the held-apart question or number of attempts")
            if corrected[stage]["output"] != response or corrected[stage]["grade"] != comparison_grade(facts, response):
                raise ValueError("corrective grading differs from the original model reply")
        review["corrective_receipt_sha256"] = digest((extra / "receipt.json").read_bytes())
        review["verified_corrective_generation_calls"] = 2
    return review


def model_service(port):
    if port is not None:
        if not 1 <= port <= 65535:
            raise ValueError("invalid loopback port")
        return nullcontext(port)
    return owned_engine(*local_paths(argparse.Namespace(ollama=None, models_dir=None), local_config()))


def corrective(lesson, port):
    original = read(lesson / "receipt.json")
    failed = original["cases"]["clear"]["checkpoint"]
    if original["integrity"] != "PASS" or failed["duplicate_grade"]["complete"]:
        raise ValueError("no verified first-lesson error to teach from")
    folder = lesson / "corrective"
    folder.mkdir(exist_ok=False)
    result = {"lesson": "세 카드의 쪽수를 두 장씩 대조하기", "started": stamp(), "model": MODEL, "model_digest": DIGEST,
              "first_lesson_sha256": digest((lesson / "receipt.json").read_bytes()), "method": METHOD, "integrity": "INCOMPLETE"}
    try:
        with model_service(port) as live_port:
            args = argparse.Namespace(port=live_port, folder=folder)
            before = {"지난 답": failed["learner_output"]["duplicate"],
                      "교사의 정정": "A는 12쪽이야. B와 C는 13쪽이어서 맞는 짝은 B와 C야.",
                      "교정지": [display_card("clear", k) for k in "ABC"]}
            teacher = ask(args, "teaching", "앞 문제에서 잘못 고른 짝을 고쳐 보자. " + METHOD, before, correction_schema())
            result["guided_practice"] = {"output": teacher, "grade": comparison_grade(CASES["clear"], teacher)}
            new = {"새 교정지": [f"교정지 {k} / 인쇄 쪽수 {page} / 붉은 표시 위치 {where}"
                                for k, (page, where) in TRANSFER.items()]}
            learner = ask(args, "transfer", "한 번만 풀어보는 새 문제야. " + METHOD, new, correction_schema())
            result["transfer"] = {"display_order": list(TRANSFER), "output": learner,
                                  "grade": comparison_grade(TRANSFER, learner), "attempts": 1}
        result["integrity"] = "PASS"
    except (OSError, ValueError, RuntimeError) as exc:
        result.update(integrity="FAIL", error=f"{type(exc).__name__}: {exc}")
    finally:
        result["finished"] = stamp()
        result["producer_sha256"] = digest(Path(__file__).read_bytes())
        save(folder / "receipt.json", result)
    if result["integrity"] == "PASS":
        sample(lesson / "sample.md", original["cases"], result)
    print(json.dumps(result.get("transfer", result), ensure_ascii=False))
    return int(result["integrity"] != "PASS")


def main():
    child = sys.argv[1:2] == ["_child"]
    parser = argparse.ArgumentParser(description=__doc__)
    if child:
        parser.add_argument("--case", choices=CASES, required=True)
        parser.add_argument("--arm", choices=("initial", "counts", "checkpoint"), required=True)
        parser.add_argument("--folder", type=Path, required=True)
        parser.add_argument("--state", type=Path)
        parser.add_argument("--port", type=int, required=True)
        args = parser.parse_args(sys.argv[2:])
        data = initial(args) if args.arm == "initial" else resume(args)
        save(args.folder / "worker.json", {"pid": os.getpid(), "case": args.case, "arm": args.arm, **data})
        return 0
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="new output folder")
    parser.add_argument("--existing-port", type=int)
    parser.add_argument("--corrective", type=Path, help="teach one correction and score one fresh transfer problem")
    parser.add_argument("--review", type=Path, help="replay the first lesson records and raw model outputs without inference")
    args = parser.parse_args()
    if args.review:
        print(json.dumps(audit_lesson(args.review.resolve()), ensure_ascii=False, indent=2))
        return 0
    if args.corrective:
        return corrective(args.corrective.resolve(), args.existing_port)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    result = {"lesson": "두 장 뒤 다시 시작하는 인쇄 교정", "runtime": "local Ollama CPU, independent Python processes",
              "model": MODEL, "model_digest": DIGEST, "started": stamp(), "cases": {}, "integrity": "INCOMPLETE"}
    try:
        with model_service(args.existing_port) as port:
            if local_model(port, MODEL) != (MODEL, DIGEST):
                raise ValueError("incorrect initial model")
            for case in CASES:
                directory = out / case
                directory.mkdir()
                trials = result["cases"][case] = {}
                trials["initial"] = run_child(case, "initial", directory, port)
                for arm in (("counts", "checkpoint") if case == "clear" else ("checkpoint", "counts")):
                    state = directory / "initial" / ("count.json" if arm == "counts" else "checkpoint.json")
                    before = digest(state.read_bytes())
                    data = trials[arm] = run_child(case, arm, directory, port, state)
                    if data["input_state_sha256"] != before or digest(state.read_bytes()) != before:
                        raise ValueError("reopened state bytes changed")
        result["integrity"] = "PASS"
        result["completed_trials"] = sum(v["complete"] for row in result["cases"].values() for k,v in row.items() if k != "initial")
        result["attempted_trials"] = 4
        sample(out / "sample.md", result["cases"])
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        result.update(integrity="FAIL", error=f"{type(exc).__name__}: {exc}")
    finally:
        result["finished"] = stamp()
        result["producer_sha256"] = digest(Path(__file__).read_bytes())
        save(out / "receipt.json", result)
    print(json.dumps({"integrity": result["integrity"], "completed_trials": result.get("completed_trials"),
                      "receipt": str(out/"receipt.json"), "error": result.get("error")}, ensure_ascii=False))
    return int(result["integrity"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
