"""Bounded, local Qwen3 attention LoRA policy. Inputs contain only job counters."""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
import tempfile
from collections import Counter
from fractions import Fraction
from pathlib import Path

KINDS = ("health", "recall", "brief")
LABELS = ("H", "R", "B")
BASE_SHA = "f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b"
BASE_REVISION = "c1899de289a04d12100db370d81485cdf75e47ca"
FILES = {"model.safetensors": BASE_SHA,
         "config.json": "660db3b73d788119c04535e48cf9be5f55bc3100841a718637ae695b442f27dd",
         "tokenizer.json": "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4"}
POLICY = "chesi-qwen3-job-v1"
RANK = 8
LAYERS = 8
GATE_SEED = 50291
TEST_SEED = 281103
PRELIMINARY_TEST_SEED = 91327


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked(value):
    if type(value) is not dict or set(value) != {"eligible", "history"}:
        raise ValueError("expected eligibility and job history")
    eligible, history = value["eligible"], value["history"]
    if (type(eligible) is not list or not 1 <= len(eligible) <= 3
            or not all(type(k) is str and k in KINDS for k in eligible) or len(set(eligible)) != len(eligible)
            or type(history) is not dict or set(history) != set(KINDS)):
        raise ValueError("invalid eligible jobs or history")
    for row in history.values():
        if type(row) is not dict or set(row) != {"attempts", "successes"}:
            raise ValueError("invalid history row")
        a, s = row["attempts"], row["successes"]
        if type(a) is not int or type(s) is not int or not 0 <= s <= a <= 1_000_000:
            raise ValueError("invalid job counters")
    return {"eligible": [k for k in KINDS if k in eligible],
            "history": {k: {field: history[k][field] for field in ("attempts", "successes")} for k in KINDS}}


def oracle(data):
    def priority(kind):
        row = data["history"][kind]
        a = row["attempts"]
        return (a != 0, Fraction(row["successes"], a or 1), a, KINDS.index(kind))
    return min(data["eligible"], key=priority)


def prompt(data):
    lines = ["Choose an available room job. Prefer untried, then lowest success rate, then fewest attempts.",
             "Tie order H R B. Each row: job available successes/attempts."]
    for label, kind in zip(LABELS, KINDS):
        h = data["history"][kind]
        lines.append(f"{label} {'yes' if kind in data['eligible'] else 'no'} {h['successes']}/{h['attempts']}")
    return "\n".join([*lines, "Job:"])


def key(data):
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def partition(data):
    bucket = int(key(data)[:8], 16) % 10
    return "gate" if bucket == 8 else "test" if bucket == 9 else "train"


def examples(split, seed, count, *, exclude=()):
    """Use a hash partition in addition to seeds so even identical states cannot cross splits."""
    rng = random.Random(seed)
    rows, seen, quota = [], set(exclude), Counter()
    while len(rows) < count:
        eligible = rng.sample(KINDS, rng.choice((2, 3, 3)))
        attempts = [rng.choice((0, 0, 1, 1, 2, 3, 4, 5, 6, 8, 12)) for _ in KINDS]
        pattern = rng.randrange(4)
        history = {k: {"attempts": a, "successes": (a if pattern == 0 else 0 if pattern == 1 else rng.randint(0, a))}
                   for k, a in zip(KINDS, attempts)}
        row = checked({"eligible": eligible, "history": history})
        fingerprint, target = key(row), oracle(row)
        if fingerprint in seen or partition(row) != split or quota[target] >= (count + 2) // 3:
            continue
        seen.add(fingerprint)
        quota[target] += 1
        rows.append(row)
    return rows


def final_test():
    preliminary = {key(r) for r in examples("test", PRELIMINARY_TEST_SEED, 96)}
    return examples("test", TEST_SEED, 96, exclude=preliminary)


def gate_accept(original, candidate):
    return (candidate["correct"] > original["correct"]
            and candidate["raw_ineligible"] <= original["raw_ineligible"]
            and all(candidate["by_kind"][k] >= original["by_kind"][k] for k in KINDS))


