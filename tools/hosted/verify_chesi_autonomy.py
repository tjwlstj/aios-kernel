"""Exercise the unattended public worker with two real native boots and a local model."""
import argparse
from contextlib import closing, contextmanager
import hashlib
import http.client
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zlib

from verify_chesi_native import FACTS, ROOT, native_text, save

sys.path.insert(0, str(ROOT / "tools/testkit"))
from lib.chesi_auto import STATUS, fields, text_section, verified_status
sys.path.insert(0, str(ROOT / "hosted/linux"))
from aios_room.learning import PRACTICE_QUALIFICATIONS


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def receipt(out, path):
    return {"file": path.relative_to(out).as_posix(), "bytes": path.stat().st_size,
            "sha256": sha(path.read_bytes())}


def read_model(port, name, out):
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as client:
        client.request("GET", "/api/tags")
        response = client.getresponse()
        raw = response.read(1024 * 1024 + 1)
        (out / "models.json").write_bytes(raw)
        require(response.status == 200 and len(raw) <= 1024 * 1024, "model inventory unavailable")
    model, = [x for x in json.loads(raw)["models"] if x["name"] == name]
    require(re.fullmatch("[a-f0-9]{64}", model["digest"]), "model digest malformed")
    return model["digest"]


@contextmanager
def observe(port, out):
    chats, wire = [], []
    class Proxy(http.server.BaseHTTPRequestHandler):
        def forward(self):
            allowed = {("GET", "/api/tags"), ("POST", "/api/show"), ("POST", "/api/chat")}
            length = int(self.headers.get("Content-Length", 0))
            if (self.command, self.path) not in allowed or not 0 <= length <= 32768:
                self.send_error(400)
                return
            body = self.rfile.read(length)
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=180)) as conn:
                conn.request(self.command, self.path, body, {"Content-Type": "application/json"})
                response = conn.getresponse()
                data = response.read(1024 * 1024 + 1)
                if len(data) > 1024 * 1024:
                    self.send_error(502)
                    return
                prefix = f"wire-{len(wire)+1:02d}-" + self.path.rsplit("/", 1)[-1]
                request_file, response_file = prefix + ".request", prefix + ".response.json"
                (out / request_file).write_bytes(body)
                (out / response_file).write_bytes(data)
                wire.append({"method": self.command, "path": self.path, "status": response.status,
                             "request": request_file, "response": response_file})
                if self.path == "/api/chat":
                    chats.append((body, data))
                self.send_response(response.status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        do_GET = do_POST = forward
        def log_message(self, *args):
            pass
    with http.server.HTTPServer(("127.0.0.1", 0), Proxy) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, chats, wire
        finally:
            server.shutdown()
            thread.join()
            save(out / "wire.json", wire)


def validate_wire(out, wire, name, digest, secret):
    for i, item in enumerate(wire):
        require(item["status"] == 200 and all(secret.encode() not in (out / item[k]).read_bytes()
                for k in ("request", "response")), "wire contains failed response or private marker")
        if item["path"] == "/api/tags":
            models = json.loads((out / item["response"]).read_bytes())["models"]
            local, = [m for m in models if m["name"] == name]
            require(local["digest"] == digest, "chat model digest changed")
        elif item["path"] == "/api/show":
            details = json.loads((out / item["response"]).read_bytes())
            require(json.loads((out / item["request"]).read_bytes()) == {"model": name}
                    and not details.get("remote_model") and not details.get("remote_host")
                    and details["details"]["format"] and details["details"]["parameter_size"],
                    "chat model identity or local weights changed")
        else:
            require(i >= 2 and [r["path"] for r in wire[i-2:i+3]] ==
                    ["/api/tags", "/api/show", "/api/chat", "/api/tags", "/api/show"],
                    "chat lacks bracketing model identity checks")


def scores(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return {table: [dict(row) for row in conn.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("room_paired_scores", "room_job_scores")}


def recall_score(content, room):
    identity, task = room["identity"] or {}, room["next_task"] or {}
    expected = {"name": identity.get("name"), "reason": identity.get("reason"),
                "identity_source": identity.get("source"), "next_task": task.get("text"),
                "task_source": task.get("source")}
    if content.startswith("```json\n") and content.endswith("\n```"):
        content = content[8:-4]
    try:
        value = json.loads(content)
    except ValueError:
        return 0
    if (not isinstance(value, dict) or set(value) - set(expected)
            or any(v is not None and type(v) is not str for v in value.values())):
        return 0
    return sum(k in value and value[k] == v for k, v in expected.items())


def cold_policy(digest, training_dir):
    qualification = PRACTICE_QUALIFICATIONS.get(("ko-room-recall-v1", digest))
    first = "labeled" if qualification and qualification["labeled"] > qualification["direct"] else "direct"
    if training_dir:
        require(qualification is not None, "training receipts supplied for an unqualified model")
        pairs = qualification["pairs"]
        raws = [(training_dir / f"train-{i}.json").read_bytes() for i in range(pairs)]
        require(sha(b"".join(raws)) == qualification["training_sha256"], "training receipt digest mismatch")
        observed = [json.loads(raw)["observation"] for raw in raws]
        for arm in ("direct", "labeled"):
            require(all(case[arm]["total"] == 5 for case in observed)
                    and sum(case[arm]["matched"] for case in observed) == qualification[arm],
                    "training receipt totals mismatch")
    return {"first": first, "qualification": qualification, "training_receipts_verified": bool(training_dir)}


def verify_boot(serial, chats, room, jobs, model, native_section, secret):
    lines = serial.read_text(encoding="utf-8").splitlines()
    start = "[SHELL] Interactive shell started"
    end = "[SHELL] reboot requested"
    home = ("[STATE] chesi home=Chesi scope=boot cell=1 node=101 node_kind=AI_SERVICE present=1 "
            "source_bound=1 binding_generation=1 source_instance=1 source_generation=1 "
            "observation_only=1 persistent_owner_memory=unsupported pending=0")
    require(all(lines.count(x) == 1 for x in (start, home, end))
            and lines.index(start) < lines.index(home) < lines.index(end), "ambiguous boot/home/reboot")
    require(not any(re.search(r"\[(?:PANIC|EXCEPTION)\]|kernel panic", line, re.I)
                    or secret in line for line in lines), "panic, exception or private marker on serial")
    done, = [line for line in lines if line.startswith("[CHESI] auto state=done ")]
    status = fields(done, "[CHESI] auto ", STATUS)
    verified_status(status, len(native_section), zlib.crc32(native_section), 1, "done", "verified")
    health = {"schema": "room-health-v1", "checks": 2, "passed": 2, "bytes": status["bytes"],
              "steps": status["steps"], "crc32": status["crc1"], "initial_chunk": status["initial_chunk"],
              "learned_chunk": status["learned_chunk"]}
    require(jobs["health"]["result"] == health, "persisted health differs from serial/ELF")
    cursor = lines.index(done) + 1
    recall = {}
    brief_seen = False
    turns = []
    for turn, (raw, response) in enumerate(chats, 1):
        body, output = json.loads(raw), json.loads(response)
        require(secret not in json.dumps([body, output]) and body["model"] == output["model"] == model
                and output["done"] is True and output["done_reason"] == "stop"
                and output["message"]["role"] == "assistant", "invalid/private inference")
        content = output["message"]["content"].strip()
        packet = json.loads(body["messages"][1]["content"])
        if "task" in packet:
            task = room["next_task"]
            require(not brief_seen and task and set(packet) == {"task", "source", "request"}
                    and packet["source"] == task["source"] and packet["task"] == task["text"],
                    "brief input differs from approved task and source")
            question = packet["request"]
            result = jobs["brief"]["result"]
            basis = {k: room[k] for k in ("room_id", "persona_id", "revision", "next_task")}
            signature = sha(json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
            answer = json.loads(content)
            require(set(answer) == {"steps"} and isinstance(answer["steps"], list) and 1 <= len(answer["steps"]) <= 3
                    and all(isinstance(step, str) and step.strip() for step in answer["steps"])
                    and result == {"schema": "room-brief-v1", "steps": answer["steps"], "source": task["source"],
                                   "task_sha256": signature}, "brief lacks verbatim model steps/owner provenance")
            strategy = "brief"
            brief_seen = True
        else:
            require(room == packet["room"] and packet["native"] == {
                "turn": turn, "cell": 1, "node": 101, "scope": "boot", "observation_only": True,
                "binding_generation": 1, "source_instance": 1, "source_generation": 1},
                "recall packet misses expected room/turn")
            question = packet["question"]
            strategy = "labeled" if "format" in body else "direct"
            require(strategy not in recall, "duplicate recall arm")
            recall[strategy] = recall_score(content, room)
        marks = ["aios# chesi ask " + native_text(question), f"[CHESI] request id={turn} cell=1 node=101",
                 f"aios# chesi reply {turn} " + native_text(content),
                 f"[CHESI] answer id={turn} text=" + native_text(content)]
        for mark in marks:
            cursor = lines.index(mark, cursor) + 1
        turns.append({"turn": turn, "strategy": strategy, "request_sha256": sha(raw),
                      "response_sha256": sha(response), "answer_sha256": sha(content.encode())})
    require(cursor <= lines.index(end) and len(chats) == sum(line.startswith("[CHESI] request ") for line in lines)
            == sum(line.startswith("[CHESI] answer ") for line in lines), "unmatched serial turn")
    require(brief_seen == ("brief" in jobs) and recall and jobs["recall"]["result"] ==
            {"schema": "room-recall-v1", "matched": max(recall.values()), "total": 5}, "recall score mismatch")
    return {"revision": room["revision"], "health": health, "turns": turns, "recall": recall}


def verify_counts(pop, boots, jobs, digest):
    pairs, selected = pop["room_paired_scores"], pop["room_job_scores"]
    require(len(selected) == len(boots) and len(pairs) == sum(len(b["recall"]) == 2 for b in boots),
            "missing/duplicate learned observations")
    paired_index = 0
    for boot, job, row in zip(boots, jobs, selected):
        arms = boot["recall"]
        best = max(arms, key=arms.get)
        require(row == {"job_id": job["job_id"], "model_digest": digest, "context": "ko-room-recall-v1",
                        "strategy": best, "matched": arms[best], "possible": 5, "paired": int(len(arms) == 2)},
                "selected learning row differs from observed numerical outcomes")
        if len(arms) == 2:
            require(pairs[paired_index] == {"origin": "job", "sample_id": job["job_id"], "model_digest": digest,
                    "context": "ko-room-recall-v1", "revision": boot["revision"], **arms},
                    "paired learning row differs from actual native observations")
            paired_index += 1


class PublicCLI:
    def __init__(self, out, room, verdict):
        self.out, self.verdict = out, verdict
        self.common = [sys.executable, "-X", "utf8", "-B", str(ROOT / "hosted/linux/aios-console.py"),
                       "chesi", "--room-dir", str(room)]

    def run(self, label, args, *, stdin=None, during=None, allowed=(0,)):
        stdout = self.out / (label + ".stdout.json")
        stderr = self.out / (label + ".stderr.txt")
        with stdout.open("wb") as output, stderr.open("wb") as errors:
            proc = subprocess.Popen([*self.common, *args], stdout=output, stderr=errors,
                                    stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                    start_new_session=os.name != "nt")
            event = {"phase": label, "pid": proc.pid, "stdin": "synthetic memo" if stdin else "DEVNULL",
                     "started_ns": time.monotonic_ns()}
            self.verdict["processes"].append(event)
            try:
                if during:
                    during(proc, stderr)
                proc.communicate(input=stdin.encode() if stdin is not None else None, timeout=400)
            finally:
                if proc.poll() is None:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
                    else:
                        os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=15)
                event.update(returncode=proc.returncode, ended_ns=time.monotonic_ns())
        require(proc.returncode in allowed, f"{label} exited {proc.returncode}; inspect stderr receipt")
        return json.loads(stdout.read_bytes())


def exercise(args, out, verdict):
    iso, elf = args.iso.resolve(), args.elf.resolve()
    qemu = (args.qemu or shutil.which("qemu-system-x86_64") or
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "qemu/qemu-system-x86_64.exe")
    qemu = Path(qemu).resolve(strict=True)
    section = text_section(elf.read_bytes())
    paths = [iso, elf, qemu, Path(__file__).resolve(), ROOT / "tools/hosted/verify_chesi_native.py",
             ROOT / "tools/testkit/lib/chesi_auto.py", ROOT / "hosted/linux/aios-console.py",
             ROOT / "hosted/linux/aios_agent/inference.py",
             *sorted((ROOT / "hosted/linux/aios_room").glob("*.py"))]
    def source_hashes():
        return {str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path): sha(path.read_bytes())
                for path in paths}
    verdict["sources"] = source_hashes()
    digest = read_model(args.port, args.model, out)
    verdict["model"] = {"name": args.model, "digest": digest}
    verdict["cold_policy"] = cold_policy(digest, args.training_dir)
    secret = "synthetic-private-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="aios-autonomy-") as tmp, observe(args.port, out) as (port, chats, wire):
        room = Path(tmp) / "room"
        db = room / "room.sqlite3"
        cli = PublicCLI(out, room, verdict)
        def run(label, *argv, **kwargs):
            return cli.run(label, list(argv), **kwargs)
        def worker(label, *extra, during=None):
            return run(label, "work", "run", "--iso", str(iso), "--qemu", str(qemu), "--model", args.model, "--port", str(port),
                       "--serial-log", str(out / (label + ".serial.log")), *extra, during=during, allowed=(0, 2))
        def jobs(label, revision, kinds):
            rows = run(label + "-list", "work", "list")
            current = [r for r in rows if r["revision"] == revision]
            require(sorted(r["kind"] for r in current) == sorted(kinds)
                    and all(r["origin"] == "maintenance" and r["state"] == "completed" for r in current),
                    label + " did not complete one of each expected maintenance job")
            return {r["kind"]: run(label + "-" + r["kind"], "work", "show", r["job_id"]) for r in current}
        def settled(label, summary, count, boots, partial):
            require(summary == {"attempts": count, "unsuccessful_attempts": 0, "failed_jobs": 0,
                    "partial_recalls": int(partial), "boots": boots, "unclean_exits": 0,
                    "pending": 0, "running": 0, "stop": "budget" if label == "watch" else "drained"},
                    label + " worker accounting differs")
            event, = [e for e in verdict["processes"] if e["phase"] == label]
            require(event["returncode"] == (2 if partial else 0), "worker exit differs from recall quality")
        try:
            initial = run("owner", "init", "--name", FACTS[0], "--reason", FACTS[1], "--next-task", FACTS[2],
                          "--identity-source", FACTS[3], "--task-source", FACTS[4], "--private-memo-stdin", stdin=secret)
            first = worker("first")
            cut = len(chats)
            first_wire_count = len(wire)
            first_jobs = jobs("first", 1, ("health", "recall", "brief"))
            boot1 = verify_boot(out / "first.serial.log", chats[:cut], initial, first_jobs, args.model, section, secret)
            verdict["boots"].append(boot1)
            arms = boot1["recall"]
            require(set(arms) == {"direct", "labeled"} and next(iter(arms)) == verdict["cold_policy"]["first"],
                    "fresh room did not calibrate a pair in the qualified order")
            settled("first", first, 3, 1, max(arms.values()) < 5)
            before = scores(db)
            save(out / "first-learning.json", before)
            verify_counts(before, [boot1], [first_jobs["recall"]], digest)
            idle = worker("idle")
            settled("idle", idle, 0, 0, False)
            require(len(wire) == first_wire_count and not (out / "idle.serial.log").exists() and scores(db) == before
                    and jobs("idle", 1, ("health", "recall", "brief")) == first_jobs, "quiet restart changed work")
            changed = {}
            def revoke(proc, errors):
                deadline = time.monotonic() + 30
                while "지금 처리할 작업이 없어." not in errors.read_text(encoding="utf-8"):
                    require(proc.poll() is None and time.monotonic() < deadline, "watcher did not reach idle")
                    time.sleep(0.1)
                require(len(chats) == cut and not (out / "watch.serial.log").exists(), "watch booted while idle")
                verdict["watch_idle_ns"] = time.monotonic_ns()
                changed.update(run("owner-revoke", "revoke", "task", "--expected-revision", "1"))
            watch = worker("watch", "--watch-seconds", "180", "--max-jobs", "2", during=revoke)
            require(changed == {**initial, "revision": 2, "next_task": None}, "unexpected owner revision")
            second_jobs = jobs("watch", 2, ("health", "recall"))
            boot2 = verify_boot(out / "watch.serial.log", chats[cut:], changed, second_jobs, args.model, section, secret)
            verdict["boots"].append(boot2)
            settled("watch", watch, 2, 1, max(boot2["recall"].values()) < 5)
            expected_first = "labeled" if arms["labeled"] > arms["direct"] else "direct"
            require(next(iter(boot2["recall"])) == expected_first, "watch did not reuse learned preference")
            verdict["strategy_reuse"] = {"after_restart": expected_first, "earlier_scores": arms,
                                        "tie": len(set(arms.values())) == 1}
            after = scores(db)
            save(out / "watch-learning.json", after)
            verify_counts(after, [boot1, boot2], [first_jobs["recall"], second_jobs["recall"]], digest)
            old = run("revoked-brief", "work", "show", first_jobs["brief"]["job_id"])
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                residual, = conn.execute("SELECT count(*) FROM room_jobs WHERE revision=1 AND result IS NOT NULL").fetchone()
            require(old.get("result") is None and residual == 0, "previous result survived owner revocation")
            validate_wire(out, wire, args.model, digest, secret)
            require(verdict["sources"] == source_hashes(), "implementation changed during verification")
            verdict["integrity"] = "PASS"
            verdict["model_quality"] = "PASS" if all(max(b["recall"].values()) == 5 for b in (boot1, boot2)) else "PARTIAL"
            if verdict["model_quality"] == "PASS":
                verdict["outcome"] = "PASS"
        finally:
            verdict["chat_requests"] = len(chats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="exact local model name including tag")
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--iso", type=Path, default=ROOT / "kernel/build/aios-kernel.iso")
    parser.add_argument("--elf", type=Path, default=ROOT / "kernel/build/aios-kernel.bin")
    parser.add_argument("--qemu", type=Path, help="qemu-system-x86_64 executable")
    parser.add_argument("--training-dir", type=Path, help="verify the six original synthetic qualification receipts")
    parser.add_argument("--output", type=Path, required=True, help="new directory for synthetic evidence")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    verdict = {"schema_version": 1, "outcome": "FAIL", "integrity": "UNVERIFIED", "model_quality": "UNVERIFIED",
               "processes": [], "boots": []}
    try:
        exercise(args, out, verdict)
    except Exception as exc:
        verdict["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        verdict["artifacts"] = [receipt(out, p) for p in sorted(out.iterdir()) if p.is_file()]
        save(out / "verdict.json", verdict)
    print(json.dumps({k: verdict[k] for k in ("outcome", "integrity", "model_quality", "error") if k in verdict}))
    return int(verdict["outcome"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
