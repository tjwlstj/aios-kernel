---
name: aios-enum-abi-integrity
description: "AIOS 공개 enum, syscall 번호, action·reason ID, dtype, 구조체 ABI와 로그·저장 형식에 노출된 숫자 계약 변경에 사용한다."
---

# AIOS Enum and ABI Integrity

Prevent silent numeric, layout, and interpretation drift.

## Treat escaped values as contracts

Assume a value is stable when it appears outside one private implementation
file, including in:

- public headers and syscalls
- `switch` statements and indexed arrays
- string/name tables
- serial logs, state topics, telemetry, and artifacts
- fixtures, baselines, parsers, and documentation

## Audit before editing

1. Record current explicit and implicit numbering.
2. Use `rg` to find every producer and consumer.
3. Inspect `_COUNT`, `_MAX`, validity helpers, tables, serialization, and
   default cases.
4. Decide whether the change is append-only, a reserved-value fill, or a real
   migration.
5. State compatibility and rollback impact before patching.

## Prefer stable patterns

- Give externally visible values explicit numbers.
- Append new stable values; do not insert into the middle casually.
- Keep `*_UNKNOWN` or `*_INVALID` for parsed external values.
- Use `*_COUNT` only for dense indexable ranges.
- Add `_Static_assert` for table length, layout, or boundary coupling.
- Reject unknown input explicitly instead of mapping it silently.
- Version schemas when meaning changes without a safe append-only encoding.

## Verify the full contract

Update header, implementation, validation, name table, parser, fixtures,
state output and all affected mirrors together using `$aios-doc-impl-sync`.
Test unknown and out-of-range input. For layout changes compare size,
alignment, offsets and field encodings with every consumer. Verify backward
readability or rejection of older persisted records as designed.

Use `$aios-kernel-change-guardian` for kernel/public-header changes and
`$aios-verification-tooling-guardian` when a verifier observes the value.

## Handoff

Report the previous numbering, resulting numbering, compatibility decision,
assertions/tests added, and any consumer that remains intentionally versioned
or unsupported.