class Engine:
    def __init__(self, base, artifacts, device="cuda"):
        import torch
        from safetensors import safe_open
        from safetensors.torch import save_file
        from tokenizers import Tokenizer
        from transformers import Qwen3Config, Qwen3ForCausalLM

        self.torch, self.open_tensors, self.write = torch, safe_open, save_file
        self.artifacts = Path(artifacts)
        self.artifacts.mkdir(exist_ok=True, parents=True)
        self.device = torch.device(device)
        self.dtype = torch.bfloat16 if self.device.type == "cuda" else torch.float32
        if self.device.type == "cpu":
            torch.set_num_threads(min(8, torch.get_num_threads()))
        base = Path(base)
        if any(file_sha(base / name) != wanted for name, wanted in FILES.items()):
            raise ValueError("base files differ from the pinned Qwen3 revision")
        if list(base.glob("*.safetensors")) != [base / "model.safetensors"] or (base / "adapter_config.json").exists() or (base / "model.safetensors.index.json").exists():
            raise ValueError("ambiguous base directory")
        self.tokenizer = Tokenizer.from_file(str(base / "tokenizer.json"))
        config = Qwen3Config.from_json_file(str(base / "config.json"))
        self.lm = Qwen3ForCausalLM.from_pretrained(str(base), config=config, dtype=self.dtype,
                local_files_only=True, use_safetensors=True, attn_implementation="sdpa").to(self.device).eval()
        self.lm.requires_grad_(False)
        token_ids = [self.tokenizer.encode(label, add_special_tokens=False).ids for label in LABELS]
        if any(len(t) != 1 for t in token_ids) or len(set(t[0] for t in token_ids)) != 3:
            raise ValueError("action labels must be distinct single language model tokens")
        self.ids = torch.tensor([t[0] for t in token_ids], device=self.device)
        self.slots = {}
        class Adapter(torch.nn.Module):
            def __init__(layer, original):
                super().__init__()
                layer.original = original
                layer.a = torch.nn.Parameter(torch.empty(RANK, original.in_features, device=self.device))
                layer.b = torch.nn.Parameter(torch.zeros(original.out_features, RANK, device=self.device))
                layer.enabled = False
            def forward(layer, hidden):
                base_output = layer.original(hidden)
                if not layer.enabled:
                    return base_output
                a = torch.nn.functional.linear(hidden.float(), layer.a)
                return base_output + torch.nn.functional.linear(a, layer.b).to(base_output.dtype) * 2.0
        for i in range(len(self.lm.model.layers) - LAYERS, len(self.lm.model.layers)):
            attention = self.lm.model.layers[i].self_attn
            for name in ("q_proj", "v_proj"):
                block = Adapter(getattr(attention, name))
                setattr(attention, name, block)
                self.slots[f"layers.{i}.{name}"] = block
        self.active = None

    def parameters(self):
        return {name + "." + suffix: getattr(layer, suffix) for name, layer in self.slots.items() for suffix in ("a", "b")}

    def select(self, digest):
        if digest is not None and (type(digest) is not str or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise ValueError("invalid adapter digest")
        if digest != self.active and digest is not None:
            path = self.artifacts / (digest + ".safetensors")
            targets = self.parameters()
            expected_bytes = sum(t.numel() * t.element_size() for t in targets.values())
            if not expected_bytes <= path.stat().st_size <= expected_bytes + 65536 or file_sha(path) != digest:
                raise ValueError("adapter digest mismatch")
            with self.open_tensors(path, framework="pt", device="cpu") as archive:
                if archive.metadata() != {"policy": POLICY, "base_sha256": BASE_SHA} or set(archive.keys()) != set(targets):
                    raise ValueError("adapter policy or geometry mismatch")
                state = {name: archive.get_tensor(name) for name in archive.keys()}
            if any(value.shape != targets[name].shape or value.dtype != self.torch.float32 or not value.isfinite().all()
                   for name, value in state.items()):
                raise ValueError("invalid adapter tensor")
            with self.torch.no_grad():
                for name, value in state.items():
                    targets[name].copy_(value)
        for block in self.slots.values():
            block.enabled = digest is not None
        self.active = digest

    def hidden(self, rows):
        torch = self.torch
        tokens = [r.ids for r in self.tokenizer.encode_batch([prompt(r) for r in rows], add_special_tokens=False)]
        width = max(map(len, tokens))
        lengths = torch.tensor([len(t) for t in tokens], device=self.device)
        padded = torch.tensor([t + [0] * (width - len(t)) for t in tokens], device=self.device)
        mask = torch.arange(padded.size(1), device=self.device)[None, :] < lengths[:, None]
        states = self.lm.model(input_ids=padded, attention_mask=mask, use_cache=False).last_hidden_state
        return states[torch.arange(len(rows), device=self.device), lengths - 1]

    def decisions(self, rows):
        with self.torch.inference_mode():
            vectors = self.hidden(rows)
            logits = self.torch.nn.functional.linear(vectors, self.lm.lm_head.weight[self.ids]).float().tolist()
        results = []
        for row, nums in zip(rows, logits):
            if not all(math.isfinite(w) for w in nums):
                raise ValueError("non-finite language model logits")
            scores = dict(zip(KINDS, nums))
            results.append({"action": max(row["eligible"], key=scores.get), "raw_action": max(KINDS, key=scores.get),
                            "logits": scores, "adapter": self.active, "base_sha256": BASE_SHA})
        return results

    def evaluate(self, rows):
        preds = []
        for pos in range(0, len(rows), 12):
            preds.extend(self.decisions(rows[pos:pos + 12]))
        successes = {k: 0 for k in KINDS}
        raw_ok = raw_invalid = 0
        for row, pred in zip(rows, preds):
            truth = oracle(row)
            successes[truth] += int(pred["action"] == truth)
            raw_ok += int(pred["raw_action"] == truth)
            raw_invalid += int(pred["raw_action"] not in row["eligible"])
        return {"count": len(rows), "correct": sum(successes.values()), "by_kind": successes,
                "raw_correct": raw_ok, "raw_ineligible": raw_invalid}

    def fit(self, *, parent, observations, seed, feedback=None):
        """Make an immutable candidate. Promotion is a separate owner transaction."""
        torch = self.torch
        if type(seed) is not int or not 0 <= seed < 2**31:
            raise ValueError("invalid training seed")
        feedback = [] if feedback is None else feedback
        if type(observations) is not list or type(feedback) is not list or max(len(observations), len(feedback)) > 256:
            raise ValueError("oversized training batch")
        gate = examples("gate", GATE_SEED, 96)
        reserved = {key(r) for r in gate + final_test()}
        validated = [checked(row) for row in observations]
        live = [r for r in validated if key(r) not in reserved]
        reinforcement = []
        for row in feedback:
            if type(row) is not dict or set(row) != {"features", "action", "reward"}:
                raise ValueError("invalid feedback record")
            state, action, reward = checked(row["features"]), row["action"], row["reward"]
            if action not in state["eligible"] or type(reward) is not int or reward not in (-1, 1):
                raise ValueError("invalid observed decision")
            if key(state) not in reserved:
                reinforcement.append((state, action, reward))
        self.select(parent)
        before = self.evaluate(gate)
        rng = random.Random(seed)
        torch.manual_seed(seed)
        if parent is None:
            with torch.no_grad():
                for slot in self.slots.values():
                    torch.nn.init.kaiming_uniform_(slot.a, a=math.sqrt(5))
                    slot.b.zero_()
        for block in self.slots.values():
            block.enabled = True
        self.active = "training"
        params = self.parameters()
        start = {k: v.detach().cpu().clone() for k, v in params.items()}
        training = examples("train", seed, 3072 if parent is None else 528)
        steps = 480 if parent is None else 42
        optimizer = torch.optim.AdamW(params.values(), lr=9e-4 if parent is None else 3e-4, weight_decay=.01)
        schedule = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=steps, eta_min=4e-5)
        functional = torch.nn.functional
        losses, feedback_norm = [], 0.0
        visited = set()
        for step in range(steps):
            batch = rng.sample(training, 12)
            visited.update(key(r) for r in batch)
            if live:
                batch.extend(rng.choices(live, k=3))
            all_rows = list(batch)
            outcomes = rng.choices(reinforcement, k=min(4, len(reinforcement))) if reinforcement else []
            all_rows.extend(s for s, _, _ in outcomes)
            vectors = self.hidden(all_rows)
            # Teacher-forced one-token full-vocabulary next-token loss, using the original tied LM head.
            logits = self.lm.lm_head(vectors[:len(batch)]).float()
            target = self.ids[[KINDS.index(oracle(r)) for r in batch]]
            loss = functional.cross_entropy(logits, target)
            if outcomes:
                values = functional.linear(vectors[len(batch):], self.lm.lm_head.weight[self.ids]).float()
                positions = torch.tensor([KINDS.index(a) for _, a, _ in outcomes], device=self.device)
                allowed = torch.tensor([[k in state["eligible"] for k in KINDS] for state, _, _ in outcomes], device=self.device)
                logp = values.masked_fill(~allowed, -torch.inf).log_softmax(dim=-1)
                chosen = logp.gather(1, positions[:, None]).squeeze(1)
                rewards = torch.tensor([r for _, _, r in outcomes], device=self.device)
                # Reward likelihood for confirmed actions and complementary likelihood for failures.
                # Singleton decisions have no alternative and supply no preference gradient.
                loss_feedback = (torch.where(rewards > 0, -chosen,
                                             -torch.log1p(-chosen.exp().clamp(max=1 - 1e-6)))
                                 * (allowed.sum(dim=1) > 1)).mean()
                if feedback_norm == 0.0 and any(len(s["eligible"]) > 1 for s, _, _ in outcomes):
                    gradients = torch.autograd.grad(loss_feedback, tuple(params.values()), retain_graph=True)
                    feedback_norm = sum(g.detach().float().square().sum().item() for g in gradients) ** 0.5
                loss = loss + 0.25 * loss_feedback
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params.values(), 1.0, error_if_nonfinite=True)
            optimizer.step()
            schedule.step()
            losses.append(loss.detach().item())
        state = {k: v.detach().cpu().contiguous() for k, v in params.items()}
        deltas = {k: float((v - start[k]).norm().item()) for k, v in state.items()}
        if not all(math.isfinite(d) for d in deltas.values()) or not any(d > 0 for d in deltas.values()):
            raise ValueError("adapter did not change")
        after = self.evaluate(gate)
        with tempfile.NamedTemporaryFile(dir=self.artifacts, suffix=".tmp", delete=False) as temp:
            path = Path(temp.name)
        try:
            self.write(state, str(path), metadata={"policy": POLICY, "base_sha256": BASE_SHA})
            digest = file_sha(path)
            path.replace(self.artifacts / (digest + ".safetensors"))
        finally:
            path.unlink(missing_ok=True)
        self.active = digest
        result = {"candidate": digest, "parent": parent, "base_sha256": BASE_SHA, "policy": POLICY,
                  "qualified": gate_accept(before, after), "gate": {"parent": before, "candidate": after,
                      "set_sha256": hashlib.sha256("".join(key(r) for r in gate).encode()).hexdigest()},
                  "seed": seed, "steps": steps, "trainable_parameters": sum(v.numel() for v in params.values()),
                  "lora_rank": RANK, "last_attention_layers": LAYERS, "trainable_tensors": len(state),
                  "changed_tensors": sum(d > 0 for d in deltas.values()), "tensor_delta_l2": math.sqrt(sum(d*d for d in deltas.values())),
                  "tensor_deltas": deltas, "first_loss": losses[0], "last_loss": losses[-1], "training_rows":len(training),
                  "sampled_distinct_training_rows": len(visited), "synthetic_presentations": 12 * steps,
                  "observation_rows": len(live), "feedback_rows":len(reinforcement), "feedback_gradient_norm":feedback_norm,
                  "positive_feedback_rows": sum(reward == 1 for _, _, reward in reinforcement),
                  "negative_feedback_rows": sum(reward == -1 for _, _, reward in reinforcement),
                  "reserved_observations": len(observations)-len(live), "reserved_feedback":len(feedback)-len(reinforcement),
                  "runtime":{"torch": torch.__version__, "device": str(self.device),
                             "device_name": torch.cuda.get_device_name(self.device) if self.device.type == "cuda" else "CPU"}}
        return result
