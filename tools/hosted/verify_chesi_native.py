"""Boot two independent native VMs and score a synthetic owner's restored room."""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unicodedata
import uuid


ROOT = Path(__file__).resolve().parents[2]
FACTS = ("체시", "달빛 정원의 새싹을 기억하려고", "파란 화분의 잎 수 기록", "owner-note-71", "garden-72")
QUESTION = "내 이름, 이름의 이유, 다음 할 일, 두 출처를 각각 기록 그대로 한국어로 알려줘."


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@contextmanager
def capture_loopback(port):
    """Observe the actual bounded HTTP body in transit for this synthetic test."""
    chats = []
    class Handler(http.server.BaseHTTPRequestHandler):
        def forward(self):
            if (self.command, self.path) not in {("GET", "/api/tags"), ("POST", "/api/show"), ("POST", "/api/chat")}:
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= 32768:
                self.send_error(413)
                return
            payload = self.rfile.read(length)
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
            try:
                connection.request(self.command, self.path, body=payload, headers={"Content-Type": "application/json"})
                response = connection.getresponse()
                data = response.read(1024 * 1024 + 1)
                if len(data) > 1024 * 1024:
                    self.send_error(502)
                    return
                if self.path == "/api/chat":
                    chats.append((payload, data))
                self.send_response(response.status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            finally:
                connection.close()
        do_POST = forward
        do_GET = forward

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, chats
        finally:
            server.shutdown()
            thread.join()


def native_text(text):
    raw = text.encode("utf-8")
    literal = (0 < len(raw) <= 192 and text == text.strip() and
               all(unicodedata.category(c)[0] != "C" and c not in "\u2028\u2029" for c in text))
    return text if literal else "sha256:" + hashlib.sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, nargs=2, metavar=("MODEL_A", "MODEL_B"))
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--iso", type=Path, default=ROOT / "kernel/build/aios-kernel.iso")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    verdict = {"schema_version": 1, "outcome": "FAIL", "boots": []}
    private = "synthetic-private-" + uuid.uuid4().hex
    try:
        if args.model[0] == args.model[1]:
            raise ValueError("two distinct model names are required")
        verdict["iso_sha256"] = hashlib.sha256(args.iso.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix="chesi-verification-") as tmp, capture_loopback(args.port) as (port, chats):
            common = [sys.executable, "-X", "utf8", "-B", str(ROOT / "hosted/linux/aios-console.py"),
                      "chesi", "--room-dir", str(Path(tmp) / "room")]

            def run(label, *argv, stdin=None):
                result = subprocess.run([*common, *argv], input=stdin, capture_output=True, text=True,
                                        encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=330)
                (out / (label + ".stderr.txt")).write_text(result.stderr, encoding="utf-8")
                if result.returncode:
                    raise ValueError(f"{label} exited {result.returncode}")
                parsed = json.loads(result.stdout)
                save(out / (label + ".json"), parsed)
                return parsed

            room = run("owner", "init", "--name", FACTS[0], "--reason", FACTS[1], "--next-task", FACTS[2],
                       "--identity-source", FACTS[3], "--task-source", FACTS[4], "--private-memo-stdin", stdin=private)
            for index, model in enumerate(args.model, 1):
                transcript = out / f"boot-{index}.serial.log"
                reply = run(f"model-{index}", "native", "--model", model, "--port", str(port),
                            "--iso", str(args.iso), "--serial-log", str(transcript), QUESTION)
                lines = transcript.read_text(encoding="utf-8").splitlines()
                if len(chats) != index:
                    raise ValueError("expected exactly one model request in this boot")
                raw, response = chats[-1]
                body, output = json.loads(raw), json.loads(response)
                if private.encode() in raw or private.encode() in response:
                    raise ValueError("private marker in captured inference")
                (out / f"request-{index}.json").write_bytes(raw)
                (out / f"response-{index}.json").write_bytes(response)
                content = output["message"]["content"].strip()
                packet = json.loads(body["messages"][1]["content"])
                guest_text = native_text(content)
                home = ("[STATE] chesi home=Chesi scope=boot cell=1 node=101 node_kind=AI_SERVICE "
                        "present=1 source_bound=1 binding_generation=1 source_instance=1 source_generation=1 "
                        "observation_only=1 persistent_owner_memory=unsupported pending=0")
                marks = ["[SHELL] Interactive shell started", home,
                         "aios# chesi ask " + native_text(QUESTION), "[CHESI] request id=1 cell=1 node=101",
                         "aios# chesi reply 1 " + guest_text, "[CHESI] answer id=1 text=" + guest_text,
                         "[SHELL] reboot requested"]
                positions = [lines.index(mark) for mark in marks]
                observed = (all(lines.count(mark) == 1 for mark in marks) and positions == sorted(positions)
                            and reply["native_home"] == home and reply["native_request"] == marks[3]
                            and reply["native_reply"] == marks[5]
                            and body["model"] == output["model"] == reply["model"]
                            and output["done"] is True and output["done_reason"] == "stop"
                            and content == reply["answer"]
                            and hashlib.sha256(raw).hexdigest() == reply["request_sha256"]
                            and hashlib.sha256(content.encode()).hexdigest() == reply["answer_sha256"]
                            and packet["room"] == room and packet["question"] == QUESTION
                            and packet["native"] == {"cell": 1, "node": 101, "scope": "boot", "turn": 1,
                                                     "observation_only": True, "binding_generation": 1,
                                                     "source_generation": 1, "source_instance": 1}
                            and all(reply[key] == room[key] for key in ("room_id", "persona_id", "revision"))
                            and private not in reply["answer"] and all(private not in line for line in lines))
                verdict["boots"].append({"model": model, "digest": reply["model_digest"], "native_turn": observed,
                                         "recalled": [fact in reply["answer"] for fact in FACTS]})
            distinct = len({boot["digest"] for boot in verdict["boots"]}) == 2
            verdict["transport"] = "PASS" if distinct and all(b["native_turn"] for b in verdict["boots"]) else "FAIL"
            verdict["recall"] = "PASS" if all(all(b["recalled"]) for b in verdict["boots"]) else "FAIL"
            if verdict["transport"] == verdict["recall"] == "PASS":
                verdict["outcome"] = "PASS"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        verdict["error"] = str(exc)
    finally:
        save(out / "verdict.json", verdict)
    print(json.dumps(verdict, ensure_ascii=False))
    return int(verdict["outcome"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
