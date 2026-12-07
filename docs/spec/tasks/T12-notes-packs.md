# T12. 관계, 경로 조회, 지식 묶음

## 목표

T04가 만든 개체 위에 장부의 주장을 근거로 관계를 쌓아 여러 문서에 흩어진 연결을 경로로 보이게 한다. 선택 자료인 지식 묶음을 읽어 아젠다, 닫는 조건, 충돌 표시 순서, 부재의 최소 탐색 조건에 반영한다. 묶음이 없어도 루프는 같은 방식으로 돈다.

## 만들 파일

- `src/telescope_cli/notes/query.py`
- `src/telescope_cli/packs.py`
- `src/telescope_cli/steps/resolve.py`, `steps/relate.py`
- `prompts/default/resolve.md`, `prompts/default/relate.md`
- `packs/example.yaml`
- 고칠 파일: `notes/store.py`(관계: `add_relation`, `current_relations`), `notes/resolve.py`(`candidates`, 문서 주체 풀기), `actions/registry.py`, `actions/local.py`(`neighbors`), `actions/record.py`(`note_relation`), `loop/policy.py`(두 행동의 선택지와 전제 조건), `loop/machine.py`(관계 노트 요청의 기록), `steps/plan.py`와 `steps/relate.py`의 묶음 입력, `agenda/close.py`, `ledger/absence.py`, `ledger/conflict.py`, `ops/material.py`, `cli.py`
- 멈춤 기준을 위해 고칠 파일: `loop/bounds.py`(라운드 열기, 전달 비율, 페이드아웃, `ρ_e`와 구조 상한, 너비 자르기, 고정점, 공통 노출, 누출 몫, `direct_link`, 남은 영향 R, `materiality_bounded`), `loop/machine.py`, `loop/policy.py`, `agenda/priority.py`, `report/build.py`(`rounds`, `leakage`, `residual`, 경계 표의 경로)
- `tests/test_notes_store.py`, `test_notes_resolve.py`, `test_notes_query.py`, `test_packs.py`, `test_steps_resolve.py`, `test_steps_relate.py`, `test_actions_notes.py`, `test_loop_packs.py`, `test_loop_bounds.py`(더한다)
- `tests/fixtures/notes/`에 순환 관계(A사 → B사 → C사 → A사)와 비율 사실(방향이 맞는 것, 반대인 것)을 담은 지어낸 문서를 더한다
- `tests/fixtures/notes/`(지어낸 XML 문서 3건: A사 → B사, B사 → C사의 관계가 서로 다른 문서에 있다), `tests/fixtures/packs/`(정상 묶음 1개, `label`이 `internal`이고 글에 표지 문자열을 심은 묶음 1개, 형식이 틀린 묶음 2개, `label`이 없는 묶음 1개)

## 요구 사항

1. `notes/store.py`(개체와 별칭은 T04의 것을 그대로 쓴다. 이 작업은 관계를 더한다)
   - `add_relation(ws, 요청)`: 02의 `relations.jsonl` 모양으로 한 줄을 추가한다. 쓰기는 `jsonl.py`의 추가 전용 함수만 쓴다.
   - 관계의 `claims`는 1개 이상이어야 하고, 모두 장부에 실재하는 현재 판의 사실이거나 `decision`이 `confirmed`인 대응이어야 한다. `attrs`의 값마다 `claim_id`가 실재해야 한다. 하나라도 어긋나면 쓰지 않고 예외(`NoteRejected`, 사유 `ref_missing` 또는 `ref_not_current`)를 낸다.
   - 방향 없는 관계(`affiliate`, `competes`)는 `src < dst`가 되게 정렬해 저장한다. 종류가 기본 목록과 묶음의 `relation_types`에 없으면 `other`로 두고 `type_label`이 비어 있지 않아야 한다.
   - `label`은 `labels.py`로 근거 주장의 표시를 합쳐 계산한다. `period`는 근거 주장의 것을 가져온다. 요청이 준 값을 믿지 않는다.
   - 같은 `(type, src, dst)`가 다른 주장에서 나오면 새 줄로 추가한다. 고칠 때는 새 줄이 `supersedes`로 이전 줄을 가리킨다.
   - `current_relations(ws)`: 접어서 현재 판만 돌려준다. 근거 주장이 모두 대체되었거나 재검토 표시가 붙은 관계는 `stale: true`를 붙여 돌려준다. 지우지 않는다.
