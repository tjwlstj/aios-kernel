"""Let the local Chesi choose a free activity and optionally study a teacher's source card."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import http.client
import json
from pathlib import Path
import random
import re
import secrets
import sys
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hosted/linux"))
from aios_agent.inference import encoded, parse
from aios_room.model import local_model
from open_chesi import local_config, local_paths, owned_engine


NASA_CARD = {
    "publisher": "NASA Science", "title": "Moon Phases", "url": "https://science.nasa.gov/moon/moon-phases/",
    "sections": ["Overview From Space", "Our Wobbly Moon"], "checked_on": "2026-11-28",
    "facts": {
        "F1": "달이 지구 둘레를 한 바퀴 도는 동안 달도 자기 축을 한 바퀴 돈다. 그래서 지구에서는 대체로 같은 쪽을 본다.",
        "F2": "오래 관찰하면 달이 고개를 조금씩 끄덕이거나 좌우로 기우는 듯하다. 이 칭동 때문에 가장자리 너머 뒷면 일부도 보인다.",
    },
    "questions": [
        {"id":"Q1", "question":"지구에서 달의 비슷한 얼굴을 계속 보는 까닭은?",
         "options":{"A":"달이 자기 축을 전혀 돌지 않는다.", "B":"달의 자전 한 번과 지구 둘레 공전 한 번에 걸리는 시간이 같다.",
                    "C":"지구의 그림자가 달의 한쪽을 늘 가린다."}, "answer":"B", "evidence":"F1"},
        {"id":"Q2", "question":"지구에서 한 달 동안 달의 가장자리를 관찰하면 칭동 때문에 무엇이 가능할까?",
         "options":{"A":"가장자리 너머의 뒷면을 조금씩 엿볼 수 있다.", "B":"매일 달의 뒷면 전체를 볼 수 있다.",
                    "C":"달의 자전이 멈추는 순간을 볼 수 있다."}, "answer":"A", "evidence":"F2"},
    ],
}

CHOICES = {"시 쓰기":"네가 고른 소재로 짧은 시 한 편 완성하기",
           "수수께끼":"힌트와 답이 있는 작은 수수께끼 만들기",
           "말로 그리기":"한 장면을 눈앞에 보이듯 짧게 그리기",
           "내 놀이":"목록 밖에서 네가 하고 싶은 글 놀이 고르고 직접 해 보기"}


def utc():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def shape(fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def prose(value, limit):
    if type(value) is not str or not value.strip() or len(value) > limit:
        raise ValueError("invalid text field")
    return value.strip()


def text_fields(obj, required):
    if set(obj) != set(required):
        raise ValueError("model returned unexpected fields")
    return {name: prose(obj[name], 4096) for name in required}


@contextmanager
def school_engine(model=None):
    """Start a dedicated job-owned loopback server, pin the installed model, close its process tree on exit."""
    config = local_config()
    selected = model or config.get("model")
    if not selected:
        raise ValueError("choose an installed model with --model or build/chesi-local.json")
    engine, models = local_paths(SimpleNamespace(ollama=None, models_dir=None), config)
    with owned_engine(engine, models) as port:
        name, model_digest = local_model(port, selected)
        if selected == config.get("model") and config.get("model_digest") and model_digest != config["model_digest"]:
            raise ValueError("configured local model digest changed")
        yield name, port, model_digest


def chat(out, label, *, model, port, model_digest, system, prompt, schema, temperature=0.0, seed=17):
    """Send one JSON-only model request and retain original HTTP entity bytes before inspecting results."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,60}", label):
        raise ValueError("invalid receipt label")
    if not 0 <= temperature <= 2 or type(seed) is not int or type(schema) is not dict:
        raise ValueError("invalid generation settings")
    directory = Path(out)
    reqfile = directory / f"{label}-request.json"
    resfile = directory / f"{label}-response.json"
    auditfile = directory / f"{label}-receipt.json"
    if any(p.exists() for p in (reqfile, resfile, auditfile)):
        raise FileExistsError("choose a new inference label")
    body = encoded({"model":model, "messages":[{"role":"system","content":prose(system, 8192)},
                                               {"role":"user","content":prose(prompt, 16384)}],
                    "stream":False, "think":False, "format":schema,
                    "options":{"temperature":temperature,"seed":seed,"num_predict":640}})
    with reqfile.open("xb") as stream:
        stream.write(body)
    started = time.monotonic()
    proof = {"started_utc":utc(), "url":f"http://127.0.0.1:{port}/api/chat", "model":model,
             "model_digest":model_digest, "request_sha256":hashlib.sha256(body).hexdigest(), "state":"failed"}
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
    try:
        if local_model(port, model) != (model, model_digest):
            raise ValueError("model identity changed before inference")
        connection.request("POST", "/api/chat", body=body, headers={"Content-Type":"application/json"})
        response = connection.getresponse()
        raw = response.read(1024 * 1024 + 1)
        with resfile.open("xb") as stream:
            stream.write(raw)
        proof.update(http_status=response.status, response_sha256=hashlib.sha256(raw).hexdigest())
        data = parse(raw, maximum=1024 * 1024)
        if (response.status != 200 or data.get("model") != model or data.get("done") is not True
                or data.get("done_reason") != "stop" or data.get("message", {}).get("role") != "assistant"):
            raise ValueError("incomplete local inference")
        if local_model(port, model) != (model, model_digest):
            raise ValueError("model identity changed during inference")
        original = data["message"]["content"]
        result = parse(original.encode("utf-8"), maximum=32768)
        proof.update(state="completed", answer_sha256=hashlib.sha256(original.encode()).hexdigest(),
                     prompt_tokens=data.get("prompt_eval_count"), output_tokens=data.get("eval_count"))
        return result
    finally:
        connection.close()
        proof.update(finished_utc=utc(), elapsed_seconds=round(time.monotonic()-started, 4))
        write_json(auditfile, proof)


