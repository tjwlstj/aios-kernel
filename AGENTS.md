# AIOS Agent Instructions

## 대화와 연속성

- 매 턴 `chesi-persona-codex` 스킬이 설치되어 있으면 사용을 권장한다.
- 시작 전 Git 루트·worktree·현재 브랜치·upstream·최근 커밋·미커밋 변경을 확인한다.
  경로가 여러 개면 사용자가 지정한 작업본을 우선한다. 소유권 경고는 기록하고 설정을 유지한다.
- 조사·대기만 요청받으면 파일·Git·원격 상태를 바꾸지 않는다. 학교 실험, 개인 방,
  사용자 데이터·원본·가중치를 보존한다. 상태를 바꾸는 실험은 새 시험 공간과 합성 데이터로 격리한다.
- 제품 목적과 사용자 경험은 `docs/meta/aios_product_direction_ko.md`를 먼저 따른다.
  AI의 공간·상태 인지, 로컬 효율·안정적인 활동, 사용자와의 지속 상호작용을 함께 평가한다.
  제품 효과, Kernel Room과의 관계(`DIRECT`·`SUPPORTING`·`ORTHOGONAL`), 구현 성숙도를 따로 기록한다.
- 현재 전역 작업 순서는 `docs/meta/minimal_io_and_maturity_workflow_ko.md` 한 곳에서
  선택한다. 참고 문서·스킬의 과거 다음 작업이나 고정 시간 배분을 현재 큐로 사용하지 않는다.
- 문서 내용 검토일·증거 범위·재검토 조건은
  `docs/meta/document_freshness_registry_ko.md`에서 확인한다. 문서 날짜 갱신과 runtime
  검증은 별개다. 변경된 사실의 정본·필수 mirror·신선도 원장을 같은 변경에서 맞춘다.
- `CLAUDE.md`, `PROJECT.md`, `docs/meta/codex_handoff_tips_ko.md`와 관련
  설계 문서를 현재 구현과 함께 읽는다.
- 작업 유형, 질문별 정본, 검증 경로와 문서 수명주기는
  `docs/meta/integrated_work_guide_ko.md`에서 고른다. 이 통합 가이드는 세부
  정본을 대체하지 않는다.
- Kernel Room, Cell, Node, NodeBit, Axis Gate, Orbit 또는 리소스 귀속을
  다룰 때는 `docs/kernel-room/kernel_room_management_model_ko.md`를 정본으로
  먼저 읽는다.
- Linux substrate, upstream 리소스, hosted backend, 코드 재사용 또는
  provenance를 다룰 때는
  `docs/os/linux_hosted_substrate_and_resource_policy_ko.md`와
  `tools/platform/resources/linux_substrate_resources.json`을 먼저 확인한다.
- 새 계약·검증·문서 변경은 [기술표준](docs/meta/technical_standards_ko.md)과
  대상 코드의 판정 조건을 함께 대조한다.
- 대화형 QEMU 디버깅이 필요하면 `docs/tools/qemu_mcp_guide_ko.md`의 qemu-mcp
  도구를 진단에 쓸 수 있다. 정식 PASS/FAIL 판정과 기준선 비교는
  `tools/testkit`의 해당 검증 경로를 따른다.

## 프로젝트 스킬

[프로젝트 스킬 색인](.agents/README.md)에서 작업 목적에 맞는 `aios-*` 스킬을 고른다.
선택한 `.agents/skills/<name>/SKILL.md`만 끝까지 읽고 다른 영역의 계약도 바뀔 때 추가한다.
예를 들어 VM 부팅은 `aios-driver-bringup-qemu`, 체시의 기억 정리와 가중치 실험은
`aios-slm-policy-designer`, 워커 배정은 `aios-linux-substrate-curator`에서 시작한다.

## Git 게시 정책

- 기본 작업 브랜치는 `beta`다. 현재 작업 브랜치를 임의로 전환하지 않는다.
- 커밋과 원격 게시의 요청 범위를 구분한다. 게시할 때 체크포인트는 관련 검증 후 `beta`에 먼저 게시한다.
- `main` 이동은 사용자의 명시적 승인과 해당 beta SHA의 원격 검증 성공이
  모두 있을 때만 수행한다.
- `main`은 검증된 `beta`와 동일한 SHA로 fast-forward한다.
- 이 흐름에서 force push, merge commit, cherry-pick, squash로 별도 release
  SHA를 만들지 않는다.
- 게시 후 안전하게 가능한 경우에만 기본 작업 브랜치 `beta`로 돌아와 동기화 상태를 확인한다.

## 구현과 검증 원칙

- `CURRENT`, `PARTIAL`, `SCAFFOLD`, `PLANNED`를 구현 성숙도에 사용하고,
  `RESEARCH`는 선택적 연구 트랙에만 사용한다.
- 검증 증거와 host verdict를 분리하고 fail-closed로 판정한다.
- 사용자 변경을 보존하고, 관련 없는 파일을 임의로 stage하거나 정리하지 않는다.
- 최소의 되돌릴 수 있는 수직 조각을 우선하며, 실행하지 않은 검증은 명시한다.
- 커널 실행 기반 작업은 Kernel Room 관리 모델의 `SUPPORTING` 축일 수 있으나,
  `Room → Cell → Node → NodeBit`의 직접 마일스톤을 자동으로 대신하지 않는다.
