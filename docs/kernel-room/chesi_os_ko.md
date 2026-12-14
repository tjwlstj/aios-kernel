# 체시의 방을 부팅하고 이어 쓰기

체시의 방은 모델을 교체해도 사용자가 승인한 이름·이유·출처·다음 작업과 방·페르소나 식별자를 보존한다. **어느 저장소를 다시 여는지**에 따라 이어지는 내용이 달라진다.

| 원하는 동작 | 실행 경로 | 다음 부팅에 남는 것 |
|---|---|---|
| Linux-hosted 기본 콘솔 확인 | `OPEN_AIOS_VM.cmd` | 기본 시험은 RAM에서 실행한다. 개인 방 디스크와 모델은 연결하지 않는다. |
| 게스트에서 제안·승인·조회 | `OPEN_AIOS_ROOM_VM.cmd` | 같은 전용 디스크를 다시 열면 승인된 버전을 읽는다. |
| 로컬 모델과 대화·작업 순환 | [OPEN_CHESI.cmd](../../OPEN_CHESI.cmd) · [OPEN_CHESI_CYCLE.cmd](../../OPEN_CHESI_CYCLE.cmd) | 호스트 저장소가 방과 작업 기록을 유지한다. QEMU의 자체 x86_64 커널은 현재 결속을 확인하고 한 번에 한 질문을 맡는다. |
| 내보낸 기록을 모델 없이 조회 | 네이티브 `chesi recall` | 부팅 시 전달한 보관 사본만 보인다. 이후 수정과 철회는 자동으로 전달되지 않는다. |

호스트와 게스트의 저장소는 자동 동기화되지 않는다. 승인한 다음 작업은 사용자가 확정한 문구다. 실행 중인 MAIN UUID Task의 결과 확인과 취소에는 [별도 운용 계약](../autonomy/agent_operating_contract_ko.md)이 적용된다.

게스트의 `chesi cancel`은 승인 대기 중인 제안을 버린다. 이미 승인된 다음 일의 철회는 [저장소](../../hosted/linux/aios_room/store.py)의 `RoomStore.revoke`가 지원한다. 현재 게스트 콘솔에는 이를 호출하는 명령이 없다. 게스트 세션 기록이나 별도 보관 사본에는 과거 값이 남을 수 있다.

## 이 PC에서 열기

2026-12-12에 검토한 개발 작업본에는 VM 실행기 두 개와 아래 정리 주기 실험 도구가 있다. 이 파일들은 당시 Git 커밋 `8916bf8`에 포함되지 않았다. 해당 작업본의 파일과 별도 부팅 매체가 있는지 먼저 확인한다.

