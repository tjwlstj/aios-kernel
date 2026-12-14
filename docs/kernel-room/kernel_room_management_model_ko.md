# AIOS Kernel Room 관리 모델

문서 상태: 정본
전체 토폴로지 성숙도: `PARTIAL` (aggregate substrate, K1 hierarchy, bounded native K2-a oracle `CURRENT`; K2 lifecycle/reconcile `PARTIAL`)
작성일: 2026-08-10
2026-12-12에 관리 단계와 체시의 방·가상 워커의 식별자 경계를 대조했다.
적용 범위: `docs/kernel-room/`의 용어, 성숙도, 구현 순서

현재 [CONSOLE_RUNTIME 수명 관리](../os/aios_service_lifecycle_guide_ko.md)는
SUPPORTING/PARTIAL 실행 기반이다. 서비스 source UUID/generation은 canonical Cell/Node
ID 또는 binding generation이 아니며 Node 101의 SLM MAIN source로 사용할 수 없다.
별도 MAIN AI_SERVICE producer와 hosted authority의 명시적 발견·결속·재결속은
`DIRECT/PARTIAL`로 구현됐다. 실제 모델 실행과 source·binding 검증 결과는
[MAIN 서비스 가이드](../os/aios_agent_binding_guide_ko.md)를 따른다. authority namespace와
instance를 포함한 hosted Cell/Node identity를 소유하며 native K1의 동일 인스턴스로
취급하지 않는다. 기존 hosted Cell 1의 `cell status/activate/deactivate`는 관리 활성
상태와 세대를 다루는 `PARTIAL` 구현이며 `cell-01`은 보존된 CLI v0.5 소스로 로컬 Linux·실제 모델 검증을 통과했다.
[Cell 수명 가이드](../os/aios_cell_lifecycle_guide_ko.md)가 계약과 실행 증거를 소유한다.
비활성화는 MAIN/backend 중지가 아니며 재활성화 뒤 명시적 발견·재결속이 필요하다.
전체 H2/H3·다중 Cell/native Cell lifecycle·자원 소유권·principal은 후속이다.
CLI v0.6에서 `backend status/start/stop/restart`를 도입했고 v0.7에서 동일 CLI가 보유한 핸들로
`recover`를 지원했다. [현재 Console 0.10.0](../../hosted/linux/aios_console/__init__.py)에서도
[이 명령들](../../hosted/linux/aios_console/shell.py)과 MAIN 실제 요청 대상의 실행 결속은
`DIRECT/PARTIAL`이다. `backend-02`에서 로컬 Linux·실제 모델·교체 후 요청 거부·명시적
복구·자원 관측·인터넷·정상 종료와 당시 소스 독립 재검증을 통과했으며
[backend 수명 가이드](../os/aios_backend_lifecycle_guide_ko.md)가 계약과 증거를 소유한다.
`backend-02`는 보존된 소스의 증거이며 이후 변경된 현재 소스의 실행 검증을 대신하지 않는다.
backend 교체는 MAIN source의 readiness·generation과 결속 신뢰에 반영하며, Linux 프로세스
식별자를 canonical Cell/Node identity로 승격하지 않는다.

## 문서 권위

