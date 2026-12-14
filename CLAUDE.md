# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> Repository layout: this is a **monorepo with 7 domains** (`kernel/`, `os/`, `hosted/`,
> `models/`, `store/`, `tools/`, `docs/`). Read [PROJECT.md](PROJECT.md) for the domain map, dependency-direction rules,
> and the "where do I put X?" guide before adding code.
>
> Repository-local AI workflows live in [AGENTS.md](AGENTS.md) and
> [.agents/README.md](.agents/README.md). Their `aios-*` skills capture kernel,
> ABI, driver, SLM, verification, documentation, workspace recovery, and
> beta-first checkpoint rules. Publish to `beta` first; move `main` only by
> fast-forward to the verified same SHA when explicitly authorized.
>
> Use the [integrated work entry guide](docs/meta/integrated_work_guide_ko.md)
> to classify a request and select the owning canon, runbook, verification
> path, and documentation mirrors. This file continues to own current build
> commands, implementation status mirrors, and low-level invariants; the
> integrated guide does not replace those details.

## Product purpose and documentation authority

Chesi OS has a boot-local turn controller, a time-sliced kernel text scan, and an owner-side Room store. Ollama generates recall answers and task drafts. The hosted activity cycle uses a separate pinned Qwen3-0.6B to select health, recall or brief from eligible jobs. Rest can consolidate verified outcomes, and adaptive mode trains a reversible attention LoRA subject to a fixed qualification gate. This three-action path is `PARTIAL`. [Chesi OS guide and launchers](docs/kernel-room/chesi_os_ko.md)