Linux 게스트 안에 승인 기록을 두려면 `OPEN_AIOS_ROOM_VM.cmd`를 연다. 이 콘솔의 `chesi remember`와 `chesi task`는 제안을 만들고, `chesi approve`는 표시된 값과 출처를 같은 방의 새 버전에 저장한다. VM을 다시 부팅한 뒤 `chesi recall`로 승인된 이름과 다음 작업을 확인할 수 있다. 게스트는 전용 ext4 디스크에 저장한 SQLite 기록을 읽는다. 모델 대화와 활동·휴식 실험의 실행기는 아래에 있다. [가상 디스크와 재부팅 재현 절차](../../tools/testkit/README.md#껐다-켜도-이어지는-체시의-방)

2026-12-10 첫 QEMU 강제 종료 시험에서 승인 직후의 버전 2가 복구되지 않았다. [저장소](../../hosted/linux/aios_room/store.py)의 동기화·저널 복구를 수정한 뒤 두 합성 방에서 승인한 이름과 작업은 버전 2로 복원됐고 닫기 직전에 제안만 한 변경은 사라졌다. 이전 이미지에서 이미 손실된 승인은 소급 복원되지 않는다. 실제 실패 디스크의 사본을 새 이미지로 열었을 때는 SQLite가 복구한 마지막 버전인 1과 당시의 이름을 돌려줬다. 실제 장비의 전원 차단 내구성은 미검증이다. [강제 종료 시험과 적용 범위](../tools/testkit_guide_ko.md#게스트-방-디스크의-두-번-부팅)

교정지 복습과 자유시간의 기록은 [체시의 일주일 수업](chesi_school_ko.md)에 정리했다.

Windows에서는 저장소 최상단의 [OPEN_CHESI.cmd](../../OPEN_CHESI.cmd)를 실행한다. 처음 한 번 이름, 이유, 출처와 선택할 다음 작업을 입력한다. 화면에 표시된 내용을 확인하고 `저장`을 입력하면 개인 방이 생긴다. 다음 실행에서는 같은 방이 열린다. 대화 중 `/기억`은 승인된 원문, `/작업`과 `/이름`은 소유자 수정, `/철회`는 항목 철회, `/종료`는 종료다. 모델이 생성한 답에는 수정 명령을 실행하는 경로가 없다.

실행에는 Python 3.11 이상, x86_64 QEMU, 빌드된 `kernel/build/aios-kernel.iso`, 로컬 Ollama 모델이 필요하다. 이 개발 PC는 사용자별 실행 설정에서 보유한 Qwen3 1.7B와 전용 루프백 서버를 선택한다. 다른 PC에서 이미 실행 중인 Ollama와 연결하는 예는 다음과 같다. 실제 설치된 모델 태그를 사용한다.

```powershell
.\OPEN_CHESI.cmd --existing-port 11434 --model qwen3:1.7b
```

## 혼자 일하는 동안

Windows에서 [OPEN_CHESI_AUTO.cmd](../../OPEN_CHESI_AUTO.cmd)를 열면 체시가 현재 방을 확인하고 할 일을 처리한 뒤 일지를 보여 준다. 첫 실행에는 소유자가 방의 내용을 승인한다. 대화 중에는 `/자율`로 같은 작업을 시작하고 `/일지`로 결과를 다시 읽을 수 있다.

| 체시가 스스로 맡는 일 | 사용자가 받는 결과 |
|---|---|
| 커널 점검 | 네이티브 커널이 타이머를 따라 자기 실행 코드 전체를 두 번 나눠 읽는다. 두 CRC32가 일치하면 읽은 바이트 수와 결과를 남긴다. 각 조각의 처리 시간을 재서 다음 조각 크기를 256~4,096바이트 사이에서 조정한다. 두 번 검증을 마친 값만 같은 부팅에서 재사용한다. |
| 기억 복원 시험 | 승인된 항목이 있으면 로컬 모델이 이름·이유·이름 출처·다음 작업·작업 출처를 답한다. 채점기는 각 칸의 값 또는 빈 상태를 현재 방과 대조한다. 첫 비교와 이후 누락이 생긴 경우 두 응답 방식을 모두 실행한다. 모델별 적중 수를 저장해 다음 작업의 첫 시도를 고른다. |
| 다음 작업 초안 | 승인된 작업이 있으면 모델이 구체적인 다음 행동 1~3개를 작성한다. 방은 그 초안을 승인된 작업과 출처, 해당 버전에 연결해 보관한다. 일지의 단계는 사용자가 읽을 제안이다. |

같은 버전에서 기본 작업은 종류마다 한 번만 생긴다. 큐는 SQLite에 남고 한 작업자가 한 번에 한 건을 맡는다. 처리 중 프로세스가 중단되면 임대 만료 뒤 남은 작업을 다시 맡을 수 있다. 물리적인 점검이나 추론은 재실행될 수 있고 결과와 점수는 한 번만 확정된다. 실패한 작업은 세 번까지 시도한다. 소유자가 방을 수정하거나 철회하면 이전 버전의 초안 본문을 지우고 진행 중인 결과의 확정을 막는다.

기본 실행은 할 일이 끝나면 종료한다. 할 일이 없거나 다른 실행기가 맡은 동안에는 새 커널이나 모델 서버를 띄우지 않는다. 다음 예로 10분 동안 방의 변경을 지켜볼 수 있다. `Ctrl+C`로 끝내거나 다른 창에서 진행 중인 작업 하나를 `work stop JOB_ID`로 취소한다. 실행기는 다음 커널 점검이나 추론을 시작하기 전에 권한을 다시 읽는다. 이미 모델에 보낸 요청은 반환 시 권한을 재확인한다. 강제 종료로 남은 임대의 기본 만료 시간은 15분이다.

```powershell
.\OPEN_CHESI.cmd --auto --watch-seconds 600 --max-jobs 12
py -3 -X utf8 hosted/linux/aios-console.py chesi work list
py -3 -X utf8 hosted/linux/aios-console.py chesi work add health
py -3 -X utf8 hosted/linux/aios-console.py chesi work show JOB_ID
```

**기억 복원은 모델별 응답 방식을 학습한다.** 기본 방식은 자유 JSON 응답을 요청하고, 다른 방식은 필드 설명과 응답 형식을 제공한다. 현재 승인된 항목의 유무에 따라 문자열 또는 null을 요구한다. 새 방은 모델 해시가 이번 훈련과 일치할 때 훈련에서 고른 방식으로 첫 시도를 시작하고 양쪽을 직접 측정한다. 다음부터는 그 방에서 얻은 점수가 우선한다. `/학습상태`는 선택 방식과 이 방의 실측 횟수를 보여 준다. `/학습`은 개인 방의 내용과 독립적인 합성 예제로 추가 연습한다. 점수에는 방식별 시도 횟수와 필드 적중 수가 담긴다.

고정 연습 6개 방에서 전략을 선택하고, 처음 보는 합성 방 8개에서 고정된 질문을 평가했다. 0.6B는 정확한 칸이 **29/40 → 39/40**, 1.7B는 **30/40 → 39/40**이었다. 두 모델 모두 비어 있어야 하는 10칸이 **2/10 → 10/10**으로 개선됐다. 실제 값이 있는 출처 12칸은 각각 **10/12 → 12/12**, **11/12 → 12/12**였다. 학습 전략은 두 모델 모두 다음 작업의 원문 한 건씩을 틀렸다. 이 수치는 이 복원 과제와 모델에 해당한다.

네이티브 셸에서도 `chesi auto start`, `chesi auto status`, `chesi auto evidence`, `chesi auto stop`을 쓸 수 있다. 소유한 ELF의 기준 CRC32가 있으면 `chesi auto start CRC32`에 부호 없는 10진수를 전달한다. 기본 점검의 일치는 두 관측 사이의 일관성을 뜻한다. 서명된 부팅 검증은 별도 범위다.

```powershell
py -3 -B hosted/linux/aios-console.py chesi native-check
py -3 -B tools/testkit/aios-testkit.py shell --strict --skip-build --chesi-auto
py -3 -B tools/hosted/verify_chesi_autonomy.py --model qwen3:1.7b --output build/chesi-worker-audit
py -3 -B tools/hosted/evaluate_room_learning.py --model qwen3:0.6b --train 6 --out build/chesi-learning-audit
```

## 활동과 휴식을 반복하며 작업 선택을 학습하기

이 개발 PC에서는 [OPEN_CHESI_CYCLE.cmd](../../OPEN_CHESI_CYCLE.cmd)를 열면 된다. 첫 실행에는 사용할 방을 승인한다. 기본값은 **두 회차, 회차마다 행동 두 번, 휴식 3초**다. 화면에서 어떤 일을 골랐는지, 몇 건을 요약했는지, 새 가중치를 채택했는지 확인할 수 있다. 실행 프로세스가 도중에 종료되면 같은 방에서 다시 열어 저장된 상태를 이어 쓴다.

| 단계 | 실제 동작 |
|---|---|
| 활동 | 로컬 Qwen3-0.6B가 가능한 작업 목록과 종류별 시도·성공 횟수를 입력받는다. `health`(커널 점검), `recall`(기억 복원), `brief`(작업 초안)의 점수를 계산한다. 소유자가 대기열에 요청한 일이 있으면 그중 허용된 종류를 우선한다. 실행기가 현재 방 버전과 가능한 목록을 다시 확인하고 한 건을 맡는다. |
| 결과 | `health`는 QEMU의 커널 점검을 사용한다. `recall`과 `brief`의 문장은 별도 로컬 Ollama 모델이 생성한다. 복원은 승인된 다섯 칸의 일치를 채점하고, 초안은 단계 수·형식과 승인 작업의 연결을 검사한다. |
| 휴식과 정리 | `--memory on`이면 정해진 시간 동안 작업 선택을 멈춘다. 직전 활동의 시도·성공·획득점·가능점을 종류별로 합산하고 해당 회차의 세부 사건을 지운다. 다음 회차의 Qwen은 누적 시도·성공 수를 읽는다. `--memory off`는 휴식과 요약을 건너뛰어 이 행동 이력을 쌓지 않는다. 방의 승인 기록과 작업 일지는 별도로 보관한다. |
| 후보 학습 | `--weights adaptive`는 휴식 뒤 실제 수행한 행동과 결과를 합성 연습에 더해 새 LoRA 어댑터를 만든다. 당시 가능한 작업 중 누적 시도 수가 가장 적었던 종류의 성공에는 양의 피드백을, 실패·부분 성공·더 자주 시도한 종류에는 음의 피드백을 준다. 선택지가 하나뿐인 구간은 훈련을 생략한다. |
| 다음 회차 | 고정 검증 96건에서 기존 가중치보다 총 정답 수가 증가하고, 세 작업 각각의 정답 수가 유지 또는 증가하고, 허용되지 않은 작업의 원점수 1위 횟수가 증가하지 않아야 한다. 실제 피드백의 경사와 체크포인트 해시를 확인한 뒤 현재 방 버전·회차·부모 어댑터가 일치하면 새 후보를 채택한다. 검증에서 떨어지면 기존 가중치로 이어 간다. |

**실행 예.** 준비된 이 PC에서 아래 첫 명령은 학습된 어댑터를 고정하고, 둘째 명령은 현재 방의 실행 상태를 읽는다. 첫 명령 끝에 `--max-actions 1`을 붙이면 행동 하나만 수행한다. 이후 동일한 설정으로 다시 실행해 남은 구간을 진행할 수 있다.

```powershell
.\OPEN_CHESI_CYCLE.cmd --weights fixed --memory on --rounds 2 --active-steps 1 --rest-seconds 3
py -3 -X utf8 hosted/linux/aios-console.py chesi work cycle-status
```

`--weights base`는 원본 모델을, `--weights fixed --adapter SHA256`는 지정한 어댑터를 유지한다. 이 둘은 `--memory on` 또는 `off`와 조합할 수 있다. `--weights adaptive`는 `--memory on`을 사용한다. 새 방의 첫 적응 실행은 지정한 `--adapter`가 있으면 그 파일에서, 생략하면 원본에서 시작한다. 같은 방의 직전 적응 실행이 끝나면 다음 자동 실행은 채택된 가중치를 이어 쓸 수 있다. `work cycle-stop --run-id UUID`는 해당 순환을 종료한다. 잠시 멈출 때는 `--max-actions`를 사용한다. 당시 모델 점수, 실제 선택과 학습 결과는 실행기의 JSONL 기록에서 대조할 수 있다.

**다른 PC에서 준비할 파일.** 위의 QEMU·ISO·Ollama에 더해 PyTorch, Transformers의 Qwen3 클래스, tokenizers, safetensors를 설치한 Python이 필요하다. 검증 환경은 Windows, RTX 5050 8GB, PyTorch 2.10.0+cu130, Transformers 5.5.0이었다. 행동 모델은 공식 고정 버전의 `model.safetensors`, `config.json`, `tokenizer.json`을 같은 로컬 폴더에 둔다. 모듈은 세 파일의 해시를 대조한다. 원본 가중치 SHA-256은 `f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b`다. [공식 모델 파일](https://huggingface.co/Qwen/Qwen3-0.6B/tree/c1899de289a04d12100db370d81485cdf75e47ca)

아래 PowerShell 예에서 첫 두 경로와 Ollama 태그를 해당 PC에 설치한 값으로 지정한다. 어댑터는 원본과 다른 디렉터리에 저장한다. `qualify`는 새 보고서 파일을 요구한다. `initial_selected`에서 검증을 통과한 어댑터의 해시를 읽는다.

```powershell
$policyPython = 'C:\chesi-ml\Scripts\python.exe'
$baseDir = 'D:\models\Qwen3-0.6B'
$adapterDir = Join-Path $PWD 'build\chesi-adapters'
$report = Join-Path $adapterDir 'first-qualification.json'
& $policyPython tools/hosted/train_chesi_weights.py qualify --base $baseDir --artifacts $adapterDir --report $report --device cuda
$adapter = (Get-Content $report -Raw | ConvertFrom-Json).initial_selected
if (-not $adapter) { throw '고정 검증을 통과한 후보가 없습니다.' }
.\OPEN_CHESI_CYCLE.cmd --weights fixed --memory on --policy-python $policyPython --policy-base $baseDir --policy-dir $adapterDir --adapter $adapter --existing-port 11434 --model qwen3:1.7b
```

반복 실행 때는 저장소의 로컬 설정 `build/chesi-cycle-local.json`에 `policy_python`, `policy_base`, `policy_dir`, `qualified_adapter`를 지정할 수 있다. 설치 환경이 바뀌면 이 경로를 갱신한다.

### 훈련으로 달라진 선택

합성 상태의 정답 기준은 가능한 작업 중 미시도 작업, 성공률이 낮은 작업, 시도 수가 적은 작업 순이다. 모두 같으면 커널 점검·기억 복원·초안 순으로 고른다. 가중치 훈련의 실제 방 입력은 작업 종류·숫자 집계·선택·평가 부호로 한정된다. Qwen3-0.6B의 마지막 어텐션 8개 층에서 쿼리와 값 투영에 rank 8 LoRA를 적용했다. 원본 모델 파일을 보존하고 매개변수 327,680개가 든 별도 어댑터를 학습했다. 합성 상태 2,626종을 5,760회 제시했고 480단계 뒤 텐서 32개 모두에서 값이 바뀌었다.

| 서로 다른 입력 96개에서의 측정 | Qwen 원본 | 채택한 어댑터 |
|---|---:|---:|
| 고정 검증에서 기준 작업 선택 | 33 | 94 |
| 별도 최종 시험에서 기준 작업 선택 | 37 | 95 |
| 최종 시험 중 허용되지 않은 작업을 세 작업 원점수 1위로 선택 | 11 | 0 |

첫 후보는 검증 총점이 80/96이었지만 기억 복원이 29건에서 27건으로 줄어 거부됐다. 두 번째 후보는 고정 검증을 통과한 뒤 최종 시험을 열었다. 학습·검증·최종 시험에 같은 상태는 없었다. 검증된 어댑터는 1,313,584바이트이며 SHA-256은 `6b21c8d3e9b318f94435f9f983f4eaa39de4acbf1fd9135c52b87d50b18738d0`다. 이 측정은 주어진 횟수와 성공률로 세 작업 중 하나를 고르는 능력을 다룬다. 대화 품질과 사용자 업무의 실제 완료는 별도 평가가 필요하다. [행동 모델](../../hosted/linux/aios_room/weight_model.py) · [학습과 시험 실행기](../../tools/hosted/train_chesi_weights.py) · [실행 중 후보 검증](../../hosted/linux/aios_room/cycles.py)

이 개발 PC의 `build/chesi-weight-adapters-v1/`에는 시험 입력을 미리 정한 `preseal-v2.json`, 채택 시점의 `qualification-v2.frozen.json`, 최종 시험의 정답·원본 선택·후보 선택 예시를 담은 `qualification-v2.json`, 데이터 중복과 파일 해시를 검사한 `stage2-audit.json`이 있다.

### 실제로 수행한 행동 비교

훈련에 쓰지 않은 합성 방 두 곳에서 행동 모델과 기억 정리를 각각 바꿔 같은 조건으로 비교했다. 각 조건은 실제 행동 세 번을 수행했다. 여덟 차례 실행에 총 16개 제품 프로세스를 사용했고, 관측기는 24건의 선택을 실행 결과와 대조했다. 학습 조건에서는 비교 내내 같은 어댑터를 고정했다.

| 행동 가중치와 기억 정리 | 승인된 다음 작업이 있는 방 | 승인된 다음 작업이 없는 방 |
|---|---|---|
| 원본 · 끔 | 복원 → 복원 → 복원 | 복원 → 복원 → 복원 |
| 원본 · 켬 | 복원 → 복원 → 복원 | 복원 → 복원 → 복원 |
| 학습 · 끔 | 점검 → 점검 → 점검 | 점검 → 점검 → 점검 |
| 학습 · 켬 | 점검 → 복원 → 초안 | 점검 → 복원 → 점검 |

이 두 방에서 원본 모델은 정리된 이력을 읽어도 같은 행동을 반복했다. 학습된 모델은 이력을 받자 방에서 가능한 다른 종류의 일을 골랐다. 실제 결과는 커널 코드 점검 9건, 기억 복원 14건(70칸 중 70칸 일치), 승인 작업의 다음 단계를 제안한 초안 1건이었다. 관측기는 휴식·요약을 12회 확인했다. 사용자가 그 제안을 실행했는지, 더 긴 순환에서 효율이 향상되는지는 이 비교의 측정 범위 밖이다. 이 PC의 `build/chesi-cycle-observation-final/timeline.csv`에는 행동 순서가, `result.json`과 `replay.json`에는 개별 판정과 재생 결과가 있다. [독립 관측기](../../tools/hosted/observe_chesi_cycles.py)

### 실제 작업 결과로 가중치를 갱신한 세 회차

새 합성 방을 원본 가중치와 빈 행동 이력으로 시작해 회차마다 두 번 일하도록 했다. 첫 프로세스는 기억을 두 번 복원하고 `quiet` 상태를 저장한 뒤 종료했다. 새 프로세스는 같은 실행 번호로 휴식을 이어받고, 정해진 시간이 지나자 두 사건을 요약한 뒤 첫 후보를 훈련했다. 다음 회차의 행동 두 번도 **직전 휴식까지 확정된 집계**를 본다. 현재 회차의 첫 행동 결과는 다음 휴식 때 합산하므로 같은 종류를 연달아 고를 수 있다.

| 회차 | 실제 완료한 작업 | 요약 전 → 후의 세부 사건 수 | 운영 중 고정 검증 정답 수(96건) | 적용 결정 |
|---|---|---:|---:|---|
| 1 | 기억 복원 2건, 각각 5/5 | 2 → 0 | 33 → 92 | 후보 채택 |
| 2 | 커널 점검 2건, 각각 2/2 | 2 → 0 | 92 → 91 | 기존 후보 유지 |
| 3 | 승인 작업의 초안 2건 | 2 → 0 | 92 → 95 | 후보 채택 |

회차마다 실제 작업 피드백 2건이 가중치 계산에 쓰였고, 세 회차 모두 피드백 경사가 0보다 컸다. 이 실행에서 받은 여섯 피드백은 모두 양수였다. 세 후보 각각의 어댑터 텐서 32개가 바뀌었다. 마지막 **95/96은 적응 실행 중의 고정 검증** 점수다. 앞에서 기록한 별도 최종 시험 **95/96은 합성 훈련으로 미리 동결했던 다른 어댑터**의 결과다. 이 PC에서 회차별 입력·경사 크기·부모 및 후보 파일 해시는 `build/chesi-adaptive-observation-final/result.json`에서 확인할 수 있다. [적응 실행 관측기](../../tools/hosted/observe_chesi_adaptation.py)

앞서 지정한 경로와 실행 중인 로컬 Ollama로 두 관측을 재현할 수 있다. `--out`은 매번 새로운 디렉터리를 지정한다. 첫 명령은 방마다 가중치와 기억 정리를 바꾸며 고정 후보를 대조하고, 둘째 명령은 세 회차의 실제 작업 결과로 새 후보를 훈련한다.

```powershell
py -3 -B tools/hosted/observe_chesi_cycles.py --out build/chesi-cycle-replay --policy-python $policyPython --policy-base $baseDir --policy-dir $adapterDir --adapter $adapter --qualification $report --model qwen3:1.7b --port 11434
py -3 -B tools/hosted/observe_chesi_adaptation.py --out build/chesi-adaptive-replay --policy-python $policyPython --policy-base $baseDir --policy-dir $adapterDir --model qwen3:1.7b --port 11434
```

### 행동 한 번 또는 세 번 뒤에 기억 정리하기

새 합성 방에서 가중치와 정리 시점을 함께 관찰한다. 네 조건 모두 같은 승인 기록과 같은 Qwen3-0.6B 어댑터에서 출발하고 여섯 번 행동한다. 한 번씩 정리하는 조건은 매번 1초, 세 번씩 정리하는 조건은 회차마다 3초씩 쉰다. 예정된 휴식은 각각 총 6초다. 가중치 고정 조건에서는 이전 행동의 집계가 언제 보이는지 비교할 수 있다. 적응 조건에서는 정리 시점에 따라 후보를 학습할 기회도 여섯 번 또는 두 번으로 달라진다.

호스트의 행동 선택기는 종류별 시도·성공 집계를 읽는다. QEMU의 네이티브 커널은 코드 점검과 질문·응답의 턴을 맡는다. 기억 복원과 초안은 호스트에서 승인 필드를 받은 별도 로컬 모델이 생성한다. 여섯 번째 행동 뒤에는 모든 조건에 같은 승인 기록과 같은 질문을 주고 답을 한 번만 받는다. 이름·이유·이름 출처·다음 작업·작업 출처가 맞으면 각각 1점이다. 이 점수는 주어진 기록을 답에 정확하게 반영하는 능력을 잰다. 자발적으로 기억 복원을 선택한 횟수와 구별해서 읽는다.

2026년 12월 10일, 날씨 관측 기록을 맡은 합성 방에서 다음 결과를 얻었다. 각 행은 별도 방 복제본의 단일 실행이다. 24개 작업이 모두 완료됐다. 정리 후에는 각 회차의 세부 사건이 집계에 반영됐고, 미정리 사건은 0건이었다.

| 정리 시점 | 가중치 | 실제 선택 순서 | 후보 채택 | 채택 판단용 96문제의 최종 점수 | 별도 예약 96문제 |
|---|---|---|---:|---:|---:|
| 매 행동 뒤 | 고정 | 점검 → 복원 → 초안 → 점검 → 복원 → 초안 | 학습 없음 | 94 | 95 |
| 세 행동 뒤 | 고정 | 점검 → 점검 → 점검 → 복원 → 복원 → 복원 | 학습 없음 | 94 | 95 |
| 매 행동 뒤 | 적응 | 점검 → 복원 → 초안 → 점검 → 복원 → 초안 | 2/6 | 96 | 95 |
| 세 행동 뒤 | 적응 | 점검 → 점검 → 점검 → 복원 → 복원 → 복원 | 1/2 | 95 | 95 |

동일한 가중치에서 정리 주기를 바꾸자 여섯 자리 중 네 자리에서 선택이 달라졌다. 적응 조건에서는 여덟 후보 각각의 텐서 32개가 바뀌었고 세 후보를 채택했다. 최종 가중치를 별도 예약 96문제에서 다시 실행하니 두 적응 조건 모두 초기 가중치와 96개 선택이 모두 같았다. 예약 점수는 작업 선택 기준에 맞는 행동을 골랐는지 센다.

실제 작업 중 선택한 복원의 첫 응답은 매 행동 뒤 정리한 두 조건에서 각각 10/10필드, 세 행동 뒤 정리한 두 조건에서 각각 15/15필드였다. 종료 후 공통 질문은 네 조건 모두 **4/5**였다. 승인된 이유인 “날씨 관측 기록의 작성자를 구분하려고”를 “날씨 관측 기록의 작성자 구분을 위해”로 바꿔 말해 원문 일치에서 1점이 빠졌다.

**해석의 한계**는 합성 방 한 종류와 조건별 한 번의 실행이다. 같은 정리 주기에서 가중치를 고정한 경우와 적응시킨 경우의 행동 순서는 같았다. 적응 조건은 정리 주기와 후보 학습 횟수가 함께 달라진다. 장기 기억력, 일반 업무 효율, 가중치 갱신만의 효과는 추가 비교가 필요하다. 앞서 동결한 행동 선택기의 예약 문제를 다시 썼으므로 95/96은 동일 문항에서의 변화 측정이다.

이 개발 PC에 남은 `build/chesi-cadence-20261210-02/`의 `independent-replay.json`과 `reserved-score.json`이 위 비교의 근거다. 아래 관측기는 새 폴더, 로컬 설정 두 파일(`build/chesi-local.json`, `build/chesi-cycle-local.json`), 고정된 모델·어댑터와 `qualification-v2.json`, QEMU와 대응하는 ISO·ELF를 요구한다. 두 번째 명령은 모델을 다시 호출하지 않고 직렬 로그·모델 요청과 응답·SQLite·가중치 파일을 읽는다.

```powershell
$trial = "build/chesi-cadence-" + [guid]::NewGuid().ToString("N")
py -3 -B -X utf8 tools/hosted/observe_chesi_cadence.py --out $trial
py -3 -B -X utf8 tools/hosted/verify_chesi_cadence.py $trial --output "$trial/independent-replay.json"
```

예약 문제 재채점은 `tools/hosted/score_chesi_cadence_weights.py`로 [행동 모델](../../hosted/linux/aios_room/weight_model.py)을 다시 실행한다. `--base`에 원본 모델 폴더를 지정하고 `--adapter LABEL=PATH`를 초기 어댑터부터 조건별 최종 어댑터 순으로 반복한다. 파일은 해당 조건의 `policy/` 아래에 있다. 파일명의 SHA-256을 독립 재생 기록의 `initial_adapter` 또는 `arms` 아래 각 조건의 `final_adapter`와 대조하고 `--out`에는 새 JSON 경로를 지정한다.

## 기억 한 건이 대화로 가는 경로

| 단계 | 실제 책임 |
|---|---|
| 소유자가 확정 | SQLite 트랜잭션으로 안정적인 Room·페르소나 UUID, 버전, 승인된 사실과 출처를 기록한다. 수정은 예상 버전과 요청 UUID를 검사한다. 같은 요청의 재전송은 현재 버전을 반환한다. |
| 네이티브 커널이 질문 접수 | `state chesi`가 K1 관리 계층 및 K2의 현재 MAIN 결속을 읽는다. `chesi ask`가 부팅 내 질문 번호를 발급한다. 답이나 취소에는 같은 번호가 필요하다. |
| 로컬 모델이 응답 | 호스트가 승인된 필드와 현재 부팅 사실을 한 요청에 담는다. 비공개 메모는 조회 대상에서 제외한다. 응답이 오는 사이 Room이 바뀌면 답을 폐기하고 진행 중인 네이티브 턴을 취소한다. |
| 사용자에게 전달 | 중계기가 모델 답을 데이터로 전달하고 커널의 확인을 기다린다. 한 줄 192바이트 안의 안전한 텍스트는 그대로, 긴 답·여러 줄은 전체 텍스트의 SHA-256으로 커널과 대조한다. 호스트 대화창은 전체 답을 표시한다. |

기본 저장 위치는 Windows의 `%LOCALAPPDATA%\AIOS\chesi`, Linux의 `${XDG_STATE_HOME:-~/.local/state}/AIOS/chesi`다. 같은 OS 계정과 관리자는 신뢰 대상이다. 여러 소유자를 한 계정 안에서 인증하는 서비스는 후속 범위다. 최신 승인 내용은 매 질문마다 읽는다. 과거에 모델에 보낸 내용과 이미 내보낸 사본은 철회 시점 이후의 원본과 수명이 다르다.

## 모델 없이 커널에서 기록 읽기

소유자가 특정 버전을 골라 카트리지 파일로 내보낼 수 있다. 대상은 기존의 소유자 전용 폴더이며 파일명은 새 이름이어야 한다. 커널은 CRC, 길이, UUID, UTF-8과 각 필드의 출처를 검사한 뒤 해당 버전의 내용을 표시한다. 출력의 `archived`와 `authority=none`은 보관 당시의 자료라는 뜻이다. CRC는 손상 검사용이다. 작성자 인증이나 이후 철회 여부는 보증하지 않는다.

```powershell
py -3 -X utf8 hosted/linux/aios-console.py chesi recall
py -3 -X utf8 hosted/linux/aios-console.py chesi export --expected-revision 1 --output "$env:LOCALAPPDATA\AIOS\chesi\approved-v1.room"
py -3 -X utf8 hosted/linux/aios-console.py chesi native-recall --cartridge "$env:LOCALAPPDATA\AIOS\chesi\approved-v1.room"
```

QEMU만 있는 컴퓨터에서도 ISO와 내보낸 파일로 부팅할 수 있다. 직렬 터미널의 `aios#`에서 `chesi recall`을 입력한다. `state chesi`로 현재 부팅의 관리 상태를 볼 수 있고, `reboot`로 이 실행을 종료한다.

```sh
qemu-system-x86_64 -cdrom kernel/build/aios-kernel.iso -boot d -m 256M -nic none -display none -monitor none -serial stdio -no-reboot -fw_cfg name=opt/chesi/room-v1,file=approved-v1.room
```

## 검증과 적용 범위

2026-12-12 검토 기준 체시의 방은 **SUPPORTING / PARTIAL**이다. 네이티브 QEMU의 현재 방 확인·질문 수명·오프라인 사본 읽기, 호스트의 승인 저장·철회·로컬 추론 왕복과 별도 Linux 게스트 디스크의 승인 복원을 구현했다. 실기기에서의 부팅, 자체 커널의 파일시스템 쓰기와 모델 텐서 계산, 원격 서비스로의 기억 이전은 검증 범위 밖이다.

이 문서의 `build/` 경로는 해당 개발 PC에 보존한 원본 위치다. 저장소를 새로 복제한 환경에는 개인 방·합성 실험 기록·가중치가 포함되지 않는다. 아래 값은 보존한 실행 결과다. 이번 문서 검토에서는 코드와 기록을 대조했고 새 실행은 하지 않았다.

- 2026-12-10 Windows 실행기로 주고받은 기본 콘솔 명령 8개, 합성 방 쓰기 9개, 재부팅 후 조회 3개를 `tools/testkit/verify_framework_launcher.py`로 대조했다. 결과는 `build/AIOS 부팅 확인 20261210-03/verified-launchers.json`에 있다.
- 강제 종료 첫 실패 분석은 `build/framework-power-cut-20261210-01/diagnosis.json`에, 수정 후 두 디스크의 버전 2와 무결성 결과는 같은 접두사의 `02`·`03` 폴더 안 `media-check.json`에 있다.

2026-11-28 자율 작업 시험에서 사용한 ISO의 SHA-256은 `78b8b9e8fd303d5b977c0351321d42573637ad865b969c634b3453f08389562b`다. 기본 CPU와 `max-smap`에서 커널 코드 158,033바이트의 CRC32가 같은 빌드의 ELF와 일치했다. 1.7B 합성 방에서는 첫 호출이 세 작업을 마치고 두 번째 호출이 커널 부팅과 모델 호출 모두 0회로 종료했다. 별도의 감시 실행은 소유자의 작업 철회를 발견해 점검과 복원 시험만 새로 수행했다.

앞선 대화 버전(`6f0baed`)의 모델 교체 시험에서는 같은 한국어 질문에 Qwen3 1.7B와 4B가 이름·이유·작업·두 출처를 각각 5/5 재현했다. 0.6B는 두 출처를 누락해 3/5였다. 이 자유 대화 시험과 위의 구조화된 복원 평가는 질문과 채점 방식이 다르다. `/기억`은 사용자가 승인한 원문을 직접 표시한다.

- 네이티브 부팅은 `py -3 -B tools/testkit/chesi-recall-smoke.py`로 검사한다. 같은 카트리지의 독립 부팅, 누락·손상·잘림·잘못된 UTF-8/UUID, 출처 없는 기록을 검사하고 원문과 종료 코드를 남긴다.
- `py -3 -B -m unittest discover -s tools/hosted/tests -p "test_chesi_room_*.py"`는 별도 프로세스 복원, 버전 충돌, 철회 후 재전송, 모델에 실제 전송한 바이트와 비공개 메모 분리를 검사한다. 별도의 Alpine Linux 두 부팅에서는 같은 데이터 디스크를 다시 열고 철회한 작업이 부활하지 않음을 확인했다.
- `py -3 -B tools/hosted/verify_chesi_native.py --model MODEL_A MODEL_B --port 11434 --output build/chesi-trial`은 새 합성 방과 두 번의 실제 부팅을 사용한다. 직렬 원문·HTTP 요청과 응답·SHA·방 버전을 대조하고, 이름·이유·작업·두 출처의 문자열 재현을 모델별로 채점한다. 다섯 문자열 일치는 이 고정 질문의 지표다. 일반적인 기억 정확도는 별도 평가가 필요하다.
- [Lean 명세](../../tools/research/formal/room/IdentityGate.lean)는 초기화와 접근 검사를 마친 방에서 승인·철회·재전송과 공개 투영의 성질을 다룬다. Lean 4.33.1의 공리 검사와 독립 재생을 수행하고 [대조 검사기](../../tools/research/formal/room/check.py)로 Lean의 실행 결과와 실제 SQLite 전이 결과를 비교한다. 인증, SQLite, 네이티브 커널, 모델 답변의 정확성은 각 실행 시험이 다룬다.
- `build/room-formal/axioms.log`에는 일곱 정리 모두 공리 의존성이 없다고 기록됐다. 2026-12-10에 강제 종료 복구를 수정한 저장소로 같은 비교를 다시 실행했다. 두 합성 방의 비공개 메모가 달라도 공개 결과는 같았다. 오래된 변경과 충돌 요청의 거부, 철회 뒤 재전송, 새 승인에 의한 복원을 포함해 10단계가 명세와 일치했다. `build/room-formal/comparison-lmiq7vs5/result.json`에 기록한 두 Lean 파일·검사기·저장소 코드의 SHA-256이 이번 검토 시점의 네 파일과 일치했다. 이 대조의 범위는 [정해진 상태 전이 사례](../../tools/research/formal/room/Conformance.lean)다. 전원 차단 후 디스크 복구는 위 VM 시험에서 따로 확인했다.
