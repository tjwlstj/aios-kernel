"""Compare one PEFT candidate against the local MAIN Q8 via owned llama.cpp probes.

Run with the offline Unsloth Python environment. This uses the AIOS request
formatter, not its managed Linux backend. Model output remains inert text.
"""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import psutil

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "hosted/linux"))
from aios_agent import inference
from aios_backend import MODEL_BYTES, MODEL_ID, MODEL_SHA
from aios_room.weight_model import FILES

STUDIO = Path.home() / ".unsloth"
CPP = STUDIO / "llama.cpp"
CONVERTER = CPP / "convert_lora_to_gguf.py"
SERVER = CPP / "build/bin/Release/llama-server.exe"
BASE = ROOT / "build/chesi-weight-base-c1899de"
MODEL = ROOT / "build/room-model-20261128/models/blobs" / ("sha256-" + MODEL_SHA)
LOOP = "127.0.0.1"
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def check(valid, msg):
    if not valid:
        raise ValueError(msg)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def offline():
    env = {k:v for k,v in os.environ.items()
           if not k.upper().endswith("_PROXY") and not k.upper().startswith(("LLAMA_", "GGML_", "HF_"))}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               NO_PROXY="*", CUDA_VISIBLE_DEVICES="-1", PYTHONDONTWRITEBYTECODE="1")
    return env


def prompts(path):
    rows = json.loads(path.read_bytes())
    check(isinstance(rows, list) and rows, "input requires a nonempty list")
    for row in rows:
        check(isinstance(row, dict) and set(row)=={"id","prompt"} and
              isinstance(row["id"], str) and row["id"].strip(), "bad prompt row")
        inference.request_body(row["prompt"])
    check(len(set(r["id"] for r in rows))==len(rows), "duplicate id")
    return rows


def fresh_port(exclude):
    for _ in range(16):
        with socket.socket(socket.AF_INET) as s:
            s.bind((LOOP, 0))
            p = s.getsockname()[1]
            if p not in exclude:
                return p
    raise RuntimeError("no unused port")


def listener(child, owner, port):
    check(child.poll() is None, "server exited; inspect local server log")
    endpoints = [tuple(c.laddr) for c in owner.net_connections(kind="tcp")
                 if c.status == psutil.CONN_LISTEN]
    check(all(e==(LOOP,port) for e in endpoints), "unexpected child listener")
    return len(endpoints)==1


def call(child, owner, port, route, body=None):
    # Direct numeric loopback socket; http.client follows neither proxies nor redirects.
    connection = http.client.HTTPConnection(LOOP, port, timeout=60)
    try:
        connection.connect()
        connection.auto_open = False
        check(listener(child,owner,port), "owned endpoint unavailable")
        connection.request("POST" if body is not None else "GET", route, body=body,
                           headers={"Content-Type":"application/json", "Connection":"close"})
        res = connection.getresponse()
        raw = res.read(131073)
        check(len(raw)<=131072 and child.poll() is None, "invalid response or process exit")
        if route=="/health" and res.status==503:
            return None
        check(res.status==200, f"{route}: HTTP {res.status}")
        return json.loads(raw)
    finally:
        connection.close()