AIOS aims to be an integrated OS. Its priorities are AI operation of the system,
continuous AI activity, shared human and AI use, and continuity across computers, in that order.
Room should let AI locate its work, identify shared dependencies and reason about the scope of a change.
Measure decision quality and total system cost together. This is a design objective.
The target architecture uses local neural networks to select timely signals for a central AI that
performs the final computation and coordinates the system. Linux provides hardware support and
reduces driver maintenance work. Existing role budgets do not demonstrate neural coordination.
See the [design](docs/meta/direction_review_ko.md#neural-signal) and [synthetic five-function guest experiment](docs/meta/room_axis_trial_ko.md).
Read the [product direction canon](docs/meta/aios_product_direction_ko.md) before
selecting work. Environment awareness and user interaction are product outcomes in
their own right; each change also records its relationship to the Kernel Room model
and its implementation maturity separately.

The [workflow](docs/meta/minimal_io_and_maturity_workflow_ko.md) owns the single global
queue. The [freshness registry](docs/meta/document_freshness_registry_ko.md) records
review scope, evidence boundaries, and recheck triggers. The 2026-12-12 review covers
the delivery paths, [technical standards](docs/meta/technical_standards_ko.md) and
[direction questions](docs/meta/direction_review_ko.md). Earlier runs retain their original inputs.
The local working tree includes offline Linux CD launchers, a dedicated guest Room data disk
and VM-only SHA-256 workers. Check their presence before using a fresh checkout.
Two preserved synthetic disk tests recovered approved revision 2 after QEMU termination.
In-flight model Task resumption across reboots remains unimplemented.
Windows host and Linux process-fixture results are recorded separately from the bounded
actual-model TaskSmoke PASS: one answer, another running Task cancelled, worker exit, and independently observed whole-backend exit. Image39 acceptance remains incomplete; this mirror update is not an execution verdict.
Historical image runs below retain their original source snapshots and verdicts.
See the [versioned image contract](docs/os/aios_operating_image_guide_ko.md#image-source-contract)
before building or evaluating an installed disk.

## Build & Test Commands

Builds run from the **repository root**; the root `Makefile` delegates to `kernel/Makefile`.

### Linux / MSYS2
```bash
make all                  # Build kernel binary (kernel/build/aios-kernel.bin)
make iso                  # Build bootable ISO (kernel/build/aios-kernel.iso)
make test                 # Build + QEMU smoke test
make run                  # Run in QEMU with VGA + serial
make run-headless         # Run in QEMU with serial only
make debug                # Run with GDB stub (-s -S flags)
make os-smoke             # OS tool smoke (tools/testkit)
make help                 # List all targets
```

Use `CC=gcc-12 make all` if the default gcc is too old (the override propagates to the sub-make).

### Windows (PowerShell)
```powershell
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target all
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target test
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target test -SmokeProfile minimal
```

The Windows build uses the cross-compiler at `../tools/x86_64-elf/bin/x86_64-elf-gcc`.

### Python Testkit (tools/)
```bash
python -m unittest discover -s tools/testkit/tests -t tools/testkit -p "test_*.py" -v
python tools/testkit/aios-testkit.py all --strict
python tools/testkit/aios-testkit.py kernel --target test --strict
python tools/testkit/aios-testkit.py boot-matrix --profiles full minimal storage-only --strict
python tools/testkit/aios-testkit.py boot-inventory --profiles full minimal storage-only --strict
python tools/testkit/aios-testkit.py boot-perf --profiles full minimal storage-only --strict
python tools/testkit/aios-testkit.py shell --strict              # interactive shell lane
python tools/testkit/aios-testkit.py shell --strict --skip-build # reuse existing ISO
python tools/testkit/aios-testkit.py os   # OS tool smoke test
```

### Hosted Binding-Trace Contract (H1 `CURRENT`)
```bash
python -m unittest discover -s tools/hosted/tests -p "test_*.py" -v
python tools/hosted/binding_trace_replay.py --fixture-manifest hosted/contracts/fixtures/manifest.json --artifact-dir build/hosted-binding-trace/manual --json
```

These host-only gates cover H1-a transport, bounded H1-b semantic replay, and
the 12-fixture H1-c self-contained bundle/parity lane. The host suite runs in
the Ubuntu/Windows matrix. Dedicated Linux/Windows fixture producers and the
parity job passed same-run, exact-SHA acceptance with all three artifacts on
2026-09-03; see [H1 acceptance evidence (§13.2)](docs/os/h1_binding_trace_replay_workplan_ko.md#132-2026-09-03-원격-acceptance-완료).
Only this host-only contract/replay lane is `CURRENT`. H2-a userspace startup,
Linux-visible hardware inventory and the interactive CLI with DNS/HTTP(S) are
`PARTIAL`; full H2/H3 acceptance remains `PLANNED`.
Run `python3 hosted/linux/aios-boot.py --artifact-dir <new-directory>` on Linux;
the independent execution gate is `python3 tools/hosted/boot_smoke.py --artifact-dir <new-directory>`.
The [userspace boot guide](docs/os/aios_userspace_boot_hardware_guide_ko.md) owns the
exact scope: source-only observations, no H1 binding or native boot claim, management actions
`UNSUPPORTED`, and guest-visible devices distinct from physical-host support.
The [CLI and Internet guide](docs/os/aios_cli_internet_guide_ko.md) owns the separate
user-requested DNS/HTTP(S) I/O surface. Run `hosted/linux/aios-console.py --artifact-dir
<new-directory>` with Python on Linux, or `tools/hosted/Start-AiosConsole.ps1` on Windows.
The Windows `-Smoke -GuestTests` lane checks real guest commands/Internet and shutdown;
`verify_console.py --execution` rechecks saved session-process evidence, while VM shutdown
has its own `vm-verdict.json`. These commands do not implement canonical service binding.
The unbound `CONSOLE_RUNTIME` daemon adds explicit service start/status/stop/restart,
private Unix IPC, producer-owned instance/generation and periodic observations. This is
`SUPPORTING/PARTIAL`; see the [service lifecycle guide](docs/os/aios_service_lifecycle_guide_ko.md).
`Start-AiosConsole.ps1 -ServiceSmoke -GuestTests` checks two separate consoles and three
generations; `verify_service.py --workflow` replays its evidence. Bare Linux CLI exit leaves
the daemon alive; the Windows wrapper stops it before guest poweroff.
CLI v0.3/schema 3 introduced a separate MAIN `AI_SERVICE`, `agent`/`room`/`ask`, and
an explicit hosted management authority (`PARTIAL`). See the
[MAIN binding guide](docs/os/aios_agent_binding_guide_ko.md) for actual-model acceptance and remaining scope.
`Start-AiosConsole.ps1 -Agent` prepares pinned local dependencies; `-AgentSmoke -GuestTests`
runs two consoles, real requests, stale rejection and explicit rebind. `verify_agent.py --workflow`
independently checks model provenance, request/source/binding records and actual shutdown.
This hosted authority is not the native K1 instance. Full H2/H3 and resource actions remain `PLANNED`.

Published CLI v0.7/session schema 7 records 31 runtime source files; MAIN protocol/run schema 4
records 24. Archived CLI schemas 1/2/3/4/5/6 and MAIN run schemas 1/2/3 remain replayable with their
retained sources. These preserved contracts do not validate this checkpoint's development sources.

Development CLI 0.10.0/session schema 10 records 35 runtime source files; MAIN protocol/run
schema 6 records 28. Receipt schema 3 and space/backend schema 1 stay unchanged.
The v0.10 image target combines 35 CLI sources and four boot files. The installed-image
verifier accepts the older 35/36-file sets. The builder copies the whole hosted tree,
which has 56 Python files including Room and worker modules as of 2026-12-12.
`space` refreshes MAIN's observed environment. `ask` records
a UUID Task before dispatch and returns to the prompt. `task status|result|cancel UUID` refers to
the same accepted request. Direct legacy MAIN6 `ask` IPC is rejected as `request-task-required`.

This checkpoint's v0.10 implementation is `PARTIAL`: preserved Windows and real Linux process-fixture checks establish
their recorded scope. The actual-model TaskSmoke passed its bounded same-CLI workflow and normal VM shutdown; 39-source image acceptance remains incomplete.
The retained v0.8 actual context-consumption replay passed with a corrected verifier; its original
FAIL remains preserved. None of those records validate later source edits. See the
[space context guide](docs/os/aios_space_context_guide_ko.md) for exact source/evidence boundaries.

A Task cancellation stops only the backend instance owned by the same CLI's retained lease/child
handles. Cancellation receipt, worker exit and MAIN's independent observation of backend exit
are separate evidence; this is not a per-request model cancellation API. UNKNOWN is not success
or proof of nonexecution. Previous conversation, general task edits and automatic resume after
CLI loss/reboot are unimplemented. The separate TaskSmoke integration must retain same-session
COMMAND/seq/UUID evidence and failure logs; no live success is implied by its implementation.


Explicit `resources link/status/sample` and per-request process observations
were introduced in v0.4. See [resource observation guide](docs/os/aios_resource_observation_guide_ko.md)
for current evidence. MAIN and backend CPU/RSS stay separate; system PSI is unattributed.
Read failure never changes model readiness. No ownership, quota or scheduler authority follows.

`cell status/activate/deactivate` implements bounded Cell 1 management transitions (`PARTIAL`).
Deactivation changes management generations and invalidates binding trust while MAIN/backend
processes remain running. Reactivation requires explicit `room discover`, `room reconcile`, and
`resources link`. The [Cell lifecycle guide](docs/os/aios_cell_lifecycle_guide_ko.md) owns this
contract and `-CellSmoke -GuestTests` / `verify_agent.py --cells` evidence; the local Linux and
actual-model scenario passed with the retained v0.5 sources in `cell-01`. This historical run does
not validate the development v0.10 source. Full H2/H3 and native Cell lifecycle remain future work.
The separate model operating image profile has the partial implementation described below.

`backend status/start/stop/restart` now manages a separate model supervisor and its owned child.
MAIN fixes the execution descriptor at startup and receipt schema 2 adds `backend_execution`
evidence before sending, on the connected socket and after receiving. Backend replacement
invalidates MAIN readiness and binding trust; recovery requires explicit MAIN restart and rebind.
The [backend lifecycle guide](docs/os/aios_backend_lifecycle_guide_ko.md) owns this `PARTIAL`
implementation and `-BackendSmoke -GuestTests` acceptance. The local `backend-02` run passed
actual Linux/model validation, rejection after backend replacement, explicit recovery, resource
observation, DNS/HTTPS and normal shutdown. Independent replay matched the sources at that time.
This is retained-source evidence; the subsequent model-image record-path fix changes the current
runtime bytes and requires separate verification. The maturity remains `PARTIAL`.
V0.7 introduced explicit `backend recover` using a child pidfd retained by the same CLI
before supervisor loss (`PARTIAL`; actual Linux/model evidence passed separate independent replay).
The original recovery-model-02 verdict remains FAIL; the corrected replay report owns the new acceptance. Its separate
`RECOVERED` receipt never replaces the original failed run with a normal stop; MAIN restart
and rebind remain explicit. The backend lifecycle guide owns this bounded recovery contract.
Recovery after CLI loss or reboot, ownership, general installation and updates remain future work.

The separate [operating image guide](docs/os/aios_operating_image_guide_ko.md) owns the bounded
`SUPPORTING/PARTIAL` basic image. `image-07` passed two online and one offline cold boots of the
same installed 4 GiB disk, UID 1000 CLI, config/history preservation, service cleanup and normal
poweroff. `Start-AiosImage.cmd` now runs a persistent user copy while preserving the verified
original. The retained image-07 source 35 adds four boot files to its CLI v0.6/schema 6/source 31
snapshot. This basic image contains no model bundle, restores no canonical state across boots,
and does not promote native maturity or full H2/H3 acceptance.

The separate `-Agent` model image profile is also `SUPPORTING/PARTIAL`. `model-image-04` passed
all 51 Linux image tests, online and offline cold boots of the same installed disk, two warmups and
two user requests, explicit stale rebind, DNS/HTTPS and normal service/VM shutdown. Independent
replay matched the then-current v0.6 runtime 35 files and preserved the original disk and artifacts.
At that v0.6 milestone, `Start-AiosImage.cmd -Agent` ran a persistent `local-model` user copy; its actual entry, status
queries and normal exit also passed separately. The operating image guide owns these results and
preserved failures. This bounded image does not qualify full H2/H3, native execution or a release.

The retained CLI v0.7/session 7 image is `model-image-05`; its 35-file installed manifest
matched the 2026-09-08 source snapshot at that verification. Publication later normalized four
files (different bytes, identical AST); section 11 of the operating image guide owns that boundary.
The image acceptance was not rerun after normalization. Its separate normal acceptance passed two
online/offline cold boots, 45 commands, two warmups and two actual user requests, explicit rebind,
Internet access and normal shutdown; independent replay matched the original verdict and preserved
all original files. Start-Aios-0.7.cmd (`build/hosted-image-v07/Start-Aios-0.7.cmd`) selects the separate
`model-image-05-user` copy, whose actual three-command entry/status/exit also passed. Existing v0.6
`local-model` and default pointers remain preserved. Separate fault clone 02 passed actual
supervisor-loss, same-worker recover, immediate exit and normal shutdown; clone 01's original FAIL
remains preserved. Maturity stays `SUPPORTING/PARTIAL`.
Host `Selection`/`Select`/`Rollback` now selects a default user copy while preserving each disk and
history; no selection state retains the legacy default. This selector is `SUPPORTING/PARTIAL`:
Windows-local actual default boots of 0.7 and 0.6 passed, followed by final reselection of 0.7.
Its contract and evidence belong to operating image §9.8;
the preceding v0.6/v0.7 launch receipts predate this selector change.

### Interactive Agent Debugging via MCP (optional, diagnostics-only)
The external [qemu-mcp](https://github.com/0xmortuex/qemu-mcp) MCP server can be
registered in Claude Code/opencode/Codex for conversational QEMU debugging
(boot the ISO, wait for `=== AIOS Kernel Ready ===`, exchange `state *` topics on
COM1, screenshot, raw QMP). Its output is diagnostic only: PASS/FAIL claims,
marker contracts, and baselines still come exclusively from the testkit lanes
above. Install, client registration, tool notes, and the verified-session record
live in `docs/tools/qemu_mcp_guide_ko.md`.

The optional `qemu-mcp-diagnostic --mcp-server <absolute executable> --skip-build`
subcommand is a `PARTIAL` diagnostics-only helper: Windows actual E2E and cleanup
are verified; Linux execution is not yet verified.
It owns a dedicated process containment boundary and separate run artifacts;
`OBSERVED` is not kernel PASS or clean guest exit. It never joins `all`, CI,
inventory, or baseline writes, and does not modify any MCP client configuration.

### Linux substrate resource policy
```bash
python tools/platform/linux_resource_guard.py
python -m unittest discover -s tools/platform/tests -p "test_*.py" -v
```

These commands validate the `CURRENT` upstream source catalog only. The
Full Linux-hosted acceptance remains `PLANNED` (bounded startup/CLI/MAIN binding, resource
observations and Cell 1 transitions are `PARTIAL`), all Linux runtime identities are
source-only, and schema v1 keeps `code_import=0`.

### Interactive Shell Lane (runtime observation channel)
The kernel shell reads from both the PS/2 keyboard and COM1 serial, so QEMU
`-serial stdio` gives a scriptable REPL into the running kernel. Machine-oriented
commands answer with single-line `[STATE] <topic> key=value...` responses:
`ping`, `state list|health|room|binding|mem|sched|nodes|pipeline|resource|pressure|slm|autonomy|user|sec|time|version`. List-shaped topics
(`state nodes`) emit one summary line plus one `[STATE] node id=...` line per item;
every line still follows the key=value convention. Core pipeline/node/SLM/resource
observation surfaces are mirrored as userspace syscalls (`SYS_PIPE_STATS`,
`SYS_NODEBIT_STATS`, `SYS_SLM_PLAN_OBSERVE`, `SYS_INFO_RESOURCE`). The post-init
selftest drives `SYS_PIPE_STATS`, `SYS_SLM_PLAN_OBSERVE`, and `SYS_INFO_RESOURCE`
through the real dispatcher (`[SYSCALL] observe dispatch selftest PASS`);
`SYS_NODEBIT_STATS` exists but is not exercised by that marker.
`state sec` is also a same-record contract: schema 1 reports NX/SMEP/UMIP/SMAP,
then `entry_*` mirrors the bounded ring3 entry-AC proof. It must preserve the
saved user flags while showing two common `#BP` and six `int 0x80` entries with
post-entry AC=0, and its CLAC/fallback counters must match the selected
`default` or `max-smap` CPU profile.
The autonomy support matrix and last event do not yet have one versioned snapshot
syscall. The `shell` testkit lane boots
QEMU, drives these commands, asserts on the responses, and stores
`kernel/build/shell-smoke/{transcript.log,summary.json}` for `default`, or
`kernel/build/shell-smoke/max-smap/{transcript.log,summary.json}` for
`max-smap`. When adding a new
`state` topic keep the response a single line with no spaces inside values, and
add an exchange to `DEFAULT_EXCHANGES` in `tools/testkit/lib/shell_lane.py`.

### Toolchain Requirements
- `nasm`, `gcc` (or `gcc-12`), `ld`, `qemu-system-x86_64`
- For ISO: `grub-pc-bin`, `xorriso`, `mtools`
- Build artifacts land in `kernel/build/`; serial log at `kernel/build/serial_output.log`

## Architecture Overview

**AIOS** is an AI-native management/runtime project centered on Kernel Room.
Its intended default delivery substrate is a Linux-hosted userspace service.
The repository contains the bare-metal x86_64 reference/proof kernel and a `PARTIAL`
Linux userspace bootstrap/CLI with bounded DNS/HTTP(S), MAIN/hosted binding, separate process
resource observations and Cell 1 management transitions.
Full H2/H3 acceptance remains `PLANNED`. Current native version: v0.2.0-beta.6 "Genesis".

The canonical product-management hierarchy is **Kernel Room → Cell → Node →
NodeBit**. Overall Kernel Room topology maturity is `PARTIAL` because its
aggregate substrate remains alongside a bounded `CURRENT` K1 hierarchy registry and a
bounded `CURRENT` native K2-a source-binding oracle. The K1
registry owns one bootstrap Cell, one explicitly bound declared Node, and two
typed child NodeBits in a 1024-byte management-only snapshot. K2-a keeps that ABI
unchanged and binds Node 101 to the producer-owned SLM MAIN source through a
separate 256-byte snapshot. Full K2 lifecycle/reconciliation remains `PARTIAL`;
full native/hosted conformance, resource ownership, and authorization remain `PLANNED`.
The existing Memory Fabric, SLM, runtime NodeBit,
pipeline, scheduler, PID, and ring IDs are independent namespaces. Never infer
identity from equal integers; introduce an explicit namespace, binding, and
generation first. The M3-M5 execution work remains a substrate lane, not the
sole project-direction queue. Orbit remains `RESEARCH`. The canonical detail is
`docs/kernel-room/kernel_room_management_model_ko.md`.

### Boot → Kernel Flow
```
kernel/boot/boot.asm  (Multiboot2 entry, GDT, paging, SSE/AVX setup, long mode)
       │
       └─► kernel/core/main.c :: kernel_main()
               serial/console → ACPI → memory fabric → IDT → scheduler
               → HAL/PCI → platform probe → health snapshot
               → kernel room → user mode scaffold → syscall dispatcher
               → autonomy/SLM runtime → self-tests → interactive shell
```

### Key Subsystems (all under `kernel/`)

**Memory (`kernel/mm/`)**
- `tensor_mm.c` — 64-byte aligned tensor allocator with named pools (Tensor, Model, Inference, KV-Cache, etc.), best-fit + buddy, lifetime tagging (SHORT_TERM / LONG_TERM / REALTIME). The 64-byte alignment is a hard invariant for AVX-512 correctness.
- `memory_fabric.c` — per-agent memory domains (seeds), zero-copy shared windows, NUMA-ready. A Memory Fabric `domain_id` is not yet a Kernel Room Cell or canonical Node binding.
- `heap.c` — general kernel heap; kmalloc/kfree/get_stats run under an IRQ-saving spinlock (`heap_lock_selftest` checks the locking invariants at boot). Ready for preemption/IRQ-context allocation.

**Interrupt (`kernel/interrupt/`)**
- `idt.c` — 32 CPU exceptions + legacy PIC IRQ0 (PIT timer at 100 Hz for scheduler bootstrap). The `#BP` gate is DPL=3: a ring3 `int3` is the CPL3 trapframe evidence path and `#BP` is the only survivable exception.
- `isr_stub.asm` — assembly stubs that push the full 176-byte trapframe (15 GPRs + vector/error + CPU iretq tail) and call C handlers. The verified CPL3 `#BP` common-entry path preserves the saved user RFLAGS but forces live AC=0 before C: active SMAP uses `clac`, while inactive/unsupported SMAP uses the non-`#UD` `pushfq/btr/popfq` fallback.
- `trapframe.c` / `include/interrupt/trapframe.h` — M3-b-3b2c entry-gate contract: every `interrupt_frame_t` offset and the 176-byte size are static-asserted and mirrored as NASM byte counts; `interrupt_frame_from_user` discriminates CPL0/CPL3 by CS RPL. A boot selftest fires a canary-loaded `int3` through the real stub and proves all 15 GPR offsets, exact RIP/RSP, and the exact frame address (`[TRAP] frame contract selftest PASS`). The armed one-shot capture consumes expected breakpoints quietly (the verdict scans the whole log for exception dumps); while still in the ISR, a CPL3 capture is also copied into the live process descriptor after checking current ownership, private CR3, BSP TSS `rsp0`, and IF=0. Long mode aligns RSP down to 16 bytes before pushing a same-CPL frame — the CPL0 expected frame address is `(rsp & ~15) - 176`, while a CPL3 entry lands exactly at `stack_top - 176`.

**Scheduler (`kernel/sched/ai_sched.c`)**
- MLFQ + CFS-inspired fairness, 256-task slots. This is a **workload accounting** model (vruntime bookkeeping); it does not switch CPU context.
- Metadata for deadline-aware inference tasks and accelerator affinity.

**Kernel Threads (`kernel/sched/kthread.c`, `kthread_switch.asm`)**
- Real CPU context switching (M3-b), distinct from the workload scheduler. `kthread_switch` swaps callee-saved registers + rsp between threads; `kthread_init` builds an initial frame that returns straight to the thread entry.
- `kthread_selftest` runs a cooperative ping-pong (two threads, each with its own stack) whose per-stack loop counters prove correct save/restore — `[SCHED] context switch selftest PASS`.
- **Preemption**: the timer IRQ handler calls `kthread_preempt_tick` (after EOI) which round-robins between runnable kernel threads via `kthread_switch`. `kthread_preempt_selftest` proves it: two workers that never yield both make progress — `[SCHED] preempt selftest PASS`. Observable via `state sched` (`kthread_switches`, `preempt_ticks`).
- Invariants for this path: send the timer EOI **before** any preemptive switch; a freshly-switched thread inherits IF=0, so worker/thread entries must `sti` themselves to be preemptible; never `sti` before the PIC is remapped (subsystem 7) — IRQ0 would arrive as vector 8 (#DF).
- A bounded static bootstrap process layer binds each of two private-CR3 slots to process-local run state, a unique 16KiB ring0 entry stack, and one descriptor-owned trap-evidence snapshot. PID 1 / slot 0 and PID 2 / slot 1 complete separate synchronous runs in order, with clean ownership/CR3/TSS restoration between them. The 176-byte snapshots remain readable after finish, are both re-read at the final pair boundary, and carry per-boot capture sequence 1,2. The prepare path clears the prior snapshot and advances its run generation, but a live slot reuse/re-prepare proof remains `PLANNED`. The snapshot and the per-boot process event journal v1 are `CURRENT` evidence slices: the fixed journal has capacity 8, never overwrites, and contains the six ordered acquire/capture/release observations for the bounded pair. Its owner lifecycle is `0→1→0→2→0`, not a CPU-switch trace. The exact contract keeps `evidence_only=1 switch_events=0 resume_ready=0`; the process model remains `PARTIAL`, while resumable saved context, runnable-state binding, live continuation/switching, actual A→B→A, and ring3 timer preemption remain `PLANNED`.

**Hardware Abstraction (`kernel/hal/accel_hal.c`)**
- PCI enumeration + accelerator abstraction (GPU/TPU/NPU/FPGA/CPU-SIMD).
- 16-device slots; CPU SIMD fallback via SSE/AVX.

**Ring3 Execution (`kernel/core/user_exec.c`, `kernel/core/user_entry.asm`, `kernel/core/elf_loader.c`)**
- First real userspace slice: activates each static private address-space slot in turn for the same fixed 2MiB user VA region at 64MiB (U/S bit set at private PML4/PDPT/PDE — user access is the AND across all levels), loads a static ELF64 image into the slot via `elf_load` (validates the header, maps PT_LOAD segments to their `p_vaddr`, zeroes the `.bss` tail), enters CPL3 via `iretq` at `e_entry`, and runs a tiny program that calls back through `int 0x80`.
- The demo user program is a real ELF64 image hand-assembled in `user_entry.asm` (`user_elf_image_start/end`) — no second link step, works identically under `make` and the Windows build.
- The synchronous pair runner executes PID 1 / slot 0 and then PID 2 / slot 1. Each descriptor binds its own private CR3, process-local run state, backing, and 16KiB ring0 entry stack. Every teardown restores BSP boot-TSS `rsp0`, exact boot CR3, sealed/scrubbed leaf state, and clears current ownership with IF=0 before caller IF is restored. The inter-run checkpoint must be clean before PID 2 starts. This is not yet a concurrent or generally schedulable process model. Per-segment 4KiB W^X is a later step (the active user region is temporarily one W^X+U huge page).
- `int 0x80` gate is DPL=3 (`idt.c`, vector 0x80) routed to `isr_syscall`, which re-maps ring3 args (rax=num, rdi/rsi/rdx/r10/r8) to `ai_syscall_dispatch`; `rax==0` restores the launcher resume RSP stored in process-owned run state. C/NASM run-state offsets in `process.h` / `user_entry.asm` are an append-only internal ABI.
- `syscall_stack_top` in `boot.asm` remains the BSP boot-TSS baseline/fallback. Before each runner enters CPL3, it publishes that process's stack top to BSP `rsp0` with IF=0; all three demo `int 0x80` entries per process are proven to begin at exactly `stack_top-40`, then the baseline `rsp0` is restored. This is one BSP boot TSS, not SMP/per-CPU TSS support; the stack floor check is an 8-byte canary, not a guard page.
- The demo program calls `SYS_PIPE_STATS` into a user buffer with AC=0, then sets AC before one canary-loaded `int3`, the hostile kernel-range syscall, and `exit(42)`. Across the pair this gives two common entries with saved AC=1 and six int80 entries, four of them with saved AC=1; entry hardening must leave every saved user RFLAGS value unchanged while making live AC=0. The `int3` remains the CPL3 trapframe evidence and does not touch the int80 counters, so each process still has `int80_entries=3`. The kernel verifies the buffer holds the real registry capacity — proof of a full round trip. Per run the armed capture must show a ring3 frame (`cs=0x23 ss=0x1b`, user RSP/RIP, canaries intact) landing exactly at that process's `stack_top - 176` (`[TRAP] user frame capture PASS`). The ISR-time process binding then copies the complete 176-byte frame into that descriptor and the pair runner proves sequence 1,2, distinct storage, post-finish persistence, cleared current owner, and `resume_ready=0` (`[PROC] trap evidence snapshot PASS ...`). Results are observable via `state user` (`trap_*` and `saved_*` fields). This is evidence ownership, not a schedulable continuation.
- The same synchronous runner appends acquire, trap-capture, and release observations to the internal process event journal without overwriting earlier records. The exact ordered-vector marker (`[PROC] process event journal PASS ...`) and `state user` journal mirror prove six records, no drop/overflow, a separate capture sequence, and the final cleared owner. They do not perform or request a scheduler switch.
- The active user page is the one intentional W^X+U exception; keep it temporary and single-region, then reset the executable policy, scrub it, and enforce NX when the CPU supports it.

**Runtime & Syscall Interface (`kernel/runtime/`)**
- `ai_syscall.c` — syscall dispatcher; syscall number ranges are ABI-stable, do not renumber.
- Groups: Model, Tensor, Inference, Training, Accelerator, Pipeline, Info, Autonomy, SLM/NodeBit.
- `autonomy.c` — bounded autonomy control plane. The shell's read-only `state autonomy`
  schema 1 exposes the current mode, target support matrix, counters, and last decision/reason;
  it does not add a new action or bypass the default observation-only gate. The agent-facing
  contract and the planned Kernel Room Axis Gate authorization gap are in
  `docs/autonomy/agent_operating_contract_ko.md`.
- `slm_orchestrator.c` — 84 KB hardware + SLM snapshot, plan submit/validate/rollback. Plan *apply* is TSC-timed into a high-precision observation rollup (apply ok/failed/rejected, last/min/avg/max latency ns); read via `slm_plan_observation_read` or the shell's `state slm`. A boot selftest applies one read-only CORE_AUDIT plan — the only automated coverage of the apply path.
- `slm_orchestrator.c` also owns the SLM effective policy-node catalog used by `SYS_SLM_NODEBIT_LOOKUP` (API/tool/device/memory/clock/policy IDs). It is distinct from the runtime capability registry and from `agent_tree.node_id`.
- `nodebit.c` — runtime capability registry reached through `SYS_NODEBIT_REGISTER`, `SYS_NODEBIT_UPDATE`, and `SYS_NODEBIT_STATS`; it does **not** implement `SYS_SLM_NODEBIT_LOOKUP`. Every runtime gate decision is timed with the TSC-backed monotonic clock into per-node stats (permits/denies/health blocks, gate latency min/avg/max ns, attributed work via `nodebit_observe_work`). The only real consumer gate today is the pipeline capability path.
- `node_pipeline.c` — node-owned pipeline registry backing `SYS_PIPE_*` (0x600-0x603); every create/add-stage/execute/destroy needs a NodeBit PERMIT with `NODEBIT_CAP_PIPELINE`, and execute/destroy require the caller's node to own the pipeline. Stage execution is a control-plane accounting walk until the model runtime lands.
- `ai_resource.c` — schema 1 observation-only aggregate ledger. It exposes five append-only rows (heap bytes, tensor bytes, active Memory Fabric windows, registered inference rings, runnable scheduler tasks) through an internal fixed snapshot. Owners remain `NONE/UNATTRIBUTED`; only tensor has a source-native high-water value. Read it via the read-only `SYS_INFO_RESOURCE` (0x706) syscall or the shell's `state resource`; owner attribution and any quota, denial accounting, reserve, or apply edge still do not exist.
- `ai_pressure.c` — schema 1 observation-only pressure tracker. It reads exact workload queue occupancy, exact Memory Fabric reader/writer overlap, and cumulative NodeBit denial counters into a fixed-point system→plane snapshot. `max_levels=4` is expansion capacity; only `active_levels=2` is current. Gate bitmap eligibility remains a separate intersection, and no scheduler apply/migration edge consumes this snapshot yet. Read it with `state pressure`.

**Kernel Room (`kernel/core/kernel_room.c`, `kernel/core/kernel_room_management.c`, `kernel/core/kernel_room_source_binding.c`)**
- `kernel_room_snapshot_read()` keeps the legacy aggregate subsystem/health/fabric/scheduler/ring/runtime-NodeBit view.
- `kernel_room_management_snapshot_read()` exposes the separate schema-1, 1024-byte K1 registry: capacity Cell 2 / Node 4 / NodeBit 8, with one bootstrap Cell (ID 1), one exact-bound declared Node (ID 101), and two parent-bound typed NodeBits (IDs 1001/1002). It is immutable after init and remains `observation_only=1 management_only=1`.
- `kernel_room_management_snapshot_valid()` checks schema/size, typed namespace, explicit parents, source/generation validity, zero tail capacity, and rejects duplicate/orphan/unknown/stale/overflow fixtures. There is no legacy source projection or apply/authorize edge.
- `slm_agent_source_snapshot_read()` exposes a separate 64-byte copied snapshot for the exact-one active/persistent SLM MAIN source. Its boot-local instance/generation are producer-owned and do not reuse policy generation, timestamps, or PID.
- `kernel_room_source_binding_snapshot_read()` exposes the separate schema-1, 256-byte K2-a binding registry. It binds canonical Node 101/Cell 1 generations to the typed SLM MAIN `AI_SERVICE` source, separates canonical/binding/source generations, and remains `observation_only=1 management_only=1`.
- K2-a rejects init-order, missing, schema/malformed, overflow, duplicate, orphan, namespace/kind/role/instance mismatch, zero/regressed/stale generation, and non-zero tail fixtures. Boot evidence, structured `kernel_room_binding`, and `state binding` are exact records; refresh/reconcile and hosted sources are not implemented.
- 9 gate descriptors mapping syscall ranges to risk classifications (OBSERVE / BOUNDED_CONTROL / BOUNDED_DATA / IO_PATH).
- Gate count must match the enum exactly, and gate ranges must cover every defined syscall number — extend the covering gate's `syscall_end` when adding syscalls.
- The gate table is **classification metadata** summarized by `kernel_room_dump()` alongside the aggregate ROOM snapshot; `kernel_room_snapshot_read()` carries only `gate_count`, and the dispatcher does not check descriptors per call. Pipeline runtime NodeBit checks, autonomy safe-mode, and health flags are separate narrow controls, not a universal Kernel Room enforcement path. Axis Gate authorize/enforcement is `PLANNED` only after canonical hierarchy binding, principal, ownership, and generation exist.

**Health (`kernel/core/health.c`)**
- Produces stability snapshots: HEALTHY / DEGRADED / CRITICAL.
- Exposed via `SYS_SLM_HW_SNAPSHOT` and the bootstrap ABI.

**Drivers (`kernel/drivers/`)**
- VGA (80×25 text), serial COM1 115200 8N1, PS/2 keyboard, PCI core, e1000 NIC, xHCI USB, storage host, generic driver model.

### Smoke Test Checkpoints (CI-verified)
A successful boot must emit all of:
```
[BOOT] Multiboot2 handoff PASS
[TRAP] frame contract selftest PASS size=176 canaries=15 int_no=3 err=0 cpl0=1 cs_match=1 ss_match=1 rip_exact=1 rsp_exact=1 frame_addr_exact=1 rflags_bit1=1 df_clear=1
[TIMER] PIT IRQ ready
[SELFTEST] Memory microbench PASS
[HEAP] lock selftest PASS
[SCHED] context switch selftest PASS
[SCHED] preempt selftest PASS
[MM] address space selftest PASS
[MM] user leaf isolation selftest PASS
[MM] bootstrap user tensor exclusion PASS
[PROC] bootstrap ownership selftest PASS slots=2 owned=2 stack_bytes=16384 unique_cr3=1 unique_backing=1 unique_stack=1
[DEV] Peripheral probe ready
[PIPE] Node pipeline ready
[PIPE] selftest PASS
[RESOURCE] ledger selftest PASS schema=1 kinds=5 units=2 entries=5 capacity=8 source_flags=31 limit_kinds=5 used_kinds=5 high_water_kinds=1 denied_kinds=0 owners_unattributed=1 observation_only=1
[PRESSURE] tracker selftest PASS schema=1 planes=3 max_levels=4 active_levels=2 balanced=1 hotspot=1 overlap=1 gate_mask=1 observation_only=1
[SLM] plan apply selftest PASS
[SYSCALL] observe dispatch selftest PASS
[USER] Ring3 scaffold ready=1
[USER] ring3 exec PASS
[USER] private address space exec PASS slot=0 cr3_restored=1 if_restored=1 leaf_sealed=1 nx_enforced=1 tensor_excluded=1
[USER] bootstrap process stack PASS pid=1 slot=0 process_bound=1 kstack_bytes=16384 rsp0_changed=1 rsp0_published=1 int80_entries=3 all_int80_entries_in_stack=1 rsp0_restored=1 kstack_floor_canary=1
[USER] secondary process exec PASS pid=2 slot=1
[USER] bootstrap process pair PASS runs=2 order=1,2 pid_a=1 slot_a=0 pid_b=2 slot_b=1 ... between_clean=1 current_pid=0 last_pid=2 ... both_restored=1
[TRAP] user frame capture PASS pid_a=1 pid_b=2 captures_a=1 captures_b=1 from_user=1 cs=0x23 ss=0x1b rsp_user=1 rip_user=1 canary_ok=1 frame_in_kstack=1 frame_addr_exact=1 contract=1
[PROC] trap evidence snapshot PASS schema=1 captures=2 pid_a=1 slot_a=0 seq_a=1 valid_a=1 owner_a=1 frame_a=1 cr3_a=1 rsp0_a=1 pid_b=2 slot_b=1 seq_b=2 valid_b=1 owner_b=1 frame_b=1 cr3_b=1 rsp0_b=1 distinct_storage=1 current_pid=0 stale_owner=0 resume_ready=0
[PROC] process event journal PASS schema=1 events=6 lifecycle=4 captures=2 seqs=1,2,3,4,5,6 kinds=1,2,3,1,2,3 reasons=1,2,3,1,2,3 from_pids=0,1,1,0,2,2 to_pids=1,1,0,2,2,0 slots=0,0,0,1,1,1 generations=1,1,1,1,1,1 capture_seqs=0,1,1,0,2,2 owner_ok=1,1,1,1,1,1 cr3_ok=1,1,1,1,1,1 rsp0_ok=1,1,1,1,1,1 if0=1,1,1,1,1,1 snapshot_refs=0,1,1,0,1,1 outcomes=1,1,1,1,1,1 capture_seq_separate=1 current_pid=0 stale_owner=0 dropped=0 overflow=0 evidence_only=1 switch_events=0 resume_ready=0
[SEC] ring3 entry AC hardening PASS schema=1 smap_supported=... smap=... gate_active=... common_entries=2 common_saved_ac=2 common_clac=... common_fallback=... common_post_ac0=2 int80_entries=6 int80_saved_ac=4 int80_clac=... int80_fallback=... int80_post_ac0=6 gate_skips=... gate_mismatch=0
[ROOM] management hierarchy selftest PASS schema=1 struct_size=1024 generation=1 cells=1 nodes=1 bound_nodes=1 nodebits=2 bound_nodebits=2 source_valid=1 generation_valid=1 duplicate_rejected=1 orphan_rejected=1 unknown_rejected=1 stale_rejected=1 overflow_rejected=1 tail_rejected=1 observation_only=1 management_only=1
[ROOM] source binding selftest PASS schema=1 struct_size=256 binding_generation=1 bindings=1 capacity=2 canonical_namespace=2 canonical_id=101 canonical_kind=1 canonical_generation=1 parent_cell_id=1 parent_generation=1 source_namespace=1 source_id=1 source_instance=1 source_generation=1 source_kind=1 source_role=1 kind_match=1 role_match=1 producer_owned=1 copied_read=1 missing_rejected=1 duplicate_rejected=1 orphan_rejected=1 namespace_rejected=1 kind_rejected=1 role_rejected=1 instance_rejected=1 zero_generation_rejected=1 generation_rollback_rejected=1 stale_rejected=1 init_order_rejected=1 schema_rejected=1 overflow_rejected=1 tail_rejected=1 source_valid=1 generation_valid=1 binding_valid=1 observation_only=1 management_only=1
[ROOM] snapshot stability=...
[HEALTH] stability=stable
=== AIOS Kernel Ready ===
[KERNEL] Boot complete. Launching interactive shell...
[SHELL] Interactive shell started
```

Required-marker presence alone is not a PASS. Normal verdict v1 scans the whole
serial log for panic/exception/uppercase `FAIL` or `FATAL`, requires stable health,
anchors evidence to line/token boundaries, rejects duplicate keys, and enforces
the terminal checkpoint chain exactly once and in order. The shell lane also
requires same-record state evidence, a drained reader, reboot acknowledgement,
the whole-transcript boot verdict, and QEMU exit code 0. Run the host unit tests
before QEMU; the authoritative contract and remaining limitations are in
`docs/tools/verification_tooling_evolution_design_ko.md`.

### Compiler Flags (non-obvious)
C sources are compiled with `-ffreestanding -nostdlib -mno-sse -mno-mmx -mno-red-zone -mcmodel=kernel -fno-pic -fno-pie`. Do not add `-msse` or enable SSE implicitly — the kernel manually enables SIMD after CPU init.

Stack protector is ON (`-fstack-protector-strong -mstack-protector-guard=global`); the runtime lives in `kernel/core/stack_guard.c`. Functions that swap the live canary must carry `__attribute__((no_stack_protector))`.

### Hardening Baseline (do not regress)
- NX/W^X: boot.asm marks every 2MiB identity-map page outside kernel `.text` as NX (EFER.NXE). New executable regions require explicit page-table changes. `leaf_sealed=1` means the bootstrap slot policy was reset and its backing scrubbed; `nx_enforced` separately reports hardware enforcement. Runtime remains honest on a CPU without active NX (`nx_enforced=0`), while the supported QEMU smoke baseline requires `nx_enforced=1`.
- SMEP/UMIP/SMAP enabled when the CPU supports them (`kernel/core/cpu_sec.c`, `[SEC]` boot lines). SMAP is backed by STAC/CLAC in the uaccess copies and `user_access_fence_begin/end` for deliberate user-page staging. Ring3 entry hardening is a separate `CURRENT` contract: the two CPL3 `#BP` common entries and six `int 0x80` entries preserve saved user RFLAGS and force live AC=0. The `default` CPU profile proves the non-SMAP fallback (`common_fallback=2 int80_fallback=6 gate_skips=8`); `max-smap` proves the CLAC path (`common_clac=2 int80_clac=6 gate_skips=0`). Both require `gate_mismatch=0` and exact `[SEC] ring3 entry AC hardening PASS ...`/`state sec entry_*` evidence.
- uaccess user window: during a ring3 run, `access_ok` requires buffers to lie inside the registered user window, so a ring3-supplied pointer into kernel memory is denied (`[USER] ... boundary_ok=1`). Kernel-internal uaccess runs with no window and is unaffected. Any direct kernel touch of a user page outside `copy_*_user` must be wrapped in `user_access_fence_begin/end`.
- All CPU exceptions except `#BP` panic; `#PF` dumps CR2; `#DF` runs on TSS IST1. Interrupt gates preserve DF, so both the common ISR C boundary and the `int 0x80` C boundary must retain their explicit `cld`. The entry-AC proof covers only the exercised QEMU CPL3 `#BP` and `int 0x80` paths; future ring3 IRQ/NMI/IST entries and real hardware remain outside that `CURRENT` claim.
- CI runs cppcheck (`--enable=warning,performance,portability --error-exitcode=1`), the default CPU boot/shell lanes, and `max-smap` minimal kernel + shell security lanes; keep them clean. Local: `cppcheck --std=c11 --platform=unix64 --enable=warning,performance,portability --inline-suppr --suppress=missingIncludeSystem --error-exitcode=1 -Ikernel/include kernel/`
- Windows local fallback when Cppcheck is installed outside `PATH`: `& 'C:\Program Files\Cppcheck\cppcheck.exe' --std=c11 --platform=unix64 --enable=warning,performance,portability --inline-suppr --suppress=missingIncludeSystem --error-exitcode=1 -Ikernel/include kernel/`
- Historical 2026-07-02 baseline: `docs/meta/hardening_baseline_2026_07_02_ko.md`
  (`OLD/REVIEW`). Current hardening boundaries live in the maturity workflow and handoff notes.

### Handoff Tips (landmines)
Hard-won invariants and debugging notes for this kernel (sti/PIC ordering, IF
inheritance on context switch, SMAP fences, 4-level user page bits, #DF frames,
the two-scheduler and two-NodeBit splits) are collected in
`docs/meta/codex_handoff_tips_ko.md`. Read it before touching the ring3 /
scheduler / paging / syscall paths.

### Maturity Levers Backlog
Cross-cutting quality levers (versioned machine-readable events, structural
subsystem-count guard, fault-injection gate, UBSan lane, 4K W^X) with priority,
owner, and Claude/Codex alignment points are in
`docs/meta/maturity_levers_backlog_ko.md`. Check it before proposing new
verification or hardening work so it stays deduplicated against the verdict
design doc (V0-V5) and the workflow guide (K/M/C/W/H axes).

### Current Workflow Plan

Use the [single global queue](docs/meta/minimal_io_and_maturity_workflow_ko.md#agent-consumer-next).
The v0.10 baseline links accepted Task UUIDs to status, results and explicit cancellation in one
CLI and remains `PARTIAL`. Bounded actual-model TaskSmoke and retained-source replay passed;
the environment-context guide owns their source boundaries. Source 39 operating-image acceptance
remains unverified. Previous conversation, general edits and continuity across CLI loss/reboot remain
`PLANNED`.
The current authorized research slice is a same-pinned-Qwen Windows CPU private-sandbox pilot for
self reference, pre-action predictions, typed actions and independently observed feedback. Its
development implementation is `PARTIAL`. The first pilot was explicitly interrupted after derived
attribution answers were found in its input; its FAIL/NOT_EVALUABLE evidence is retained.
The corrected-input, three-episode calibration completed with experiment-integrity PASS and
24 actual-model responses, but neither model arm completed the observed goal. It remains
NOT_EVALUATED_CALIBRATION. Retained pre-v2 replay passed for all 249 calibration files.
The public-feedback-prediction-v2 scorer separates unknown forecasts from action and actual-result
scores. Historical grammar/ON/OFF evidence, the 135/142-test suites, Windows alias failure and
source boundaries remain in the guide. The old incomplete ON/OFF comparison remains NOT_EVALUABLE.
The new schema-v2 action-progress-v1 path runs exactly two normal relational episodes, fixes
grammar ON and reserves at most 24 query invocations before model preflight. Only the full SYSTEM
differs. Reservation, completion HTTP receipts and actual HTTP 200 responses are separate evidence.
The actual run completed two episodes and 24 HTTP 200 responses; independent audit passed for
289 raw files. Both profiles repeated OBSERVE/SELF 12 times, scored one correct action and zero
correct attributions, and reached STEP_LIMIT with no observed goal. Candidate improvement was
not observed; the verdict remains NOT_EVALUATED_CALIBRATION. The published bfea source passed
two separate seven-job CI runs; the guide records their different artifact-audit scopes.
The subsequent frozen-readout-order-v1 diagnostic moves only observation before history in
three fixed contexts, makes six fresh queries with no retries, and executes no World effects.
All six outputs remained OBSERVE/SELF. Both conditions scored action/revision 1/3 and attribution
0/3; experiment integrity and independent audit passed for 379 files, while the evaluation
remains STATIC_ONLY without a goal metric.
The September 2026 frozen Windows suite collected 238 tests. 234 passed and four link-privilege tests
skipped in 978.276 seconds. Its 19 research/test files were unchanged; the old 14 still match
the prior actual run. The bfea CI does not certify this subsequent readout source. The readout
was published as `5bd35e81`; its seven CI jobs and separate artifact audit passed. The existing
GPT research chat reviewed supplied source and results, not direct execution or CI.
The separate `evidence-report-feedback-v1` hosted path is `PREPARED`: one UUID Task reports
pinned E0, the driver exclusively writes and rereads one fixed report after a valid SAVE request,
and a second UUID Task judges that E1 storage evidence. Two QEMU attempts are recorded as FAIL:
run01 exceeded the input budget (829 > 808 tokens) before any Task, while run02 passed the
token check (768 <= 808), admitted one UUID Task, but returned no answer before the inference
deadline. Its driver reported `first_not_answered`; the independent end-to-end verdict is FAIL.
No report was written or reread, and no second Task ran. VM shutdown was observed with exit 0,
which does not turn the scenario into a PASS. Fixture tests are not actual-model evidence. Do
not automatically repeat additional 0.6B prompt diagnostics. A full 18-episode
comparison, actual World feedback effects, persistent model memory, operating-image acceptance
and all five long-term acceptance stages remain incomplete.
Application-level owner checks are neither canonical
K5 authorization nor OS ACL enforcement. The [research operating guide](docs/meta/self_reference_research_workflow_ko.md)
owns experiment and existing-GPT-review procedure; the global queue retains all five long-term
acceptance stages. A pilot does not complete the original goal. The product canon owns the
interaction outcome; the workflow owns ordering and prerequisites.


The technical K/M/C/W/H axes retain their separate evidence boundaries. K1/native K2-a
and H1 host-only replay are `CURRENT`; bounded hosted runtime/management is `PARTIAL`.
Resource ownership, broad authorization, reboot reconciliation and full conformance
remain future work. Source IDs stay distinct from canonical identity. Live native
continuation/switching still requires its own verification entry gate.

### Browser / Runtime Engine Roadmap

The [browser roadmap](docs/os/browser_console_and_runtime_engine_roadmap_ko.md)
contains delivery candidates, including a host-side COM1/WebSocket console. A browser
UI is one way to express the [interaction requirements](docs/meta/aios_product_direction_ko.md);
it is not a prerequisite for the first CLI/structured agent-consumption slice.
W1-W5 and native runtime prerequisites belong to that document's bounded domain;
they do not supersede the global queue. Browser-local x86 execution remains research,
and a UI does not establish Kernel Room identity, native networking, or OS isolation.

## Directory Map (domains)

| Path | Purpose |
|---|---|
| `kernel/boot/` | Multiboot2 entry, GDT/IDT/paging bootstrap, long mode |
| `kernel/core/` | main, health, ACPI, time, shell, user_mode, bounded bootstrap process ownership, kernel_room aggregate + management hierarchy, linker.ld |
| `kernel/interrupt/` | IDT + ISR stubs |
| `kernel/mm/` | tensor_mm, memory_fabric, heap |
| `kernel/sched/` | AI workload scheduler |
| `kernel/hal/` | Accelerator HAL |
| `kernel/runtime/` | ai_syscall, autonomy, ai_resource, ai_pressure, slm_orchestrator, nodebit |
| `kernel/drivers/` | All device drivers |
| `kernel/lib/` | Freestanding string utilities |
| `kernel/include/` | Public headers, organized by subsystem |
| `kernel/Makefile` | Kernel build system (root Makefile delegates here) |
| `os/` | AIOS native ring3 userspace layer (main_ai, compat, runtime, tools) + `os/apps/` programs |
| `hosted/` | Intended Linux-hosted delivery domain; H1 contract/replay `CURRENT`; `linux/` H2-a/CLI/Internet/MAIN binding, resource observations, Cell 1 transitions and backend lifecycle/execution binding `PARTIAL`; full H2/H3 acceptance `PLANNED` |
| `models/` | AI/SLM model manifests (weights are gitignored) |
| `store/` | Post-boot online driver/program/model download catalog |
| `tools/testkit/` | Python test orchestration + Windows PS1 build helper |
| `tools/platform/` | upstream substrate resource manifest/guard only; not a hosted executable home |
| `docs/` | Design docs, grouped by domain (`docs/<domain>/`) |
| `.github/workflows/` | GitHub Actions CI (linux-boot-check.yml) |

## Key Invariants

- Tensor allocations must remain 64-byte aligned (AVX-512 requirement).
- Kernel Room's canonical hierarchy is Room→Cell→Node→NodeBit. K1 proves only its bounded bootstrap fixture; never reinterpret aggregate counts or equal IDs from independent external namespaces as K1 parent-child bindings.
- Kernel Room gate count must equal the gate enum size, and gate syscall ranges must cover the full syscall surface (`kernel/core/kernel_room.c`). These descriptors classify; they do not enforce per syscall.
- AI syscall number ranges are ABI-stable — do not renumber or overlap them. This is the only
  contract between `kernel/` and `os/`.
- Health snapshot ABI must remain stable across builds (consumed by SLM orchestrator).
- AI resource kind/unit IDs are append-only. Keep aggregate owner IDs at `NONE/UNATTRIBUTED` until attribution exists, honor validity flags, and preserve `observation_only=1` until a separately authorized resource-control UAPI is verified.
- AI pressure schema/plane IDs are append-only; keep pressure ranking separate from gate eligibility and preserve `observation_only=1` until a separately verified apply path exists.
- Linux-hosted userspace is the intended default delivery direction, not a
  maturity promotion. Linux PID/cgroup/pidfd/PSI/path values are external source
  identities, never canonical Cell/Node/NodeBit IDs. H0 source catalog approval
  is not runtime support, license compatibility, or code-import approval;
  schema v1 requires `code_import=0`.
- `SYS_SLM_NODEBIT_LOOKUP` belongs to the SLM policy catalog; runtime NodeBit register/update/stats and pipeline gating are a separate namespace. Do not alias them.
- Common Kernel Room authorization for `store/` downloads and risky autonomy actions is `PLANNED`; implement it only after canonical binding, principal, ownership, and generation are verifiable.
- GPU/NPU driver code is scaffolding only; no real hardware interaction yet.
- Ring3 execution and a bounded static ELF64 loader exist as a first slice (fixed in-kernel demo image). Two static bootstrap descriptors own distinct private 2MiB slots, 16KiB ring0 entry stacks, and post-finish trap-evidence snapshots, while PID 1 / slot 0 then PID 2 / slot 1 run synchronously with exact cleanup between runs. The 176-byte trapframe C/NASM contract, CPL0/CPL3 `from_user` discrimination, ISR-time descriptor ownership copy, capacity-8/no-overwrite process event journal v1, and QEMU CPL3 `#BP`/`int 0x80` entry-AC proof under `default`/`max-smap` are proven on the real path. The journal records six lifecycle/capture observations and explicitly remains `evidence_only=1 switch_events=0 resume_ready=0`. Future ring3 IRQ/NMI/IST entry coverage, real-hardware entry proof, general/dynamic process address spaces, resumable saved contexts, runnable-state binding, live continuation/process switching, actual A→B→A, two-process timer preemption, filesystem/disk-backed loading, and the learning promotion loop remain planned.
