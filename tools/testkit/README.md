# AIOS Testkit

`aios-testkit.py shell --strict`는 `state chesi`와 네이티브 턴의 접수·응답·취소를 검사한다. `chesi-recall-smoke.py`는 보관 카트리지를 연결한 새 QEMU들을 실행해 정상·거절 경로를 확인한다. [체시 OS 가이드](../../docs/kernel-room/chesi_os_ko.md)

이 디렉토리는 AIOS의 테스트 도구를 기능별로 분리해 담는 전용 공간이다.
자체 커널 도구는 `kernel/build/`에 결과를 남긴다. Linux 기반 [기본 콘솔과 방](#aios-기본-콘솔-iso-부팅하기),
[PXE 워커](#디스크-없는-linux-워커를-pxe로-부팅하기)의 아래 예시는 루트 `build/`를 사용한다.
[검증한 결과와 한계](../../docs/tools/testkit_guide_ko.md)는 실행 절차와 따로 기록한다.

**2026-12-15 공개 범위** · `OPEN_AIOS_*.cmd`, `framework-boot.py`, CD·방 생성기와 검증기,
`vm-worker-*.py`, `vm_worker_*.py`와 게스트 워커를 포함한다.
부팅 원본과 생성된 이미지, 볼륨, 실험 기록은 각 절차에 따라 별도로 준비한다.

구조:

- `aios-testkit.py`
  - 공통 엔트리포인트
- `lib/common.py`
  - 호스트 탐지, 공통 실행 함수, build lock
- `lib/kernel_lane.py`
  - 커널 빌드/ISO/QEMU smoke와 `default`/`max-smap` CPU profile
- `lib/boot_matrix_lane.py`
  - `full/minimal/storage-only` 부팅 smoke를 순차 실행하고 matrix 요약을 생성
- `lib/boot_inventory.py`
  - compact inventory를 baseline과 비교하고 baseline fixture를 갱신
- `lib/boot_perf.py`
  - host-local perf baseline을 생성하고 threshold 기반 회귀를 비교
- `lib/boot_log.py`
  - serial log를 checkpoint / health / inventory / microbench 요약 JSON으로 파싱
- `lib/boot_verdict.py`
  - 전체 serial log의 fatal, health, terminal checkpoint 순서·중복을 fail-closed로 판정
- `lib/baseline_guard.py`
  - inventory/perf baseline 쓰기의 strict matrix·profile·record 출처를 검증
- `lib/shell_lane.py`
  - QEMU `-serial stdio`로 커널 셸을 구동하고 reboot acknowledgement와 clean exit까지 검증
- `lib/qemu_mcp_diagnostic.py`
  - 별도 격리된 qemu-mcp 세션의 prompt/ping/QMP 관찰·artifact·cleanup을 관리하는 진단 전용 보조 경로
- `lib/os_lane.py`
  - OS 계층 도구 smoke
- `kernel/build-windows.ps1`
  - Windows 커널 빌드/부팅용 전용 엔트리포인트
- `tests/`
  - QEMU 없이 verdict, baseline guard, matrix, shell 반례를 검증하는 Python host unit test
  - `test_build_windows_verdict.ps1`은 직접 PowerShell IDE/process-pair/pressure/resource/trap snapshot/process event journal/ring3 entry AC 판정을 검증

원칙:

- 실제 구현은 `tools/testkit/` 아래에서만 확장한다 (별도 호환 래퍼는 두지 않는다)
- 빌드는 루트 `Makefile`이 `kernel/`로 위임하므로, testkit은 항상 저장소 루트에서 실행한다
- `kernel/build/.testkit-lock/`으로 동시 실행을 차단
- `all`은 항상 `kernel -> os` 순서로 순차 실행
- 정상 부팅은 전체 로그의 fatal/health/terminal chain을 fail-closed로 판정
- baseline 쓰기는 `--strict`와 완전한 trusted matrix 결과를 모두 요구
- `qemu-mcp-diagnostic`은 `all`/CI/inventory/baseline에 연결하지 않는다.
  `OBSERVED`는 진단 절차 관찰일 뿐 커널 PASS나 clean guest exit가 아니다.

선택적 qemu-mcp 진단 (`PARTIAL`, Windows 실제 E2E 확인·Linux 실행 미검증):

```powershell
py -3 tools/testkit/aios-testkit.py qemu-mcp-diagnostic --mcp-server "C:\path\to\qemu-mcp.exe" --skip-build --timeout 90
```

기존 ISO를 쓰는 경우 freshness는 `unknown`으로 기록한다. 결과는 전용
`kernel/build/qemu-mcp-diagnostic/<run-id>/`에 보존하며 기존 smoke 로그는 덮어쓰지 않는다.
프로토콜·프로세스 격리·정리 한계는 [qemu-mcp 가이드](../../docs/tools/qemu_mcp_guide_ko.md)를 따른다.

스모크 프로파일:

- `full`
  - 기본값
  - QEMU에 `e1000` NIC와 `qemu-xhci` USB 컨트롤러를 추가해 optional 장치 초기화까지 본다
- `minimal`
  - optional NIC/USB 없이 커널이 기본 부팅 경로를 완료하는지 본다
  - 하드웨어가 비어 있는 환경에서도 부팅 기준선을 유지하는지 확인할 때 쓴다
  - 로그에서는 `No Intel E1000-compatible controller found`, `No USB host controller found`를 기대한다
- `storage-only`
  - 현재 QEMU 토폴로지는 `minimal`과 같다
  - 대신 storage bring-up과 `storage-bootstrap` SLM seed를 추가로 요구한다
  - `IDE channels`는 marker-only가 아니라 서로 다른 primary/secondary 주소와 각 채널의 `status/live`가 완전한 레코드여야 한다
  - 즉, "저장장치만 남은 최소 부팅 경로"를 별도 프로파일로 강하게 본다

CPU 프로파일은 smoke profile과 직교한다.

- `default`: QEMU 기본 CPU의 non-SMAP fallback. exact entry-AC marker는
  `smap_supported=0 smap=0 gate_active=0 common_fallback=2
  int80_fallback=6 gate_skips=8`을 요구한다.
- `max-smap`: QEMU `-cpu max`의 SMAP/CLAC 경로. exact marker는
  `smap_supported=1 smap=1 gate_active=1 common_clac=2 int80_clac=6
  gate_skips=0`을 요구한다.
- 양쪽 모두 saved user RFLAGS challenge와 live AC=0을 분리해
  `common_entries=2 common_saved_ac=2 common_post_ac0=2 int80_entries=6
  int80_saved_ac=4 int80_post_ac0=6 gate_mismatch=0`으로 검증한다.

부팅 요약 내보내기:

- `--export-boot-summary`
  - `default` smoke 성공 후 `kernel/build/boot-summary/test-<profile>.json` 생성
  - `max-smap` smoke 성공 후
    `kernel/build/boot-summary/test-<profile>-max-smap.json` 생성
  - checkpoint, selftest, perf profile, device summary, health, user-mode scaffold,
    primary process stack, 두 process 순차 실행 `process_pair`, process-owned
    trap evidence `process_trap_snapshot`, lifecycle evidence `process_event_journal`,
    CPU profile과 entry-AC를 결속한 `security`, K1 `kernel_room_management`,
    native K2-a `kernel_room_binding`, legacy Kernel Room snapshot,
    controller state, network/USB/storage bootstrap selection, SLM seed 결과,
    AI Resource Ledger와 AI Pressure Tracker schema/selftest를 저장
  - `process_trap_snapshot.ready`는 `record_count`(prefix 행 수)=1,
    `fullmatch_count=1`, 모든 semantic 값 exact를 함께 만족할 때만 참
  - `process_event_journal.ready`도 prefix/fullmatch가 각각 정확히 하나이고 six-record
    ordered vector와 `dropped=0 overflow=0 evidence_only=1 switch_events=0
    resume_ready=0`이 exact일 때만 참
  - `security.ready`는 CPU feature/entry-AC prefix와 fullmatch가 각각 하나이고,
    ASCII uint32 anchored full-row와 안정성 의미 검사를 통과한 ROOM family도
    정확히 하나이며,
    `feature < entry-AC < legacy ROOM` 순서와
    요청한 `default`/`max-smap`의 exact 값이 맞아 `profile_match=true`일 때만 참
  - `kernel_room_binding.ready`는 K1/K2 prefix/fullmatch가 각각 정확히 하나이고
    typed semantic 값이 exact이며 `entry-AC < K1 management < K2 binding < legacy
    ROOM` 순서일 때만 참

공통 smoke marker:

- `[DEV] Peripheral probe ready`
- `[USER] Ring3 scaffold ready=1`
- `[USER] bootstrap process pair PASS runs=2 order=1,2 ... between_clean=1 ... both_restored=1`
- `[TRAP] frame contract selftest PASS size=176 canaries=15 ... frame_addr_exact=1 rflags_bit1=1 df_clear=1`
- `[TRAP] user frame capture PASS pid_a=1 pid_b=2 ... from_user=1 cs=0x23 ss=0x1b ... frame_addr_exact=1 contract=1`
- `[PROC] trap evidence snapshot PASS schema=1 captures=2 pid_a=1 slot_a=0 seq_a=1 ... pid_b=2 slot_b=1 seq_b=2 ... current_pid=0 stale_owner=0 resume_ready=0`
- `[PROC] process event journal PASS schema=1 events=6 lifecycle=4 captures=2 seqs=1,2,3,4,5,6 kinds=1,2,3,1,2,3 ... from_pids=0,1,1,0,2,2 to_pids=1,1,0,2,2,0 ... dropped=0 overflow=0 evidence_only=1 switch_events=0 resume_ready=0`
- `[SEC] ring3 entry AC hardening PASS schema=1 smap_supported=... smap=... gate_active=... common_entries=2 common_saved_ac=2 ... common_post_ac0=2 int80_entries=6 int80_saved_ac=4 ... int80_post_ac0=6 gate_skips=... gate_mismatch=0`
- `[ROOM] management hierarchy selftest PASS schema=1 struct_size=1024 generation=1 cells=1 nodes=1 bound_nodes=1 nodebits=2 bound_nodebits=2 ... overflow_rejected=1 tail_rejected=1 observation_only=1 management_only=1`
- `[ROOM] source binding selftest PASS schema=1 struct_size=256 binding_generation=1 bindings=1 capacity=2 canonical_namespace=2 canonical_id=101 ... producer_owned=1 copied_read=1 ... binding_valid=1 observation_only=1 management_only=1`
- `[RESOURCE] ledger selftest PASS schema=1 kinds=5 units=2 entries=5 ... owners_unattributed=1 observation_only=1`
- `[PRESSURE] tracker selftest PASS schema=1 planes=3 max_levels=4 active_levels=2 ... observation_only=1`
- `[ROOM] snapshot stability=...`
- `[HEALTH] stability=...`

필수 문자열 존재만으로 PASS하지 않는다. normal verdict v1은 전체 로그의 panic,
exception, 대문자 단어 `FAIL`/`FATAL`을 금지하고, health가
`stability=stable degraded=0 failed=0`인지 확인한다. ring3 scaffold부터 shell 시작까지의
terminal checkpoint는 각각 정확히 한 번, 정의된 순서로 나타나야 한다. 증거 행과 토큰
경계를 고정하고 contract-bearing 행의 중복 key를 거부하므로 인용·접두사 위장도 PASS하지 않는다.
Resource와 pressure의 observation-only selftest, trapframe 계약의 두 `[TRAP]`
마커, process-owned snapshot과 process event journal의 `[PROC]` 마커는 행 전체 exact
record다. snapshot과 journal은 user trap 뒤와 Kernel Room 앞에 각각 정확히 한 번,
정해진 순서로 있어야 한다. journal은 six-record vector, 별도 event/capture sequence,
owner/CR3/`rsp0`/IF/frame reference, `dropped=0 overflow=0 evidence_only=1
switch_events=0 resume_ready=0`까지 정본과 같아야 한다. 임의 필드를 붙이거나 같은
레코드를 중복해도 PASS하지 않는다. owner lifecycle `0→1→0→2→0`은 순차 bootstrap
관찰이며 실제 context resume, CPU switch, A→B→A, preemption은 아직 구현 범위가 아니다.
Resource Ledger, Pressure Tracker, 초기 Trapframe contract의 same-family 행은 exact
family root 또는 root 바로 다음 문자가 whitespace인 anchored 행이다. root-only와
space/tab sibling은 비정본 상충 증거로 거부하고, `selftest-extra`처럼 whitespace
경계가 없는 접두사 공유 행은 family로 오인하지 않는다. 여러 evidence 실패는 raw
serial line 순으로 정렬해 실제 가장 이른 행을 `first_failure`로 보존한다.
K1 management marker와 native K2-a binding marker도 각각 exact-one full row다. 순서는
`entry-AC < K1 management < K2 binding < legacy ROOM`이어야 한다. structured
`kernel_room_management.ready`와 `kernel_room_binding.ready`는 각 schema/size/count,
typed identity, source/generation validity, 모든 negative rejection과 순서를 함께
만족할 때만 참이다. checked-in compact inventory baseline은 이 조각에서 바뀌지 않는다.

부팅 매트릭스:

- `boot-matrix`
  - 현재는 `full`, `minimal`, `storage-only` 프로파일을 지원
  - 각 프로파일의 full summary를 `kernel/build/boot-matrix/<profile>.json`에 저장
  - aggregate summary를 `kernel/build/boot-matrix/summary.json`에 저장

부팅 인벤토리:

- `boot-inventory`
  - `kernel/build/boot-matrix/summary.json`을 재사용해 compact inventory를 비교
  - 현재 inventory는 `ready`, `stability`, `device_summary`, `health_summary`, `controller_states`, `slm_seeded_plan_count`, `process_stack`
  - current 결과는 `kernel/build/boot-inventory/current/<profile>.json`
  - baseline fixture는 `tools/testkit/fixtures/boot-baseline/<profile>.json`
  - `--write-baseline`은 `--strict`, matrix 전체 PASS, 정확한 profile 순서,
    canonical verdict와 profile별 controller/process/numeric proof를 모두 요구
  - 이번 snapshot/journal 조각은 compact inventory/baseline 스키마를 변경하지 않는다

대화형 셸 레인:

- `shell`
  - QEMU 시리얼을 stdio에 붙여 "실행 중 커널"과 명령/응답으로 대화하는 레인
  - `[SHELL] Interactive shell started` 대기 → `ping`, `state list/health/room/binding/mem/sched/nodes/pipeline/resource/pressure/slm/autonomy/user/sec/time/version`,
    미지 토픽 오류 응답까지 순차 검증 → `reboot`로 클린 종료 (`-no-reboot` 덕에 QEMU exit)
  - 응답 프로토콜: 한 줄 `[STATE] <topic> key=value ...` (값에 공백 없음).
    리스트형 토픽(`state nodes`)은 요약 한 줄 + 항목당 `[STATE] node id=...` 한 줄
  - `state autonomy`는 schema, 안전 모드, target별 지원도, queue/event 통계와 마지막 decision/reason을 read-only로 노출
  - `state room`은 schema 1/1024B, capacity 2/4/8, Cell/Node/NodeBit count 1/1/2,
    exact IDs/parents, source/generation validity와 zero negative counters를
    `observation_only=1 management_only=1` canonical full row로 검증
  - `state binding`은 schema 1/256B, Node 101/Cell 1과 SLM MAIN source의 typed
    identity·instance·generation·validity를 `observation_only=1 management_only=1`
    canonical full row로 검증
  - `state pressure`는 schema 1, observation-only/gate 분리 계약, 세 pressure plane과 raw queue/fabric/NodeBit 증거를 한 줄로 노출
  - `state user`는 trap capture와 process-owned snapshot의 `saved_*` mirror를 같은
    레코드에서 검증하며 `saved_resume_ready=0`을 요구한다. 같은 record의 journal
    `event_*` 21개 필드는 schema/count/first·last sequence/lifecycle/captures/order와
    owner/CR3/`rsp0`/IF/snapshot/outcome/current/stale/drop/overflow 경계 및
    `event_evidence_only=1 event_switches=0 event_resume_ready=0`을 mirror한다
  - `state sec`는 `schema=1 nx smep umip smap_supported smap canary`와
    `entry_schema=1 entry_ready=1` 뒤의 common/int80 saved-AC, CLAC/fallback,
    post-AC0, gate skip/mismatch 필드를 CPU profile별 canonical full row와
    exact하게 mirror한다
  - 각 교환은 한 response record의 토큰 경계로 검증하고, 종료 전 reader를 drain한 뒤
    전체 transcript에 normal boot verdict를 다시 적용한다
  - `default` 아티팩트: `kernel/build/shell-smoke/transcript.log` (전체 시리얼 대화),
    `kernel/build/shell-smoke/summary.json` (교환별 pass/fail, boot verdict, termination)
  - `max-smap` 아티팩트:
    `kernel/build/shell-smoke/max-smap/{transcript.log,summary.json}`
  - `--skip-build`로 기존 ISO 재사용 가능
  - 새 `state` 토픽을 추가하면 `lib/shell_lane.py`의 `DEFAULT_EXCHANGES`에 교환을 등록한다

부팅 성능:

- `boot-perf`
  - `kernel/build/boot-summary/test-<profile>.json`을 재사용해 perf record를 비교
  - current 결과는 `kernel/build/boot-perf/current/<profile>.json`
  - baseline은 로컬 전용 `kernel/build/boot-perf/baseline/<profile>.json`
  - 기본 비교는 `memcpy MiB/s`, `memset/memcpy/memmove cyc_per_kib`, `dram latency x100`
  - 비교는 같은 profile/size/iterations/tier와 finite positive metric만 허용
  - `--write-baseline`은 inventory와 같은 trusted-source guard와 필수 perf metric 완전성을 요구

권장 사용 (저장소 루트에서 실행):

```powershell
py -3 -m unittest discover -s tools/testkit/tests -t tools/testkit -p "test_*.py" -v
pwsh -NoProfile -File .\tools\testkit\tests\test_build_windows_verdict.ps1
python .\tools\testkit\aios-testkit.py info
python .\tools\testkit\aios-testkit.py kernel --target test --strict
python .\tools\testkit\aios-testkit.py kernel --target test --strict --export-boot-summary
python .\tools\testkit\aios-testkit.py kernel --target test --strict --cpu-profile default
python .\tools\testkit\aios-testkit.py kernel --target test --strict --cpu-profile max-smap
python .\tools\testkit\aios-testkit.py kernel --target test --strict --smoke-profile minimal
python .\tools\testkit\aios-testkit.py kernel --target test --strict --smoke-profile minimal --export-boot-summary
python .\tools\testkit\aios-testkit.py kernel --target test --strict --smoke-profile storage-only --export-boot-summary
python .\tools\testkit\aios-testkit.py boot-matrix --profiles full minimal storage-only --strict
python .\tools\testkit\aios-testkit.py boot-inventory --profiles full minimal storage-only --strict
python .\tools\testkit\aios-testkit.py boot-inventory --profiles full minimal storage-only --strict --write-baseline
python .\tools\testkit\aios-testkit.py boot-perf --profiles full minimal storage-only --strict --write-baseline
python .\tools\testkit\aios-testkit.py boot-perf --profiles full minimal storage-only --strict
python .\tools\testkit\aios-testkit.py shell --strict
python .\tools\testkit\aios-testkit.py shell --strict --skip-build
python .\tools\testkit\aios-testkit.py os
python .\tools\testkit\aios-testkit.py all --strict
python .\tools\testkit\aios-testkit.py all --strict --smoke-profile minimal --export-boot-summary
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target test
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target test -SmokeProfile minimal
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target test -CpuProfile max-smap
```

## AIOS 기본 콘솔 ISO 부팅하기

Windows에서 [OPEN_AIOS_VM.cmd](../../OPEN_AIOS_VM.cmd)는 미리 만든 BIOS CD를 QEMU에서 부팅하고 같은 창에 `aios>`를 표시한다. 기본 경로는 `build/aios-framework/basic/`다. 실행 도구가 있는 작업본에서 이미지가 없다면 [로컬 원본 준비](#framework-inputs)부터 확인한다. 콘솔에서 다음과 같이 가상 장치를 조회하고 AIOS 서비스를 시작하거나 멈출 수 있다.

```text
about
hardware cpu
hardware memory
service start
service status
service stop
exit
```

부팅 CD에는 Linux 커널과 RAM에서 실행할 사용자 공간, 생성 당시의 AIOS 콘솔이 들어 있다. 실행기는 `framework.json`의 소스 해시를 작업 폴더와 대조하고 ISO와 `aios-framework.iso.json`을 함께 검사한다. PID 1이 장치·프로세스 정보를 읽을 파일시스템을 준비하고 UID 1000으로 콘솔을 실행한다. 이 프로필은 저장 디스크와 가상 NIC 없이 동작한다. 작업 상태의 수명은 한 부팅이다. 모델과 사용자 방은 이미지에 포함하지 않는다. 직렬 콘솔은 COM1, 115200 baud다. 대화 모드의 기록에는 입력한 명령과 응답이 저장된다.

자동 검사에서는 `about`, `status`, CPU·메모리 조회, 같은 서비스의 시작·상태·정지, `exit`를 순서대로 실행한다. 게스트 전원 종료와 QEMU 종료 코드까지 확인한다. `--out`을 생략하면 매회 `build/framework-sessions/` 아래 새 폴더에 `serial.log`, `exchanges.json`, `process.json`, `verdict.json`이 생긴다.

```powershell
py -3 -B -X utf8 tools/testkit/framework-boot.py --image build/aios-framework/basic/image --iso build/aios-framework/basic/bios/aios-framework.iso
```

<a id="framework-inputs"></a>
### 로컬 원본 준비와 기본 CD 생성

저장소 루트의 PowerShell에서 Python 3.11 이상과 QEMU x86_64를 사용한다. 아래 파일은 저장소에서 제공하지 않는다.
원본 경로는 따옴표 없이 입력한다. 콘솔·방·워커 예시는 같은 PowerShell 세션의 변수를 공유한다.

- **공통** · 보존된 `image-07/system.raw`, Alpine 3.24.1의 `boot/vmlinuz-virt`, MBR·Ext 형식을 읽는 7-Zip CLI가 필요하다.
  [공통 원본 SHA-256](../hosted/build_vm_worker_image.py)의 `DISK_SHA256`, `KERNEL_SHA256`과 일치해야 한다.
  이전 호스트에서는 `build/room-work-reboot-final-01/launch.json`의 `base`, `argv`의 `-kernel`과 `-cdrom` 뒤에 원본 경로가 남아 있다.
  해당 기록은 선택 사항이다. **고정 디스크 원본이 없으면 이 생성기로 재현할 수 없다.** 새로 설치한 디스크의 바이트 일치는 보장되지 않는다.
- **콘솔·방·TCP 워커** · 같은 Alpine 버전의 로컬 설치 ISO에서 부팅 커널에 맞는 모듈을 읽는다. 직렬 워커에는 ISO가 필요 없다.
- **BIOS CD 제작** · Windows용 GRUB의 `grub-mkimage.exe`와 `i386-pc/`가 함께 있는 폴더, xorriso가 필요하다.
  [설치된 운영 이미지](../../docs/os/aios_operating_image_guide_ko.md#image-source-contract)와 별도 절차다.

```powershell
$disk = (Resolve-Path -LiteralPath (Read-Host 'image-07/system.raw 경로') -ErrorAction Stop).Path
$kernel = (Resolve-Path -LiteralPath (Read-Host 'vmlinuz-virt 경로') -ErrorAction Stop).Path
$sevenzip = (Resolve-Path -LiteralPath (Read-Host '7z.exe 경로') -ErrorAction Stop).Path
```

콘솔·방·TCP 워커에 사용할 ISO는 한 번 지정한다.

```powershell
$alpine = (Resolve-Path -LiteralPath (Read-Host 'Alpine 3.24.1 ISO 경로') -ErrorAction Stop).Path
```

기본 CD를 만들 때는 아래 두 도구를 지정한다. 방 전용 CD만 만들 때는 첫 두 줄을 실행한 뒤 방 준비 절차로 이동한다.
출력 디렉터리는 새 경로여야 한다. 이전 검증 자료나 개인 방은 그대로 보존한다.

```powershell
$grub = (Resolve-Path -LiteralPath (Read-Host 'Windows용 GRUB 폴더') -ErrorAction Stop).Path
$xorriso = (Resolve-Path -LiteralPath (Read-Host 'xorriso.exe 경로') -ErrorAction Stop).Path
py -3 -B -X utf8 tools/hosted/build_framework_image.py --disk $disk --kernel $kernel --alpine-iso $alpine --sevenzip $sevenzip --output build/aios-framework/basic/image
if ($LASTEXITCODE -ne 0) { throw 'AIOS 이미지 생성 실패' }
py -3 -B -X utf8 tools/hosted/pack_framework_iso.py --image build/aios-framework/basic/image --out build/aios-framework/basic/bios --grub-mkimage "$grub/grub-mkimage.exe" --grub-modules "$grub/i386-pc" --xorriso $xorriso
```

[생성기](../hosted/build_framework_image.py)는 호환되는 두 USB 모듈과 콘솔 소스 35개의 지문을 기록한다. 방 프로필에는 방 소스 3개와 볼륨 준비 코드가 추가된다. ISO 생성 후 커널·initramfs·GRUB 설정을 다시 읽어 대조한다. `framework-boot.py`에서 `--iso`를 생략하면 같은 커널과 initramfs를 QEMU에 직접 전달해 부트로더와 사용자 공간 문제를 따로 진단할 수 있다. 자체 x86_64 커널의 `aios#` 검사는 위의 `aios-testkit.py shell --strict`로 실행한다.

### 껐다 켜도 이어지는 체시의 방

[OPEN_AIOS_ROOM_VM.cmd](../../OPEN_AIOS_ROOM_VM.cmd)를 열면 같은 BIOS 부팅 과정에서 32 MiB ext4 가상 디스크를 연결한다. 기본 방 경로는 `build/aios-framework-room/my-room/room.raw`다. 각 `approve`는 바로 앞에 표시된 제안 하나를 실제로 저장한다. 아래 예시를 시험할 때는 새 연습용 방을 사용한다. 개인 방의 기존 내용을 확인할 때는 `chesi status`, `chesi recall`, `exit`만 입력한다.

```text
chesi remember {"name":"체시","reason":"함께 읽던 기록을 이어가기 위해","source":"방 주인 입력"}
chesi approve
chesi task {"text":"파란 수첩의 다음 장 읽기","source":"방 주인 입력"}
chesi approve
exit
```

같은 실행기를 다시 열어 `chesi recall`을 입력하면 이름·이유·출처와 다음 작업·그 출처가 보인다. `chesi status`는 방과 페르소나 식별자, 현재 버전을 보여 준다. 승인 전에는 `chesi cancel`로 제안을 취소할 수 있다. `exit`는 방 디스크를 마운트 해제하고 전원을 끈다. 이 경로는 게스트 SQLite의 승인 기록을 읽으며 모델을 호출하지 않는다. 대화 때 입력한 원문과 응답은 디스크 폴더의 `sessions/` 아래 해당 OS 계정용 실행 기록에 저장된다. 다른 장소에 방을 보관하려면 새 디스크를 원하는 폴더에 만들고 `OPEN_AIOS_VM.cmd --room-volume "경로\room.raw"`로 연다.

**새 환경에서 준비하기.** 위에서 확인한 로컬 Alpine 원본과 도구로 영속 프로필을 한 번 만들고 새 볼륨을 준비한다. 이미지와 볼륨은 각각 새 폴더를 요구한다. 이미 준비한 방을 다시 열 때는 실행기만 사용한다.

```powershell
$room = 'build/aios-framework-room'
$roomBuild = "$room/durable"
py -3 -B -X utf8 tools/hosted/build_framework_image.py --room-volume --disk $disk --kernel $kernel --alpine-iso $alpine --sevenzip $sevenzip --output "$roomBuild/image"
if ($LASTEXITCODE -ne 0) { throw '방 프로필 생성 실패' }
py -3 -B -X utf8 tools/hosted/pack_framework_iso.py --image "$roomBuild/image" --out "$roomBuild/bios" --grub-mkimage "$grub/grub-mkimage.exe" --grub-modules "$grub/i386-pc" --xorriso $xorriso
if ($LASTEXITCODE -ne 0) { throw '부팅 ISO 생성 실패' }
py -3 -B -X utf8 tools/hosted/framework_room_volume.py --output "$room/my-room" --base $disk --alpine-iso $alpine
```

볼륨 생성기는 원본 운영 디스크를 읽기 전용으로 연결한 별도 오프라인 VM에서 새 `room.raw`를 포맷한다. 로컬에 e2fsprogs가 준비돼 있으면 `--base`와 `--alpine-iso` 대신 `--mke2fs`에 그 실행 파일을 지정할 수 있다. `volume.json`에는 파일시스템 UUID와 최초 지문이 있다. 방을 보관하거나 옮길 때는 VM을 종료하고 이 파일과 `room.raw`를 같은 비공개 폴더에 둔다.

**두 번 부팅해 검증하기.** 합성 데이터를 쓰는 검사는 사용한 적 없는 별도 볼륨을 요구한다. 첫 부팅에서 이름과 다음 작업을 차례로 승인하고, 다음 부팅에는 `chesi status`, `chesi recall`, `exit` 세 명령만 보낸다. 재생 검사는 두 부팅의 직렬 원문과 시작·종료 기록을 대조한다.

```powershell
$trial = "$room/verification/" + [guid]::NewGuid().ToString('N')
py -3 -B -X utf8 tools/hosted/framework_room_volume.py --output "$trial/disk" --base $disk --alpine-iso $alpine
if ($LASTEXITCODE -ne 0) { throw '시험 볼륨 생성 실패' }
py -3 -B -X utf8 tools/testkit/framework-boot.py --image "$roomBuild/image" --iso "$roomBuild/bios/aios-framework.iso" --room-volume "$trial/disk/room.raw" --prove-room --out "$trial/reboot"
py -3 -B -X utf8 tools/testkit/framework-boot.py --verify-room "$trial/reboot"
py -3 -B -X utf8 tools/testkit/framework-boot.py --image "$roomBuild/image" --iso "$roomBuild/bios/aios-framework.iso" --expect-missing-room-volume --out "$trial/missing"
```

### 승인 직후 가상 머신이 강제 종료된 경우

새 합성 시험 볼륨을 준비한다. 아래 예시는 개인 방(`my-room`)과 분리한 `verification/`만 사용한다. 실행기는 이름과 다음 작업이 각각 저장됐다는 응답을 받고, 세 번째 변경은 승인 대기 상태에 둔 채 자신이 실행한 QEMU 프로세스를 강제 종료한다. 종료 직후 디스크 사본을 보존하고 같은 디스크로 새 VM을 부팅한다. 버전 2의 값과 출처가 모두 복원되고 세 번째 변경이 승인 대기열에도 없어야 통과한다.

```powershell
$trial = "$room/verification/" + [guid]::NewGuid().ToString('N')
py -3 -B -X utf8 tools/hosted/framework_room_volume.py --output "$trial/disk" --base $disk --alpine-iso $alpine
if ($LASTEXITCODE -ne 0) { throw '시험 볼륨 생성 실패' }
py -3 -B -X utf8 tools/testkit/framework-boot.py --image "$roomBuild/image" --iso "$roomBuild/bios/aios-framework.iso" --room-volume "$trial/disk/room.raw" --prove-room-power-cut --out "$trial/recovery"
py -3 -B -X utf8 tools/testkit/framework-boot.py --verify-room-power-cut "$trial/recovery"
py -3 -B -X utf8 tools/testkit/verify_framework_room_media.py "$trial/recovery" --room-volume "$trial/disk/room.raw" --sevenzip $sevenzip --out "$trial/media-check.json"
```

마지막 명령은 7-Zip의 Ext 판독기로 종료된 디스크의 SQLite 파일을 메모리에 읽는다. 전체 페이지의 무결성, 승인 두 건의 내용 지문, 방·페르소나 식별자와 출처를 확인한다. 이미지를 갱신할 때는 기존 `$room/my-room`을 유지하고 부팅 파일만 새로 준비한다. [첫 실행의 승인 손실과 수정 이후 두 번의 복구](../../docs/tools/testkit_guide_ko.md#게스트-방-디스크의-두-번-부팅)는 QEMU 프로세스 강제 종료에서 관측했다. 물리 전원 차단은 미검증이다.

## 디스크 없는 Linux 워커를 PXE로 부팅하기

이 시험은 한 대의 QEMU 가상 PC를 두 번 새로 부팅한다. 가상 NIC가 QEMU 전용 네트워크에서 DHCP와 iPXE/TFTP로 부팅 스크립트, Linux 커널, initramfs를 받는다. 부팅한 Python 워커는 직렬 콘솔 `ttyS0`에서 UTF-8 입력을 받아 SHA-256을 계산한다. 모델 가중치는 필요 없다. 실물 PC의 펌웨어, 실제 LAN에서의 작업 전송과 모델 추론은 별도 검증 대상이다. 워커 UUID는 가상 PC를, Linux 부팅 UUID는 해당 부팅을 가리킨다. [관리 모델](../../docs/kernel-room/kernel_room_management_model_ko.md)의 Node 또는 Cell에 연결하려면 명시적 결속이 필요하다. [부팅 실행기](vm-worker-boot.py) · [게스트 워커](../../hosted/linux/aios_vm_worker.py)

저장소 루트의 PowerShell에서 Python 3.11 이상과 네트워크 부팅 ROM이 포함된 x86_64 QEMU를 사용한다. 기존 `build/vm-worker-assets/`에 `boot.json`, `vmlinuz`, `initramfs.cpio.gz`가 있으면 직접 실행할 수 있다. 매 실행마다 새 증거 폴더를 지정한다.

```powershell
$assets = 'build/vm-worker-assets'
$evidence = 'build/vm-worker-pxe-' + [guid]::NewGuid().ToString('N')
py -3 -B -X utf8 tools/testkit/vm-worker-boot.py --assets $assets --out $evidence
Get-Content -Raw -Encoding utf8 (Join-Path $evidence 'verdict.json')
```

`boot-1/`과 `boot-2/`에 각 부팅의 네트워크 캡처(`network.pcap`), 콘솔 원문(`serial.log`), 작업과 응답(`exchange.jsonl`), QEMU 종료 기록(`process.json`)이 남는다. `pxe.json`은 캡처에서 확인한 DHCP 교환과 TFTP 파일 읽기 요청을 담는다. `verdict.json`에서 같은 워커 UUID, 서로 다른 Linux 부팅 UUID, 같은 작업의 재전송 결과와 이전 부팅 작업의 거부를 확인할 수 있다.

### 이 PC의 로컬 원본으로 이미지 다시 만들기

[공통 원본 준비](#framework-inputs)에서 `$disk`, `$kernel`, `$sevenzip`을 지정한다. [이미지 생성기](../hosted/build_vm_worker_image.py)는 직렬 워커에 GRUB나 xorriso를 사용하지 않는다.

```powershell
$assets = 'build/vm-worker-assets-' + [guid]::NewGuid().ToString('N')
py -3 -B -X utf8 tools/hosted/build_vm_worker_image.py --disk $disk --kernel $kernel --sevenzip $sevenzip --worker-id 64382fd5-3c74-44ad-a511-dfbdbd964e4a --output $assets
```

같은 가상 PC의 재현에는 예시의 워커 UUID를 유지하고, 별도 VM에는 새 UUID를 배정한다. 새 이미지를 시험하려면 위 부팅 명령에서 방금 생성한 `$assets`를 쓰고 `$evidence`를 새로 만든다. 생성기는 원본 디스크와 커널을 코드에 고정한 SHA-256과 비교한다. 실행기는 TFTP에 내놓는 커널·initramfs와 현재 워커 소스를 `boot.json`의 지문과 대조한다. 이 검사는 로컬 파일의 바이트 일치를 확인한다. 게시자 서명, UEFI Secure Boot, 실물 장비 신원 증명은 검사 범위 밖이다.

## 두 워커에 독립 작업 배정하기

로컬 마스터는 SQLite에 작업 큐와 현재 배정을 저장한다. 두 가상 PC에는 각각 별도의 워커 UUID를 넣는다. 각 워커는 동시에 한 건의 SHA-256 작업을 맡고, 마스터는 결과를 확정하기 전에 입력의 UTF-8 바이트 수와 해시를 다시 계산한다. `lease_id`는 해당 작업을 특정 워커의 특정 부팅에 맡긴 배정 번호다. 마스터와 게스트, 작업 전달을 연결하는 실행기는 각각 별도 프로세스다. [마스터 CLI](../hosted/vm_worker_master.py) · [큐와 배정 구현](../../hosted/linux/aios_vm_coordinator.py)

### 내 작업 파일을 두 워커에서 실행하기

각 작업에는 UUIDv4 한 개와 해시를 계산할 텍스트를 넣는다. 아래 두 줄을 UTF-8 `jobs.jsonl`로 저장한다. 빈 텍스트부터 UTF-8 기준 4,096바이트까지 입력할 수 있다. [배치 실행기](../hosted/run_vm_worker_batch.py)

```jsonl
{"job_id":"a1c3d808-1bf6-4c52-9240-849314379a63","payload":"첫 번째 작업"}
{"job_id":"65924f70-681c-4b09-a945-03a795bc9698","payload":"두 번째 작업\n둘째 줄"}
```

저장소 루트의 PowerShell에서 두 직렬 워커의 기존 이미지 경로를 `$assetsA`, `$assetsB`에 지정한다.
이미지가 없으면 [공통 원본 준비](#framework-inputs) 후 다음 블록을 한 번 실행한다. 같은 DB를 다시 열 때는 여기서 생성한 두 이미지를 유지한다.

```powershell
$assetsA = 'build/vm-worker-assets-a'
$assetsB = 'build/vm-worker-assets-b'
foreach ($directory in @($assetsA, $assetsB)) {
    py -3 -B -X utf8 tools/hosted/build_vm_worker_image.py --disk $disk --kernel $kernel --sevenzip $sevenzip --worker-id ([guid]::NewGuid()) --output $directory
    if ($LASTEXITCODE -ne 0) { throw "직렬 워커 이미지 생성 실패 $directory" }
}
```

두 이미지가 준비되면 같은 세션에서 배치를 실행한다.

```powershell
$run = 'build/user-batch-' + [guid]::NewGuid().ToString('N')
py -3 -B -X utf8 tools/hosted/run_vm_worker_batch.py --input jobs.jsonl --assets-a $assetsA --assets-b $assetsB --db build/my-jobs.sqlite --out $run
Get-Content -Raw -Encoding utf8 (Join-Path $run 'results.json')
```

`results.json`에는 입력 순서대로 작업 UUID, 담당 워커, 부팅 UUID, 확정된 바이트 수와 SHA-256이 남는다. 같은 작업 묶음을 다시 열 때는 입력과 DB를 유지하고 `$run`만 새 경로로 정한다. 전체 작업이 이미 끝났으면 저장된 해시와 길이를 원문으로 검산하고 `cache_hit: true`, `vm_boots: 0`을 기록한다. 이전 VM의 PXE 검증과 종료 판정은 그 실행의 출력 폴더에서 확인한다. 작업 결과는 VM 종료 검사 전에 저장되므로, 재조회가 성공해도 이전 실행의 종료 판정은 실패일 수 있다. 입력 순서·내용 또는 워커 구성이 바뀐 묶음에는 새 DB 경로를 사용한다.

두 워커가 등록된 뒤 처리 중인 QEMU 프로세스 하나가 비정상 종료되면, 배치 실행기가 해당 부팅의 미완료 작업을 회수해 살아 있는 워커에 새 번호로 배정한다. `results.json`의 `losses`와 `events.jsonl`에서 종료된 워커와 이전 배정 번호를 확인할 수 있다. 두 워커 모두 사라지거나, 실행 중인 워커가 시간 안에 답하지 않거나 잘못된 해시를 반환하면 해당 실행은 실패로 기록된다.

### 전용 가상망에서 TCP로 작업 보내기

이 작업 폴더에서 실측한 이미지는 `build/vm-worker-net-a-matched-20261210`과 `build/vm-worker-net-b-matched-20261210`이다. 두 이미지가 있으면 아래 배치 명령의 `$netA`, `$netB`에 이 경로를 쓰면 된다. `matched`는 부팅 커널과 e1000 모듈이 함께 검증된 사본을 가리킨다.

기본 직렬 배치는 위 예시대로 실행한다. TCP 전송에는 `--network`로 만든 서로 다른 워커 이미지 두 개가 필요하다. [공통 원본 준비](#framework-inputs)에서 `$disk`, `$kernel`, `$sevenzip`, `$alpine`을 지정한다. 생성기는 이 ISO에서 커널 버전에 맞는 e1000 드라이버를 가져온다. 이미지 출력 폴더는 처음 한 번만 새로 만들고 이후 실행에서 재사용한다. [이미지 생성기](../hosted/build_vm_worker_image.py)

```powershell
$netA = 'build/net-worker-a'
$netB = 'build/net-worker-b'
foreach ($directory in @($netA, $netB)) {
    py -3 -B -X utf8 tools/hosted/build_vm_worker_image.py --network --alpine-iso $alpine --disk $disk --kernel $kernel --sevenzip $sevenzip --worker-id ([guid]::NewGuid()) --output $directory
    if ($LASTEXITCODE -ne 0) { throw "워커 이미지 생성 실패: $directory" }
}
$run = 'build/user-tcp-batch-' + [guid]::NewGuid().ToString('N')
py -3 -B -X utf8 tools/hosted/run_vm_worker_batch.py --transport tcp --input jobs.jsonl --assets-a $netA --assets-b $netB --db build/my-tcp-jobs.sqlite --out $run
Get-Content -Raw -Encoding utf8 (Join-Path $run 'results.json')
```

각 VM에는 독립된 QEMU 가상망 `10.0.2.0/24`가 있다. 게스트 `10.0.2.15/24`가 `10.0.2.100:4100`으로 접속하면 QEMU가 해당 VM용 호스트 루프백 `127.0.0.1`의 임시 포트에 연결한다. 게스트의 첫 `HELLO`에는 부팅 인자 `aios_session`의 32자리 16진수 값이 담긴다. 마스터는 이 공개 식별자와 워커·부팅 UUID로 연결과 패킷 기록을 대조한다. 자격 증명이나 장치 인증은 이 시험의 범위 밖이다.

워커는 작업 중에도 0.5초마다 하트비트를 보낸다. 마지막 유효 하트비트에서 2초가 지나면 `suspect`로 표시하고 현재 배정을 유지한다. 6초가 되기 전에 다음 순번이 도착하면 `ready`로 복귀한다. 6초 동안 하트비트가 없으면 `lost`로 전환하고 미완료 작업을 회수한다. 잘못된 부팅 UUID나 결과 해시를 받으면 해당 실행은 실패한다.

짧은 지연과 가상 NIC 단절을 따로 시험하려면 아래 명령을 실행한다. 실행 중에는 각 VM의 `health.jsonl`에 상태가 바뀔 때마다 한 줄씩 추가된다. 실행이 끝나면 `verdict.json`에서 두 조건의 판정을 보고, 각 조건의 `run/boot-1/worker-1/` 또는 `worker-2/`에서 최종 상태 이력 `health.json`과 TCP 교환 기록 `wire.json`을 대조한다. 일반 배치에서도 `boot-1/worker-*/`에 같은 형식의 기록이 남는다. `network.pcap`과 이를 풀어 쓴 `wire.json`에는 해당 VM으로 실제 전송된 작업의 입력 텍스트와 반환된 결과가 들어간다. `serial.log`는 부팅·종료 진단을 담는다. [네트워크 검증 실행기](vm-worker-network-check.py)

```powershell
$check = 'build/vm-worker-network-' + [guid]::NewGuid().ToString('N')
py -3 -B -X utf8 tools/testkit/vm-worker-network-check.py --assets-a $netA --assets-b $netB --out $check
Get-Content -Raw -Encoding utf8 (Join-Path $check 'verdict.json')
py -3 -B -X utf8 tools/testkit/vm-worker-network-check.py --verify $check
```

### 두 VM으로 복구 과정 재현하기

저장소 루트에서 [직렬 워커 두 개 준비](#내-작업-파일을-두-워커에서-실행하기)에 사용한 `$assetsA`, `$assetsB`를 그대로 쓴다. A와 B의 `boot.json`에 서로 다른 `worker_id`가 있어야 한다.

```powershell
$fleetRun = 'build/vm-worker-fleet-' + [guid]::NewGuid().ToString('N')
py -3 -B -X utf8 tools/testkit/vm-worker-fleet.py --assets-a $assetsA --assets-b $assetsB --out $fleetRun
Get-Content -Raw -Encoding utf8 (Join-Path $fleetRun 'verdict.json')
py -3 -B -X utf8 tools/testkit/vm-worker-fleet.py --verify $fleetRun
```

`--out`에는 새 경로가 필요하다. `--verify`는 이미 끝난 실행 폴더를 읽어 독립 판정을 출력한다. DHCP·TFTP 트래픽은 각 VM의 전용 QEMU 네트워크를 지나고, 실행기는 마스터에 표준 입출력으로 요청하며 워커에는 직렬 포트로 작업을 전달한다. 작업 입력은 최대 4,096 UTF-8 바이트의 문자열이다. 이 경로가 여는 자원은 독립 계산을 위한 VM, 로컬 큐와 실행 증거이며, 체시 수업 자료나 모델 가중치를 읽을 필요가 없다. [두 워커 실행기](vm-worker-fleet.py)

실행기는 A와 B에 한 건씩 배정한 직후 마스터 프로세스를 종료한다. 같은 DB를 연 새 마스터가 원래 배정을 복원하면 두 워커에 전달한다. 이어서 A의 결과를 보류한 채 가상 PC A를 강제 종료하고, 실행기가 마스터에 `offline`을 명시적으로 알린다. B가 새 배정 번호로 그 작업을 처리하고 마스터는 A에서 늦게 온 결과를 거부한다. 추가 작업에서는 워커가 이미 계산한 결과도 취소 뒤에는 확정할 수 없는지 확인한다. 실행기는 B의 정상 종료를 확인한 뒤에도 `offline`을 호출한다. 이 시험의 장애 판정은 실행기가 관찰한 프로세스 종료를 사용한다. 주기적인 heartbeat와 응답 시간 초과에 따른 자동 감지는 별도 검증 대상이다.

마스터가 관측한 순서는 `events.jsonl`, 재시작 전후 응답은 `master-1/replies.jsonl`과 `master-2/replies.jsonl`, 최종 작업 상태는 `final-jobs.json`에 남는다. 각 VM의 `worker-a/`와 `worker-b/`에서 직렬 로그, PXE 패킷, 종료 상태를 확인할 수 있다. A와 B가 같은 작업을 각각 계산할 수 있어도, 마스터는 유효한 배정의 결과 한 건만 반영한다.

### 마스터 CLI에 직접 요청하기

`--db`에 이 워커 그룹 전용 SQLite 경로를 주고 허용할 워커마다 `--worker-id`를 한 번씩 지정한다. 기존 DB를 다시 열 때는 같은 ID 집합을 사용한다. 아래 명령은 앞 예시와 같은 두 이미지의 UUID를 읽어서 별도 큐를 연다.

```powershell
$idA = (Get-Content -Raw -Encoding utf8 (Join-Path $assetsA 'boot.json') | ConvertFrom-Json).worker_id
$idB = (Get-Content -Raw -Encoding utf8 (Join-Path $assetsB 'boot.json') | ConvertFrom-Json).worker_id
py -3 -B -X utf8 tools/hosted/vm_worker_master.py --db build/vm-worker-local.sqlite --worker-id $idA --worker-id $idB
```

표준 입력에 JSON 객체 하나를 한 줄로 보내면 표준 출력으로 응답 한 줄이 온다. 예를 들어 `{"op":"submit","payload":"hello"}`를 입력하면 `value`에 새 작업 UUID가 반환된다. 이어서 `{"op":"status","job_id":"받은 UUID"}`로 상태를 읽는다. 입력을 닫으면 마스터 프로세스는 종료된다. 실제 작업을 계산하려면 위 두 VM 실행기처럼 게스트의 직렬 연결을 중계하는 호출자가 필요하다.

| `op` | `op`와 함께 보낼 필드 | 동작 |
|---|---|---|
| `register` | `ready` | 게스트의 `READY` 원문으로 워커·부팅 UUID, PID·UID, CPU·메모리, 계산 기능을 등록한다. 같은 워커의 새 부팅을 등록하면 이전 세대의 진행 건은 큐로 돌아간다. |
| `submit` | `payload`, 선택적 `job_id` | 입력을 큐에 넣고 작업 UUID를 돌려준다. 응답 유실에 대비하려면 처음부터 호출자가 만든 UUIDv4를 보낸다. |
| `claim` | `worker_id`, `boot_id` | 등록한 현재 부팅에 가장 오래된 대기 작업을 배정한다. 배정할 수 있으면 직렬로 보낼 `JOB`, 그렇지 않으면 `null`을 돌려준다. |
| `pending` | `worker_id`, `boot_id` | 해당 부팅에 진행 중인 원래 `JOB`을 그대로 읽는다. 마스터 재시작 뒤에도 동일한 배정 번호로 전달을 이어 갈 수 있다. |
| `accept` | `frame` | 게스트가 보낸 `RESULT`의 배정 번호와 결과를 검증한다. 처음 확정하면 `true`, 현재 배정의 동일 결과를 다시 받으면 `false`다. |
| `offline` | `worker_id`, `boot_id` | 해당 부팅을 종료된 세대로 기록하고, 진행 작업을 다시 대기시킨다. 재배정 때 새 배정 번호를 발급한다. |
| `cancel` | `job_id` | 대기 또는 진행 작업을 취소한다. 이후 도착하는 결과는 거부한다. 이미 게스트에 전달된 계산은 끝날 수 있다. |
| `status` | `job_id` | 상태(`queued`, `running`, `done`, `cancelled`), 배정 정보, 확정된 결과를 읽는다. |

정상 응답은 `{"ok":true,"value":...}`이고, 요청이 거부되면 `{"ok":false,"error":"..."}`다. `stale-lease`는 더 이상 유효하지 않은 배정의 결과, `cancelled`는 취소한 작업에 뒤늦게 들어온 결과를 뜻한다.

`submit` 응답을 받지 못했다면 같은 DB에 같은 `job_id`와 `payload`를 다시 보낸다. 처음 접수된 작업의 UUID가 돌아오고 기존 상태가 유지된다. 같은 ID로 내용을 바꾼 요청은 거부된다. `job_id`를 생략하면 호출할 때마다 새 작업이 생긴다.

추가 구상:

- 현재 검증 계약과 단계별 로드맵의 정본은
  `docs/tools/verification_tooling_evolution_design_ko.md`다
- `docs/tools/boot_kernel_testkit_expansion_plan_ko.md`는 초기 확장 기록으로 유지한다
