---
name: aios-kernel-room-architecture
description: "AIOS Kernel Room 관리 계층, Cell, Node, NodeBit, Axis Gate, Orbit, binding이나 자원 귀속을 설계·검토·변경할 때 사용한다. 체시의 방 저장과 구별한다."
---

# AIOS Kernel Room Architecture

Read `docs/kernel-room/kernel_room_management_model_ko.md` and
`docs/kernel-room/development_guide_ko.md` fully. Check the implementation
and verification scope. Preserve `REVIEW` topology notes as context.
The management dependencies below do not set the global work queue.

## Preserve the hierarchy

Use these meanings consistently:

- `Kernel Room`: authoritative management view of identities, relationships,
  lifecycle, generation, and aggregate state.
- `Cell`: primary bounded management and isolation domain.
- `Node`: logical execution, service, or resource subject bound to a Cell.
- `NodeBit`: fine-grained state, capability, eligibility, or validity fact that
  belongs to one Node.
- `Axis Gate`: a transition and security boundary consuming canonical state.
- `Orbit`: a derived placement or distance view. Keep it `RESEARCH` until a
  separately justified runtime exists.

Never infer identity from equal numeric IDs across Memory Fabric, SLM agent
profiles, SLM policy nodes, runtime NodeBit, pipelines, scheduler tasks,
processes, or rings. Require an explicit namespace and binding.

## Apply the direction gate

Before selecting work, label its relationship to the management model:

- `DIRECT`: creates or validates a Room, Cell, Node, NodeBit, or binding.
- `SUPPORTING`: improves execution substrate required by an already named
  management milestone.
- `ORTHOGONAL`: useful maintenance that does not advance the hierarchy.
- `RESEARCH`: optional exploration with no maturity implication.

Name the milestone served by supporting work. Record product value separately.
Check the adapter before attributing any visual room, Chesi store or persona,
Task UUID, VM worker or physical machine to this graph. A worker's
`worker_id` and per-boot `boot_id` belong to the worker protocol. Require
an explicit binding, lifecycle and invalidation across re-registration.

## Check dependencies against the current implementation

1. Inspect namespaces, lifecycle, generation, validity and ownership.
2. For a read-only v0 slice require `management_only=1` with a Cell, a bound
   Node and at least one parent-bound NodeBit. Keep native bootstrap/oracle
   and hosted lifecycle evidence distinct.
3. Project legacy NodeBits with namespace, source generation and parent
   validity. Preserve each source table. Aggregate snapshots and gate
   descriptors prove observation and classification only.
4. Keep attribution for pipelines, rings, tasks, resources and pressure
   `observation_only=1` until separate apply UAPI authorization and rollback
   proof. Preserve scheduling, quota and policy.
5. Validate proposals against current generations. Before enforcement prove
   principal, ownership, binding, operation class, revalidation and rollback.

## Verify the smallest vertical slice

Prefer one bounded hierarchy proof before broad integration. Require:

- unique Cell, Node, and NodeBit identities within explicit namespaces
- every Node bound to an existing Cell
- every NodeBit bound to an existing parent Node
- source binding and generation validity
- fail-closed rejection of orphan, duplicate, unknown, and stale records
- no scheduler, resource, capability, or hardware mutation in a management-only
  slice

When code changes add evidence, use `$aios-verification-tooling-guardian`. When
IDs or enums change, use `$aios-enum-abi-integrity`. For kernel implementation,
use `$aios-kernel-change-guardian`. For mirrored documentation, use
`$aios-doc-impl-sync`. For authorize, policy, proposal, or apply design, use
`$aios-slm-policy-designer`.

## Reject direction drift

Do not:

- equate Cell with a convenience tuple of existing subsystem objects before its
  lifecycle and ownership semantics are defined
- merge Axis Gate and NodeBit merely because both affect policy
- merge the two existing NodeBit namespaces by numeric coincidence
- add per-syscall enforcement before caller identity and target ownership exist
- add a Room-level sequence counter and claim cross-subsystem atomicity unless
  every source participates in a defined consistency protocol
- promote bootstrap fixtures, aggregate counts, or declared profiles into live
  managed Nodes
