---
name: aios-linux-substrate-curator
description: "AIOS Linux-hosted 서비스·모델 backend, 운영 이미지, UUID Task, 워커 등록·배정, upstream, SPDX, 출처·코드 재사용 검토에 사용한다."
---

# AIOS Linux substrate, hosted services and workers

Read `docs/os/linux_hosted_substrate_and_resource_policy_ko.md` fully and inspect
`tools/platform/resources/linux_substrate_resources.json` first. Inspect
the matching implementation and evidence. If policy, manifest or guard is
missing, inconsistent or has unresolved baseline tokens, report the affected
gap and withhold that acceptance. Never invent schema or marker values.

## Follow the requested boundary

- **Hosted runtime** — Keep product code in `hosted/`. Read
  `docs/os/aios_backend_lifecycle_guide_ko.md` for MAIN, model processes and
  rebind. Distinguish H1 replay, bounded H2 observation, full H2/H3 acceptance
  and native reference tests. Check dependencies against current evidence.
  Require explicit semantic kind, binding and producer-owned generation for
  `AI_SERVICE`. PID, cgroup, process generation and Memory Fabric domain alone
  cannot identify one. H4/H5 need K5 principal, ownership, authorization and
  separate approval.
- **Operating image** — Read `docs/os/aios_operating_image_guide_ko.md` and
  `docs/os/aios_space_context_guide_ko.md`. Compare installed source identities
  against `validate_manifest` in `tools/hosted/verify_image.py`. For UUID
  Task check `TASK_SOURCES` in `tools/hosted/verify_console.py`, the boot
  files and guest actions. Match exact paths and hashes, beyond file counts. Keep console ISO, source-tree tests and historical disk
  acceptance separate. In `tools/hosted/qemu_image.py`, `build` downloads and
  `smoke` includes online boots even with `--offline`. For offline work only
  use a qualified, separate working copy with `run --offline`.
- **Workers** — Trace `hosted/linux/aios_vm_coordinator.py` and
  `tools/hosted/run_vm_worker_batch.py` through `worker_id`, fresh `boot_id`,
  `job_id` and `lease_id`. Test restart, loss, reassignment, stale response,
  duplicate completion and cancellation. Check capability, observed resources
  and health evidence separately. Keep SHA-256 jobs distinct from split
  inference. Use `$aios-driver-bringup-qemu` for isolated PXE tests and
  `$aios-kernel-room-architecture` for explicit management bindings.
- **Source curation** — Keep upstream references as metadata only, with
  `code_import=0`. Preserve per-row `identity_semantics` (`none` or
  `source_only`). Limit `tools/platform/` to resource and guard work.
  Pin immutable references where required. Keep archives, source trees,
  patches, copied snippets and generated derivatives outside implementation
  paths until authorized. A guard pass proves the manifest contract only.

## Gate every import proposal

Collect all evidence required by the canonical policy before any code import.

- exact upstream project, URL, revision, and integrity identity
- license review under the repository's stated compatibility policy
- required SPDX and copyright preservation
- provenance from upstream material to every imported or derived file
- an explicit bounded destination, ownership, update, and rollback plan
- review and verification appropriate to the code path being changed

If any gate is unknown or only planned, return a source-only or design-only
result. Never downgrade an unknown field to an empty value that passes by
omission.

## Validate policy or resource edits

Run both from the repository root before accepting a change.

```powershell
py -3 tools/platform/linux_resource_guard.py
py -3 -m unittest discover -s tools/platform/tests -p "test_*.py" -v
```

Reject missing input, unknown fields, duplicate identity, mutable references,
provenance/license failures or nonzero exits. Check affected docs and testkit
without refreshing unrelated baselines. Route guard/CI rule changes to
`$aios-verification-tooling-guardian`. Use the kernel and ABI skills for
native code and public numeric contracts. Report source-only rows, outstanding
import gates, verified runtime scope and missing acceptance separately.
