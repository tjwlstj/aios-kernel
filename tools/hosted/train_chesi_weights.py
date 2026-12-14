"""Fit or serve a bounded attention LoRA on the pinned local Qwen3-0.6B model."""
import argparse
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hosted/linux"))
from aios_room import weight_model as wm


def request(engine, obj):
    if not isinstance(obj, dict):
        raise ValueError("expected object")
    if obj.get("op") == "predict" and set(obj) == {"op", "adapter", "features"}:
        engine.select(obj["adapter"])
        return engine.decisions([wm.checked(obj["features"])])[0]
    if obj.get("op") == "fit" and set(obj) in ({"op","parent","observations","seed"}, {"op","parent","observations","seed","feedback"}):
        try:
            return engine.fit(parent=obj["parent"], observations=obj["observations"], seed=obj["seed"], feedback=obj.get("feedback"))
        finally:
            engine.select(None)
    raise ValueError("unknown weight operation or fields")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("serve", "qualify"))
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--seed", type=int, default=31871)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    with redirect_stdout(sys.stderr):
        engine = wm.Engine(args.base, args.artifacts, args.device)
    if args.mode == "serve":
        for line in sys.stdin:
            try:
                if len(line) > 262144:
                    raise ValueError("request too large")
                with redirect_stdout(sys.stderr):
                    result = request(engine, json.loads(line))
                packet = {"ok": True, "result": result}
            except (ValueError, TypeError, OSError, RuntimeError) as exc:
                packet = {"ok": False, "error": str(exc)[:300]}
            print(json.dumps(packet, separators=(",", ":"), allow_nan=False), flush=True)
        return
    if not args.report or args.report.exists():
        parser.error("qualify requires a new --report output path")
    report = engine.fit(parent=None, observations=[], seed=args.seed)
    report["initial_selected"] = report["candidate"] if report["qualified"] else None
    args.report.parent.mkdir(exist_ok=True, parents=True)
    with args.report.with_suffix(".frozen.json").open("x", encoding="utf-8") as frozen:
        json.dump(report, frozen, indent=2, allow_nan=False)
    # Hold out the test for accepted candidates; these scores cannot change selection.
    held = wm.final_test() if report["qualified"] else []
    checks, samples = {}, {}
    for name, digest in (("base", None), ("candidate", report["candidate"])):
        engine.select(digest)
        checks[name] = engine.evaluate(held)
        samples[name] = engine.decisions(held[:6]) if held else []
    report["test"] = checks
    report["examples"] = [{"features": row, "expected":wm.oracle(row), **{name: vals[i] for name,vals in samples.items()}}
                          for i,row in enumerate(held[:6])]
    with args.report.open("x", encoding="utf-8") as dest:
        json.dump(report, dest, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps({k:report[k] for k in ("qualified", "candidate", "gate", "test", "initial_selected")}), flush=True)


if __name__ == "__main__":
    main()