def run_arm(label, out, rows, meta, artifact=None):
    port = fresh_port({v["port"] for v in meta["arms"].values()})
    args = [str(SERVER), "-m", str(MODEL), "--offline", "--no-webui", "--host", LOOP,
            "--port", str(port), "-ngl", "0", "--device", "none", "-c", "1024",
            "-t", "4", "-tb", "4", "-np", "1", "--alias", MODEL_ID]
    if artifact is not None:
        args.extend(["--lora", str(artifact)])
    record = meta["arms"][label] = {"port":port, "command":args, "requests":[]}
    with (out / (label+".log")).open("xb") as log:
        child = subprocess.Popen(args, cwd=SERVER.parent, env=offline(),
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 creationflags=FLAGS)
        record.update(pid=child.pid, started_ns=time.time_ns())
        try:
            owner = psutil.Process(child.pid)
            deadline = time.monotonic()+120
            while time.monotonic()<deadline:
                if listener(child,owner,port):
                    health = call(child,owner,port,"/health")
                    if health and health.get("status")=="ok":
                        break
                time.sleep(.2)
            else:
                raise TimeoutError("server startup timeout")
            adapters = call(child,owner,port,"/lora-adapters")
            record["lora"] = adapters
            if artifact is None:
                check(adapters==[], "unexpected base adapter")
            else:
                check(len(adapters)==1 and adapters[0]["scale"]==1 and
                      Path(adapters[0]["path"]).resolve()==artifact, "adapter not active")
            for row in rows:
                body = inference.request_body(row["prompt"])
                check(json.loads(body)["n_predict"]==64,"unexpected MAIN token budget")
                t = time.perf_counter_ns()
                payload = call(child,owner,port,"/completion",body)
                elapsed = time.perf_counter_ns()-t
                text = payload["content"]
                tokens = payload["tokens_predicted"]
                check(isinstance(text,str) and type(tokens) is int and 0<=tokens<=64 and
                      payload.get("model")==MODEL_ID and payload.get("truncated") is False,
                      "unexpected completion format")
                row[label] = text
                record["requests"].append(dict(id=row["id"], elapsed_ns=elapsed,
                    tokens=tokens, stop_type=payload.get("stop_type"),
                    request_sha256=inference.digest(body), text_sha256=inference.digest(text.encode())))
            check(call(child,owner,port,"/lora-adapters")==adapters, "adapter drift")
        finally:
            record["owner_stopped"] = child.poll() is None
            if record["owner_stopped"]:
                child.terminate()
                try:
                    child.wait(8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(8)
            record.update(exit_code=child.returncode, ended_ns=time.time_ns())


def probe(adapter, out, inputs):
    out.mkdir(parents=True, exist_ok=False)
    meta = {"scope":"local llama.cpp Q8 comparison", "outcome":"FAIL", "arms":{}}
    try:
        rows = prompts(inputs)
        paths = [inputs, SERVER, SERVER.with_name("llama.dll"), SERVER.with_name("llama-server-impl.dll"),
                 CONVERTER, Path(__file__).resolve(), Path(inference.__file__), MODEL,
                 adapter/"adapter_model.safetensors", adapter/"adapter_config.json",
                 *(BASE/f for f in FILES)]
        hashes = meta["sha256"] = {str(p):sha(p) for p in paths}
        check(hashes[str(MODEL)]==MODEL_SHA and MODEL.stat().st_size==MODEL_BYTES,
              "MAIN model hash mismatch")
        check(all(hashes[str(BASE/f)]==v for f,v in FILES.items()), "float base mismatch")
        check(not (adapter/"adapter_model.bin").exists(), "safetensors only")
        artifact = out / "main-lora.gguf"
        cmd = [sys.executable, "-B", "-X", "utf8", str(CONVERTER), "--base", str(BASE),
               "--outtype", "f32", "--outfile", str(artifact), str(adapter)]
        meta["convert_command"] = cmd
        with (out/"convert.log").open("xb") as log:
            proc = subprocess.run(cmd, env=offline(), stdin=subprocess.DEVNULL, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=180, creationflags=FLAGS)
            meta["converter_exit"] = proc.returncode
            check(proc.returncode==0, "conversion failed; inspect convert.log")
        with artifact.open("rb") as f:
            check(f.read(4)==b"GGUF","GGUF header missing")
        hashes[str(artifact)] = sha(artifact)
        run_arm("base",out,rows,meta)
        run_arm("adapter",out,rows,meta,artifact)
        check(all(sha(Path(p))==v for p,v in hashes.items()), "inputs changed")
        check(all(a["owner_stopped"] and a["exit_code"] is not None for a in meta["arms"].values()),
              "server lifetime invalid")
        check([r["request_sha256"] for r in meta["arms"]["base"]["requests"]] ==
              [r["request_sha256"] for r in meta["arms"]["adapter"]["requests"]], "prompt mismatch")
        write(out/"results.json",rows)
        meta.update(outcome="PASS", count=len(rows), results_sha256=sha(out/"results.json"))
    except BaseException as e:
        meta["reason"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        write(out/"metadata.json",meta)


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for flag in ("adapter","out","input"):
        cli.add_argument("--"+flag,type=Path,required=True)
    a = cli.parse_args()
    probe(a.adapter.resolve(),a.out.resolve(),a.input.resolve())
    print(a.out / "results.json")
