# AIOS 문서 신선도 원장

> 문서 역할: 사람용 내용 검토·재검토 조건 원장
> 문서 수명주기: 활성
> 2026-12-15에 공개 범위와 검증 경로를 갱신했다. 근거는 각 실행·외부 조사 시점에 한정한다.
> [방향 문답](direction_review_ko.md) · [기술 표준](technical_standards_ko.md) · [문서 검사기](../../tools/check_docs.py)

이 원장은 **어떤 사실을 어느 문서에서 확인하고, 언제 다시 확인할지**를 관리한다.
[문서 색인](../README.md)은 탐색, [통합 작업 진입 가이드](integrated_work_guide_ko.md)는
요청별 작업 절차를 소유한다. 제품 목적은 [제품 방향 정본](aios_product_direction_ko.md),
현재 전역 작업 큐는 [성숙도 작업흐름](minimal_io_and_maturity_workflow_ko.md)이 소유한다.
이 표의 재검토 후속은 문서 확인 조건이며 새 구현 우선순위가 아니다.

### 2026-12-15 검토 범위

- CD·방 실행기와 워커 시험 도구를 공개 소스에 포함했다. 새 체크아웃에는 기존 부팅 매체와 로컬 기록이 없다.
- 기본 BIOS CD를 QEMU에서 다시 부팅했다. 가상 워커의 복구와 연결 단절은 기존 기록을 재검사했다. PXE와 실장비는 이번에 시험하지 않았다.
- [연구 페이지](../../site/index.html)와 [관측 보고서](observation_study_ko.md)에 게임·워커·Lean 실험의 조건과 한계를 정리했다. 원본 로그와 모델은 별도로 보관한다.

### 2026-12-12 검토 범위

- `work/chesi-room-os`의 커밋과 작업본, 공유 `beta`를 구분했다. 문서와 실행 경로를 대조하고 프로젝트 스킬을 정리했다. 미추적 VM 도구와 로컬 증거는 해당 작업본에서만 확인했다.
- 기존 Windows VM 실행기 기록, 수정 후 합성 방의 강제 종료 복원 두 건, 가상망 장애 기록, 네 조건의 24회 행동을 독립 검증기로 다시 읽었다. 네이티브 셸과 Lean은 기존 기록을 대조했다. 새 VM 부팅·실제 모델 추론·가중치 훈련은 수행하지 않았다.
- 인계서와 외부 비교 자료의 적용 범위는 [방향 문답](direction_review_ko.md)에 정리했다. 3~4월 보고서에는 역사 기록임을 표시했다. 과거의 조사일과 실패 원본을 보존한다.

<details>
<summary>12월 12일 로컬 점검과 재현 범위</summary>

작업본의 Windows Python 3.11에서 확인했다. 같은 검사를 다른 진입점으로 되풀이한 결과는 중복 집계하지 않았다.