2. `notes/resolve.py`(`normalize_name`, `resolve`, `ensure`는 T04의 것이다. 이 작업은 아래 둘을 더한다)
   - `candidates(ws, name, type) -> list[entity_id]`(최대 8): 정규화한 이름이 포함 관계인 개체. 자동으로 합치지 않는다.
   - 문서의 주체를 가리키는 말(당사, 동사, 회사)은 그 문서의 `meta.entity_code`를 가진 개체로 푼다. 없으면 `None`이다.
3. `notes/query.py`
   - `load(ws) -> MultiDiGraph`: 현재 판의 관계를 networkx로 올린다. 관계마다 `rel_id`와 `claims`를 간선 속성으로 둔다.
   - `neighbors(g, entity_id, types=None, direction="both")`, `paths(g, src, dst, max_hops=3)`: 경로는 방향을 무시하고 찾되 결과에 각 관계의 원래 방향과 `rel_id`를 남긴다.
   - `evidence(ws, rel_id) -> list[claim]`: 관계에서 근거 주장으로 내려간다.
4. 걸음 `resolve`, `relate`(01의 걸음 표의 입력과 출력 필드)
   - `steps/resolve.py`: 규칙이 `None`을 내고 후보가 1개 이상일 때만 돈다. 묶음은 이름, 주변 문장, 후보 개체의 번호표(`E1`…)다. `pick`이 `new`면 개체 추가 요청을, 번호면 그 개체를, `unsure`면 "풀지 못함"을 돌려준다. 후보가 없으면 걸음 없이 새 개체 요청을 만든다. 개체 요청의 이름은 모델이 쓴 글이 아니라 코드가 인용에서 뽑은 이름이고, `label`은 묶음의 표시다. 호출자가 `notes.resolve.ensure`로 적는다.
   - `steps/relate.py`: 묶음은 사실 1개의 인용(명사 토큰에 번호), 개체 번호표, 관계 종류 목록(기본 + 묶음), 묶음 자리의 `attrs` 목록(번호)이다. 개체 번호표에는 5의 이름 후보에서 풀린 개체만 올린다.
   - `type`은 목록 안의 값이거나 `none`이다. `none`은 실패가 아니라 "관계 없음"이고 관계를 만들지 않는다. `src`, `dst`, `attrs[].claim`은 번호표의 번호여야 한다. `attrs`는 최대 3개다.
   - `src`나 `dst`가 문서의 주체가 아니면 그 개체의 이름이나 별칭이 인용에 글자 그대로 있어야 받는다. 없으면 그 요청은 탈락한다(`bad_text`).
   - `attrs[].name`은 묶음 자리의 `attrs` 목록의 번호로만 받는다. 지식 묶음이 없으면 `attrs`를 받지 않는다. `type`이 `other`일 때의 `type_label`은 인용의 명사 토큰 번호로 받고 코드가 글자를 잘라 넣는다. 토큰이 없으면 탈락한다.
   - 두 걸음은 파일을 쓰지 않는다. 관계 노트 요청을 돌려주고 `loop.machine`이 `notes.store`로 기록한다.
   - 두 걸음의 `build`는 가림 카드를 넘기지 않는다. `internal` 항목이 든 묶음은 `internal_model`로 가거나 걸음 실패(`blocked_label`)다. 개체 번호표의 별칭은 별칭마다의 `label`을 가진 항목으로 넣는다.
5. 행동
   - `note_relation`(`actions/record.py`): `refs`의 주장이 장부에 있는 사실이나 확정된 대응일 때만 받는다. 인용 속 이름 후보는 코드가 만든다: `search.tokenize`가 뽑은 인용의 명사, 그 사실의 `subject`, 문서의 `entity`다. 모델은 이름을 내지 않는다. 후보를 `resolve` 규칙으로 풀고, 풀리지 않았는데 `candidates`가 있는 이름마다 `resolve` 걸음을, 이어서 `relate` 걸음을 뒤따를 걸음으로 돌려준다. 후보도 없는 명사는 개체로 만들지 않는다. 개체가 `unsure`로 남으면 관계를 추가하지 않고 사유를 다음 `choose` 묶음의 직전 거부 사유에 넣는다.
   - `neighbors`(`actions/local.py`): 개체의 이웃과 `max_hops` 안의 경로를 번호표와 함께 낸다. 모델을 부르지 않는다.
   - 두 행동 모두 `log/calls.jsonl`에 한 줄을 남기고 서명으로 반복을 거른다. `loop.policy`는 마디에 관계로 옮기지 않은 사실이 있을 때만 `note_relation`을, 대상 개체가 관계 노트에 있을 때만 `neighbors`를 선택지에 넣는다.