이 문서는 AIOS `Kernel Room`의 관리 의미, 불변식과 분야별 구현 의존 순서를 정하는 정본이다.
같은 디렉터리의 문서가 이 문서와 충돌하면 이 문서를 우선한다.
제품 목적과 사용자·AI 상호작용의 성공 기준은
[제품 방향 정본](../meta/aios_product_direction_ko.md)이, 전역 다음 작업은
[성숙도 작업흐름](../meta/minimal_io_and_maturity_workflow_ko.md#agent-consumer-next)이 소유한다.
관리 계층의 확장 순서를 모든 제품 작업의 우선순위로 해석하지 않는다.

현재 코드의 read-only room snapshot과 Axis Gate descriptor는 보존해야 할
기반이지만, 그 둘만으로 Kernel Room의 관리 모델이 구현됐다고 보지 않는다.

## 한 줄 정의

`Kernel Room`은 `Room -> Cell -> Node -> NodeBit` 계층의 식별자, 관계, 상태,
유효성, 세대를 일관된 관리 뷰로 묶는 AIOS의 운영 핵이다.

```text
Kernel Room
└─ Cell
   ├─ lifecycle / health / budget / pressure / generation
   └─ Node
      ├─ execution or resource identity
      └─ NodeBit
         └─ fine-grained state / capability / eligibility / validity

Axis Gate : 위 상태를 바꾸려는 요청의 전이·보안 경계
Orbit     : 위 상태로부터 계산할 수 있는 배치·거리 관점
```

여기서 `관리`는 곧바로 스케줄링, 할당, 권한 변경을 수행한다는 뜻이 아니다.
첫 단계의 관리는 안정된 ID와 관계를 등록하고, 읽기 전용 상태를 같은 세대의
계층으로 조회할 수 있게 한다는 뜻이다.

이 관리 뷰는 AI가 자신의 작업 공간, 현재 대상과 상태, 사용할 수 있는 행동과 실패
이유를 구조적으로 파악하는 기반이다. 공간 인지는 실행 환경을 이해하고 행동에
사용한다는 제품 의미이며 의식의 주장이 아니다. 로컬 자원 효율과 사용자와의 지속
상호작용은 함께 추구하는 제품 결과다. 관리 record가 존재한다는 사실만으로 에이전트가
그 record를 소비하거나 사용자의 중단·복구 요청을 처리했다고 판정하지 않는다.
현재 MAIN의 제한된 환경 문맥 전달과 v0.10 Task는 `PARTIAL`이다. 이전 대화나
사용자 선택 workspace의 자동 문맥은 없다. [환경 문맥 가이드](../os/aios_space_context_guide_ko.md)가
보존된 v0.8 실제 소비 재생, v0.10 fixture와 한정 실제 모델 Task PASS를 구분한다.
각 실행은 관측 문맥의 출처·시점·유효성·범위와 소비자/모델, 답변/행동을 함께 증명한다. 상태 출력이나 CPU·RSS 관측만으로 공간 인지 또는 효율 개선을 판정하지 않는다.

## 관리 권위와 원본 상태

Kernel Room이 정본으로 소유해야 하는 것은 다음과 같다.

- Cell, Node, NodeBit의 타입이 구분된 ID namespace
- Room-to-Cell, Cell-to-Node, Node-to-NodeBit 관계
- record의 schema, size, generation, validity 규칙
- 중복, orphan, stale generation을 거부하는 관리 불변식
- 각 상태가 어느 subsystem에서 왔는지 나타내는 source binding

Kernel Room이 곧바로 소유하지 않는 것은 다음과 같다.

- Memory Fabric, scheduler, driver, SLM 내부의 mutable 배열과 lock
- allocator나 scheduler의 실제 적용 정책
- 자연어 plan 해석
- 디바이스 직접 제어

원본 상태는 기존 subsystem이 계속 소유한다. Kernel Room은 public read API나
명시적인 adapter를 통해 그 상태를 관리 record로 투영한다. 내부 배열을 몰래
공유하거나 숫자 ID가 같다는 이유로 서로 다른 namespace를 같은 Node로 보지 않는다.

Linux-hosted userspace service는 의도된 기본 delivery 방향이지만 Kernel Room
계층에서는 external source adapter다. Linux PID/cgroup/pidfd/PSI/namespace도 같은
external source 규칙을 따른다. H0 upstream resource manifest와 guard의 `CURRENT`는
K2 binding이나 hosted runtime 성숙도를 승격시키지 않는다. Linux 기준선과
`source_only`·`code_import=0` 경계는
[Linux-hosted substrate 정책](../os/linux_hosted_substrate_and_resource_policy_ko.md)을
따른다.

## 핵심 단위

### Room

전체 관리 계층의 root다. Room은 schema와 generation, Cell 집합, 전체 유효성 및
집계 상태를 제공한다. 현재 `kernel_room_snapshot_t`는 여러 subsystem의 수를 모으는
aggregate snapshot이며, 이 관리 계층 전체와 동일하지 않다.

### Cell

상태와 자원 책임을 묶는 최소 관리 범위다. Cell은 단순 task나 memory domain의
별칭이 아니다. 첫 관리 record는 최소한 아래 의미를 구분할 수 있어야 한다.

- stable `cell_id`와 cell kind
- lifecycle / health / risk state와 각각의 validity
- resource budget / usage source reference
- pressure source reference
- generation과 last-observed time
- bound Node 수와 capacity

Memory Fabric domain, process, ring, service는 Cell의 source 또는 binding 대상이 될 수
있지만, 그중 하나가 자동으로 Cell 그 자체가 되지는 않는다.

### Node

Cell 안에서 주소를 가질 수 있는 실행 또는 자원 단위다. agent, planner, worker,
device service, pipeline owner 같은 기존 개념은 Node source 후보다.

관리 대상으로 승격된 Node는 정확히 하나의 active Cell에 결속되어야 한다. 아직
결속할 수 없는 기존 항목은 `UNBOUND` source로 관측할 수 있지만, bound Node 수에
포함하거나 배치·적용 대상으로 사용하지 않는다.

`agent_tree_node_t`, runtime `nodebit_entry_t`, `slm_nodebit_t`, pipeline owner와 process
PID는 현재 서로 다른 namespace다. 명시적인 binding 없이 숫자 값만 비교하지 않는다.

### NodeBit

Node에 속한 가장 작은 관리 상태 단위다. NodeBit은 하나의 의미가 섞인 임의 bitmap이
아니라, 최소한 아래 class를 구분하는 typed view여야 한다.

- state: present, ready, active, degraded 같은 현재 상태
- capability: 허용 가능한 동작 범위
- eligibility: health, affinity, budget 등 현재 후보 가능성
- risk / mediation: 위험도와 중재 필요성
- validity: 어떤 bit가 실제 source에 의해 뒷받침되는지

pressure score와 gate eligibility는 계속 별도 축으로 둔다. 현재 runtime NodeBit과 SLM
NodeBit은 각각 유효한 subsystem 표면이지만, Kernel Room 관리 NodeBit의 동일 원본으로
간주하지 않는다. 후속 binding과 generation 계약을 통해 adapter로 연결한다.
화면의 공간·아이콘·도구 목록을 NodeBit 자체로 정의하지 않는다. UI나 에이전트가
표시하는 가능한 행동은 source validity와 현재 지원 범위를 반영해야 하며,
capability 표시는 principal·ownership·authorize 증거를 대신하지 않는다.

### Axis Gate

Axis Gate는 Kernel Room의 정체성이 아니라 후속 전이·보안 경계다.

현재 9개 descriptor의 syscall range와 risk 정보는 `CURRENT`인 분류 메타데이터다.
dispatcher가 이를 호출마다 강제하지 않으므로 per-syscall enforcement는 `PLANNED`다.
후속 Axis Gate는 Cell 상태와 NodeBit을 소비할 수 있지만, Cell/Node identity를 대신
정의해서는 안 된다.

따라서 다음 순서를 금지한다.

```text
gate enforcement -> 나중에 principal / Cell / Node 의미를 끼워 맞춤
```

먼저 관리 대상과 관계를 고정하고, 그 뒤에 누가 어떤 상태 전이를 요청할 수 있는지
정의한다.

### Orbit

Orbit는 권한, 위험, 지연, 자원 거리로부터 계산되는 배치 관점이다. 명시적인 runtime,
ABI, verifier가 없으므로 현재 상태는 `RESEARCH`다. Cell/Node 모델의 필수 저장 단위로
두거나 scheduler의 다른 이름으로 사용하지 않는다.
사용자와 AI가 공유하는 작업 공간을 설계한다는 이유만으로 Orbit runtime을 요구하거나
화면의 거리·위치를 Orbit 또는 canonical Cell/Node identity로 채택하지 않는다.

## 현재 구현과 성숙도

### 관리 계층과 사용자가 보는 방의 관계

2026-11-26 「Kernel Room 워커 인계서」의 여섯 역할별 Cell, Seed, Identity Fence와
Residency Snapshot은 설계 제안이다. 여기서 말하는 이름·이유·출처·다음 작업의 복원은
[체시의 방](chesi_os_ko.md)에서 일부 구현했다. 각 경로에서 실제로 이어지는 범위는 다음과 같다.

| 식별자 또는 기록 | 유효한 범위 | 관리 계층에 연결할 때 확인할 점 |
|---|---|---|
| [네이티브 체시 턴](../../kernel/core/chesi_room.c) | K1/K2-a 결속을 확인한 한 부팅 안의 질문 번호 | 카트리지의 승인 기록은 내보낸 버전의 읽기 전용 사본이다. 현재 소유자의 권한은 원본 저장소에서 판단한다. |
| [소유자 저장소](../../hosted/linux/aios_room/store.py)의 Room·페르소나 UUID와 revision | 호스트 또는 해당 VM 디스크의 승인 이력 | 이름·작업 문구를 다시 읽어도 MAIN UUID Task, 결속 세대, backend 핸들은 복원되지 않는다. |
| [가상 워커](../tools/testkit_guide_ko.md)의 등록·부팅·작업 배정 기록 | 해당 워커 시험과 개별 배정 | 물리 호스트, VM, 워커를 Cell·Node에 연결하려면 별도 source adapter와 유효한 결속이 필요하다. |

위 소비·저장·배정 경로는 관리축에서 `SUPPORTING`이다. 소유자 승인 규칙을 다룬
[Lean 명세](../../tools/research/formal/room/IdentityGate.lean)의 범위는 방 안의 상태 전이다.
K5의 principal 식별, 다중 소유자 격리, 외부 서비스 반출 통제는 별도 과제다.

자율 모드의 네이티브 코드 점검은 실행 중인 방의 결속과 상태를 확인한다. 방의 재시작을 넘는 작업 큐, 소유자 수정·철회 처리, 로컬 모델의 전략별 적중 수는 호스트가 관리한다. 이 기능의 Kernel Room 관계는 `SUPPORTING`이다.

### 구현별 판정

| 대상 | 상태 | 정확한 경계 |
|---|---|---|
| `kernel_room_snapshot_read()`와 `[ROOM] snapshot`/`[ROOM] gates` | `CURRENT` | aggregate read-only 관측과 정적 gate 요약 |
| 9개 Axis Gate descriptor | `CURRENT` | syscall range 분류 메타데이터만 해당 |
| Kernel Room 전체 토폴로지 | `PARTIAL` | aggregate substrate, K1 bootstrap hierarchy, native K2-a 결속과 별도 hosted MAIN/Cell 1 관리 전이가 있음. 전체 lifecycle/reconcile/ownership은 후속 |
| Memory Fabric domain/window | `CURRENT` subsystem, `SCAFFOLD` adapter | Cell source 후보일 뿐 Cell identity가 아님 |
| SLM agent tree | `CURRENT` subsystem, bounded K2-a source `CURRENT` | exact-one active/persistent MAIN을 producer-owned boot-local instance/generation으로 복사 조회 |
| runtime NodeBit | `CURRENT` subsystem, `SCAFFOLD` adapter | capability table과 per-node 통계, pipeline gate 범위 |
| SLM NodeBit catalog | `CURRENT` subsystem, `SCAFFOLD` adapter | API/tool/device action policy view, 별도 namespace |
| K1 management hierarchy registry v0 | `CURRENT` | schema 1/1024B producer, exact host 계약, strict QEMU/shell 검증 완료 |
| K2-a native `AI_SERVICE` source binding oracle | `CURRENT` | 별도 schema 1/256B snapshot이 Node 101을 SLM MAIN source에 결속; exact boot/summary/`state binding` 검증 |
| K2 전체 source lifecycle / reconciliation | `PARTIAL` | native K2-a는 boot-local immutable 결속만 제공. 별도 hosted MAIN은 명시적 발견/재결속을 제공하지만 전체 source coverage·host reboot reconciliation은 후속 |
| H1 OS-neutral lifecycle trace/replay | `CURRENT` | H1-a/b/c contract·12 fixtures·artifact/parity가 동일 run·exact SHA의 원격 Linux/Windows/parity 및 세 artifact 검증을 통과; live producer는 없음 |
| Linux-hosted source adapter | `PARTIAL` | 별도 MAIN의 실제 모델·producer lifecycle·명시적 발견/결속/재결속 로컬 증거가 있음. 전체 H2/H3 acceptance는 `PLANNED`; MAIN 가이드가 증거를 소유 |
| hosted Cell 1 관리 수명 | `PARTIAL` | `cell status/activate/deactivate`가 관리 활성 상태·세대와 결속 신뢰를 다룸. MAIN source/process 수명은 별도이며 cell-01은 보존된 CLI v0.5 소스로 검증; Cell 수명 가이드 참조 |
| hosted MAIN/backend 자원 관측 | `PARTIAL` | 명시적 관계 아래 각각의 CPU/RSS를 관측. system PSI는 unattributed, ownership은 false이며 resource action은 `UNSUPPORTED` |
| hosted backend 수명·MAIN 실행 결속 | `PARTIAL` | v0.6의 명시적 supervisor/자식 수명·요청 대상 검증과 v0.7의 동일 CLI 보유 pidfd 복구. backend-02는 당시 v0.6 증거이며 후속 실제 실행·독립 재생은 backend 수명 가이드 참조; CLI 소실·재부팅 뒤 복구는 후속 |
| 에이전트가 소비하는 작업 공간·행동·결과 흐름 | `PARTIAL` | 제한된 환경 문맥 전달과 UUID Task 접수·조회·결과·동일 소유 backend 취소 기능. 보존된 실제 문맥 소비·Task fixture와 한정 실제 모델 Task PASS는 별도 증거이며 이미지는 미완료 |
| K3 legacy management NodeBit projection | `PLANNED` | runtime/SLM source adapter와 generation binding 없음 |
| K4 per-Cell/per-Node pressure와 resource attribution | `PLANNED` | pressure는 system-to-plane, resource owner는 unattributed. 귀속 후에도 관측만 수행 |
| K5 principal·ownership·Axis Gate authorize/enforcement | `PLANNED` | 검증된 관리 identity, 결속, 세대, 대상 소유권과 rollback 계약 필요 |
| Orbit runtime, 분산 Cell/Node mesh | `RESEARCH` | 선택적 미래 연구이며 현재 구현 약속이 아님 |

`CURRENT subsystem, SCAFFOLD adapter`는 그 subsystem의 구현을 낮춰 말하는 표현이
아니다. 그 기능은 현재 동작하지만 Kernel Room 계층에 연결하는 adapter 역할은 아직
준비 재료라는 뜻이다.

## 관리 불변식

첫 registry부터 아래를 지킨다.

1. public schema와 numeric ID는 타입별로 분리하고 기존 값은 재사용하지 않는다.
2. 서로 다른 namespace의 ID가 우연히 같아도 같은 Node로 간주하지 않는다.
3. managed Node는 정확히 하나의 active Cell에 결속된다.
4. NodeBit은 존재하는 managed Node와 명시적인 class/validity를 가져야 한다.
5. duplicate ID, orphan binding, unknown source, overflow, stale generation은 성공으로
   축약하지 않는다.
6. snapshot은 `schema_version`, `struct_size`, `generation`, source/validity 정보를
   가져야 하며 확장 필드는 versioning한다.
7. `observation_only=1`과 `management_only=1`인 동안 scheduler, allocator, quota,
   migration, capability, policy를 변경하지 않는다.
8. pressure ranking과 eligibility bitmap은 별도 축으로 유지한다.
9. cross-subsystem snapshot이 원자적이지 않다면 best-effort라고 명시한다. SMP나
   concurrent writer 전에 generation/seqlock 등 실제 일관성 계약을 별도로 증명한다.

## K1 구현 조각

첫 수직 조각은 `management_only read-only hierarchy registry v0`로 구현됐다.

이 조각은 Cell 표만 만든 뒤 나머지 계층을 미래로 미루는 단계가 아니다. v0는
`Cell 1개`, 그 Cell에 결속된 `managed Node 1개`, 그 Node를 부모로 가리키는 typed
`NodeBit 2개`를 한 1024B snapshot 안에 함께 둔다. capacity는 각각 2/4/8이다. 이후 단계는 이
최소 hierarchy를 새로 완성하는 단계가 아니라 실제 subsystem source와 상태를 더 넓게
연결하는 단계다.

포함할 것:

- bounded Room / Cell / Node / NodeBit record capacity
- typed ID와 source kind/source ID
- boot-seeded Cell ID 1, exact-one binding을 가진 managed Node ID 101,
  parent-bound typed NodeBit ID 1001/1002
- schema/size/generation/validity
- read-only snapshot
- duplicate/orphan/unknown/stale/overflow와 non-zero unused tail negative selftest
- boot marker, structured summary, `state room` mirror

포함하지 않을 것:

- per-syscall Axis Gate enforcement
- NodeBit capability 변경
- scheduler migration 또는 budget apply
- allocator reserve/release/throttle
- process principal 또는 distributed Node mesh
- Orbit scheduling

exact 부트 증거는 아래처럼 producer와 Python/PowerShell verifier에 함께 고정한다.

```text
[ROOM] management hierarchy selftest PASS schema=1 struct_size=1024 generation=1 cells=1 nodes=1 bound_nodes=1 nodebits=2 bound_nodebits=2 source_valid=1 generation_valid=1 duplicate_rejected=1 orphan_rejected=1 unknown_rejected=1 stale_rejected=1 overflow_rejected=1 tail_rejected=1 observation_only=1 management_only=1
```

정상 marker만 확인하지 않는다. host verifier는 missing, duplicate, truncation,
unexpected extension, orphan, stale generation, capacity overflow, non-zero unused tail을
fail-closed로 거부해야 한다. 기존 `[ROOM] snapshot`과 `[ROOM] gates`는 호환성을 위해
그대로 유지한다.

## K2-a bounded native semantic oracle

첫 K2 조각은 K1 ABI를 확장하지 않고 별도 계약으로 구현됐다.

- SLM producer는 계산된 agent tree에서 `node_id=1`, role/model `MAIN`,
  active/persistent인 source를 exact-one으로 선택한다.
- source는 64B copied snapshot에서 typed namespace, semantic kind `AI_SERVICE`,
  role, lifecycle, boot-local `source_instance=1`, 전용 `source_generation=1`을
  소유한다. `policy_generation`, timestamp, PID를 재사용하지 않는다.
- Kernel Room은 schema 1/256B, capacity 2의 별도 binding snapshot에서 canonical
  Node 101과 parent Cell 1의 generation, source identity/generation, kind/role
  일치를 고정한다.
- public reject reason ID는 append-only이며 init-order, missing, schema/malformed,
  overflow, duplicate, orphan, namespace/kind/role/instance, zero generation,
  rollback, stale, non-zero tail을 구분한다.
- boot marker와 structured `kernel_room_binding`, `state binding`은 exact-one
  full-row로 검증하며 순서는 `entry-AC < K1 management < K2 binding < aggregate ROOM`이다.

```text
[ROOM] source binding selftest PASS schema=1 struct_size=256 binding_generation=1 bindings=1 capacity=2 canonical_namespace=2 canonical_id=101 canonical_kind=1 canonical_generation=1 parent_cell_id=1 parent_generation=1 source_namespace=1 source_id=1 source_instance=1 source_generation=1 source_kind=1 source_role=1 kind_match=1 role_match=1 producer_owned=1 copied_read=1 missing_rejected=1 duplicate_rejected=1 orphan_rejected=1 namespace_rejected=1 kind_rejected=1 role_rejected=1 instance_rejected=1 zero_generation_rejected=1 generation_rollback_rejected=1 stale_rejected=1 init_order_rejected=1 schema_rejected=1 overflow_rejected=1 tail_rejected=1 source_valid=1 generation_valid=1 binding_valid=1 observation_only=1 management_only=1
```

이 oracle은 한 부팅 안의 immutable 결속만 증명한다. source refresh,
exit/recreate, explicit rebind, lease, cross-reboot uniqueness, Linux service,
resource attribution, authorize/apply는 증명하지 않으므로 K2 전체는 `PARTIAL`이다.

## 관리 분야의 의존 순서

아래는 관리 기능 사이의 의존 관계와 완료 이력이다. 현재 전역 다음 작업은
[실제 에이전트 소비 흐름](../meta/minimal_io_and_maturity_workflow_ko.md#agent-consumer-next)이며
이 목록의 미완료 항목 전체를 먼저 끝내야 하는 것은 아니다. 제품 상호작용을 개선하는
작업이 관리축에서 `SUPPORTING`이어도 제품 결과의 우선순위에서 배제하지 않는다.

1. 관리 정본과 namespace 대응표 고정 — 완료
2. management-only read-only hierarchy registry v0 — `CURRENT` (2026-08-11)
3. bounded native K2-a semantic oracle — `CURRENT` (2026-08-15)
4. H1 OS-neutral lifecycle trace/replay와 stable reason fixture — `CURRENT` (2026-09-03)
5. Linux-hosted observe-only source adapter와 explicit reconcile — bounded MAIN·Cell 1·backend `PARTIAL`, 전체 coverage 후속
6. legacy NodeBit typed projection과 source generation 결속
7. per-Cell/per-Node pressure·resource attribution 관측
8. principal과 상태 전이 계약
9. Axis Gate authorize/enforcement와 rollback proof
10. 선택적 Orbit 연구

2단계의 완료 조건은 앞서 정의한 최소 Cell/Node/NodeBit 전체 hierarchy proof다.
3~5단계는 Cell-only, Node-only, NodeBit-only 구현 순서가 아니라 v0에 이미 존재하는
관계와 typed view를 실제 source에 연결하고 coverage를 확대하는 순서다.

K2 semantic field/reject 의미는 substrate-neutral을 목표로 한다. 현재 native producer의
`CURRENT` 증거는 Node 101 `AI_SERVICE`를 SLM agent-tree MAIN에 묶은 K2-a oracle뿐이며,
OS-neutral lifecycle trace 계약은 H1 verifier/fixture와 exact-SHA 원격 cross-OS acceptance로
고정됐다. 근거는 [H1 원격 acceptance 증거 (§13.2)](../os/h1_binding_trace_replay_workplan_ko.md#132-2026-09-03-원격-acceptance-완료)를
따른다. H1 자체는 host-only trace/replay 증거이며, 별도 Linux userspace MAIN의
producer-owned service instance/generation과 hosted authority binding은 `PARTIAL`로
구현·검증됐다. [MAIN 가이드](../os/aios_agent_binding_guide_ko.md)가 그 실행 증거를 소유한다.
H2-a의 초기화·하드웨어 inventory 실행체는 `PARTIAL`이다.
inventory 결과는 `UNBOUND`/`source_only`로 남고 K2나 전체 topology를
승격하지 않는다. [유저스페이스 작업 가이드](../os/aios_userspace_boot_hardware_guide_ko.md)를 따른다.
이 실행 환경의 고유 CLI·사용자 요청 DNS/HTTP(S)도 `SUPPORTING/PARTIAL`이다.
인터넷 I/O 성공과 canonical service binding을 구분하며
[CLI·인터넷 가이드](../os/aios_cli_internet_guide_ko.md)에 운영·검증 범위를 기록한다.
native oracle은 전용 producer-owned instance/generation과 copied read API를 사용한다.
기존 `policy_generation`, timestamp, Memory Fabric domain ID,
process PID/run generation, Linux PID/pidfd/cgroup/PSI를 편의상 generation이나
canonical identity로 대신 쓰지 않는다. hosted adapter도 K1 1024B immutable
snapshot과 분리된 같은 semantic field/reason 계약을 소비해야 하며
missing, duplicate, role mismatch, orphan, zero/regressed/stale generation,
init-order failure를 거부한다.

커널 실행 기반, storage, userspace 작업은 이 모델을 지탱하는 substrate 축으로 계속
발전할 수 있다. 다만 그 축의 완료 수가 Kernel Room 관리 모델의 성숙도를 대신하지
않는다.

## 비목표

- Kernel Room을 모든 subsystem의 mutable god object로 만드는 것
- gate descriptor를 Cell/Node identity처럼 취급하는 것
- 현재 aggregate count를 hierarchy proof로 해석하는 것
- NodeBit lookup 하나를 전체 정책 강제로 과장하는 것
- 구현 없는 Orbit 용어에 맞춰 scheduler를 재작성하는 것
- 정상 부트 marker만으로 control/apply가 안전하다고 주장하는 것
