---
name: aios-kernel-change-guardian
description: "AIOS native 커널과 런타임, MM, 스케줄러, HAL, 드라이버, 어셈블리, 링커, syscall 또는 공개 헤더 코드를 수정할 때 사용한다."
---

# AIOS Kernel Change Guardian

Scope this skill to native code and its public interfaces. Use
`$aios-linux-substrate-curator` for Linux userspace services.

## Declare the change contract

Before editing, identify:

- touched files and symbols
- the invariant being changed or preserved
- boot, memory, privilege, interrupt, ownership, and cleanup effects
- enum, struct layout, syscall, ABI, log, or persistent-format impact
- the nearest negative test and rollback path

## Keep the patch bounded

- Implement the smallest vertical slice that proves the requested behavior.
- Avoid broad refactors unless explicitly requested.
- Preserve public numbering and layout unless a migration is part of the task.
- Keep invalid or unsupported states rejectable.
- Preserve bootstrap behavior unless the slice intentionally advances it.
- Prefer explicit states and reason codes over hidden fallback.
- Do not claim runtime support that the code cannot exercise.

## Guard high-risk invariants

For privilege, MM, or process work, fail-stop when restoration of CR3, TSS
`rsp0`, IF, stack ownership, current process, or sealed mappings cannot be
proven. For state machines, inspect every transition and default path. For
autonomy, require a bounded action surface, verifier, and rollback path.

Use `$aios-enum-abi-integrity` for stable numbers or public layout and
`$aios-verification-tooling-guardian` for evidence or verdict changes.
For documented syscalls, state topics, boot markers and selftests, apply
`$aios-doc-impl-sync` to every affected mirror in this patch.

## Verify from narrow to broad

1. formatter, compile, and `git diff --check`
2. relevant host unit tests and static analysis
3. the narrow kernel selftest or QEMU reproduction
4. affected smoke profiles
5. shell/inventory/security/fault lanes when their contracts change

Never describe a timeout-killed VM as a clean exit. Preserve the first failure
and its raw evidence.

## Handoff

Report exact files, the preserved invariant, risk level, commands and results,
rollback behavior, and what remains intentionally incomplete.