6. `packs.py`
   - `load_packs(ws) -> Packs`: `tele.toml`의 `packs`에 적힌 이름을 워크스페이스의 `packs/<name>.yaml`에서 읽어 pydantic으로 검사한다. 목록이 비면 빈 `Packs`를 돌려준다. 02에 없는 키, 걸음·행동·주장 종류를 더하려는 키가 있으면 설정 오류로 거부한다. `label`(`public`\|`internal`)이 없는 묶음도 거부한다. 기본값을 두지 않는다(`# 미정: U47`).
   - `slots_for(packs, entity_type)`: `plan` 걸음의 묶음에 넣을 자리와, `relate` 걸음에 넣을 `attrs`를 낸다. 자리에서 나온 마디는 `origin: pack`이고 `label`에 묶음의 표시를 합친다. 자리의 `section_hints`는 묶음의 표시와 함께 `absence.baseline_queries`의 `hints`로 넘긴다. 자리의 `question`, `attrs`는 묶음의 표시를 가진 항목으로 `plan`과 `relate`의 묶음에 넣는다. `internal`인 묶음의 자리에는 가림 카드를 붙이지 않는다(가림 보기에서 빠진다).
   - `close_extra(packs, node)`: 자리의 `min_count`를 `agenda.close`의 조건에 더한다. 조건을 느슨하게 만들지 못한다.
   - `absence_conditions(ws, packs)`: `[absence]`와 묶음 값 가운데 큰 쪽을 낸다. 묶음 값이 더 작으면 무시하고 경고를 낸다.
   - `priority_order(packs, topic)`: `source_priority`의 순서를 낸다. `ledger.conflict`의 표시 순서 함수가 이 목록을 인자로 받는다. 묶음이 없으면 발행일 순이다. 충돌의 어느 쪽도 숨기지 않는다.
   - 주장의 주제는 코드가 정한다: 수치인 `actual`은 `figure`, `term`은 `contract`, `plan`과 `outlook`은 `plan`, `report`는 `event`, `speaker`가 `regulator`면 `regulation`이다. `# 미정: U31` 주석을 남긴다.
7. `packs/example.yaml`: 02의 예시 모양을 채운 묶음 하나다. `label`은 `public`이다. 산업, 회사, 사건의 이름을 넣지 않는다.
8. 명령(`ops/material.py`의 함수와 일대일, `--json` 지원)
   - `tele notes [<개체>]`: 개체 목록 또는 한 개체의 이웃을 표로 낸다. 관계마다 `rel_id`, 근거 주장 번호, `stale` 여부를 보인다.
   - `tele notes path <개체> <개체>`: 경로와 각 관계의 근거 주장 번호를 낸다.
   - `tele notes alias <별칭> <개체>`: 사용자가 별칭을 확정한다. 별칭의 표시는 확정한 때의 전송 모드가 정한다(`labels.for_input(mode)`). `notes.store.set_alias`에 넘긴다. 외부 식별자가 같아 코드가 정한 별칭은 그 별칭이 나온 문서의 표시를 넘긴다.
   - `tele pack [list|show <이름>|add <파일>|use <이름>|off <이름>]`: `add`는 검사한 뒤 워크스페이스의 `packs/`에 복사한다. `use`와 `off`는 `tele.toml`의 `packs`를 고친다.
9. `recall` 단계와 `recall` 행동의 결과에 관계 노트의 이웃을 더한다.
10. 지식 묶음의 `bounds`(02의 "지식 묶음"): `packs.bounds_overrides(ws, packs)`가 파라미터별 허용 방향 표대로 넓히는 쪽의 값만 받고, 반대 방향의 값은 무시하고 경고를 낸다. `vocab`의 동의어는 `bounds_vocab.yaml`에 더하되, 그 동의어로 고른 기준치는 M이 묶음 없이 고른 것보다 작을 때만 쓴다(묶음 동의어로만 성립하면 후보로만 보인다. 01의 "중요성 기준선"). 받은 값의 `bound.sources`는 `pack`이다.

### 파급 감쇠와 페이드아웃 (`loop/bounds.py`, 01의 "파급 감쇠와 페이드아웃", "남은 영향과 멈춤의 종류")

