# AIOS 프로젝트 스킬

[공통 작업 규칙](../AGENTS.md)을 확인한 뒤 요청한 **동작**에 맞는 한 행부터 연다.
같은 이름이 다른 작업에 등장해도 변경 범위가 겹칠 때만 스킬을 추가한다.
저장소의 `aios-*` 이름으로 개인 전역 스킬과 구별한다.

| 요청 예시 | 먼저 읽을 스킬 | 확인할 경계 |
|---|---|---|
| 프로젝트를 재개하고 방향을 논의하자 | [aios-repo-triage-planner](skills/aios-repo-triage-planner/SKILL.md) | [방향 문답](../docs/meta/direction_review_ko.md)의 선택지와 [전역 작업 순서](../docs/meta/minimal_io_and_maturity_workflow_ko.md) 구분 |
| 오래된 문서와 기술표준을 정리해 줘 | [aios-doc-impl-sync](skills/aios-doc-impl-sync/SKILL.md) | [기술표준](../docs/meta/technical_standards_ko.md), 구현, 상위 문서와 [검토 원장](../docs/meta/document_freshness_registry_ko.md) 대조 |
| VM을 부팅해 줘. 방 복구나 PXE도 확인해 줘 | [aios-driver-bringup-qemu](skills/aios-driver-bringup-qemu/SKILL.md) | [실행 방법](../tools/testkit/README.md)에서 기본 ISO, 영속 디스크, 워커, native 장치 시험을 구별 |
| 워커 배정, 운영 이미지나 모델 서비스를 검토해 줘 | [aios-linux-substrate-curator](skills/aios-linux-substrate-curator/SKILL.md) | [backend 수명](../docs/os/aios_backend_lifecycle_guide_ko.md), 등록과 재배정, upstream 출처·사용 조건 |
| 워커를 Node에 연결하려면 어떻게 할까 | [aios-kernel-room-architecture](skills/aios-kernel-room-architecture/SKILL.md) | Cell·Node·NodeBit 귀속, 명시적 연결과 세대 |
| 체시가 기억을 정리하는 간격과 가중치 변화를 관찰해 줘 | [aios-slm-policy-designer](skills/aios-slm-policy-designer/SKILL.md) | [체시의 방](../docs/kernel-room/chesi_os_ko.md)에서 승인 기억, 행동 선택, 학습 결과를 따로 측정 |
| 로그가 잘려도 PASS가 되는지 감사해 줘 | [aios-verification-tooling-guardian](skills/aios-verification-tooling-guardian/SKILL.md) | 원문 재생, 실패 반례, 종료와 CI 판정 |
| 네이티브 드라이버나 메모리 관리를 수정해 줘 | [aios-kernel-change-guardian](skills/aios-kernel-change-guardian/SKILL.md) | 불변식, 실패 시 복원, 영향받는 부팅 시험 |
| syscall 번호나 구조체 배치를 바꿔 줘 | [aios-enum-abi-integrity](skills/aios-enum-abi-integrity/SKILL.md) | 생산자와 소비자, 호환성과 범위 밖 입력 |
| 경로가 끊기거나 Git 소유권 경고가 떠 | [aios-workspace-recovery](skills/aios-workspace-recovery/SKILL.md) | 실제 작업본과 접근 권한을 읽기 전용으로 진단 |
| 커밋하거나 beta에 게시해 줘 | [aios-beta-checkpoint-release](skills/aios-beta-checkpoint-release/SKILL.md) | 요청한 단계까지만 진행하고 main은 명시 승인과 동일 SHA의 원격 검증 필요 |

## 무엇을 함께 읽을까

- [통합 작업 가이드](../docs/meta/integrated_work_guide_ko.md)에서 분야별 정본과 검증 경로를 고른다.
  [제품 목적](../docs/meta/aios_product_direction_ko.md), 실행 증거, 관리 계층 기여도를 구분한다.
- 예를 들어 새 장치의 상태를 셸에 노출하면 커널 변경에 장치 시험과 문서 동기화를 더한다.
  숫자 계약이나 PASS 규칙을 바꿀 때 해당 스킬도 읽는다. 기존 명령 실행만으로는 그 변경을 뜻하지 않는다.

## 스킬 수정 후 확인

`SKILL.md`의 `name`은 폴더명과 맞추고 `description`에는 요청을 판별할 단서를 쓴다.
`agents/openai.yaml`의 표시 이름, 25~64자 설명, `$스킬명`이 포함된 예시를 함께 점검한다.
설치된 `skill-creator`의 `scripts/quick_validate.py`에 각 스킬 폴더를 넘긴 뒤
표의 요청처럼 서로 헷갈리기 쉬운 사례를 비교한다. 저장소 루트에서
`py -3 -B -X utf8 tools/check_docs.py`로 문서와 스킬 색인의 누락도 검사한다.
구조 검사와 실제 세션의 자동 선택은 따로 확인한다.
