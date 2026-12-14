# AIOS Testkit 가이드

> 개발 경계 — 2026-09-13: 환경 문맥·오류 안내에 이어 v0.10은 UUID Task의
> 접수·조회·결과·동일 CLI 소유 backend의 명시적 취소를 연결한다(`PARTIAL`).
> 버전·schema·source 수와 보존된 v0.8 실제 소비·v0.10 fixture의 범위는
> [환경 문맥 가이드](../os/aios_space_context_guide_ko.md)가 소유한다. 실제 모델 Task의 한정 흐름은 PASS이며
> source 39개 운영 이미지 acceptance는 미완료다. 본문의 과거 계약·실행 기록·source
> 일치 주장은 각 보존 소스의 당시 범위이며 새 개발 소스의 검증으로 승계하지 않는다.
> 이번 문서 검토는 외부 자료 재조사나 runtime 재실행 판정이 아니다.

작성일: 2026-04-10

가상 부팅 검증일: 2026-12-10 (기본 콘솔, 게스트 방 기록의 재부팅 복원, 두 PXE 가상 워커)

2026-12-12에는 실행기·이미지 구성·검증 코드와 보존된 결과를 대조했다.
기본 CD와 방 CD의 `framework.json`에 기록된 소스 35개와 38개(공통 35개, 방 전용 3개)의 SHA-256이
각각 현재 파일과 일치했다. Windows 실행 기록의 `scripts_sha256` 3개도 일치했다.
이는 파일 대조 결과다. 이날 VM 부팅이나 모델 실행을 반복하지 않았다.

아래 `build/` 경로는 해당 호스트의 기록이다.
2026-12-15 공개 소스에 `OPEN_AIOS_*.cmd`, CD·방과 가상 워커 도구 및 전용 검증기를 포함했다.
새로 받은 폴더에서는 [필요한 로컬 원본](../../tools/testkit/README.md)을 먼저 확인한다.

**2026-12-15 기본 콘솔 재검사** · 기존 Linux BIOS ISO의 사용자 공간 파일 35개와 공개용 소스를 대조했다.
QEMU 10.2.0 TCG에서 디스크와 네트워크 없이 부팅해 서비스 시작·조회·정지를 포함한 콘솔 명령 8개와 정상 종료를 확인했다.
ISO의 SHA-256은 `83717f1ed498f70c6cf6d03461989239bf085138c32750c69cdcc5f663cc8218`다.
워커 복구와 가상망 장애는 보존한 기록을 검증기로 다시 읽었다. 새 설치판, PXE와 물리 장비는 이번 검사 범위에서 제외했다.

### 기본 OS 콘솔의 가상 부팅