11. 라운드: T07이 01의 라운드 표대로 적는 `round`의 근거에 관계 노트의 `claims`를 더한다. 관계를 따라 대상이 바뀐 마디는 부모 + 1이다. 라운드 k+1은 k ≥ 1일 때 라운드 k의 관측 노출 합이 라운드 0..k 누적의 `round_theta` 이상일 때만 연다. 노출을 하나도 모르면 `max_rounds`까지만 연다.
12. 전달 비율: `transfer_ratio(ws, rel, parent_entity) -> (r, claim_id) | "unmeasured"`. 01의 조건(가정 없는 수치 사실만. 계산은 모델이 쓴 산식이라 받지 않는다. `%`면 `value/100`, 0~1, `subject`가 부모 대상이고 관계의 `src`/`dst` 방향과 맞음)을 모두 채운 것만 받고 여럿이면 최대값이다. 못 받으면 미측정 홉이고 r = 1이다(`# 미정: U56`).
13. 페이드아웃: 경로 영향 `X_k = X₀ × Π r`이 `CT` 아래로 내려가는 첫 홉에서 그 너머의 관계 가지, `neighbors`, `find_source`, `fetch` 선택지를 뺀다(`options_cut`의 `faded_out`). 워크스페이스 안의 `search`·`read`는 남긴다. 마디는 닫는 조건을 채웠으면 닫고 아니면 `limit`/`faded_out`, 만들지 않은 가지는 `cut`(`faded_out`, `value`, `threshold`)이다. 미측정 홉이 `max_unknown_hops`를 넘으면 `limit`/`ratio_unknown`이다. 감쇠는 `round ≥ 1`인 `value`, `estimate` 마디에만 쓴다.
14. 구조 상한: 개체마다 나가는 비율의 합 `ρ_e`를 잰다. 경로의 모든 홉이 측정되었고 홉 개체마다 `ρ_e ≤ 1`일 때만 `faded_out` 마디의 `bound.bound_value`를 `X_k × (max_rounds − k)`로 쓴다. 아니면 `null`(상한 미보장)이다. 분해 잔여(부모 값과 확정된 하위 구성 요소 합의 차)도 구조 상한으로 쓴다.
15. 너비 자르기: 한 개체의 상대방 가지는 비중 큰 순으로 누적 비중이 `cum_share`에 닿을 때까지, `max_children` 이하로 만든다. 나머지는 `cut`(`tail_share`, 개체, 수, 꼬리 몫)으로 남기고 합산 감시(T09)에 넣는다.
16. 고정점과 공통 노출: 라운드 k+1의 후보가 모두 페이드아웃, 미측정 홉, 전파 1회로 탈락하면 `node` 사건에 `reason: fixed_point`와 라운드 번호를 쓴다. 이미 다룬 개체 2개 이상과 관계가 있는 개체(`query.neighbors`의 공통 이웃)를 고르기 순서에서 같은 노출의 연쇄 개체보다 앞에 둔다.
17. `direct_link` 신호: 뿌리 대상이나 판단 주체와 장부의 사실로 직접 이어진 새 개체가 생기면 그 가지에 신호를 붙인다. 이 신호로 연 가지는 깊이 +1, `pass1_steps`만 받는다.
18. 누출 몫: 마디 `scope` 밖 개체로 나간 비율의 합과 근거 주장을 `bounds.leakage`에 넣는다.
19. 남은 영향과 `materiality_bounded`: `residual(ws) -> (R | None, 이유)`를 01의 식으로 계산한다. 정렬되지 않는 값이나 `E_bound`가 없는 경계 마디가 있으면 판정 불가다. 크기 규칙 대상 마디가 있고 R < 1이며 약화 표시 2개 이상인 열린 가지가 없으면 `investigate`를 끝내고 `run_end.stop_reason = materiality_bounded`, `stop_kind = bounded`를 쓴다. 보고에 01의 고정 머리말을 붙이고 "수렴했다", "결론이 났다"로 쓰지 않는다. 다른 사유로 멈춘 보고에도 R 또는 판정 불가 이유를 적는다.
20. 보고: `bounds.rounds`(라운드별 마디 수와 노출 합), 경계 표의 `path`와 `ratios`, `leakage`, `residual`, `graph`(02. T13의 관계망 그림이 이것만 읽는다)를 채운다.

## 하지 않을 것

- 근거 주장이 없는 개체 속성이나 관계를 쓰지 않는다. 모델이 낸 관계를 주장 없이 받지 않는다.
- 이름이 비슷하다는 이유만으로 개체를 합치지 않는다. 별칭은 사용자가 확정한 것과 외부 식별자가 같은 것만 넣는다.
- 묶음에 산업 이름으로 갈라지는 코드나 프롬프트를 두지 않는다. 묶음으로 걸음, 행동, 주장 종류를 더하지 않는다. 묶음으로 멈춤 기준을 좁히지 않는다.
- 경로 곱의 꼬리 상한을 조건(모든 홉 측정, `ρ_e ≤ 1`) 없이 보장으로 쓰지 않는다. 원인 추적 마디에 감쇠를 쓰지 않는다.
- 묶음이 있을 때만 도는 루프 단계를 만들지 않는다.
- 관계 노트에 인용 문구를 따로 저장하지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_notes_store.py tests/test_notes_resolve.py tests/test_notes_query.py \
  tests/test_packs.py tests/test_steps_resolve.py tests/test_steps_relate.py \
  tests/test_actions_notes.py tests/test_loop_packs.py tests/test_loop_bounds.py
