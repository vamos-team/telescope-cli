# T08. 틀과 빈자리

## 목표

산업별 틀을 읽어 그래프와 비교하고, 빈자리와 틀에 없던 노드를 계산한다. 모델은 틀의 수정을 제안만 한다.

## 만들 파일

- `src/telescope_cli/frame/model.py`, `gaps.py`
- `frames/telecom.yaml`
- `prompts/default/revise_frame.md`
- `cli.py`에 `frame` 명령
- `tests/test_frame.py`, `tests/test_gaps.py`

## 요구 사항

1. `model.py`: 02의 `frame.yaml`을 읽고 검증한다. 자리의 `edge_types`가 `schema`에 없거나 `id`가 겹치면 실패한다. 자리 추가는 파일 끝에 덧붙이고, 누가 추가했는지(`added_by: user|model`, `run_id`)를 남긴다.
2. `frames/telecom.yaml` 초안. 최소한 아래 자리를 둔다.

   | 층 | 자리 | 관계 | 대상의 위치 |
   |---|---|---|---|
   | industry | 주요 사업자 | `in_market` | dst |
   | industry | 규제·감독 기관 | `regulates` | dst |
   | company | 사업 구성 | `operates` | src |
   | company | 주요 고객 | `supplies` | src |
   | company | 주요 공급자 | `supplies` | dst |
   | company | 계열사 | `affiliate` | 양쪽 |
   | company | 주요 주주 | `owns` | dst |
   | company | 출자 회사 | `owns` | src |
   | company | 경쟁사 | `competes` | 양쪽 |

   자리마다 `question`, `min_count`, `section_hints`를 채운다. 이 파일은 초안이며 사용자가 고친다(03의 A6).
3. `gaps.py`
   - `gaps(g, frame, targets) -> list[Gap]`: 대상 노드와 자리의 조합마다 확인된 관계 수를 세고, `min_count`보다 적으면 `Gap`을 낸다. `Gap`은 노드, 자리, 현재 수, 지금까지 이 빈자리로 시도한 수집 횟수를 가진다.
   - 대상 노드는 `tele.toml`의 `targets`와, 깊이 한도 안의 회사 노드다. `industry` 층의 자리는 워크스페이스의 시장 노드에 적용한다.
   - 시도 횟수는 `queue.jsonl`에서 같은 `reason.slot`과 노드의 `done`, `failed` 작업 수로 센다.
   - `unplaced(g, frame) -> list[node_id]`: 어떤 자리의 관계에도 걸리지 않은 노드. 대상 회사와 직접 이어진 것부터 정렬한다.
   - `coverage(g, frame, targets) -> dict`: 자리별 채움 상태 요약. 화면과 인사이트가 쓴다.
4. 틀 수정 제안
   - `propose_revision(llm, frame, unplaced_nodes, sample_edges) -> list[SlotProposal]`: 틀에 없던 노드와 그 관계 표본을 주고, 새 자리가 필요한지 묻는다.
   - 출력 스키마: 자리 제안 목록(`id`, `level`, `question`, `edge_types`, `role`, 근거가 된 노드 이름들). 필요 없으면 빈 목록.
   - 제안은 자동으로 틀에 넣지 않는다. 실행 기록에 `frame_proposal` 사건으로 남기고, 사용자가 승인하면 `frame.yaml`에 추가한다.
   - `edge_types`가 `schema`에 없는 제안은 버리고 그 사실을 기록한다.
5. `tele frame show|coverage|proposals|accept <제안 번호>`

## 하지 않을 것

- 모델이 틀을 직접 고치게 하지 않는다.
- 틀에 맞지 않는 노드를 버리지 않는다. `unplaced`로 남긴다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_frame.py tests/test_gaps.py
cd /tmp/demo && tele frame coverage
```
테스트에는 다음 경우가 있어야 한다: `min_count` 미달 자리의 계산, 방향에 따른 위치(`role`) 구분, 양쪽 관계의 계산, 시도 횟수 세기, 어디에도 걸리지 않은 노드 찾기, `schema`에 없는 관계 종류를 가진 제안 거부.
