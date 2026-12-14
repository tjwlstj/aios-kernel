---
name: aios-verification-tooling-guardian
description: "AIOS testkit, CI, PASS/FAIL, 로그 파서, marker, state, selftest, 증거 재생·위변조 검사, baseline 판정을 감사하거나 변경할 때 사용한다."
---

# AIOS Verification Tooling Guardian

## Identify the contract under test

Read `docs/tools/verification_tooling_evolution_design_ko.md`,
`docs/tools/testkit_guide_ko.md` and the affected subsystem contract. Locate
every producer and consumer. Separate guest evidence, observation, external
verdict, process outcome, artifact and CI status. Record the exact scope.

- **Native** — trace `tools/testkit/lib/` from boot records to
  `boot_verdict.py` and `shell_lane.py`. Use `$aios-kernel-change-guardian`
  for native changes and `$aios-enum-abi-integrity` for stable numbers.
- **Framework and Room** — trace `tools/testkit/framework-boot.py` and
  `tools/testkit/lib/framework_room.py`, `tools/testkit/lib/framework_powercut.py`.
  Correlate each command, serial response, boot identity and termination. Replay staged
  CMD launches via `verify_framework_launcher.py`. Keep disk inspection
  (`verify_framework_room_media.py`) separate. Test truncated/missing
  exchanges, mismatched volume and accidental persistence of pending data.
- **Workers** — replay `vm-worker-fleet.py` or
  `vm-worker-network-check.py` with `--verify`. Tie wire evidence, health
  events and lease outcomes to the right worker and boot. Use synthetic
  inputs since packet captures and logs can contain payloads.
- **Room approval** — compare Lean theorem scope to the synthetic RoomStore
  trace in `tools/research/formal/room/check.py`. Keep native boot and model
  behavior outside that verdict.
- **Learning** — use `tools/hosted/verify_chesi_cadence.py` to check trial
  lineage and decisions. Score reserved examples separately. See
  `$aios-slm-policy-designer` for experimental controls.

## Apply fail-closed verdict rules

For a normal boot or shell verdict, require every applicable rule:

- all required profile markers are present
- fatal events are scanned across the entire log, including after PASS
- panic, exception, unexpected `FAIL`, and `FATAL` fail the contract
- health values are parsed and semantically validated
- terminal checkpoints are unique and ordered
- proof markers use anchored records and exact token boundaries
- quoted diagnostics, prefixes, and values such as `PASSFAIL` or `ready=10`
  are not evidence
- fields forming one claim come from the same record
- duplicate keys on contract-bearing records fail
- canonical values are case-sensitive and leading indentation cannot turn
  quoted output into proof
- timeout, skip, unsupported, infrastructure error, and kernel failure remain
  distinct outcomes
- guest exit and host termination reasons are recorded
- shell PASS requires acknowledged reboot/exit, drained output, and a clean
  QEMU exit
- verdict output includes machine-readable reasons and first-failure context

Expected-fault lanes must define their allowed fatal or degraded outcome
separately. Never weaken the normal contract to accommodate them.

## Test pure verdict logic first

Add host tests before QEMU integration when practical. Cover:

- complete normal log
- missing required marker
- PASS followed by panic or exception
- explicit FAIL or FATAL
- harmless substrings such as `failed=0`
- degraded or malformed health
- reordered, duplicated, or conflicting checkpoints
- token-prefix impostors and quoted markers
- duplicate or conflicting fields
- blank lines before failure so raw-log line numbers remain correct
- truncated output
- stale PASS artifact from a previous run

Keep verdict evaluation pure and dependency-light where possible.

## Change kernel evidence safely

1. State the invariant and failure policy.
2. Distinguish ordinary test failure from uncertain machine state.
3. Fail-stop when CR3, TSS `rsp0`, IF, stack ownership, current process, or
   sealed mappings cannot be proven restored.
4. Emit one bounded human-readable marker with stable key/value facts.
5. Expose durable runtime state through `state <topic>` when useful.
6. Update Python, PowerShell, shell exchanges, CI and docs together.
   Review affected baselines under their separate approval rules.
7. Add negative or rollback proof for cleanup paths.

## Protect baselines

Treat checked-in baseline writes as approval operations:

- require strict mode and a complete non-skipped source matrix
- match requested and produced profiles exactly
- run all guards before touching a fixture
- reject unknown states, impossible counters, non-finite metrics, and
  incomparable test shapes
- generate a candidate for explicit approval when practical
- never refresh a baseline merely to make a failing comparison pass

## Preserve artifacts and provenance

For each executed profile retain, when available:

- raw serial log
- parsed events and boot summary
- verdict and reasons
- exact QEMU arguments and termination reason
- git SHA and dirty state
- kernel/ISO hashes
- QEMU/compiler/linker/assembler versions
- duration and timeout state

Create a fresh artifact directory per run before launching external processes. An
early build, launch, or read failure must replace stale PASS state with an
honest failure or skip. Drain output before final marker and exit-code
decisions. Do not overwrite the only raw log while building a matrix.

## Keep platform contracts aligned

- Until a shared marker manifest exists, update Python and PowerShell smoke
  contracts together.
- Keep `make test`, direct PowerShell, Python testkit, and CI semantics
  explicit. Report missing parity.
- Use an explicit CPU profile such as QEMU `-cpu max` before claiming
  SMAP/SMEP coverage.
- Keep performance results advisory unless the host and variance policy support
  a hard gate.

## Validate affected layers

Use the matching replay above for hosted runs. For native changes select
all affected checks in the following order.

1. parser/formatter checks and `git diff --check`
2. host unit tests for verdicts and guards
3. Python/PowerShell syntax and fixture checks
4. relevant static analysis
5. one minimal QEMU smoke reproducing the contract
6. `full`, `minimal`, and `storage-only` when shared markers, health, device
   expectations, or baselines change
7. shell lane for state topics or clean-exit behavior
8. inventory strict comparison for stable structured output
9. security CPU or expected-fault profile when required

Report exact commands, outcomes, and unrun lanes. A timeout-killed VM is not a
clean exit.

## Close the audit

Identify the exact evidence-to-verdict rule and the negative case that
would break it. Report platform differences and remaining gaps. Promote
only the scope backed by matching code, regular tests and raw evidence.