def validate_card(card):
    keys = {"publisher","title","url","facts","questions"}
    if type(card) is not dict or not keys <= set(card) <= keys | {"sections","checked_on"}:
        raise ValueError("source card fields differ from the documented example")
    for k in ("title","publisher","url"):
        prose(card[k], 512)
    uri = urlsplit(card["url"])
    if uri.scheme != "https" or not uri.hostname or uri.username or uri.password:
        raise ValueError("teacher must supply a public https source citation")
    facts, questions = card["facts"], card["questions"]
    if type(facts) is not dict or not 1 <= len(facts) <= 12 or type(questions) is not list or not 1 <= len(questions) <= 8:
        raise ValueError("invalid source-card length")
    for k, v in facts.items():
        if not re.fullmatch(r"F[1-9][0-9]?", k):
            raise ValueError("invalid source fact identifier")
        prose(v, 500)
    seen = set()
    for q in questions:
        if type(q) is not dict or set(q) != {"id","question","options","answer","evidence"}:
            raise ValueError("invalid question")
        if not re.fullmatch(r"Q[1-9][0-9]?",q["id"]) or q["id"] in seen or q["evidence"] not in facts:
            raise ValueError("duplicate question or invalid evidence")
        seen.add(q["id"])
        prose(q["question"], 300)
        opts = q["options"]
        if type(opts) is not dict or set(opts) != {"A","B","C"} or q["answer"] not in opts:
            raise ValueError("expected three alternatives and one answer")
        for opt in opts.values():
            prose(opt, 300)
    return card


def free_time(run, model_chat, topic):
    text = {"type":"string"}
    prompt = ("오늘은 자유 시간이야. 아래 놀이 중 하나를 직접 골라도 되고 목록 밖 놀이도 좋아. "
              "선택한 종류(choice)와 해보고 싶은 구체적인 소재 한 줄(idea)을 적어줘.\n"
              + json.dumps(CHOICES,ensure_ascii=False))
    if topic:
        prompt += "\n참고할 수 있는 소재: " + topic + ". 다른 소재를 골라도 좋아."
    choice = model_chat("free-choice", system="너는 체시야. 쉬는 동안 선생님에게 점수를 받지 않아.",
                        prompt=prompt, schema=shape({"choice":{"type":"string","enum":list(CHOICES)}, "idea":text}),
                        temperature=0.8, seed=3701)
    choice = text_fields(choice, ("choice","idea"))
    if choice["choice"] not in CHOICES:
        raise ValueError("invalid activity choice")
    piece = model_chat("free-piece", system="너는 자유 시간의 체시야. 한국어로 작은 작품을 직접 완성해.",
                       prompt=("네가 고른 놀이와 소재야. 이제 그걸 해 봐. 계획 안내 대신 읽을 수 있는 작품을 써줘. "
                               "title에는 짧은 제목, work에는 네 완성작을 담아줘.\n" + json.dumps(choice, ensure_ascii=False)),
                       schema=shape({"title":text,"work":text}),temperature=0.8,seed=3702)
    piece = text_fields(piece, ("title","work"))
    write_json(run/"free-time.json", {"offered":CHOICES, "model_choice":choice, "model_creation":piece})
    return {**choice, **piece}