.venv/bin/tele notes path A사 C사
.venv/bin/tele report                      # 첫 줄의 stop_kind, 라운드 표, 경계 표, R 또는 판정 불가
.venv/bin/tele claim <경로에 나온 주장> --tree
```

테스트에는 다음 경우가 있어야 한다.

- 근거 주장이 없는 관계 거부, 대체된 주장을 가리키는 관계 거부, 근거 없는 `attrs` 거부.
- 방향 없는 관계의 정렬, `other`와 `type_label`, 표시 물려받기(근거 하나가 `internal`이면 관계도 `internal`).
- 비슷한 이름은 후보로만 나오고 합쳐지지 않음, 문서 주체를 가리키는 말 풀기(풀기 순서의 테스트는 T04에 있다).
- `relate`: `none`은 관계를 만들지 않고 걸음 실패로 세지 않음. 인용에 없는 개체를 `dst`로 낸 요청 탈락. 묶음이 없을 때 `attrs` 무시. `type_label`이 인용에서 잘린 글자임. 번호표에 인용과 문서에서 풀린 개체만 오름.
- 서로 다른 문서 두 건에 걸친 두 단계 경로, 경로의 관계에서 근거 주장으로 내려가기, 근거가 대체된 관계의 `stale` 표시.
- 표시: `label`이 없는 묶음 거부. `internal` 묶음의 자리에서 나온 마디가 `internal`이고, 그 `section_hints`가 든 기준 검색어의 표시가 `internal`임. `local`에서 확정한 별칭이 `internal`이고 `external`에서 확정한 별칭이 `public`임.
- 전송 모드(나간 내용을 모으는 가짜 어댑터): `external` 모드에서 `internal` 항목이 든 `resolve`, `relate`의 묶음은 외부 어댑터를 부르지 않고 `internal_model`로 가며, 없으면 `blocked_label`임. `local` 모드에서 외부 어댑터가 불리지 않음. 표지 문자열, `internal` 별칭, `internal` 묶음의 글이 외부 별칭이 받은 내용에 없음(가려진 `plan` 포함).
- 형식이 틀린 묶음 거부, 묶음 값이 `[absence]`보다 느슨할 때 무시, `min_count`가 닫는 조건에 더해짐, `source_priority`에 따른 표시 순서와 양쪽 모두 표시.
- 묶음의 `bounds`: `ct_ratio`를 낮추는 값은 받고 높이는 값은 무시하며 경고. `vocab` 동의어가 기준치 판정에 쓰임. `bound.sources`가 `pack`.
- 파급(11~20): 순환 관계 그래프에서 전파 1회로 유한 걸음에 끝나고 고정점이 기록됨. 비율 사실의 방향이 반대이면 미측정 홉이고, 두 번째 미측정 홉에서 `ratio_unknown`으로 멈춤. 경로 영향이 `CT` 아래로 내려가는 홉에서 `faded_out`과 `cut`이 남고 그 너머의 수집 선택지가 없음. `ρ_e > 1`인 개체를 지나면 구조 상한이 `null`이고 R이 판정 불가. 상대방 열 개 가운데 누적 비중 `cum_share`까지만 가지가 생기고 나머지는 `tail_share` 한 줄. 모든 홉이 측정되고 R < 1이면 `materiality_bounded`와 `bounded`로 끝나고 고정 머리말이 붙음. 약화 표시 2개인 열린 가지가 있으면 그렇게 끝나지 않음. 크기 규칙을 모두 끈 실행이 횟수 상한과 구조 규칙으로 정해진 `stop_reason`에 끝남.
- 같은 워크스페이스와 같은 FakeLLM 대본으로 묶음이 있을 때와 없을 때 단계 전환의 순서가 같고 `stop_reason`이 정해진 값으로 끝남.
- 고장 모델(`resolve`, `relate`, 그리고 두 행동을 고르는 `choose`): 스키마에 어긋난 출력은 한 번 재시도 뒤 `failed`. 번호표에 없는 개체나 주장 번호는 `bad_handle`로 그 항목만 탈락. 목록 밖의 관계 종류와 목록 밖의 선택지는 `out_of_list`로 실행하지 않음. 같은 서명의 `note_relation` 반복은 `skipped: repeat`. 빈 응답은 `empty`. 어느 경우에도 `entities.jsonl`과 `relations.jsonl`에는 확인을 통과한 줄만 남는다.
