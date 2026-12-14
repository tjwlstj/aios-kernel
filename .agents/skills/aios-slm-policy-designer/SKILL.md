---
name: aios-slm-policy-designer
description: "AIOS 체시의 방 기억·승인·복원, Lean IdentityGate, 학교 실험, 자율 행동, 가중치 학습, 정리 주기(cadence), SLM 정책과 적용·롤백 설계에 사용한다."
---

# AIOS SLM Policy Designer

## Separate Chesi memory, learning and action

Read `docs/kernel-room/chesi_os_ko.md` for the active protocol and
`docs/kernel-room/chesi_school_ko.md` for the school experiment. Trace
`hosted/linux/aios_room/` from `store.py` approval and source through
`cycles.py`, `consolidation.py` and `weight_model.py`. Treat proposals,
approved records, summaries, model output and action authority separately.
Preserve school data, personal rooms, models and original adapters.

For approval and revocation claims, check the statements and assumptions in
`tools/research/formal/room/IdentityGate.lean`. Distinguish theorem checks
from the bounded RoomStore comparison in `tools/research/formal/room/check.py`
and separate disk, authentication and model tests.

For a cadence comparison, start each arm in an isolated synthetic room with
identical approved context and parent adapter. Cross fixed/adaptive weights
with consolidation after one/three actions. Match action and rest budgets.
Record candidate opportunities separately because cadence changes their count.

- In `tools/hosted/`, use `observe_chesi_cadence.py` for the trial and
  `verify_chesi_cadence.py` for independent replay. Check local model, QEMU
  and storage prerequisites first. A planning request needs no trial.
- Separate feedback, training, candidate gate and held-out scoring of the
  final adapter (`score_chesi_cadence_weights.py`). Preserve parent hashes,
  candidate decisions and rollback. Keep held-out data out of selection.
- Report action order, completed work, pending events, spontaneous recalls
  and the common approved-context question separately. One room does not
  establish a general improvement.

## Place intelligence at the right layer

- Keep free-form LLM reasoning, context, memory, and orchestration in
  userspace or a host runtime.
- Keep the kernel surface deterministic, typed, bounded, and auditable.
- Treat an in-kernel model as an optional bounded policy component, not a
  general code writer or direct hardware operator.

When a policy names Kernel Room, Cell, Node, NodeBit, Axis Gate, or resource
ownership, first read `docs/kernel-room/kernel_room_management_model_ko.md` and
use `$aios-kernel-room-architecture`.

## Establish identity before enforcement

- Require explicit Cell binding, one parent per NodeBit, namespace, source
  and generation. Keep Axis Gate downstream of canonical state.
- Require principal, target ownership, operation class, stale-generation
  revalidation and rollback before authorization.

## Define the action contract

Record `schema`, `target`, `action`, bounded parameters or `delta`,
`risk_level`, `reason`, `support_state`, `verifier_requirement` and
`rollback_token`.

Use enum-backed actions, clampable ranges, explicit unsupported-target
rejection, and versioned schemas. Never generate raw pointers, register writes,
or unbounded command text.

## Separate phases

1. Observe current state through a stable snapshot or `state <topic>`.
2. Propose without mutating.
3. Validate schema, support matrix, policy, and bounds.
4. Apply one reversible action.
5. Measure before/after evidence.
6. Commit or roll back explicitly.
7. Record the decision and outcome for audit.

Do not silently turn observe-only or unsupported behavior into an apply path.

## Design failure first

Define rejection, timeout, partial-apply, stale-state, verifier-failure, and
rollback-failure behavior before the happy path. Make unsupported targets
visible and safe.

## Verify and document

Use `$aios-enum-abi-integrity` for action/reason IDs,
`$aios-kernel-change-guardian` for low-level implementation, and
`$aios-verification-tooling-guardian` for evidence and verdict changes. Keep
declared targets separate from actionable targets in docs.
