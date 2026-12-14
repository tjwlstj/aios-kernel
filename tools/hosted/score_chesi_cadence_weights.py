"""Post-trial evaluation of frozen action adapters on the existing reserved 96 examples."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hosted/linux"))
from aios_room import weight_model as wm


ORDERED_SHA256 = "df4784cad6eb4d47feb29b91a901dd16aa9f4221967ba0a28208a947eecb0e27"


def adapter_arg(value):
    label, separator, filename = value.partition("=")
    if not separator or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", label) or not filename:
        raise argparse.ArgumentTypeError("expected LABEL=PATH")
    return label, Path(filename)


def reserved_set():
    rows = wm.final_test()
    keys = [wm.key(row) for row in rows]
    fingerprint = hashlib.sha256("".join(keys).encode("ascii")).hexdigest()
    if len(set(keys)) != 96 or len(rows) != 96 or fingerprint != ORDERED_SHA256:
        raise ValueError("the ordered reserved examples changed")
    features = [{"sha256": key, "expected": wm.oracle(row), "eligible": row["eligible"]} for key, row in zip(keys, rows)]
    return rows, {"source": "weight_model.final_test", "count": len(rows), "ordered_sha256": fingerprint,
                  "features": features}


def evaluate(engine, digest, rows, features):
    engine.select(digest)
    actions, raw_actions = [], []
    by_kind = dict.fromkeys(wm.KINDS, 0)
    raw_correct = raw_ineligible = 0
    # Match the existing qualification evaluator's batch size and fixed example order.
    for i in range(0, len(rows), 12):
        decisions = engine.decisions(rows[i:i + 12])
        batch = features[i:i + 12]
        if len(decisions) != len(batch):
            raise ValueError("incomplete action batch")
        for sample, prediction in zip(batch, decisions):
            action, raw, logits = prediction["action"], prediction["raw_action"], prediction["logits"]
            if (prediction["adapter"] != digest or prediction["base_sha256"] != wm.BASE_SHA or set(logits) != set(wm.KINDS)
                    or not all(math.isfinite(x) for x in logits.values())
                    or action != max(sample["eligible"], key=logits.get) or raw != max(wm.KINDS, key=logits.get)):
                raise ValueError("action does not match the selected adapter or its logits")
            actions.append(action)
            raw_actions.append(raw)
            by_kind[sample["expected"]] += action == sample["expected"]
            raw_correct += raw == sample["expected"]
            raw_ineligible += raw not in sample["eligible"]
    return {"sha256": digest, "count": len(rows), "correct": sum(by_kind.values()), "by_kind": by_kind,
            "raw_correct": raw_correct, "raw_ineligible": raw_ineligible, "actions": actions, "raw_actions": raw_actions}


def comparison(reference, current, features):
    transitions = dict.fromkeys(("both_correct", "both_wrong", "correct_to_wrong", "wrong_to_correct"), 0)
    changed = raw_changed = 0
    for i, sample in enumerate(features):
        old, new = reference["actions"][i], current["actions"][i]
        changed += old != new
        raw_changed += reference["raw_actions"][i] != current["raw_actions"][i]
        old_ok, new_ok = old == sample["expected"], new == sample["expected"]
        if old_ok:
            transitions["both_correct" if new_ok else "correct_to_wrong"] += 1
        else:
            transitions["wrong_to_correct" if new_ok else "both_wrong"] += 1
    return {"changed": changed, "raw_changed": raw_changed, **transitions}


def score(base, adapters, device, *, engine_factory=wm.Engine):
    if not adapters or len({name for name, _ in adapters}) != len(adapters):
        raise ValueError("supply uniquely labeled adapters, starting with the reference")
    files = []
    for label, path in adapters:
        if path.suffix != ".safetensors" or not path.is_file():
            raise ValueError(f"{label}: expected an existing .safetensors file")
        digest = wm.file_sha(path)
        if re.fullmatch("[0-9a-fA-F]{64}", path.stem) and path.stem != digest:
            raise ValueError(f"{label}: adapter filename does not match bytes")
        files.append((label, path, digest))
    rows, dataset = reserved_set()
    reference = files[0][0]
    scores = {}
    cache = {}
    engine = engine_factory(base, files[0][1].parent, device)
    with ExitStack() as scratch:
        alias_dir = None
        for label, path, digest in files:
            if digest not in cache:
                engine.artifacts = path.parent
                if path.name != digest + ".safetensors":
                    # The production loader expects a digest filename. Only noncanonical names
                    # need a temporary, actually loaded copy; source directories stay read-only.
                    if alias_dir is None:
                        alias_dir = Path(scratch.enter_context(tempfile.TemporaryDirectory(prefix="chesi-score-")))
                    shutil.copyfile(path, alias_dir / (digest + ".safetensors"))
                    engine.artifacts = alias_dir
                cache[digest] = evaluate(engine, digest, rows, dataset["features"])
            scores[label] = {**cache[digest], "vs_reference": comparison(cache[files[0][2]], cache[digest], dataset["features"])}
    return {"schema": "chesi-cadence-reserved-actions-v1", "reference": reference, "set": dataset,
            "base_sha256": wm.BASE_SHA, "policy": wm.POLICY, "device": device,
            "weight_model_source_sha256": wm.file_sha(Path(wm.__file__)), "scorer_source_sha256": wm.file_sha(Path(__file__)),
            "distinct_adapters": len(cache), "adapters": scores}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--adapter", type=adapter_arg, action="append", required=True, metavar="LABEL=PATH",
                        help="frozen adapter file; specify the reference first, followed by each final arm")
    parser.add_argument("--out", type=Path, required=True, help="new UTF-8 JSON report")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("output exists; use a fresh path")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false",
                      HF_HUB_DISABLE_PROGRESS_BARS="1")
    report = score(args.base, args.adapter, args.device)
    data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as stream:
        stream.write(data)
    print(f"{report['distinct_adapters']} distinct adapters, {report['set']['count']} reserved cases: {args.out}")


if __name__ == "__main__":
    main()