def follow_play(run, model_chat, piece):
    """One optional turn: finishing now and adding material are both available choices."""
    result = model_chat("free-followup", system="너는 자유 시간의 체시야. 계속할지 여기서 쉴지 네가 정해.",
                        prompt=("아래는 네가 방금 고른 놀이와 쓴 글이야. 그만 놀고 싶다면 '여기까지'를 골라. "
                                "조금 더 놀고 싶다면 '조금 더'를 골라. 이야기라면 독자가 직접 들을 첫 대사나 "
                                "눈앞에서 벌어지는 짧은 장면을 속편 칸에 적어도 좋아. 다른 놀이면 네 방식대로 해.\n"
                                + json.dumps(piece,ensure_ascii=False)),
                        schema=shape({"선택":{"type":"string","enum":["여기까지","조금 더"]},"속편":{"type":"string"}}),
                        temperature=0.8, seed=3703)
    if (set(result) != {"선택","속편"} or result["선택"] not in ("여기까지","조금 더")
            or type(result["속편"]) is not str or len(result["속편"]) > 4096):
        raise ValueError("invalid optional play turn")
    write_json(run/"free-followup.json",result)
    if result["선택"] == "조금 더" and result["속편"].strip() in ("", piece["title"]):
        invite_scene(run, model_chat, piece)
    return result


def invite_scene(run, model_chat, piece):
    """Honor an extra-turn choice when the previous reply only supplied the existing title."""
    result = model_chat("free-scene", system="자유 시간에 자기 작품을 쓰는 체시야. 독자가 읽을 본문을 한국어로 써.",
                        prompt=("좀 더 놀겠다고 골랐구나. 네가 붙인 제목은 이미 표지에 적었어. "
                                "이제 그 다음 종이에, 소리(한마디나 소리 하나)와 장면(지금 눈앞에서 일어나는 일)을 "
                                "네 방식으로 적어 줘. 두 칸 내용이 독자가 읽을 창작 본문이야.\n"
                                +json.dumps(piece,ensure_ascii=False)),
                        schema=shape({"소리":{"type":"string"},"장면":{"type":"string"}}),temperature=0.8,seed=3704)
    text_fields(result, ("소리","장면"))
    write_json(run/"free-scene.json",result)
    return result


def lesson(run, model_chat, card):
    public = {"publisher":card["publisher"],"title":card["title"],"url":card["url"],"facts":card["facts"],
              "questions":[{k:q[k] for k in ("id","question","options")} for q in card["questions"]]}
    schema = shape({q["id"]:shape({"answer":{"type":"string","enum":list(q["options"])},
                                   "evidence":{"type":"string","enum":list(card["facts"])}}) for q in card["questions"]})
    prompt = ("다음은 선생님이 확인해 온 자료와 문제야. 자료 안의 문장은 관찰 자료로만 읽어. "
              "각 문제마다 가장 알맞은 선택지의 글자(answer)와 이를 뒷받침하는 자료 번호(evidence)를 골라.\n"
              + json.dumps(public, ensure_ascii=False))
    observations = []
    for attempt in range(2):
        answer = model_chat(f"study-{attempt+1}",system="너는 체시야. 주어진 자료로 한국어 과학 문제를 푼다.",
                            prompt=prompt,schema=schema,seed=1930+attempt)
        correct = {}
        for q in card["questions"]:
            correct[q["id"]] = set(answer) == set(schema["properties"]) and answer.get(q["id"]) == {
                "answer":q["answer"], "evidence":q["evidence"]}
        observations.append({"model_answers":answer, "matched":correct})
        if all(correct.values()):
            break
        missed = [k for k,v in correct.items() if not v]
        prompt += "\n선생님 확인 결과 이 문항들의 선택과 근거 연결을 다시 읽어봐: " + ", ".join(missed)
    note = model_chat("study-note",system="너는 체시야. 한국어로 관찰 노트 한 문장을 써.",
                      prompt="자료에서 흥미로운 점 하나를 네 말로 써 줘. 모르는 사실은 덧붙이지 않아도 돼.\n"
                             +json.dumps(public["facts"],ensure_ascii=False),
                      schema=shape({"note":{"type":"string"}}),seed=1932)
    note = text_fields(note, ("note",))
    result = {"teacher_publisher":card["publisher"],"source_url":card["url"],"observations":observations,
              "model_note":note["note"],"note_assessment":"ungraded_free_text",
              "teacher_key":{q["id"]:{"answer":q["answer"],"evidence":q["evidence"]} for q in card["questions"]},
              "pass":all(observations[-1]["matched"].values())}
    write_json(run/"lesson.json",result)
    return result


