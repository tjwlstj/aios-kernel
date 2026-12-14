---
name: aios-driver-bringup-qemu
description: "AIOS 가상화 부팅, QEMU BIOS ISO, 방 디스크 재부팅·강제 종료, PXE 워커 시험 또는 native PCI, e1000, USB, storage 드라이버 확인에 사용한다."
---

# AIOS Driver Bring-up and QEMU Runbook

## Choose one boot target

Read `tools/testkit/README.md` for prerequisites and exact commands. Check
image and ISO identities, a fresh evidence folder, and the requested network
boundary before launching. Use only synthetic input and dedicated test media.

- **Linux console** — `OPEN_AIOS_VM.cmd` or `tools/testkit/framework-boot.py`
  with `--image <image> --iso <iso>`. Exercise `aios>`, service start/stop and exit.
  Omitting `--iso` skips the BIOS ISO path.
- **Persistent Room** — `OPEN_AIOS_ROOM_VM.cmd` opens the user's disk.
  For tests, use a durable build and a new `tools/hosted/framework_room_volume.py`
  disk per experiment via `--room-volume`, never `my-room`. Exercise missing
  media via `--expect-missing-room-volume` with no attached disk.
  Pair `--prove-room` with `--verify-room` for two clean boots, or
  `--prove-room-power-cut` with `--verify-room-power-cut` to check durable
  approvals after an abrupt stop. Compare approved fields, sources and
  absence of pending changes. Use
  `verify_framework_room_media.py` for offline disk evidence and
  `verify_framework_launcher.py` for staged Windows launches separately.
- **PXE worker** — `vm-worker-boot.py` for isolated boot, `vm-worker-fleet.py`
  for independent jobs and recovery, `vm-worker-network-check.py` for TCP
  latency and disconnect. Replay the latter two with `--verify <run>`.
  Keep DHCP/TFTP inside QEMU. Leave real LAN, firmware, firewall, Windows
  disks and physical nodes untouched. Use `$aios-linux-substrate-curator` for
  coordinator design or installed operating images.
- **Native x86_64** — `aios-testkit.py shell --strict` checks `aios#`.
  Inspect driver, state, profile and `docs/tools/testkit_guide_ko.md`.
  Preserve unrelated devices and profile behavior.

## Native device checkpoints

Advance the first unproven step only. Check identity and capabilities, then
BAR/MMIO/PIO or config access, reset/init, descriptor/ring ownership, bounded
poll or IRQ, one completed transfer, cleanup/retry and failure handling.
Expose the relevant result, reason, count or state as an exact record.
Keep diagnostics separate. A probe proves discovery only.

## Verify proportionally

1. Run host tests or static checks for pure logic first.
2. Run the narrow QEMU profile that contains the device.
3. For shared native boot or device changes run `full`, `minimal`, and
   `storage-only`. Run shell for state topic or clean-exit changes.
4. Preserve raw serial and termination reason. Verify each requested exchange
   and expected shutdown. EOF or exit code alone cannot establish success.

Use `$aios-verification-tooling-guardian` when changing markers or verdicts and
`$aios-kernel-change-guardian` for kernel implementation.

## Report bounded support

Use exact phrases such as `probe only`, `init complete`, `TX smoke only`,
`bounded poll path`, or `interrupt wiring pending`. List the next unproven rung.
