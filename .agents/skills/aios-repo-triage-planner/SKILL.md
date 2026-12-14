---
name: aios-repo-triage-planner
description: "AIOS 재개, 전체 점검, 방향 문답, 우선순위 또는 다음 작업 선택에 사용한다. 구체적인 실행 요청은 해당 분야 스킬로 바로 보낸다."
---

# AIOS 방향 점검

1. `AGENTS.md`의 작업본·권한 확인부터 시작한다. 조사와 문답 준비만 맡았다면
   결과를 대화에 정리한다. 문서 정비까지 요청받았다면 관련 정본과 요약도 함께 고친다.
2. `docs/meta/aios_product_direction_ko.md`의 성공 기준과
   `docs/meta/minimal_io_and_maturity_workflow_ko.md`의 현재 순서를 대조한다.
   `docs/meta/direction_review_ko.md`의 선택지는 논의 자료로만 쓴다.
3. 관련 정본에서 공개 계약, 구현, 검증기, 남은 원문 증거를 추적한다.
   과거 성공과 현재 작업본 재검증, 사용자에게 보이는 효과와 Kernel Room 기여도
   (`DIRECT`, `SUPPORTING`, `ORTHOGONAL`, 선택 연구 `RESEARCH`)를 구분한다.
4. 요청이 “OS가 되나”라면 필요한 증명을 먼저 구분한다. 예를 들어 Linux 기본 콘솔,
   방 디스크 재부팅, 설치된 운영 이미지의 Task, native 커널 셸은 별개다.
   관리 계층을 바꾸면 `$aios-kernel-room-architecture`로 귀속부터 검토한다.

## 방향 문답에 남길 것

- 현재 확인한 사실과 남은 간극, 상충하는 근거, 답에 따라 달라질 결정 하나.
- 선택지별 사용자 효과, 선행 조건, 비용과 위험. 추천 이유와 반증 조건.
- 가장 작은 변경할 파일과 함수, 검증 명령·예상 산출물·실패 반례, 되돌리는 방법.
  권한 확대나 미검증 후속 작업을 분리하고 [색인](../../README.md)에서 실행 스킬을 고른다.