2026-12-10에 QEMU 10.2.0에서 현재 AIOS Console 0.10.0을 담은 BIOS CD를 부팅했다. GRUB가 커널을 읽고 UID 1000의 `aios>`가 나타났다. 게스트가 가상 CPU 2개와 사용 가능 총 메모리 468.31 MiB를 보고했다. 자동 검사에서는 명령 8개를 주고받았고, 같은 서비스 인스턴스의 시작·조회·정지를 거쳐 게스트가 전원을 껐다. 동일한 커널과 initramfs의 직접 부팅에서도 8개 검사를 통과했다. Windows 대화형 실행기로 같은 CD를 다시 부팅해 `help`, `status`, `exit` 입력도 확인했다. 실행별 원문과 판정은 `build/aios-framework/runs/{bios-01,direct-01,launcher-01}`에 있다. [실행·이미지 재생성 안내](../../tools/testkit/README.md#aios-기본-콘솔-iso-부팅하기)

이 프로필의 성숙도는 `SUPPORTING / PARTIAL`이다. 부팅 세션 동안 RAM에서 동작하며 개인 방·모델·영속 디스크를 연결하지 않는다. 별도 자체 커널은 같은 날 현재 소스에서 새로 빌드해 정규 셸 검사 33개, 사용자 모드 프로그램의 종료값 42, 게스트 재부팅 요청과 QEMU 종료 코드 0을 확인했다. 해당 실측은 `build/framework-native-20261210-01/result.json`에 있다. 운영 이미지 디스크에서의 재부팅 복구는 [운영 이미지 가이드](../os/aios_operating_image_guide_ko.md)의 별도 수락 범위를 따른다.

Windows 기본 실행기도 실제 명령 입력으로 검사했다. 첫 시험에서는 코드 페이지를 바꾸던 `chcp`가 표준 입력 파일을 읽어 게스트에는 `exit`만 도달했다. 종료 코드는 0이었지만 독립 검사는 8개 중 1개만 실행된 것으로 실패를 기록했다. 실행기를 수정한 뒤 같은 파일 입력 방식으로 기본 콘솔 명령 8개, 합성 방에서의 승인·조회·종료 9개, 새 부팅에서의 조회·종료 3개가 직렬 원문과 일치했다. 일반 방 실행기가 고른 디스크와 BIOS 이미지, 실제 Windows 프로세스 계보도 대조했다. 모든 시험은 개인 방과 분리한 복사본에서 수행했다. 판정은 `build/AIOS 부팅 확인 20261210-03/verified-launchers.json`에 남아 있다.

원본 입력·출력과 시험용 사본 전체가 있는 호스트에서만 [독립 검증기](../../tools/testkit/verify_framework_launcher.py)에 **증거 폴더**를 전달한다.
판정 JSON 한 개만으로는 재생할 수 없다.

```powershell
py -3 -B -X utf8 tools/testkit/verify_framework_launcher.py "build/AIOS 부팅 확인 20261210-03"
```

이 실행에서 부팅 매체는 BIOS CD이고, 쓰기 가능한 디스크에는 방 데이터가 있다. 오프라인 콘솔 진입·승인 기록의 부팅 간 복원·정상 종료를 확인했다. v0.10 운영 이미지의 수락 조건에는 설치된 시스템 디스크에서의 직접 부팅과 실제 모델의 UUID Task 답변·취소가 따로 있다. 파일 목록과 현재 생성기·검증기의 불일치는 [운영 이미지 수락 기준](../os/aios_operating_image_guide_ko.md#image-source-contract)에서 확인한다. · [전역 작업 큐](../meta/minimal_io_and_maturity_workflow_ko.md#agent-consumer-next)

### 게스트 방 디스크의 두 번 부팅

같은 날 `room-volume-v1` 프로필에서 영문 표식과 한국어 표식을 담은 독립 합성 방 두 개를 각각 두 번 부팅했다. 첫 부팅에서 승인 전 조회는 변경 전 값을 돌려줬고, 이름·작업의 개별 승인으로 버전이 0에서 1, 2로 올랐다. 다음 부팅의 입력은 `chesi status`, `chesi recall`, `exit`였다. 새 Linux 부팅 ID에서 같은 방·페르소나 UUID와 다섯 필드를 정확히 돌려받고 디스크를 마운트 해제한 뒤 전원을 껐다. 해당 호스트의 원문과 판정은 `build/aios-framework-room/verification/reboot-01`, `reboot-ko-01`에 있다. `--verify-room`이 이 기록을 독립 재생한다. [실행 절차](../../tools/testkit/README.md#껐다-켜도-이어지는-체시의-방)

별도 `missing-01`에서는 게스트가 필수 디스크 부재를 감지하고 콘솔 진입 전에 종료 코드 1을 출력한 뒤 전원을 껐다. 이미 사용한 디스크를 합성 시험에 넘긴 `reused-01`은 VM 실행 전에 거절됐다.

2026-12-10의 첫 강제 종료 시험에서는 콘솔에서 저장 완료한 버전 2가 복구되지 않았다. `build/framework-power-cut-20261210-01/diagnosis.json`에 기록한 디스크 복사본에서 SQLite가 롤백 저널을 복구하자 승인 이력은 버전 1까지만 남았다. 수정된 게스트는 SQLite가 저널 파일을 삭제한 디렉터리까지 동기화한 뒤 승인을 반환한다. 기존 데이터에 유효한 롤백 저널이 남아 있으면 소유권과 Room 형식을 확인한 뒤 SQLite로 복구하고 다시 읽기 전용으로 연다.

새 이미지와 다른 두 합성 디스크에서 미승인 제안이 표시된 직후 QEMU를 강제 종료했다. 새 부팅에서는 두 경우 모두 방과 페르소나 UUID, 버전 2 및 승인된 다섯 필드가 일치했고 대기 제안은 없었다. 종료 직후의 디스크와 다음 부팅 직전 디스크의 SHA-256은 일치했다. ext4 슈퍼블록의 복구 필요 비트가 강제 종료 뒤 설정되고 새 게스트의 정상 종료 뒤 해제됐다. 최종 디스크의 SQLite 무결성 검사와 승인 이력 두 건을 독립적으로 확인했다. 원본은 `build/framework-power-cut-20261210-02`와 `-03`에 있다. 실물 PC나 SSD의 전력 차단은 이 시험 범위 밖이다. [실행 및 재검증 방법](../../tools/testkit/README.md#승인-직후-가상-머신이-강제-종료된-경우)

### 개발 VM의 모델 질문과 설치 이미지 검증

보존된 v0.8 동기 문맥 소비는 `SpaceSmoke`/`verify_agent.py --space`의 해당 source
계약을 따른다. v0.10은 접수 직후 프롬프트로 돌아오므로 기존 고정 명령 배열을 그대로
실행한 결과가 Task 완료 증거가 되지 않는다. 별도 `TaskSmoke`는 동일 CLI의 COMMAND/seq/UUID,
정상 첫 답변, 별도 진행 중 질문의 취소·worker 종료·MAIN의 독립 backend 종료 관측을
연결한다. 현재 진입은 `Start-AiosConsole.ps1 -TaskSmoke`와
`verify_agent.py <run-directory> --tasks`다. 개발 VM의 `task-model-smoke-01`은 실제 모델의
첫 답변 1건과 별도 진행 중 질문 취소 1건, 전체 backend 종료 관측과 VM 정상 종료를 통과했다.
두 번의 답변과 보고서 저장·재읽기를 요구하는 `--evidence-report`의 보존 실행 01·02는 실패했다.
각 실행의 증거와 한계는 [환경 문맥 가이드 §6.3·§6.4](../os/aios_space_context_guide_ko.md)를 따른다.

`tools/hosted/Start-AiosConsole.ps1 -ServiceSmoke -GuestTests`는 일반 Linux 사용자 서비스의
시작→첫 CLI 종료→두 번째 CLI 재접속→재시작→중지/시작→최종 중지를 검증한다.
`py -3 tools/hosted/verify_service.py <run-directory> --workflow`는 보존된 runtime-source와
서비스·두 CLI·control 실행 증거를 독립 재생한다. VM poweroff 판정은 별도다.
정확한 계약과 실제 결과는 [서비스 가이드](../os/aios_service_lifecycle_guide_ko.md)를 따른다.

별도 MAIN 경로는 `Start-AiosConsole.ps1 -AgentSmoke -GuestTests`다. 실제 모델 bytes와
provenance, warmup·질문, 두 CLI 사이 동일 producer, 재시작 뒤 stale 거부와 명시적 재결속,
서비스/backend/VM 종료를 `verify_agent.py <run-directory> --workflow`로 재검증한다.
fixture 의미 검증과 live acceptance는 분리하며, 정확한 결과·제한은
[MAIN 서비스 가이드](../os/aios_agent_binding_guide_ko.md)를 따른다. native testkit baseline은 별도다.
`-ResourceSmoke -GuestTests`는 MAIN/backend 관계를 명시적으로 연결한 실제 추론 전후
CPU/RSS와 Linux system PSI, DNS/HTTPS 및 종료를 검사한다. `verify_agent.py --resources`로
재생하며 상세 acceptance는 [자원 관측 가이드](../os/aios_resource_observation_guide_ko.md)를 따른다.

보존된 CLI v0.7/session schema 7/source 31개와 MAIN protocol/run schema 4/source 24개의
Cell 경로는 `Start-AiosConsole.ps1 -CellSmoke -GuestTests`다.
`cell status/activate/deactivate`, parent 세대·결속 무효화·명시적 재결속, 실제 모델 요청과
CPU/RSS·DNS/HTTPS·정상 종료를 `verify_agent.py <run-directory> --cells`로 검증한다.
Cell 비활성화는 MAIN/backend 프로세스 중지가 아니며 native Cell lifecycle 증거도 아니다.
구현은 `PARTIAL`, 로컬 Linux·실제 모델 검증은 v0.5 `cell-01`에서 당시 보존 소스로 통과했으며 최종 결과는
[Cell 수명 가이드](../os/aios_cell_lifecycle_guide_ko.md)를 따른다. 과거 CLI schema 1~6과
MAIN run schema 1~3의 증거는 당시 보존 소스로 재생한다. `cell-01`의 측정 대상은 당시의 v0.5다.

새 `Start-AiosConsole.ps1 -BackendSmoke -GuestTests`는 제품 backend supervisor 두 수명과
MAIN 두 수명, 교체 후 요청 거부와 명시적 복구, receipt schema 2의 실제 요청 대상 증거,
DNS/HTTPS와 정상 종료를 검사한다. `backend status/start/stop/restart`의 로컬 Linux·실제
모델 검증은 `backend-02`에서 완료했다. 당시 소스 대조와 독립 재검증도 통과했으며
성숙도는 `PARTIAL`을 유지한다. `backend-02`는 보존된 소스의 증거이며 이후 변경된
현재 소스의 실행 검증을 대신하지 않는다.
[backend 수명 가이드](../os/aios_backend_lifecycle_guide_ko.md)가 정확한 acceptance를 소유한다.

CLI v0.7의 동일 CLI `backend recover`는 별도 `qemu_console.py --recovery-smoke` 경로다.
`recovery-model-02`의 실제 supervisor 소실·보유 pidfd TERM·잔존 자식 종료·새 세대와
MAIN 재결속·모델 응답·인터넷·정상 종료 기록은 수정된 검증기로 독립 재생하여 PASS였다.
원본 실행의 FAIL verdict는 보존하며 재검증 당시 제품 source 31개와 실행 snapshot의 일치를 확인했다.
재생 진입점은 `verify_agent.py <run-directory> --recovery-smoke`이며 기본으로 해당 실행의
`runtime-source/`를 사용한다. 베타 형식 정리 뒤 checkout의 byte 차이를 과거 증거에 덮어쓰지 않는다.
이 실제 개발 VM 증거는 당시 이미지 source 35개의 디스크 복구 acceptance와 구분한다.

기존 설치 디스크 검증은 `Start-AiosImage.cmd -Action Build -ImageDirectory <새 경로> -GuestTests`
뒤 같은 경로의 `-Action Smoke`로 진행했다. 이 절차에는 외부 네트워크를 쓰는 단계가 있고 현재 v0.10 소스의
설치 이미지 계약은 미완료다. 실제 `image-07`은 온라인 두 번·오프라인 한 번
cold boot, UID 1000 CLI, 설정/history 보존·서비스 cleanup·정상 poweroff를 통과했다.
당시 v0.6 이미지 source 35개는 CLI source 31개와 boot module 4개이며, 모델을 포함하지 않는
`SUPPORTING/PARTIAL` 증거다. 기본 `Start-AiosImage.cmd`는 이미 검증된 원본을 보존하고
사용자 복사본을 실행한다. [운영 이미지 가이드](../os/aios_operating_image_guide_ko.md)가
실제 판정·검사 개수·실패 이력과 native baseline·모델 실행과의 경계를 소유한다.

보존된 v0.7/session 7/source 35개의 `model-image-05`는 별도 정상 모델 이미지로 online·offline
두 부팅 45명령, 실제 warmup·질문 각 2회, 재결속·인터넷·정상 종료를 검증했다.
당시 소스 독립 재검증 (`build/hosted-image-v07/model-image-05-replay/report.json`)은 원본 verdict와
정확히 일치하며 전체 원본 파일을 보존했다. 빌드 당시 Linux 이미지 검사는 53개·skip 0 PASS였고,
이후 추가된 장애 검증기 검사 수를 소급 합산하지 않는다.
전용 0.7 실행기 (`build/hosted-image-v07/Start-Aios-0.7.cmd`)의 사용자 사본 세 명령·정상 종료도
별도 PASS다. 기존 v0.6 사본·포인터를 보존한다. 장애 주입 도구 `qemu_image_recovery.py`와
별도 `verify_image_recovery.py`는 정상 verifier와 구분한다. 장애 복사본 02는 실제 6명령의
recover·즉시 exit·정상 종료 PASS이며 01의 원본 FAIL은 보존한다. 후속 closure를 포함한
집중 host 검사 27개는 2.655초·skip 0 PASS로, 위 빌드 당시 Linux 53개와 별도다.
기본 이미지 `Selection`·`Select`·`Rollback`은 Windows 로컬에서 0.7·0.6의 실제 기본 부팅과
최종 0.7 재선택을 검증한 `SUPPORTING/PARTIAL`이다. selector gate는 정상 source 전체·최신 사용자
boot 전체를 재생하고 이전 사용자 boot는 disk/archive/serial/history metadata만 대조한다.
기존 이미지·장애 검사 수를 이 선택 경로의 PASS로 합산하지 않는다(운영 이미지 가이드 §9.8).
선택 경로의 frozen 집중 검사는 별도 34개·41.121초·skip 0 PASS다. 이전 fixture import 실패와
실제 시험 01의 launcher 경로 준비 실패는 각각 보존하고 실제 시험 02 PASS와 구분한다.

## 목적

Linux userspace 초기화·하드웨어 관측에는 별도
`python3 tools/hosted/boot_smoke.py --artifact-dir <새 디렉터리>`를 사용한다.
이는 native QEMU/testkit baseline과 독립이며 runtime 네 artifact, 실제 process exit,
stdout 일치와 외부 판정을 남긴다. Windows 개발 VM 실행은
`tools/hosted/Start-AiosBootDemo.ps1`이며 정확한 의미·범위는
[유저스페이스 가이드](../os/aios_userspace_boot_hardware_guide_ko.md)를 따른다.
고유 대화형 CLI·DNS/HTTP(S)의 실제 Linux 검증은
`tools/hosted/Start-AiosConsole.ps1 -Smoke -GuestTests`다. 저장된 세션은
`verify_console.py --execution`으로 process/stdout와 명령 의미를 재검증하고,
VM 종료는 별도 `vm-verdict.json`에 보존한다.
[CLI·인터넷 가이드](../os/aios_cli_internet_guide_ko.md)가 해당 실행 계약을 소유한다.

기존 테스트 도구는 `scripts/` 아래에 커널/OS smoke 엔트리포인트가 섞여 있었고,
같은 `kernel/build/` 산출물을 병렬로 건드릴 때 Windows에서 object file lock 충돌이
나기 쉬웠다.

이번 정리는 다음을 목표로 한다.

- 테스트 도구를 전용 디렉토리로 분리
- kernel lane / os lane / 공통 헬퍼를 세분화
- 호환 래퍼였던 `scripts/`는 제거하고 `tools/testkit/`로 일원화
- 같은 `kernel/build/`를 동시에 쓰는 실행을 명시적으로 차단

## 새 디렉토리

- `tools/testkit/aios-testkit.py`
  - 메인 엔트리포인트
- `tools/testkit/lib/common.py`
  - 공통 경로, 실행 함수, host 판별, run lock
- `tools/testkit/lib/kernel_lane.py`
  - 커널 빌드/ISO/QEMU smoke
- `tools/testkit/lib/boot_matrix_lane.py`
  - `full/minimal/storage-only` 프로파일을 순차 실행하고 matrix 요약 생성
- `tools/testkit/lib/boot_inventory.py`
  - compact inventory를 baseline fixture와 비교
- `tools/testkit/lib/boot_perf.py`
  - host-local perf baseline과 threshold 기반 비교
- `tools/testkit/lib/boot_log.py`
  - serial log를 checkpoint / health / inventory / selftest / CPU security / K1 hierarchy / native K2-a binding 요약 JSON으로 파싱
- `tools/testkit/lib/boot_verdict.py`
  - 전체 serial log의 fatal, health, terminal checkpoint 순서·중복을 fail-closed로 판정
- `tools/testkit/lib/baseline_guard.py`
  - inventory/perf baseline 쓰기의 strict matrix·profile·verdict 출처를 검증
- `tools/testkit/lib/shell_lane.py`
  - 같은 response record의 커널 shell 교환, 전체 transcript boot verdict,
    reader drain, reboot acknowledgement와 QEMU termination을 검증
- `tools/testkit/lib/os_lane.py`
  - `os/tools` smoke와 샘플 기반 검증
- `tools/testkit/tests/`
  - QEMU 없이 실행하는 verdict/baseline/matrix/shell host unit test
- `tools/testkit/kernel/build-windows.ps1`
  - Windows 전용 커널 빌드/부팅 엔트리포인트

## 엔트리포인트

과거 `scripts/` 아래에 있던 호환 래퍼(`aios-allinone.py`, `build-windows.ps1`)는
모노레포 정리 과정에서 제거했고, 모든 엔트리포인트를 `tools/testkit/` 아래로 일원화했다.

- `tools/testkit/aios-testkit.py`
- `tools/testkit/kernel/build-windows.ps1`

## 병렬 실행 방지

공유 경로:

- `kernel/build/aios-kernel.bin`
- `kernel/build/aios-kernel.iso`
- `kernel/build/tool-smoke/*`
- `kernel/build/serial_output.log`

이 파일들은 서로 다른 lane이 동시에 건드리면 충돌 가능성이 있다.
그래서 `testkit`은 `kernel/build/.testkit-lock/` 디렉토리 락을 사용한다.

동작:

1. `info`를 제외한 모든 실행은 락을 먼저 잡는다.
2. 이미 다른 실행이 락을 잡고 있으면 즉시 실패한다.
3. 충돌 시 `owner.json`을 읽어 label/pid/host를 보여준다.
4. 이전 실행이 비정상 종료한 경우에만 락을 수동 제거한다.

이 정책은 "병렬 처리 최적화"보다 "빌드 산출물 무결성"을 우선한다.

## 권장 명령

### Testkit host unit test

저장소 루트에서 아래처럼 `-t tools/testkit`을 지정한다. 이때 시험은 `tests.*` 패키지로 로드된다.
작업본의 `test_framework_powercut.py`는 같은 패키지의 `test_framework_room`을 상대 경로로 읽고,
개별 파일을 검색할 때는 같은 폴더에서 읽는다. 두 방식 모두 같은 다섯 가지 반례·복원 검사를 수행한다.
두 워커의 기록 재검사까지 하려면 실행 프로세스의 `AIOS_VM_FLEET_TEST_RUN`과
`AIOS_VM_NETWORK_TEST_RUN`에 각각 완전한 직렬 배정 기록과 TCP 장애 실험 쌍의 디렉터리를 지정한다.
미지정 시 해당 기록 검사는 건너뛴다. 로컬 실행기를 포함한 소스와 보존 기록은 별도 준비물이다.

```powershell
py -3 -m unittest discover -s tools/testkit/tests -t tools/testkit -p "test_*.py" -v
pwsh -NoProfile -File .\tools\testkit\tests\test_build_windows_verdict.ps1
```

이 검사는 QEMU보다 먼저 실행하며 PASS 뒤 panic, health 실패, checkpoint 역순·중복,
인용/접두사/들여쓰기 마커, 중복 key와 중복 exact observation record,
불완전 baseline/perf 출처, stale shell artifact,
clean-exit 누락, process pair 레코드 누락/불완전, pressure marker
누락/불완전·apply-capable 변형, resource marker 누락/축약/상충 변형,
trapframe 계약/유저 캡처 marker의 값 변조·확장 변형, process-owned trap
snapshot의 malformed/extended/duplicate/owner/sequence/current/stale/resume 반례,
process event journal의 missing/duplicate/truncated/extended/reordered/stale/sequence/
  overflow/switch-capable 반례, ring3 entry AC marker의 CPU-profile mismatch와
  saved-AC/post-AC0/CLAC/fallback/skip/mismatch 변형, `state user`
  trap/`saved_*`/`event_*` 및 `state sec entry_*` 증거 flip을 Python host unit test로
고정한다. 별도의 `test_build_windows_verdict.ps1`도 Windows 직접
판정기의 IDE evidence 문법과 process pair/pressure/resource/trapframe/process
snapshot/event journal/entry-AC 필수성 및 exact record 단일성을 같은 의미론으로 검증한다.

### 전체

```powershell
python .\tools\testkit\aios-testkit.py all --strict
python .\tools\testkit\aios-testkit.py all --strict --smoke-profile minimal
python .\tools\testkit\aios-testkit.py all --strict --smoke-profile minimal --export-boot-summary
```

### 커널만

```powershell
python .\tools\testkit\aios-testkit.py kernel --target all --strict
python .\tools\testkit\aios-testkit.py kernel --target test --strict
python .\tools\testkit\aios-testkit.py kernel --target test --strict --export-boot-summary
python .\tools\testkit\aios-testkit.py kernel --target test --strict --cpu-profile default
python .\tools\testkit\aios-testkit.py kernel --target test --strict --cpu-profile max-smap
python .\tools\testkit\aios-testkit.py kernel --target test --strict --smoke-profile minimal
python .\tools\testkit\aios-testkit.py kernel --target test --strict --smoke-profile minimal --export-boot-summary
python .\tools\testkit\aios-testkit.py kernel --target test --strict --smoke-profile storage-only --export-boot-summary
```

### 대화형 커널 셸

```powershell
python .\tools\testkit\aios-testkit.py shell --strict
python .\tools\testkit\aios-testkit.py shell --strict --skip-build
python .\tools\testkit\aios-testkit.py shell --strict --cpu-profile max-smap
```

현재 레인은 `state room`, `state binding`, `state resource`, `state pressure`를 포함한
18개 교환을 수행한다. `state list`는 `health,room,binding,mem,...` 순서로 두 Kernel
Room 토픽을 지원 목록에 포함해야 한다.
`state room`은 schema 1/1024B, ready/generation 1, capacity Cell 2·Node 4·NodeBit 8,
현재 count 1/1/2, bound count 1/2, Cell/Node/NodeBit ID와 exact parent,
source/generation validity, zero negative counters, `observation_only=1
management_only=1`을 하나의 canonical full row로 검사한다.

```text
[STATE] room schema=1 struct_size=1024 ready=1 generation=1 cells=1 cell_capacity=2 nodes=1 node_capacity=4 bound_nodes=1 nodebits=2 nodebit_capacity=8 bound_nodebits=2 cell_id=1 node_id=101 node_parent=1 nodebit_ids=1001,1002 nodebit_parents=101,101 source_valid=1 generation_valid=1 duplicate=0 orphan=0 unknown=0 stale=0 overflow=0 observation_only=1 management_only=1
```

`state binding`은 별도 schema 1/256B record로 canonical Node/Cell과 SLM MAIN source의
namespace, kind, role, instance, 세 generation 및 validity를 exact하게 검사한다.

```text
[STATE] binding schema=1 struct_size=256 ready=1 binding_generation=1 bindings=1 capacity=2 canonical_namespace=2 canonical_id=101 canonical_kind=1 canonical_generation=1 parent_cell_id=1 parent_generation=1 source_namespace=1 source_id=1 source_instance=1 source_generation=1 source_kind=1 source_role=1 lifecycle=1 kind_match=1 role_match=1 producer_owned=1 source_valid=1 generation_valid=1 binding_valid=1 last_reject=0 observation_only=1 management_only=1
```

resource 응답은 schema 1, `observation_only=1`, aggregate 5행, owner row 0/
unattributed row 5, source별 used/limit와 validity 수를 같은 `[STATE] resource ...`
레코드에서 확인한다. pressure 응답은
schema 1, `observation_only=1`, `gate_filter_separate=1`, 계층 깊이와 세 plane,
queue/fabric/NodeBit raw 증거가 같은 `[STATE] pressure ...` 레코드에 있는지
토큰 경계로 확인한다.
shell 전체 transcript에는 normal boot verdict도 다시 적용해 exact resource/pressure
boot marker와 런타임 state 레코드를 서로 독립적으로 검증한다.
`state sec`는 기존 보안 기능과 entry-AC 증거를 한 레코드에 결속한다. 앞부분은
`schema=1 nx smep umip smap_supported smap canary`, 뒤에는
`entry_schema=1 entry_ready=1 entry_gate_active entry_common
entry_common_saved_ac entry_common_clac entry_common_fallback
entry_common_post_ac0 entry_int80 entry_int80_saved_ac entry_int80_clac
entry_int80_fallback entry_int80_post_ac0 entry_gate_skips
entry_gate_mismatch`를 요구한다. 전체 행은 선택한 CPU profile의 canonical record와
exact하게 같아야 한다.
`default` 결과는 `kernel/build/shell-smoke/`에, `max-smap` 결과는
`kernel/build/shell-smoke/max-smap/`에 각각 transcript와 summary로 보존한다.

### 두 가상 워커의 독립 SHA-256 작업

사용자 작업 파일은 `tools/hosted/run_vm_worker_batch.py`가 받는다. UTF-8 JSONL 한 줄에 작업 UUID와 텍스트를 넣으면 배치 전용 SQLite DB와 작업별 결과를 얻는다. [배치 실행 예시](../../tools/testkit/README.md#내-작업-파일을-두-워커에서-실행하기)

TCP 배치는 `build_vm_worker_image.py --network --alpine-iso <로컬 ISO>`로 만든 이미지 두 개를 사용한다. `run_vm_worker_batch.py --transport tcp`로 실행하면 게스트가 전용 가상망의 `10.0.2.100:4100`으로 연결해 SHA-256 작업을 받는다. 전용 시험 명령은 `tools/testkit/vm-worker-network-check.py --assets-a <A> --assets-b <B> --out <새 폴더>`다. 짧은 지연에서는 같은 배정의 회복을, NIC 단절에서는 해당 배정을 회수하고 다른 워커가 작업을 완료하는지 검사한다. 실행 중에는 `health.jsonl`에서 상태 변화를 보고, 종료 후에는 `health.json`의 최종 이력을 확인한다. 각 VM의 `network.pcap`과 `wire.json`에는 실제 전송한 입력 텍스트와 반환 결과가 기록된다. [자산 준비와 실행 명령](../../tools/testkit/README.md#전용-가상망에서-tcp로-작업-보내기)

2026-12-10 Windows/QEMU 실측에서 0·18·27·4,096바이트 입력을 두 VM이 두 건씩 처리했다. 동일 배치의 재조회는 VM 부팅 0회였다. 별도 실행에서는 4,096바이트 전송 중 워커 B를 종료한 뒤, 같은 부팅을 유지한 A가 새 배정 번호로 작업을 완료했다. 재현에 사용한 입력과 일반 실행·재조회·장애 주입 기록은 이 작업 폴더의 `build/vm-worker-batch-accept-20261210/`에 있다. 이미 계산한 결과가 늦게 도착하는 경우와 마스터 프로세스 재시작은 `build/vm-worker-fleet-20261210-02/`의 별도 시험에서 검증했다. 각 VM은 전용 PXE 가상망으로 부팅했고 작업 데이터는 직렬 포트를 이용했다.

`tools/testkit/vm-worker-fleet.py`는 서로 다른 UUID의 Linux VM 두 대를 PXE로 부팅하고 직렬 포트로 작업을 배정한다. SQLite 마스터 재시작, 워커 소실 후 재배정, 이전 배정 결과와 취소 이후 결과의 거부를 검사한다. 실행에는 `--assets-a`, `--assets-b`, 새 증거 폴더 `--out`을 주고, 보존한 실행은 `--verify <폴더>`로 다시 확인한다. 로컬 마스터 명령, 오프라인 부팅 자산 준비, 패킷·직렬·DB 기록의 위치는 [Testkit의 두 워커 실행 안내](../../tools/testkit/README.md#두-워커에-독립-작업-배정하기)를 따른다.

2026-12-10 Windows/QEMU의 TCP 일반 배치에서는 0·18·27·4,096바이트 작업을 두 VM이 두 건씩 완료했다. `build/vm-worker-network-20261210-02`의 별도 지연 시험에서 B는 QMP로 3.203초 정지한 뒤 재개 0.422초 만에 다음 하트비트를 보냈고 원래 배정을 마쳤다. NIC 단절 시험에서는 B의 QEMU 프로세스가 살아 있는 동안 마지막 유효 신호에서 6.078초 뒤에 배정을 회수했고 A가 새 배정 번호로 완료했다. 독립 재생은 네 VM의 패킷·상태 전이·종료 기록과 SQLite를 대조한다. `build/vm-worker-network-20261210-02-independent.json`의 판정은 PASS다. 두 조건에서 작업을 각 4건 완료했고 짧은 지연 중 재배정은 0건, 단절 뒤 재배정은 1건이었다. 첫 실행 `01`의 정상 종료 뒤 연결 손실을 중복 기록한 오류는 수정 전의 원본으로 보존했다.

### 선택적 qemu-mcp 진단 보조 경로 — `PARTIAL`

```powershell
py -3 tools/testkit/aios-testkit.py qemu-mcp-diagnostic --mcp-server "C:\path\to\qemu-mcp.exe" --skip-build --timeout 90
```

이 명령은 별도 qemu-mcp 프로세스로 `minimal/default` ISO의 prompt, 새 ping 응답,
QMP running 상태를 관찰하고 자신이 만든 프로세스와 temp만 정리한다. `BuildLock`은
재사용하되 정규 kernel/shell verdict에는 참여하지 않으며 `--strict`, 임의 ISO/VM 이름/
QMP/extra-args/baseline 옵션을 열지 않는다. `--skip-build`를 생략하면 기존 ISO 빌더를
사용하고, 지정하면 해당 ISO의 SHA-256과 `freshness=unknown`을 기록한다.
2026-09-02 Windows에서 재사용 ISO와 당일 ISO 재생성 경로 모두 실제 `OBSERVED`와
정리를 확인했다. Linux process-group 경로와 remote CI 연동은 미검증/미연결이다.

산출물은 `kernel/build/qemu-mcp-diagnostic/<run-id>/`의 summary, serial, QEMU log,
MCP transcript, stderr와 선택적 실패 화면이다. serial은 종료 전 복사 시점의 증거이며
종료까지 완전한 로그나 clean guest exit 증거가 아니다. exit 0/`OBSERVED` 역시 커널
PASS가 아니다. `TIMEOUT`/`VM_EXITED`는 exit 1, infrastructure/cleanup/abort는 exit 2다.
키보드 인터럽트는 정리·summary 저장 뒤 다시 전파한다.

Windows 실제 E2E와 Linux 경로의 검증 상태 및 상세 운영 계약은
[qemu-mcp 가이드](qemu_mcp_guide_ko.md) §7을 정본으로 삼는다.

### 부팅 매트릭스

```powershell
python .\tools\testkit\aios-testkit.py boot-matrix --profiles full minimal storage-only --strict
```

### 부팅 인벤토리

```powershell
python .\tools\testkit\aios-testkit.py boot-inventory --profiles full minimal storage-only --strict
python .\tools\testkit\aios-testkit.py boot-inventory --profiles full minimal storage-only --strict --write-baseline
```

### 부팅 성능

```powershell
python .\tools\testkit\aios-testkit.py boot-perf --profiles full minimal storage-only --strict --write-baseline
python .\tools\testkit\aios-testkit.py boot-perf --profiles full minimal storage-only --strict
```

### OS 도구만

```powershell
python .\tools\testkit\aios-testkit.py os
```

### Windows 커널 전용

```powershell
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target all
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target test
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target test -SmokeProfile minimal
pwsh -File .\tools\testkit\kernel\build-windows.ps1 -Target test -CpuProfile max-smap
```

## 스모크 프로파일

`kernel` lane이 QEMU를 직접 띄우는 경우에는 `--smoke-profile` 또는 `-SmokeProfile`으로
optional 하드웨어 구성을 나눌 수 있다.

- `full`
  - 기본값
  - `e1000` NIC와 `qemu-xhci` 컨트롤러를 추가한 일반 부팅 smoke
- `minimal`
  - `-nic none`으로 네트워크를 비우고 USB 컨트롤러도 추가하지 않는다
  - 즉, "부트 가능한 최소 하드웨어"에서 커널이 준비 상태까지 가는지를 본다
- `storage-only`
  - 현재 QEMU 토폴로지는 `minimal`과 같다
  - 대신 storage bring-up과 `storage-bootstrap` seed를 추가로 요구한다
  - 즉, "저장장치만 남은 최소 경로"를 별도 프로파일로 강하게 본다

이 프로파일은 "고장난 장치 시뮬레이션"이 아니라 "optional 장치가 없는 상태"를 검증하는 용도다.
그래서 부팅 기준선과 optional 초기화 경로를 분리해 회귀를 찾기 좋다.

### CPU 프로파일

`--cpu-profile`/`-CpuProfile`은 위 smoke profile과 독립적으로 QEMU CPU 보안 기능을
고른다.

- `default`: QEMU 기본 CPU. `smap_supported=0 smap=0 gate_active=0`이며
  `common_fallback=2 int80_fallback=6 gate_skips=8`을 요구한다.
- `max-smap`: QEMU `-cpu max`. `smap_supported=1 smap=1 gate_active=1`이며
  `common_clac=2 int80_clac=6 gate_skips=0`을 요구한다.

양쪽 모두 `common_entries=2 common_saved_ac=2 common_post_ac0=2`,
`int80_entries=6 int80_saved_ac=4 int80_post_ac0=6 gate_mismatch=0`이어야 한다.
이는 실제 QEMU CPL3 `#BP`/int80 재현이지 future ring3 IRQ/NMI/IST나 실기기 증거가 아니다.

현재 smoke 검증은 세 프로파일을 로그 패턴으로도 구분한다.

- `공통`
  - `[DEV] Peripheral probe ready`
  - `[USER] Ring3 scaffold ready=1`
  - `[USER] bootstrap process pair PASS runs=2 order=1,2 ... between_clean=1 ... both_restored=1`
  - `[TRAP] frame contract selftest PASS size=176 canaries=15 ... frame_addr_exact=1 rflags_bit1=1 df_clear=1`
  - `[TRAP] user frame capture PASS pid_a=1 pid_b=2 ... from_user=1 cs=0x23 ss=0x1b ... frame_addr_exact=1 contract=1`
  - `[PROC] trap evidence snapshot PASS schema=1 captures=2 pid_a=1 slot_a=0 seq_a=1 ... pid_b=2 slot_b=1 seq_b=2 ... current_pid=0 stale_owner=0 resume_ready=0`
  - `[PROC] process event journal PASS schema=1 events=6 lifecycle=4 captures=2 seqs=1,2,3,4,5,6 kinds=1,2,3,1,2,3 ... from_pids=0,1,1,0,2,2 to_pids=1,1,0,2,2,0 ... dropped=0 overflow=0 evidence_only=1 switch_events=0 resume_ready=0`
  - CPU profile별 exact `[SEC] ring3 entry AC hardening PASS schema=1 ... common_entries=2 common_saved_ac=2 ... int80_entries=6 int80_saved_ac=4 ... gate_mismatch=0`
  - `[RESOURCE] ledger selftest PASS schema=1 kinds=5 units=2 entries=5 ... owners_unattributed=1 observation_only=1`
  - `[PRESSURE] tracker selftest PASS schema=1 planes=3 max_levels=4 active_levels=2 ... observation_only=1`
  - `[ROOM] snapshot stability=stable`
  - `[HEALTH] stability=stable ... degraded=0 failed=0`
- `full`
  - `[NET] E1000 ready`
  - `[USB] XHCI ready=1`
- `minimal`
  - `[NET] No Intel E1000-compatible controller found`
  - `[USB] No USB host controller found`
- `storage-only`
  - `[NET] No Intel E1000-compatible controller found`
  - `[USB] No USB host controller found`
  - `[STO] IDE ready=1`
  - `[STO] IDE channels`
  - `label=storage-bootstrap`

`[STO] IDE channels`는 marker-only 증거로 인정하지 않는다. `primary`와 `secondary`가
서로 다른 command/control 주소 쌍으로 한 번씩 나타나고, 각 채널의 `status`와 `live`가
완전한 레코드 안에 있어야 한다.

필수 문자열 존재만으로 PASS하지 않는다. 정상 verdict v1은 전체 로그에서 panic, exception,
대문자 단어 `FAIL`/`FATAL`을 금지하고, ring3 scaffold부터 shell 시작까지의 terminal checkpoint가
각각 정확히 한 번 순서대로 나타나는지 검증한다. 증거는 정해진 행 시작점과 토큰 경계에서만
인정하므로 `PASSFAIL`, `ready=10`, 인용된 과거 마커는 통과하지 않는다. contract-bearing 행의
중복 key도 거부하고, verdict line number는 raw serial artifact와 일치한다. `failed=0`,
`apply_failed=0` 같은 소문자 상태 필드는 fatal로 오인하지 않는다.
Resource와 pressure selftest, trapframe 계약의 두 `[TRAP]` marker
(`frame contract selftest`, `user frame capture`), process-owned snapshot과 process
event journal의 `[PROC]` marker는 required substring 뒤의 임의 필드를 허용하지 않는
exact record다. snapshot과 journal은 세 profile 모두에서 user trap 뒤, Kernel Room
앞에 각각 정확히 한 번, 정해진 순서로 필요하다. journal은 capacity 8/no-overwrite의
여섯 record ordered vector, 별도 event/capture sequence, `dropped=0 overflow=0
evidence_only=1 switch_events=0 resume_ready=0`까지 정본과 같아야 한다. canonical
record에 `apply_enabled=1`이나 `extra=1`을 덧붙이거나 같은 exact record를 두 번 제시한
로그도 정상 PASS가 아니다. 선행 공백을 제거해 증거로 승격하지도 않는다.

Resource Ledger, Pressure Tracker, 초기 Trapframe contract의 family는 exact root 또는
root 바로 다음 문자가 whitespace인 anchored 행으로 한정한다. root-only truncation과
space/tab으로 이어진 비정본 sibling은 canonical 행이 함께 있어도 실패한다.
`selftest-extra`처럼 root 다음 문자가 whitespace가 아닌 접두사 공유 행은 family가 아니다.
여러 상충 evidence가 있으면 Python/PowerShell 모두 raw serial line 순으로 실제 가장
이른 행을 `first_failure`로 남긴다.

K1 `[ROOM] management hierarchy selftest PASS ...`도 세 profile 공통 exact record다.
schema 1/1024B, count 1/1/2, bound count 1/2, source/generation validity,
`duplicate_rejected=1`, `orphan_rejected=1`, `unknown_rejected=1`,
`stale_rejected=1`, `overflow_rejected=1`, `tail_rejected=1`, observation/management-only를
고정한다. native K2-a `[ROOM] source binding selftest PASS ...`도 schema 1/256B,
typed canonical/source identity, producer-owned copied read, generation/validity, 모든
named rejection을 고정한 exact record다. 순서는
`entry-AC < K1 management < K2 binding < aggregate ROOM`이며 각 family는 정확히 한 번만
허용한다. compact inventory와 checked-in baseline schema는 바꾸지 않는다.

## 부팅 요약 export

`kernel` lane과 `all` lane은 `--export-boot-summary`를 지원한다.
이 옵션은 현재 `test` 부팅 smoke에서만 유효하다.

출력 위치:

- `kernel/build/boot-summary/test-full.json`
- `kernel/build/boot-summary/test-minimal.json`
- `kernel/build/boot-summary/test-storage-only.json`
- `max-smap`은 같은 profile 이름 뒤에 `-max-smap`을 붙인다.
  예: `kernel/build/boot-summary/test-minimal-max-smap.json`

현재 JSON에는 다음 정보가 들어간다.

- checkpoint별 line/text/seen
- selftest 결과와 `memset` / `memcpy` / `memmove`
- profile 요약과 cache/latency 정보
- device summary
- health summary
- `user_mode` scaffold 상태
- `process_stack`의 primary PID 1 entry-stack proof
- `process_pair`의 PID 1→PID 2 순차 실행, 고유 CR3/backing/stack, 실행 사이·최종 cleanup proof
- `process_trap_snapshot`의 exact record 수, fullmatch 수, PID/slot owner,
  sequence, CR3/`rsp0`, distinct storage, current/stale/resume 상태
- `process_event_journal`의 exact record/fullmatch 수, six-record ordered vector,
  event/capture sequence 분리, owner/CR3/`rsp0`/IF/frame reference, current/stale,
  dropped/overflow/evidence-only/switch/resume 상태
- `kernel_room_management`의 exact record/fullmatch 수, schema/size/generation,
  Cell/Node/NodeBit count·binding, source/generation validity, negative rejection,
  observation/management-only와 checkpoint order
- `kernel_room` snapshot / gate 요약
- `resource`의 schema, kind/unit/entry 수, source/validity 수와 unattributed/observation-only 계약
- `pressure`의 schema, active/max level, balanced/hotspot/overlap/gate-mask
  selftest와 observation-only 계약
- network / usb / storage controller 상태
- network / USB / storage bootstrap candidate 선택 정보와 점수
- SLM MainAI 설정과 seeded plan 목록

즉, 지금 단계의 export는 "부팅 이벤트 파서 + bounded 두 process 순차 실행 +
non-resumable process-owned trap evidence snapshot + process event journal v1"까지
구현된 상태다. `process_pair.ready`, `process_trap_snapshot.ready`,
`process_event_journal.ready`는 PASS 접두사만으로 참이 되지 않는다. snapshot과 journal은
각각 `record_count`(prefix 행 수)=1, `fullmatch_count=1`이고 모든 의미 값이 exact일 때만
`ready=true`다. journal의 `0→1→0→2→0` owner lifecycle은 순차 bootstrap 증거이며
context resume, CPU switch, 실제 A→B→A 또는 preemption 구현을 뜻하지 않는다.

## boot-matrix

`boot-matrix`는 현재 `full`, `minimal`, `storage-only`를 지원하는 첫 번째 matrix orchestration이다.
이 lane은 각 프로파일마다 기존 `kernel --target test --export-boot-summary` 경로를 재사용한다.

산출물:

- `kernel/build/boot-matrix/full.json`
- `kernel/build/boot-matrix/minimal.json`
- `kernel/build/boot-matrix/storage-only.json`
- `kernel/build/boot-matrix/summary.json`

`summary.json`에는 다음이 들어간다.

- 요청한 프로파일 순서
- baseline profile
- profile별 ready / stability / device summary / controller state / SLM seeded plan count / primary process stack proof
- baseline 대비 device delta
- baseline 대비 controller state delta
- baseline 대비 seeded plan 수 차이

## boot-inventory

`boot-inventory`는 `boot-matrix` 실행 결과를 compact inventory로 다시 정리해서,
repo 안의 baseline fixture와 비교하는 lane이다.

현재 inventory 필드:

- `ready`
- `stability`
- `device_summary`
- `health_summary`
- `controller_states`
- `slm_seeded_plan_count`
- `process_stack` (정적 owner/CR3/backing/16KiB stack 고유성 + PID 1의 BSP `rsp0` 게시·`int 0x80` entry·복원 증거)

두 process 순차 실행 증거는 필수 smoke verdict, profile별 full boot summary의
`process_pair`/`process_trap_snapshot`, shell `state user`의 trap/`saved_*` mirror에
존재한다. 기존 compact inventory/baseline의
`process_stack` 스키마는 승인 없는 fixture 변경을 피하기 위해 이번 조각에서 확장하지 않는다.

출력 위치:

- `kernel/build/boot-inventory/current/<profile>.json`
- `kernel/build/boot-inventory/summary.json`
- baseline fixture: `tools/testkit/fixtures/boot-baseline/<profile>.json`

동작:

- 기본 실행
  - baseline과 비교만 수행
- `--write-baseline`
  - `--strict`가 반드시 필요하다
  - 전체 matrix가 PASS하고 요청 profile과 결과 순서가 정확히 일치해야 한다
  - canonical verdict와 profile별 controller/process/numeric proof가 정확할 때만 fixture를 갱신한다

현재 단계의 baseline은 QEMU `full/minimal/storage-only` 프로파일용 정적 fixture다.
즉, 성능 수치가 아니라 장치 수, health 요약, controller state, seeded plan 수,
정적 process/entry-stack 불변식 같은 비교적 안정적인 항목만 포함한다.

## boot-perf

`boot-perf`는 serial log에서 이미 뽑아둔 selftest/profile 정보를 다시 사용해,
같은 호스트에서의 성능 회귀를 완만한 threshold로 확인하는 lane이다.

현재 baseline 위치:

- `kernel/build/boot-perf/baseline/<profile>.json`

현재 결과 위치:

- `kernel/build/boot-perf/current/<profile>.json`
- `kernel/build/boot-perf/summary.json`

현재 비교 대상:

- `profile memcpy MiB/s`
- `memset` / `memcpy` / `memmove`의 `cyc_per_kib`
- `dram latency x100`

기본 threshold:

- throughput(`memcpy MiB/s`)
  - baseline 대비 35% 이상 하락 시 실패
- cycle/latency 계열
  - baseline 대비 45~50% 이상 상승 시 실패

중요:

- `boot-perf` baseline은 기본적으로 로컬 `kernel/build/` 아래에만 둔다
- 즉, inventory처럼 팀 공용 fixture를 기본값으로 삼지 않는다
- 이유는 QEMU와 호스트 환경 차이로 성능 수치가 장치/OS마다 크게 흔들릴 수 있기 때문이다
- 비교는 같은 profile/size/iterations/tier끼리만 허용하고 필수 metric 양쪽이 finite positive여야 한다
- `--write-baseline`은 inventory와 같은 strict source guard와 perf 필수 metric 완전성을 통과해야 한다

## 확장 규칙

앞으로 테스트가 늘어날 때는 다음 규칙을 권장한다.

1. 새 lane은 `tools/testkit/lib/`에 모듈로 추가
2. shared state를 쓰면 반드시 기존 lock 정책을 그대로 사용
3. 샘플/fixture는 lane 밖에서 재사용 가능한 위치에 두고, lane은 orchestration만 담당
4. host-specific 스크립트는 `tools/testkit/kernel/`, `tools/testkit/os/`처럼 하위 디렉토리로 분리
5. 모든 구현·엔트리포인트는 `tools/testkit/` 아래에만 둔다 (별도 `scripts/` 래퍼는 두지 않는다)

## 현재 범위

현재 `testkit`은 다음까지만 정리한다.

- kernel build / ISO / smoke
- Windows kernel helper
- OS tool smoke
- host/tool info
- shared build lock
- boot summary parser와 normal verdict v1
- full/minimal/storage-only matrix
- checked-in boot inventory와 host-local boot perf baseline
- interactive shell state lane, 같은 response record 판정, 전체 transcript verdict,
  reader drain과 clean reboot/exit termination gate
- PID 1→PID 2 순차 ring3 pair 필수 checkpoint, 구조 파서와 shell state 계약
- process-owned non-resumable trap evidence snapshot의 세 profile 공통 exact-once
  marker, structured `process_trap_snapshot`, shell `state user saved_*` mirror
- capacity 8/no-overwrite process event journal v1의 세 profile 공통 exact ordered-vector
  marker, structured `process_event_journal`, shell `state user event_*` mirror
- ring3 entry AC hardening의 `default`/`max-smap` exact marker와 shell
  `state sec entry_*` same-record mirror
- K1 hierarchy v0 exact marker, structured `kernel_room_management`, shell
  `state room` canonical full-row mirror
- native K2-a exact marker, structured `kernel_room_binding`, shell `state binding`
  canonical full-row mirror와 `entry-AC < management < binding < aggregate ROOM` 순서
- boot summary `security`의 feature/entry record count, fullmatch,
  ASCII uint32 anchored full-row·안정성 의미 검사를 통과한 ROOM exact-one,
  `feature < entry-AC < legacy ROOM` 순서, requested CPU profile,
  `profile_match`, `ready` 결속
- 별도 `kernel_room_binding.ready`의 K1/K2 exact-one semantic과
  `entry-AC < K1 management < K2 binding < legacy ROOM` 순서 결속
- `state autonomy` schema 1의 read-only mode/support/counter/last-decision 계약
- AI Pressure Tracker required marker, structured `pressure` summary,
  `state pressure` observation-only/gate-separation 계약
- AI Resource Ledger exact required marker와 structured `resource` summary
  및 append-only `SYS_INFO_RESOURCE=0x706`, `state resource` same-record 계약
  (aggregate-only; owner attribution/quota/apply는 아직 없음)
- QEMU 없는 host unit test와 CI 선행 gate

아직 하지 않은 것:

- 일반 kernel/matrix의 timeout/guest-exit/host-kill을 분리하는 streaming collector
- profile별 raw log와 provenance를 보존하는 run bundle
- shared Python/PowerShell marker manifest
- post-link ELF structural verifier
- fault injection과 expected outcome lane
- trap snapshot/journal을 실제 재개 context로 사용하는 live switch, 실제 A→B→A와 timer preemption
- generic `[EVT]{json}`, shared marker manifest, `events.jsonl` artifact
- `max-smap` minimal kernel smoke와 shell은 정규 CI에 포함됨. 아직 없는 것은
  smoke-profile×CPU-profile 전체 교차 CI matrix
- future ring3 IRQ/NMI/IST entry와 실기기 AC proof
- trace dataset 전용 lane
- per-lane config file

즉, 현재는 정상 bootstrap의 fail-closed verdict와 기본 회귀 lane까지 구현됐고,
shell 종료 의미는 구현됐다. 일반 kernel/matrix 종료 의미·재현 artifact·fault/stress
검증은 후속 단계다.

## 추가 구상 문서

부팅 커널 테스트를 더 세분화하는 다음 구상은 아래 문서에 정리한다.

- `docs/tools/verification_tooling_evolution_design_ko.md`
  - 현재 검증 계약과 V0~V5 진화 로드맵의 정본
- `docs/tools/boot_kernel_testkit_expansion_plan_ko.md`
  - 2026-04 초기 확장 기록(OLD/REVIEW)
