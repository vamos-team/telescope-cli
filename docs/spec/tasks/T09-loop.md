# T09. 적응적 수집 반복

## 목표

빈자리와 급증 점수로 다음 수집 대상을 정하고, 승인된 것을 받아 적재하고 그래프에 추가하는 바퀴를 한도 안에서 반복한다.

## 만들 파일

- `src/telescope_cli/loop/planner.py`, `runner.py`
- `prompts/default/select_candidates.md`
- `cli.py`에 `run` 명령
- `tests/test_planner.py`, `tests/test_runner.py`

## 요구 사항

1. `planner.py`
   - `plan(ws, g, frame, llm, log, round) -> list[Task]`
   - 입력 모으기(코드): T08의 `gaps`와 `unplaced`, T04의 `candidates`.
   - 후보 묶기(코드): 후보 용어를 세 종류로 나눈다.

     | 종류 | 조건 | 만들어지는 작업 |
     |---|---|---|
     | 새 회사 | 용어가 회사 이름으로 보이고 그래프에 없거나 문서가 없는 노드 | 그 회사의 공시 수집 |
     | 빈자리 보충 | 빈자리가 있는 회사의 다른 기간 또는 다른 종류의 공시 | 해당 공시 수집 |
     | 재추출 | 이미 적재된 문서의 구역에 후보 용어가 몰려 있고 아직 추출하지 않은 구역 | 수집 없이 그 구역을 추출 |

   - 점수에 따른 기본 자르기(코드): 합친 점수를 내림차순으로 놓고, 이웃한 점수의 차이가 가장 큰 지점에서 자른다. 그 결과가 상한을 넘으면 상한에서 자른다.
   - 에이전트의 선택(모델): 기본 자르기 결과, 점수 목록, 빈자리 요약, 남은 예산을 주고 **몇 개를 쓸지와 임계값**을 받는다.
     - 출력 스키마: `count`(정수), `threshold`(수), `reason`(문장), `drop`(뺄 후보의 용어 목록).
     - `count`는 `1 ≤ count ≤ max_candidates_per_round`와 남은 수집 예산으로 강제한다. 범위를 벗어나면 경계값으로 고치고 기록에 남긴다.
     - 모델은 후보를 새로 만들 수 없다. `drop`에 없는 이름이 오면 무시한다.
     - 모델 호출이 실패하면 기본 자르기 결과를 그대로 쓴다. 실행은 멈추지 않는다.
   - 깊이 한도: 대상 회사에서 `max_depth`보다 먼 회사는 작업으로 만들지 않는다.
   - 우선순위: 빈자리의 층(`company`가 `industry`보다 먼저), 대상 회사와의 거리(가까운 것 먼저), 합친 점수 순으로 정렬한다.
   - `candidates` 사건을 실행 기록에 남긴다(고른 수, 임계값, 이유, 강제 조정 여부).
2. `runner.py`
   - `run(ws, llm, approve) -> RunResult`: 01의 "한 바퀴의 흐름"을 구현한다.
   - 승인(`approve`)은 함수로 주입한다. 대화형에서는 사용자에게 묻고, 비대화형에서는 `--approve` 값에 따른다.
   - 승인이 필요한 경우: 새 회사를 수집 대상으로 넣을 때, 깊이가 한 단계 늘 때. 이미 대상인 회사의 추가 공시는 승인 없이 대기열에 `approved`로 넣는다.
   - 멈춤 조건과 `stop_reason`:

     | 조건 | stop_reason |
     |---|---|
     | 한 바퀴에서 새로 추가된 관계가 0 | `no_new_edges` |
     | `max_rounds`에 닿음 | `max_rounds` |
     | `max_fetch_per_run`에 닿음 | `fetch_budget` |
     | 만들 작업이 없음 | `no_tasks` |
     | 사용자가 모든 작업을 거부 | `all_rejected` |

   - 바퀴가 끝날 때마다 T08의 `propose_revision`을 부르고 제안을 기록한다.
   - 한 작업이 실패해도 나머지를 계속한다. 실패는 대기열과 기록에 남긴다.
   - 바퀴마다 추가된 노드 수, 관계 수, 거부 수, 남은 빈자리 수를 출력한다.
3. `tele run [--approve ask|all|none] [--rounds N] [--dry-run]`
   - `--dry-run`은 첫 바퀴의 작업 목록까지만 만들고 수집과 추출을 하지 않는다.
   - `--approve none`은 승인이 필요한 작업을 `pending`으로 남기고 나머지만 실행한다.

## 하지 않을 것

- 모델이 한도를 바꾸거나 후보를 새로 만들게 하지 않는다.
- 승인 없이 새 회사의 공시를 받지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_planner.py tests/test_runner.py
cd /tmp/demo && tele run --dry-run && tele run --approve ask --rounds 2
```
테스트에는 다음 경우가 있어야 한다: 점수 차이 지점에서 자르기, 상한을 넘는 `count`의 강제 조정과 기록, 모델 실패 시 기본 자르기 사용, 깊이 한도 밖 회사 제외, 새 회사 승인 요청, 다섯 가지 멈춤 조건, 한 작업 실패 후 계속 진행. OpenDART와 모델은 가짜로 대체한다.