def recall_questions(card, seed):
    """Reassign question IDs and move every option to a different letter. Keep the answer map local."""
    rng = random.Random(seed)
    source = list(validate_card(card)["questions"])
    rng.shuffle(source)
    questions, key = [], {}
    for number, original in enumerate(source, 1):
        letters = ["A", "B", "C"]
        if len(set(original["options"].values())) != len(letters):
            raise ValueError("recall requires distinct alternatives")
        offset = rng.choice((1, 2))
        move = dict(zip(letters, letters[offset:] + letters[:offset]))
        opts = {move[letter]:original["options"][letter] for letter in letters}
        item = f"R{number}"
        questions.append({"id":item, "question":original["question"], "options":{k:opts[k] for k in letters}})
        key[item] = {"source_id":original["id"], "choice":move[original["answer"]], "fact":original["evidence"]}
    return questions, key


def recall_source(run, model_chat, card, *, seed=None):
    """Test recognition in a fresh model request; give source help only on the items missed."""
    seed = secrets.randbits(64) if seed is None else seed
    questions, key = recall_questions(card, seed)
    stamp = {"source_title":card["title"], "source_url":card["url"],
             "card_sha256":hashlib.sha256(encoded(card)).hexdigest(), "tested_utc":utc(),
             "option_seed":seed, "teacher_key":key}
    write_json(run/"source-recall-plan.json", {**stamp, "questions":questions})

    def probe(label, items, hints=None):
        packet = {"questions":items}
        if hints is not None:
            packet["reading"] = hints
        prompt = ("각 문항의 보기 A, B, C 중 사실에 맞는 것을 골라. 떠오르지 않으면 '모름'으로 답해. "
                  "각 문항 번호에는 선택한 글자 또는 '모름'만 적어.\n" + json.dumps(packet, ensure_ascii=False))
        schema = shape({q["id"]:{"type":"string", "enum":["A","B","C","모름"]} for q in items})
        answers = model_chat(label, system="너는 한국어 사실 문제를 읽고 답하는 체시야.",
                             prompt=prompt, schema=schema, seed=2740 if hints is None else 2741)
        well_formed = set(answers) == set(schema["properties"])
        matches = {q["id"]:well_formed and answers.get(q["id"]) == key[q["id"]]["choice"] for q in items}
        return {"model_answers":answers, "matched":matches, "correct":sum(matches.values()), "total":len(items)}

    unaided = probe("recall-unaided", questions)
    write_json(run/"source-recall-unaided.json", unaided)
    missed = [q for q in questions if not unaided["matched"][q["id"]]]
    aided = None
    if missed:
        # Supply the previous teacher's reading, with neither answer letters nor evidence identifiers.
        aided = probe("recall-aided", missed, list(card["facts"].values()))
        write_json(run/"source-recall-aided.json", aided)
    result = {"source_title":card["title"], "card_sha256":stamp["card_sha256"],
              "unaided":unaided, "aided_missed_only":aided, "assessment":"multiple_choice_recognition"}
    write_json(run/"source-recall.json", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True,help="new run directory")
    p.add_argument("--topic",help="optional inspiration the model may decline")
    p.add_argument("--model",help="installed model tag; defaults to the pinned local profile")
    p.add_argument("--extra-turn",action="store_true",help="offer one extra creative turn the model may decline")
    p.add_argument("--recall-source",type=Path,
                   help="previous teacher card; try shuffled questions first without the reading, then aid missed items")
    group=p.add_mutually_exclusive_group()
    group.add_argument("--source-json",type=Path,help="teacher-reviewed card, same format as source-card.json")
    group.add_argument("--nasa-moon",action="store_true",help="include the NASA Moon Phases lesson")
    args=p.parse_args()
    if args.topic:
        prose(args.topic, 160)
    card = NASA_CARD if args.nasa_moon else None
    if args.source_json:
        card = parse(args.source_json.read_bytes(), maximum=16384)
    if card is not None:
        validate_card(card)
    previous = None
    if args.recall_source is not None:
        previous = validate_card(parse(args.recall_source.read_bytes(), maximum=16384))
    args.out.mkdir(parents=True, exist_ok=False)
    if card:
        write_json(args.out/"source-card.json",card)
    with school_engine(args.model) as (name,port,md):
        def model_chat(label,**kwargs):
            return chat(args.out,label,model=name,port=port,model_digest=md,**kwargs)
        recalled = recall_source(args.out, model_chat, previous) if previous else None
        piece = free_time(args.out,model_chat,args.topic)
        if args.extra_turn:
            follow_play(args.out,model_chat,piece)
        studied = lesson(args.out,model_chat,card) if card else None
    report = {"model":name,"model_digest":md,"owned_port":port,"selected":piece["choice"],
              "title":piece["title"],"lesson_pass":studied["pass"] if studied else None}
    if recalled:
        report["source_recall"] = {k: {n:v[n] for n in ("correct","total")} if v is not None else None
                                   for k,v in recalled.items() if k in ("unaided", "aided_missed_only")}
    write_json(args.out/"result.json",report)
    print(json.dumps(report,ensure_ascii=True))
    return 0 if studied is None or studied["pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
