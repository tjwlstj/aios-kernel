---
name: aios-doc-impl-sync
description: "AIOS 기술표준, README, 설계, 로드맵, 인계서, 신선도 원장 정비 또는 코드가 문서화된 syscall, state, marker, 성숙도 표기를 바꿀 때 사용한다."
---

# AIOS Documentation and Implementation Sync

## Trace each changed fact

1. Start at `AGENTS.md` and `docs/meta/technical_standards_ko.md`. Use
   `docs/meta/integrated_work_guide_ko.md` for the owner and lifecycle.
   Compare the implementation, public interface, verifier, CI and artifact.
   Check `$aios-kernel-room-architecture` for hierarchy or attribution claims.
2. Record the exact target, input identity, command, verdict and missing proof.
   Preserve original run dates, failures, source snapshots and historical labels.
   Keep current content review separate from rerunning evidence.
3. Search for the old wording, symbols and commands across the repository.
   Update every affected mirror, navigation link and corresponding row in
   `docs/meta/document_freshness_registry_ko.md` together. For skill edits,
   check the index, `SKILL.md` discovery text and `agents/openai.yaml`.

## Update all affected surfaces in the same patch

| Surface | Coupled sites |
|---|---|
| Shell `state` topics | `kernel/core/shell.c` (`state_list`), `CLAUDE.md`, `tools/testkit/lib/shell_lane.py` (`DEFAULT_EXCHANGES`), `docs/tools/testkit_guide_ko.md` |
| Syscall existence and maturity | `kernel/include/runtime/ai_syscall.h`, top-level mirrors, subsystem design |
| Boot markers and selftests | Source, `CLAUDE.md`, `boot_log.py`, `shell_lane.py`, `boot_verdict.py` (`EXACT_REQUIRED_RECORDS`), PowerShell checks |
| Kernel Room gates and hierarchy | `kernel/core/kernel_room.c`, management model, development guide, top-level mirrors, roadmap and handoff |
| Product purpose | Product direction, global workflow, agent contract, top-level mirrors and relevant guides |
| VM launch, persistent Room, worker workflow | CMD entry points, `tools/testkit/README.md`, runner and independent replay, OS guide |
| Learning or recall claims | `docs/kernel-room/chesi_os_ko.md`, matching observer, verifier, protocol and artifact |

Top-level mirrors are `CLAUDE.md`, `README.md`, and `PROJECT.md`. Check all
three for changed maturity labels and stale denials, even for a code-first edit.

## Use bounded maturity labels

- `CURRENT`: implemented and exercised by the stated regular verification path.
- `PARTIAL`: implemented with a material platform, verdict, or coverage limit.
- `SCAFFOLD`: an interface or manual path exists without a regular contract.
- `PLANNED`: no implementation exists yet.
- `RESEARCH`: an optional hypothesis or experiment, not an implementation
  maturity level.

Report `PREPARED`, `NOT_EVALUABLE` and actual verdicts separately.
Declarations, stubs, probe logs and isolated happy paths do not establish
`CURRENT` support. Name the missing evidence.

## Verify the synchronization

From the repository root run `py -3 -B -X utf8 tools/check_docs.py`
(Linux `python3 -B -X utf8 tools/check_docs.py`) for relative links, heading
targets, fenced blocks and document/skill indexes. Check content accuracy
and runtime evidence separately. Re-run the narrow evidence path when practical.
Keep probe, init, data path, production support and management progress
separate. Preserve historical
`OLD`/`REVIEW` material with a pointer to the current owner. Search again for
stale claims, check links, commands and fences, and run `git diff --check`.
Report tested scope, missing proof and skipped lanes.