| 확인 경로 | 결과와 한계 |
|---|---|
| [Testkit 호스트 시험](../tools/testkit_guide_ko.md#testkit-host-unit-test) | 198개 중 197개 통과. 호스트용 GCC 호환 컴파일러가 필요한 C 시험 1개 건너뜀. PowerShell 판정 자체 시험 149건 통과 |
| [Linux 자료 관리](../../tools/platform/README.md) | 자료 13건의 guard 통과, 플랫폼 단위 시험 26개 통과 |
| 방과 워커의 선택 검사 | 게스트 콘솔 3개, VM 작업·조정기 13개, 주기 실험 9개 통과. 방 저장소 15개 중 14개 통과, POSIX 권한·심볼릭 링크 1개 건너뜀 |
| [문서와 스킬](technical_standards_ko.md) | 문서 검사기 회귀 시험 4개, 프로젝트 스킬 11개 형식과 UI 설정 대조 통과. 실제 자동 선택 성능은 미측정 |

첫 표준 검색에서 강제 종료 시험이 형제 모듈을 불러오지 못했다. 시험 모듈의 가져오기 경로만 고쳐 패키지 검색과 개별 검색을 모두 확인했다. 가상망·직렬 워커의 원본은 각각 `build/vm-worker-network-20261210-02`, `build/vm-worker-fleet-20261210-02`를 지정했다. 변형 검사는 임시 사본을 사용했다.

아래는 생성된 기록이 남은 이 작업본에서 사용한 읽기 전용 재검사 명령이다.

```powershell
py -3 -B -X utf8 tools/testkit/verify_framework_launcher.py "build/AIOS 부팅 확인 20261210-03"
py -3 -B -X utf8 tools/testkit/framework-boot.py --verify-room-power-cut build/framework-power-cut-20261210-02/recovery
py -3 -B -X utf8 tools/testkit/framework-boot.py --verify-room-power-cut build/framework-power-cut-20261210-03/recovery
py -3 -B -X utf8 tools/hosted/verify_chesi_cadence.py build/chesi-cadence-20261210-02
```

</details>

<details>
<summary>2026년 9월 개발·연구의 검토 이력</summary>

2026-09-13 추가 내용 검토: 이 체크포인트의 개발 소스 v0.10의 문맥·접수·조회·결과·취소 계약과
보존된 결과, 새 Windows hosted 전체 990개 수집·85개 제외 및 Linux Task fixture 3개
PASS를 대조했다. 검사 대상 runtime·계약·도구 소스는 150개이며 Python 파일만의 수가 아니다.
실제 모델 `task-model-smoke-01`은 정상 답변·진행 중 Task 취소·worker/전체 backend 종료와
정상 VM 종료의 한정 범위에서 PASS다. 보존 source의 독립 재생도 PASS이며 원본 artifact 222개와
runtime 39개·검사 대상 source 150개의 불변·일치 범위를 확인했다. 새 이미지 acceptance와
외부 자료 재검토는 수행하지 않았다. 아래 해당 행만 갱신하며 과거 source와 외부 기준일은 유지한다.

같은 날 추가한 자기 참조 실증 검토는 사용자가 승인한 반복 절차와 전체 다섯 단계 수락
기준, 첫 Windows CPU sandbox pilot의 6개 scenario·4필드 출력·독립 검증·CI 구성의
소스 대조다. 이어 첫 pilot의 명시적 중단·FAIL/NOT_EVALUABLE, 원본 409개 불변과
규칙 실행 79개/6 episode/27 decision 독립 재생, derived attribution 입력 제거와
normal 3 episode calibration 선행을 대조했다. 별도 2호출 prompt probe의 행동/귀속
분리도 확인했다. calibration-01 원본은 3/3 episode·24모델응답·무결성 PASS지만 모델
목표 완료 0이다. 보존된 v2 이전 scorer의 calibration 249파일/3episode/28decision/24query와
rules-02 79파일/6episode/27decision 재생은 PASS, 원본 328개는 불변이다.
GPT의 공개 피드백 예측 credit 지적과 실제 파일 14 World 재현의 영향 범위를
대조했다. 이어 validation-02의 134개/132 PASS·2 skip·104.096초, source별 검사 범위와
grammar probe의 6응답/파일 행동 0·ON 형식/귀속 오류를 확인했다. 당시 validation-03은
135개/133 PASS·2 skip·106.369초이며 grammar probe 독립 감사 78파일 PASS도 대조했다.
calibration-02 ON 재생은 250파일/3episode/28decision/24query PASS지만 모델 목표는
양쪽 모두 0이다. OFF는 22HTTP 응답 중 마지막 생성 미완료로 FAIL/NOT_EVALUABLE,
관계 episode 미완료다. 원본 479개 불변·조건 대조 PASS와 별개로 전체 ON/OFF 비교는
NOT_EVALUABLE이며 효과 비교를 수행하지 않았다. 마지막 실패 응답 포함 비용과 게시 전
grammar 끝 LF 정리의 byte 경계, 새 코드의 rules-04 독립 재생 PASS를 정본 §6과 대조했다.
이후 ae20 원격 Windows 실패와 경로 수정, b60 CI 7/7 PASS·artifact 감사는 연구 가이드
§6.4–§6.5에 구분했다. 새 schema v2의 두 prompt 비교와 당시 Windows 191개 중
188 PASS·권한 조건 3 skip·178.638초, 실제 두 episode·24 HTTP 200·독립 감사 PASS를
대조했다. 원본 289파일·호출자 19파일·현재 source 14개·trusted consumer 3개는 불변이며,
두 조건 모두 OBSERVE/SELF 반복·목표 0으로 후보 개선을 관측하지 못했다.
그 단계의 개발 구현은 `PARTIAL`이며 후속 원문 진단·기존 GPT의 다음 실험안 검토와
새 v2 source의 CI는 당시 별도 확인 대상이었다. 외부 연구의 현재 사실을 확인한
것으로 기록하지 않는다.

2026-09-24 추가 내용 검토: bfea의 두 CI 7/7 terminal success와 서로 다른 artifact
감사 범위, GPT round06의 제공 자료만을 대상으로 한 검토·한 변경 채택을 연구 가이드
§7.4와 대조했다. 고정 상태의 관측 블록 순서만 바꾼 readout은 새 6 HTTP 200·
실행 무결성 PASS, 새 묶음 379파일의 독립 감사 PASS다. 원본 289파일·호출자 26파일·
연구 source/test 19개·trusted source 6개·driver 불변과 raw 비용을 확인했다.
두 조건 모두 OBSERVE/SELF 세 번으로 action/revision 1/3·귀속 0/3이며 개선은 미관측이다.
당시 Windows 전체 검사는 238개 중 234 PASS·link 권한 조건 4 skip·978.276초이고
실제 8.3 TEMP 별칭·source 19개 불변·기존 14개의 과거 실제 실행과의 일치를 확인했다.
개발 구현은 `PARTIAL`, 결과는 `STATIC_ONLY`로 실제 행동·목표 완료를 시험하지 않았다.
이후 readout 게시 SHA `5bd35e81`의 CI 7/7과 별도 artifact 감사, 기존 GPT 대화의
제공 자료 한정 검토를 대조했다. `evidence-report-feedback-v1`은 E0 계획 생성·
별도 두 UUID Task driver·독립 계약 코드가 준비된 `PREPARED`다. 실제 QEMU run01은
토큰 예산 초과로 Task 0개, run02는 첫 Task 접수 후 답변 미완료로 독립 FAIL이다.
저장·E1 피드백은 실행되지 않았고 합성 검사는 이를 대신하지 않는다. 장기 다섯 단계는 미완료다.
당시 검토는 새 운영 이미지·native 권한·가중치 학습 검증을 포함하지 않았다.

</details>

## 1. 읽는 방법

2026-11-28에 체시 OS의 네이티브 점검, 모델별 복원 전략, 활동·휴식 순환의 CLI와 SQLite 요약, Qwen3 행동 가중치 훈련을 대조했다. 행동 선택은 원본 모델·후보의 파일 해시, 고정 검증, 후보 동결 뒤 연 별도 시험이 근거다. 합성 방 두 곳에서 원본·고정 어댑터와 기억 정리의 조합을 실행한 독립 관측(8/8, 실제 행동 24회), 별도 방에서 적응 실행을 재개해 실제 행동 6회·후보 채택 2회·거부 1회를 확인했다. 모델 원본·행동 입력·보상·검증 규칙·휴식 요약·소유자 버전 결속이 바뀌면 해당 비교를 다시 실행한다. 커널 프로토콜·카트리지·소유자 저장·임대·철회·모델 답변의 채점 변경은 각 운영 시험에서 재검토한다. [체시 OS 가이드](../kernel-room/chesi_os_ko.md)

2026-11-28에는 로컬 1.7B 교육의 첫날을 검토했다. 이후 12월 4일까지의 [일주일 수업](../kernel-room/chesi_school_ko.md)은 연습·자유시간 7회, 자료 수업 3회가 기록됐다. 12월 12일에는 기록의 존재와 메타데이터만 확인했고 답안을 다시 채점하지 않았다.

- **역할·수명주기**는 각 문서의 상단과 색인을 대조한 값이다. 수명주기 `활성`은
  현재 계약이나 절차로 사용하는 문서, `REVIEW`는 현재 정본과 대조할 참고,
  `OLD`는 역사 기록을 뜻한다. 구현의 `CURRENT/PARTIAL/PLANNED`와 별개다.
- **마지막 내용 검토일**에는 검토한 범위를 함께 적는다. 기존 문서가 갱신일만
  기록했다면 그 사실을 표시한다. 날짜가 없으면 `미기록`으로 남긴다.
- **근거 기준·범위**는 별도의 시점이다. 오늘 목적·링크·문구를 정리해도 과거 실행의
  source pin, 검증일, 외부 자료 확인일은 그대로다. 표 전체가 최근 갱신됐다는 이유로
  모든 행의 기술적 근거가 최신이라고 읽지 않는다.
- **담당·후속**은 문서의 사실 소유 도메인과 다음 확인 책임을 뜻한다. 특정 AI 세션을
  영구 소유자로 두지 않는다. 세션이 바뀌어도 문서·코드·보존 증거에서 확인한다.

2026-09-09에는 아래 문서의 역할과 연결을 대조하고, 후속 v0.8 개발 변경이 영향을 주는
문서는 해당 코드·검증 경로를 추가 대조했다. 모든 본문을 현재 runtime으로
재검증하거나 모든 외부 링크의 현재 내용을 다시 조사한 것은 아니다. 이 범위 밖의
문서는 [전체 색인](../README.md)에서 찾고, 작업에 사용하게 될 때 필요한 행을 추가한다.

## 2. 재검토 규칙

| 조건 | 필요한 확인 | 완료 기록 |
|---|---|---|
| 제품 목적·관리 의미·전역 우선순위 변경 | 해당 정본을 먼저 고치고 영향을 받는 계약·색인·mirror를 대조 | 내용 검토일과 바뀐 범위; 실행 성숙도는 별도 근거가 있을 때만 수정 |
| API·schema·명령·경로·source 목록·권한·실행 방법 변경 | 그 사실의 소유 가이드와 실제 코드·검증 경로 대조 | 바뀐 계약과 유효한 증거의 source 범위; 과거 기록은 보존 |
| 관련 작업 착수 | 결정에 필요한 현재 branch·파일·도구·권한·관측 시점을 확인 | 확인한 상태와 미확인 사항을 해당 작업 결과에 남김; 전체 문서를 다시 읽을 필요 없음 |
| 외부 근거 확인 후 30일 경과, 관련 작업 착수, 또는 release/API/EOL 변경 인지 | 사용할 주장에 한해 공식 1차 자료를 다시 확인 | 실제 확인일·정확한 URL/버전·달라진 주장. 자동 pin 변경이나 upstream 코드 반입은 하지 않음 |
| `REVIEW/OLD` 문서를 현재 설계에 인용 | 현재 정본·코드와 충돌하는 전제부터 구분 | 유효한 참고 범위만 인용; 문서 안의 “다음”을 전역 큐로 복사하지 않음 |
| 링크·서식만 수정 | 경로와 문서 역할의 일치 확인 | 링크 정비 범위만 기록; 기술 내용·외부 자료·실행 검토일을 새 날짜로 덮지 않음 |

30일은 외부 정보를 의사결정에 다시 쓰기 위한 **재확인 기준**이다. 모든 문서를 매달
일괄 수정하라는 뜻은 아니며, 안정된 내부 계약을 문서 나이만으로 무효화하지 않는다.
공식 자료를 확인할 수 없으면 해당 주장과 확인 필요 조건을 남기고, 이를 새 기술 선택의
확정 근거로 사용하지 않는다. 관련 없는 작업까지 멈추거나 구현 성숙도를 자동 하향하지 않는다.

## 3. 제품·작업·관리 정본

| 문서 | 역할 | 수명주기 | 마지막 내용 검토일·범위 | 근거 기준·범위 | 재검토 trigger | 담당 도메인·후속 |
|---|---|---|---|---|---|---|
| [기술 표준](technical_standards_ko.md) | 공통 변경·증거 작성 기준 | 활성 | 2026-12-12, 실행 환경·ID·복구·평가 | 기존 계약과 대조하는 기준 | 권한·버전·저장·검증 형식 변경 | 분야 정본과 상위 요약 대조 |
| [프로젝트 시작](../../README.md), [문서 색인](../README.md), [방 허브](../kernel-room/README.md) | 작업본의 실행·탐색 경로 | 활성 | 2026-12-15, 통합 OS의 네 목표와 신경망 설계 진입점 | 로컬 파일과 게시 버전을 구별 | 새 가이드와 실행기 변경 | 문서 관리, 공개 도구와 로컬 자산 구별 |
| [커널](../../kernel/README.md), [OS](../../os/README.md), [hosted](../../hosted/README.md), [모델](../../models/README.md), [배포](../../store/README.md), [도구](../../tools/README.md) | 도메인별 진입 | 활성 | 2026-12-15, native·Linux와 예제 데이터·실험 절차 | 선언과 데이터 경로 분리 | 실행 주체와 폴더 구조 변경 | PROJECT와 해당 도메인 대조 |
| [제품 방향](aios_product_direction_ko.md) | 제품 목적·공간·상호작용·성공 기준 정본 | 활성 | 2026-12-12, 시스템 규모의 공간 인지, 신경망·공통축·최종 연산 목표와 Linux 선택 배경 | 방 복원·같은 CLI의 Task 제어는 PARTIAL, 재부팅 뒤 실행 중인 질문의 자동 재개는 PLANNED | 사용자 목적·성공 기준 변경 | 제품 방향; 운용 계약·전역 큐에 영향 전달 |
| [통합 작업 진입](integrated_work_guide_ko.md) | 요청 분류·사실 소유자·변경 절차 | 활성 | 2026-12-12, 기술 표준과 문답, 방·워커·주기 실험 라우팅 | 저장소의 작업 절차와 문서 구조 검사 | 작업 규칙·도메인·정본 경로 변경 | 문서 운영; 진입 경로와 스킬 라우팅 대조 |
| [AGENTS](../../AGENTS.md), [프로젝트 스킬](../../.agents/README.md) | 작업 규칙·도메인별 절차 라우터 | 활성 | 2026-12-12, 스킬 11종의 트리거와 UI, 검증 명령 대조 | 스킬과 YAML 정적 검증, 실제 자동 선택 성능은 미측정 | 권한·작업 절차·도구·정본 경로 변경 | 저장소 운영; 관련 스킬의 규칙·링크 대조 |
| [전역 작업흐름](minimal_io_and_maturity_workflow_ko.md) | 유일한 전역 큐·기술축 성숙도 정본 | 활성 | 2026-12-12, 구성요소별 신호 전달 목표와 게스트 수치 시험·선행조건 구별 | 가상 디스크의 승인 복원과 운영 이미지의 질문 처리 구별. 증거 보고 실행 FAIL 보존 | 단계 완료·선행조건·사용자 우선순위 변경 | roadmap; `agent-consumer-next`와 기술축 표 함께 대조 |
| [자기 참조 연구·실증](self_reference_research_workflow_ko.md) | 실험·beta 이후 기존 GPT 검토·로컬 반영 운영 가이드 | 활성 | 2026-09-24, bfea/5bd CI·GPT06/07 범위·6응답/379파일 감사와 E0·QEMU 두 시도 대조 | RESEARCH/PARTIAL; 기존 실패 보존·STATIC_ONLY 개선 미관측; 새 Task 코드는 PREPARED, 실행은 두 번 FAIL | 실행·검증 결과, 실험 조건·모델 pin·연구 제안 채택 변경 | 연구·검증; 실제 artifact와 영향 mirror를 대조하고 원본 실패 보존 |
| [PROJECT](../../PROJECT.md) | 도메인 맵·의존 방향 정본 | 활성 | 2026-12-12, 연산 구조와 관리 계층의 구분, 소스 목록 | 방·워커와 실험 도구를 분리하고 모델·카탈로그는 SCAFFOLD로 유지 | 파일 이동·새 도메인·의존 경계 변경 | 저장소 구조; 각 도메인 README 연결 |
| [CLAUDE](../../CLAUDE.md) | 구현 mirror·빌드·저수준 불변식 | 활성 | 2026-12-12, 통합 OS 목표와 역할별 예산의 구현 범위 | 기본·방 CD, 설치 후보, 네이티브 검증과 보존 자료 구분 | 명령·공개 계약·gate·구현 상태 변경 | 구현·검증; 변경 사실의 원 소유 가이드 대조 |
| [인수인계](codex_handoff_tips_ko.md) | 환경·장애 원인·검증 경계 운영 참고 | 활성 | 2026-12-12, 기본 CD·방·설치 이미지의 실행 진입점 | native·hosted 역사 본문 유지; Windows 전체·Linux fixture와 한정 실제 모델 TaskSmoke PASS는 별도 | 실행 환경·명령·재현 조건 변경 | 작업 운영; 실제 현재 상태를 먼저 재확인 |
| [관리 모델](../kernel-room/kernel_room_management_model_ko.md) | 관리 의미·권위·불변식·분야별 의존 정본 | 활성 | 2026-12-12, K1~K5, v0.10 결속과 인계서 용어의 범위 | 관리 의미·native ABI 유지; hosted Task와 canonical identity 분리 | identity·세대·관계·용어·관리 권위 변경 | Kernel Room; topology·개발 가이드 동기화 |
| [관리 개발 가이드](../kernel-room/development_guide_ko.md) | 관리 변경·검증 운영 가이드 | 활성 | 2026-12-12, 관리 변경 절차와 방·워커의 검증 경로 | native 계약·과거 실행 증거 유지; 한정 실제 모델 Task PASS·이미지 미완료 | 개발 절차·검증 경로·관리 계약 변경 | Kernel Room; 작은 변경과 verifier 대조 |
| [관리 topology](../kernel-room/kernel_room_topology_ko.md) | 관리 정본에 종속된 개념도 | 활성 | 2026-12-12, 호스트 재결속과 네이티브 증거 구별 | hierarchy·identity·binding 설계; 독립 성숙도 정본 아님 | 관리 모델의 용어·관계 변경 | Kernel Room; 개념도와 정본 일치 확인 |
| [에이전트 운용 계약](../autonomy/agent_operating_contract_ko.md) | 상태·행동·거부·결과·복구 계약 | 활성 | 2026-12-12, 신호 누락과 최종 판단, 기존 승인·질문의 수명 | Task PARTIAL; 고정 서버 정적 근거와 실제 backend 종료 검증은 별도 | 상태 schema·행동·권한·사용자 개입·서버 pin/slot 설정 변경 | autonomy·hosted; 실제 소비·결과 검증은 전역 큐에서 선택 |

[저장소 문서 색인](../README.md), [Kernel Room 허브](../kernel-room/README.md),
[hosted 도메인 진입](../../hosted/README.md)은 2026-09-09 역할·경계 정비를 반영한
활성 색인이다. 저장소 문서 색인은 2026-09-13에 v0.10 Task와 증거 정본의 진입을
추가 대조하고 자기 참조 연구·실증 가이드의 진입을 연결했다. README·PROJECT·CLAUDE의
첫 실패·calibration 재생·v2 검사/grammar probe·후속 source와 미완료 행동 비교 경계도 함께 대조했다.
2026-09-24에는 연구의 고정 상태 6응답·독립 감사·당시 238개 검사, 5bd 게시/검토와
후속 증거 보고 Task의 코드 `PREPARED`와 실제 QEMU 두 시도의 FAIL을 같은 mirror와
문서 색인에 반영했다. 버전·테스트 수·source별 상세 결과는 위 정본과 아래 가이드가 소유한다.
새 문서·도메인·실행 경로가 생기면 연결을 함께 대조한다.
hosted 도메인 진입과 Kernel Room 허브는 2026-09-13에 v0.10 Task의 문맥·취소 경계를
추가 대조했다. 이 체크포인트의 v0.10과 보존된 v0.9·기존 beta·이미지 기록을 구분하며, 보존된 실제 문맥
소비/fixture와 한정 실제 모델 Task PASS·미완료 새 이미지의 증거를 분리한다.

## 4. 실행·검증 가이드

아래의 날짜는 각 가이드가 명시한 내용·근거 시점이다. 실행 ID, 정확한 명령, 버전,
해시, 성공과 실패의 원본은 각 가이드가 소유하며 이 원장에 중복하지 않는다.

| 문서 | 역할 | 수명주기 | 마지막 내용 검토일·범위 | 근거 기준·범위 | 재검토 trigger | 담당 도메인·후속 |
|---|---|---|---|---|---|---|
| [체시 OS](../kernel-room/chesi_os_ko.md) | 승인 복원·순환·학습 | 활성 | 2026-12-12, 방 디스크·행동 비교·명세 검토 | 12월 10일 실행과 전이 대조, 장기 효과 미확인 | 프로필·승인·학습·출처·평가 입력 변경 | 방 저장·학습, 합성 방으로 검증 |
| [학교](../kernel-room/chesi_school_ko.md) | 교육 이력과 보존 절차 | 활성 | 2026-12-12, 7회 기록의 메타데이터 | 11월 28일~12월 4일, 내용 재채점 없음 | 일정·교육 모델·채점 기준·저장 형식 변경 | 학교 기록 보존, 새 시험 분리 |
| [Testkit 진입](../../tools/testkit/README.md) | 게스트별 준비와 사용 예시 | 활성 | 2026-12-15, CD·워커·가상망과 설치판 구별 | 이미지·볼륨 별도 준비 | 부팅·전송·보존 경로 변경 | Testkit, 검증 가이드와 대조 |
| [Linux 실행 기반 정책](../os/linux_hosted_substrate_and_resource_policy_ko.md) | 실행 기반·source 반입 경계 정본 | 활성 | 2026-09-13, 환경 문맥·Task 구현 경계 정정 | upstream exact reference 확인은 **2026-08-23** 유지; source 목록과 runtime 구현은 별도 | 실행 책임·반입 정책 변경; upstream 작업 착수/30일 | hosted·Linux resource; 공식 근거와 manifest부터 대조 |
| [H1 trace/replay](../os/h1_binding_trace_replay_workplan_ko.md) | bounded H1 계약·검증 정본 | 활성 | 2026-09-03, 보존된 원격 acceptance | host-only 계약/replay 증거; live producer·H2 runtime 제외 | H1 field/reason/lifecycle·bundle·checker 변경 | hosted·testkit; 해당 source의 재생 계약 확인 |
| [부팅·하드웨어](../os/aios_userspace_boot_hardware_guide_ko.md) | 시작 로그·Linux-visible inventory 운영 가이드 | 활성 | 2026-12-12, 기본 CD와 설치 이미지 진입 구별 | 보존된 source 관측·실행별 artifact; native 드라이버 지원 아님 | bootstrap·inventory·권한·source/검증 변경 | hosted; boot 계약과 실제 관측 대조 |
| [CLI·인터넷](../os/aios_cli_internet_guide_ko.md) | 고유 CLI·DNS/HTTP(S) 실행 가이드 | 활성 | 2026-12-12, v0.10 질문 지원, 부팅 경로와 과거 인터넷 실행 기록 분리 | 보존된 기존 CLI·인터넷 증거와 새 Task의 실제 모델 검증을 구분 | 명령·네트워크 계약·launcher 변경 | hosted; CLI 사용법·session 판정 대조 |
| [일반 서비스](../os/aios_service_lifecycle_guide_ko.md) | CONSOLE_RUNTIME 수명·재접속 계약 | 활성 | 2026-09-04, 본문 공식 검토 기록 | 서비스 기반과 실제 MAIN AI_SERVICE를 구분 | 서비스 수명·identity·receipt·재접속 변경 | hosted; source와 service verifier 대조 |
| [MAIN 결속](../os/aios_agent_binding_guide_ko.md) | 실제 모델 요청·명시적 관리 결속 계약 | 활성 | 2026-12-12, 기존 실행 시점과 v0.10 질문 경계 | 당시 결속·모델 실행과 후속 문맥·Task 검증의 source를 구분 | MAIN protocol·binding·모델 profile 변경 | hosted·Kernel Room; 모델 응답과 실행 증거 구분 |
| [MAIN 환경 문맥](../os/aios_space_context_guide_ko.md) | 환경 관측·신선도·실제 모델 입력과 소비 검증 정본 | 활성 | 2026-12-12, TaskSmoke의 backend 소유권과 환경 문맥 범위 | PARTIAL; `6.3의 실제 모델 TaskSmoke PASS와 `6.4의 증거 보고 Task 코드 PREPARED/실행 FAIL·미완료 image39를 분리. 합성 검사는 새 실행 증거가 아님 | 관측 범위·TTL·입력·receipt·모델 실행·실제 검증 결과 변경 | hosted·autonomy·testkit; raw→입력→실행→사용자 출력과 거부·복구 대조 |
| [자원 관측](../os/aios_resource_observation_guide_ko.md) | MAIN/backend 관계·CPU/RSS·PSI 관측 | 활성 | 2026-12-12, 기존 관측의 버전 시점 명시 | 당시 source 관측 증거 유지; Task 자원 창과 모델 계산 귀속을 구분 | 관계·관측 필드·source 유효성 변경 | hosted·resource; 관측과 제어 주장 분리 |
| [Cell 수명](../os/aios_cell_lifecycle_guide_ko.md) | 한정 Cell 관리 전이·재결속 계약 | 활성 | 2026-12-12, 기존 Cell 수명 증거의 버전 구별 | 당시 관리 세대 전이·거부 증거 유지; 전체 hierarchy·Task acceptance와 별도 | 관리 상태·세대·reconcile 변경 | Kernel Room·hosted; 해당 세대 전이와 verifier 확인 |
| [backend 수명](../os/aios_backend_lifecycle_guide_ko.md) | 실행 대상 결속·같은 CLI의 recover | 활성 | 2026-12-12, v0.7 복구 근거와 v0.10 CLI 소유 경계 | 같은 CLI retained handle 범위의 명시적 정지와 MAIN의 독립 종료 관측; 한정 실제 모델 TaskSmoke PASS | backend identity·owner lease·receipt·recover 변경 | hosted; 허용된 cleanup·정상 종료 경계 확인 |
| [운영 이미지](../os/aios_operating_image_guide_ko.md) | 설치·반복 부팅·기본 선택·acceptance 정본 | 활성 | 2026-12-15, 기본 CD 재부팅과 생성기 확인. 9월 설치 증거 유지 | 이전 경로 집합 35·36개, v0.10 후보 39개와 현재 트리 56개의 불일치. 새 설치판 미검증 | Build/Smoke/Run·selector·installer·OS lock·pin 변경 | hosted·Windows; 원본/사용자 사본·실행 도구 범위 확인 |
| [검증 설계](../tools/verification_tooling_evolution_design_ko.md) | verdict·evidence·provenance 정본 | 활성 | 2026-09-03, 본문 최종 갱신 기록 | 정규 lane과 진단 lane 분리; 설계된 후속 기능은 별도 | verdict·artifact·baseline·CI 판정 계약 변경 | testkit; fail-closed와 증거 출처 대조 |
| [Testkit](../tools/testkit_guide_ko.md) | 실제 검증 명령·결과 사용 가이드 | 활성 | 2026-12-15, 기본 CD 부팅과 가상 워커 기록 재검사 | QEMU 가상 콘솔, 방 디스크 정상·비정상 종료, 독립 SHA-256 작업과 전용 가상망. 기존 SpaceSmoke·TaskSmoke는 각 보존 소스 판정을 유지 | 이미지·승인 명령·저장 형식·부팅 및 전송 방식·증거 경로 변경 | testkit·hosted, 새 실행과 보존 원본 재검증 구분 |
| [QEMU MCP](../tools/qemu_mcp_guide_ko.md) | 진단 편의 도구 운영 가이드 | 활성 | 2026-08-28, 도입 기준 기록 | 등록·도구 노출도 당시 환경의 기록; 정규 verdict 아님 | 실제 도구 사용 착수·등록/버전 변경·외부 근거 30일 | 개발 도구; 현재 등록·노출 상태를 직접 확인 |

로컬 `build/`와 이미지 원본은 비추적 증거다. fresh checkout에서 파일이 없다는 이유로
이전 PASS를 현재 재생했다고 쓰지 않는다. 반대로 과거 이미지의 source bytes가 현재 파일과
다르면 그 원본의 보존 runtime으로 재생하고, 새 source의 검증 여부는 별도로 기록한다.
원본 FAIL을 사후 PASS로 덮거나 문서 날짜에 맞추어 원본 artifact를 바꾸지 않는다.

## 5. 분야별 후보·참고·외부 조사

다음 문서는 후보·설계·당시 조사 맥락을 제공한다. 현재 제품 방향과 충돌하는 문장을
그대로 구현 지시로 사용하지 않는다. 외부 주장이 필요한 경우에만 §2의 공식 자료 재검토를
수행하며, 조사 날짜를 이번 문서 정비일로 덮지 않는다.

| 문서 | 역할 | 수명주기 | 마지막 내용 검토일·범위 | 근거 기준·범위 | 재검토 trigger | 담당 도메인·후속 |
|---|---|---|---|---|---|---|
| [방향 문답](direction_review_ko.md) | 인계서 대응과 외부 비교, 선택별 실험 | REVIEW | 2026-12-14, 다섯 기능과 하위망의 수치 상태 설계 검토 | 혼합형과 다섯 기능을 함께 검토, 실제 신경망 통합 성능 미확정 | 방향 결정, 외부 버전 변경 또는 30일 경과 | 제품 논의, 합의한 내용만 정본 반영 |
| [신호 공통축 시험](room_axis_trial_ko.md) | 기본 이미지 게스트 실험과 외부 연구 비교 | REVIEW | 2026-12-12, 원본 ISO와 시험용 직접 부팅 3회 재검사, 호스트 후보 거부 시험 | 합성 입력과 규칙 기반 판정에 한정, 실제 MAIN·장치 적용 미검증 | 데이터·부호·판정 변경 또는 30일 경과 | 방향 문답과 전역 작업흐름 |
| [관측 보고서](observation_study_ko.md)와 [체험 페이지](../../site/index.html) | 게임·워커 비용과 단일 모듈 검증 | REVIEW | 2026-12-15, 공개 집계와 화면 동작 | 고정된 평가 조건, 원본 기록 비공개 | 집계·시나리오·실행 환경 변경 또는 30일 경과 | 실험 기록과 공개 수치 및 화면 대조 |
| [하위 신경망 설계](lower_network_ko.md) | 비언어 수치 상태와 공유 시점 | REVIEW | 2026-12-14, 합성 경로에서 12개 내부 상태와 고정 규칙 비교 | 단일 채널 실험, 실제 장치·MAIN 수치 연산기 미연결 | 관측 형식·모델·목표 변경 또는 30일 경과 | 방향 문답과 하위망 설계 |
| [MAIN 가중치 수집](main_weight_lab_ko.md) | 가상화 코딩과 Qwen3 LoRA 후보 | REVIEW | 2026-12-14, 기본 ISO·게스트 프로그램·별도 Q8과 원본 로딩 재검사 | 70단계 연구 후보 보관, 2차 후보 미달, 운영 MAIN 탑재 미검증 | 모델·실행기·평가 문항 변경 또는 30일 경과 | 학습·연구와 별도 실행 기록 |
| [3월 점검](inspection_and_gaps_ko.md), [3월 보고서](inspection_report_2026_03_30.md), [4월 보고서](inspection_report_2026_04_15.md) | 초기 점검 이력 | OLD | 2026-12-12, 수명주기와 현행 문서 링크 | 3월 22일·30일과 4월 15일의 기록 | 과거 주장 재사용 시 | 커널, 현재 코드와 다시 비교 |
| [빌드 프로젝트 조사](aios_build_project_landscape_2026_08_03_ko.md) | 외부 사례 참고 | REVIEW | 2026-12-12, 제목에 조사 시점 명시, 후속 비교 링크. 8월 10일의 구현 검토 유지 | 외부 조사는 **2026-08-03**, RESEARCH | 비교·도입 작업 착수 또는 외부 근거 30일 | 도구·제품 조사; 선택한 사례의 현재 1차 자료 확인 |
| [과거 AI-native OS 조사](ai_native_os_github_landscape_ko.md) | 역사적 외부 조사 | OLD | 2026-12-12, 12월 비교로 연결. 4월 21일의 조사 근거 유지 | 당시 공개 프로젝트 스냅샷 | 새 비교 근거로 재사용할 때 | 제품 조사; 당시 결론 보존하고 새 공식 근거를 별도 기록 |
| [모델 스택 추천](../models/agent_model_stack_recommendations_ko.md) | 모델·학습 전략 참고 | REVIEW | 2026-09-09, 분류·내용 경계 | 원문 기재 기준은 **2026-03-28**, 출처별 실제 확인일은 미확인; 모델·라이선스·조합의 현재성도 재검증하지 않음 | 모델 선택·다운로드·학습 착수 또는 외부 근거 30일 | 모델·runtime; 실제 목적·하드웨어와 공식 자료로 재평가 |
| [초기 자율 OS 요구](../os/ai_agent_autonomous_os_requirements_ko.md) | 초기 native 요구 참고 | REVIEW | 2026-09-09, 분류·내용 경계 | 기존 기술 내용의 원 검토일 미기록; 초기 경로·기능 부재 전제는 현재 계약 아님 | 요구 재사용·현재 제품 계약으로 반영할 때 | autonomy·native; 제품 정본·운용 계약과 충돌 분리 |
| [품질 backlog](maturity_levers_backlog_ko.md) | SUPPORTING/ORTHOGONAL 품질 후보 | 활성 | 2026-09-09, 후보와 역사 구분 | 당시 진단·이전 다음 단계는 보존 기록; 현재 전역 큐 아님 | 해당 후보를 실제 작업으로 선택할 때 | 검증·품질; 현재 gap 재현 후 전역 큐에서 우선순위 판단 |
| [브라우저·runtime roadmap](../os/browser_console_and_runtime_engine_roadmap_ko.md) | W 분야의 브라우저 전달 설계 가이드 | 활성 | 2026-09-13, v0.10 문맥·Task와 W 기능 경계 대조 | hosted 개발 소스와 W의 PLANNED/RESEARCH는 별도; 브라우저 구현 검증 아님 | W 기능·browser adapter·engine 작업 착수 | W·autonomy; 실제 소비 계약·현재 구현 경계 대조 |

역사 기록을 삭제하거나 모두 활성으로 다시 쓰는 것이 신선도 관리의 목표는 아니다.
현재 결정에 쓰는 사실의 소유자와 유효 범위를 찾을 수 있고, 필요한 부분을 다시 검토할 수
있으면 된다. `REVIEW`의 정정·재분류가 필요할 때는 본문 배너·색인·이 행을 같은 작업에서
맞추며, 전역 구현 큐의 변경은 전역 작업흐름에서 별도로 결정한다.

## 6. 한 번의 갱신을 마치는 방법

1. 현재 변경이 영향을 주는 사실 소유 문서를 고르고 실제 본문·코드·근거를 대조한다.
2. 확인한 주장, 확인하지 않은 범위, 실행/외부 근거의 날짜를 분리해 적는다.
3. 해당 행의 내용 검토일·범위와 trigger·담당 후속을 갱신한다. 역할 변경은 배너와 색인도 맞춘다.
4. 중복 수치·결론을 다른 문서에 늘리지 않고 소유 문서로 연결한다. 링크와 변경 범위를 확인한다.

구조 점검은 `py -3 -B -X utf8 tools/check_docs.py`로 수행한다. 자동 검사로 내용의 신선도나 실행 판정을 갱신하지 않는다. 새 실증이 없는 변경은 검토한 근거와 남은 범위를 적고 마친다.
