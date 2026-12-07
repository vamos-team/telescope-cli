# T04. 아젠다

## 목표

질문 나무를 추가 전용 파일에 쌓고, 모델 없이 명령으로 만들고 고친다. 마디를 닫는 판정은 코드가 장부만 보고 하고, 다음에 다룰 마디의 순서를 정한다. 마디의 대상과 주장의 `subject`가 가리킬 개체와 별칭의 저장도 여기서 만든다.

## 만들 파일

- `src/telescope_cli/agenda/__init__.py`, `schema.py`, `store.py`, `close.py`, `expand.py`, `priority.py`
- `src/telescope_cli/notes/__init__.py`, `notes/store.py`(개체와 별칭만), `notes/resolve.py`(규칙만)
- `src/telescope_cli/ops/agenda.py`, `cli.py`에 `agenda`, `scope`, `watch` 명령
- `src/telescope_cli/ops/claims.py` 수정: 주장을 적거나 기각한 뒤 닫는 조건을 다시 확인한다
- `src/telescope_cli/ops/material.py` 수정: `add`가 개체 줄을 만든다
- `tests/test_agenda_store.py`, `test_agenda_close.py`, `test_agenda_expand.py`, `test_agenda_priority.py`, `test_ops_agenda.py`, `test_notes_store.py`, `test_notes_resolve.py`

## 요구 사항

1. `schema.py`
   - 02의 "아젠다" 마디 필드를 모두 가진 pydantic 모양을 둔다. `kind`(7종), `status`(5종), `status_reason`, `origin`, `trigger.type`은 02의 목록을 열거형으로 둔다.
   - `status`와 `status_reason`의 짝이 02의 표와 맞지 않으면 `ValueError`다. `open`의 `status_reason`은 `null`이다.
   - `target`은 `entities`에 개체 하나이거나 `set`이다. 둘 다 차 있으면 거부한다. 뿌리 마디만 `trigger`를 가진다.
2. `store.py`
   - `load(ws) -> Tree`: `agenda.jsonl`을 `jsonl.fold_last`로 접어 나무를 만든다. `Tree`는 `get`, `children`(`order` 순), `ancestors`, `descendants`, `roots`, `leaves`를 준다.
   - `add_node(ws, *, parent, kind, question, target, origin, label, basis_claims=(), approved=True, stamped_from=None, trigger=None) -> Node`: 새 번호로 한 줄을 추가한다. `label`은 호출자가 02의 아젠다 `label` 규칙으로 구해 넘긴다. 부모, 조상, 대상 개체의 표시는 합치지 않는다. `depth`는 뿌리가 0이고 부모보다 1 크다. `order`는 형제의 마지막 다음이다. `root`를 채운다.
   - 한도는 `[limits]`에서 읽는다. `depth`가 `max_depth`를 넘거나, 부모의 자식 수가 `max_children`에 닿았거나, 전체 마디 수가 `max_nodes`에 닿았으면 `LimitError`(어느 한도인지 담는다)를 내고 쓰지 않는다. `hold`인 마디도 수에 든다.
   - `update(ws, node_id, **changes) -> Node`: 바뀐 값을 넣은 마디 전체를 같은 `node_id`의 새 줄로 추가한다. 이전 줄은 남는다.
   - `set_status(ws, node_id, status, reason, closed_by=())`: 02의 짝 검사를 거쳐 `update`한다.
   - 마디를 지우는 함수는 없다.
3. `close.py` (장부만 본다. 모델과 네트워크를 쓰지 않는다)
   - `check(ws, node) -> Decision | None`: 01의 "마디를 닫는 조건" 표를 종류별 함수로 옮긴다. `Decision`은 `status`(`answered` 또는 `not_found`), `status_reason`, `closed_by`를 가진다. 조건 미달이면 `None`과 모자란 것의 목록(`missing`)을 준다.
   - 보는 주장은 그 마디에 붙은(`node_id`) 현재 판이고, `review_needed`나 `rejected` 표시가 없는 것이다.
   - 닫는 주장의 조건(01): 마디에 대상 개체가 있으면 주장의 `subject`가 그 개체(집합에서 찍어 낸 마디면 그 대상)와 같아야 한다. 마디 `scope`에 기간이 있으면 주장의 `period`가 그 안이어야 한다. 이때 `subject`나 `period`가 `null`인 주장은 세지 않는다. 판정은 `counts(node, claim)` 한 곳에 둔다.
   - `locate`: 사실 1개 이상 또는 `confirmed`인 대응. `value`: 속성에 `unknown`이 없는 수치 사실 또는 `aligned`인 계산. `match`: `confirmed`인 대응. `ambiguous`만 있으면 닫지 않는다. `criterion`: 성격이 `term`인 사실과, 그것을 `deps`에 가지고 `test`가 있는 계산. `estimate`: 추정 1개 이상이고 `counter.calls`가 1건 이상(반증 탐색의 읽기 조건은 T06의 `draft_estimate`가 본다). `options`: 제안 1개 이상이고 기댄 추정이 모두 기각되지 않음.
   - `not_found`는 `locate`, `value`, `match`, `criterion`에서만, 그 마디에 붙은 부재 주장이 있을 때 낸다. `type`이 `not_separable`인 부재는 `accepted` 표시가 있을 때만 센다. `answered`의 조건과 함께 차면 `answered`다.
   - 자식이 있는 마디와 `compare`: 자식(찍어 낸 하위 마디 포함)이 모두 `open`이 아니고 하나 이상이 `answered`나 `not_found`면 `answered`다. 모두 `hold`나 `limit`이면 닫지 않고 `hold`(`needs_info`)로 둔다(01의 "추가 정보 필요"). 승인이나 사용자 답을 기다리는 자식(`pending`, `ask_user`)이 있으면 판정하지 않는다. 자식이 있는 마디에는 종류별 조건을 적용하지 않는다.
   - `needs_info`는 코드만 매기고 코드만 푼다. `apply`와 다시 판정(`recheck`)은 `needs_info` 마디를 `open`처럼 다시 본다: 자식이 다시 열리면 `open`, 위 조건을 채우면 `answered`. 사용자가 손으로 보류한 마디(`user_hold`, `user_drop`)는 건드리지 않는다.
   - `apply(ws, node_id) -> Node`: `open`이고 `approved`인 마디에만 `check`를 돌려 닫고, 닫히면 부모를 따라 올라가며 다시 확인한다. 닫는 시점의 규칙(`propose_close`가 왔거나 읽지 않은 탐색 결과가 남지 않음)은 부르는 쪽이 본다. `ops`는 그 마디의 도구 호출 기록에 읽지 않은 결과가 없을 때만 부르고, 루프의 판정은 T07이다.
   - `reopen_affected(ws, claim_ids) -> list[Node]`: `closed_by`의 주장이 대체되었거나, 재검토 표시가 붙었거나, 기각되었으면 `check`를 다시 돌린다. 조건이 깨진 마디는 `open`으로 돌리고 `closed_by`를 비우며, 닫혀 있던 조상도 다시 연다.
   - `extra` 인자로 닫는 조건에 주장 수를 더할 수 있게 둔다(지식 묶음의 `min_count`. T12에서 쓴다).
4. `expand.py`
   - `stamp(ws, set_node_id, templates, label) -> StampResult`: `templates`(`kind`, `{대상}` 자리를 둔 `question`, 최대 `max_children`개)를 집합 마디의 `templates`에 새 줄로 적고, `target.set.members` × 틀로 하위 마디를 찍는다. 찍어 낸 마디는 `{대상}`을 개체 이름으로 바꾼 질문, 같은 `scope`, 그 대상 하나, `stamped_from`, `stamp_slot`(틀의 순번)을 가진다. 질문 글에 개체 이름이 들어가므로 찍어 낸 마디의 `label`은 집합 마디, 틀(`stamp`의 `label` 인자), 그 대상 개체의 표시를 합친 값이다. 이미 찍힌 (대상, 틀)은 건너뛴다(두 번 불러도 같다).
   - 찍어 낸 마디는 `max_children`을 보지 않고 `max_depth`와 `max_nodes`는 본다. 대상 수 × 틀 수가 `max_nodes`의 남은 수를 넘으면 틀을 뒤에서부터 줄이고 줄인 수를 `StampResult.trimmed`에 담는다. 틀 하나도 들어가지 않으면 하나도 찍지 않고 `LimitError`를 낸다(`# 미정: U29`).
   - 틀을 내는 `plan` 걸음은 T06이다. 이 작업의 명령은 사용자의 질문을 틀 하나로 쓴다.
   - `collect(ws, set_node_id) -> Table`: 행은 대상, 열은 틀(`stamp_slot`)이다. 칸은 하위 마디의 번호, 상태, 사유, `closed_by`를 가진다. 닫히지 않은 칸은 값 없이 상태만 가진다. 칸의 값 표기와 화면 출력은 T10이다.
5. `priority.py`
   - `next_node(ws, exclude=()) -> Node | None`: 후보는 `open`이고 `approved`이며 자식이 없는 마디다.
   - 순서는 지켜보기 → 크기 → 깊이 → `order` → `node_id`다. 지켜보기는 마디 자신이나 대상 개체에 `watch` 표시가 현재인 것이다. 크기는 `size.ratio`가 큰 것이 먼저이고, 아직 재지 않은 마디(`size: null`)는 잰 마디보다 먼저다. 깊이는 얕은 것이 먼저다.
   - `ranked(ws) -> list[Node]`: 같은 순서의 전체 목록. 크기가 작은 마디도 목록에서 빠지지 않는다.
6. `ops/agenda.py`와 명령 (모두 `--json`을 받는다. 사용자가 만든 마디는 `origin: user`, `approved: true`, 표시는 만든 때의 전송 모드가 정한다(`labels.for_input(mode)`))
   - `tele agenda show [<마디>]`: 나무를 들여쓰기로 낸다. 마디마다 번호, 종류, 상태와 사유, 크기, 붙은 현재 판 주장 수, 지켜보기 여부를 낸다.
   - `tele agenda add "<질문>" --kind <종류> [--parent <마디>] [--target <개체> | --set <이름> --member <개체>… [--child-kind <종류>]]`: `--parent`가 없으면 뿌리 마디이고 `trigger.type`은 `question`이다. `<개체>`는 개체 번호이거나 이름이다. 이름은 `notes.resolve.resolve`로 풀고, 없으면 `notes.store.add_entity`로 개체 줄을 만든다(종류는 `--target-type`, 기본 `other`). 대상이 집합이면 질문을 틀 하나(종류는 `--child-kind`, 기본 `value`)로 써서 바로 `stamp`를 부른다.
   - `tele agenda edit <마디> [--question --kind --target]`: 질문을 고치면 `label`은 이전 표시와 새 글의 표시(`labels.for_input(mode)`)를 합친 값이다. 닫힌 마디를 고치면 `open`으로 돌리고 `apply`를 다시 돌린다.
   - `tele agenda hold <마디>`, `drop <마디>`: `hold`(`user_hold`, `user_drop`)로 둔다. 열린 후손에도 같이 적용한다. `drop`은 줄을 지우지 않는다.
   - `tele agenda reopen <마디>`: `open`으로 돌리고 `counters`를 0으로 한다. 사용자가 보류한 후손도 함께 연다. 그 마디나 후손이 `needs_info`이면 그 밑의 `limit` 잎도 열어 다시 찾게 한다(01의 "다시 찾기"의 사용자 요청). 사이에 승인이나 답을 기다리는 마디가 있으면 그 밑은 열지 않는다. 대상을 구하는 `revisit_targets(tree, node_id=None)`를 두고 T07의 다시 찾기도 이것을 쓴다.
   - `tele agenda move <마디> --parent <마디> [--order N]`: 자기 후손 밑으로는 옮기지 못한다. 옮긴 뒤의 깊이와 가지 수가 한도 안이어야 한다. 옮긴 가지 전체의 `depth`와 `root`를 새 줄로 고친다.
   - `tele scope <마디> [--sources … --from … --to …]`: 그 마디와 후손의 `scope`를 바꾼다. 그 가운데 `not_found`와 `limit`인 마디는 다시 연다. 영향받은 마디 목록을 낸다.
   - `tele watch <개체|마디> [--off]`: `ledger.store.add_mark`로 `watch` 또는 `unwatch`를 적는다. 바뀐 `ranked` 순서를 낸다. 다시 조사하지는 않는다.
7. `notes/store.py`와 `notes/resolve.py` (개체와 별칭만. 관계와 조회는 T12)
   - `add_entity(ws, *, type, name, codes=None, label, first_claim=None, run_id=None) -> entity_id`: 02의 `entities.jsonl` 모양으로 한 줄을 추가한다. `current_entities(ws)`, `get_entity(ws, entity_id)`는 같은 `entity_id`의 마지막 줄로 접어 현재 판을 준다.
   - `update_entity(ws, entity_id, **changes)`: 바뀐 값을 넣은 개체 전체를 같은 `entity_id`의 새 줄로 추가한다. 고칠 수 있는 필드는 02의 목록(`codes`, `code_labels`, `code_candidates`, `attrs`, `first_claim`)뿐이고 `name`, `type`, `label`을 바꾸려 하면 `ValueError`다. `add_code(ws, entity_id, key, value, label)`은 확정된 식별자 하나를 더하고, 같은 키의 다른 후보를 `rejected`로 적는다. 후보를 찾는 조회는 T08이다.
   - `set_alias(ws, 별칭, entity_id, label)`: 02의 모양(`{"별칭": {"entity_id": …, "label": …}}`)으로 `aliases.json`을 임시 파일에 쓴 뒤 이름을 바꿔 넣는다. `label`이 없으면 `ValueError`다. `aliases_of(ws, entity_id) -> list[(별칭, label)]`을 둔다. 이미 다른 개체를 가리키는 별칭은 거부한다.
   - `resolve.normalize_name(name)`: 공백 제거, 법인 표기 제거, 영문 소문자화, 전각 문자를 반각으로.
   - `resolve.resolve(ws, name, type=None, codes=None) -> entity_id | None`: ① 키와 관계없이 `codes`의 값이 같은 개체 ② `aliases.json` ③ 정규화한 이름이 같은 개체(종류를 주면 종류도 같은 것. 여럿이면 번호가 앞선 개체) ④ 없으면 `None`. 모델을 부르지 않는다. 이름이 비슷하다는 이유로 합치지 않는다.
   - `resolve.ensure(ws, name, type, codes, label) -> entity_id`: `resolve`가 `None`이면 `add_entity`를 부른다. 개체 줄을 만드는 길은 이 함수 하나다. 뒤의 작업(T06의 `plan`, T08, T12)도 이 함수를 쓴다.
   - `ensure`가 식별자와 함께 이름이나 별칭으로 기존 개체를 찾았을 때: 그 개체에 같은 키가 없으면 같은 번호로 식별자를 더한다(`add_code`, `code_labels`는 `label`). 같은 키에 다른 값이 있으면 이름만 같은 다른 대상으로 보고 새 개체를 만든다.
   - `ops/material.py`의 `add`는 `--entity`나 `--entity-code`가 있으면 `ensure`를 부른다(종류 `company`, 표시는 문서의 표시와 입력한 때의 모드의 표시를 합친 값. 개체 이름과 `code_labels`에 같이 쓴다). 식별자는 `codes.entity_code`에 적는다. `codes`의 키는 식별자를 준 연결 장치가 정하고, `local`은 이 키를 쓴다.
8. `ops/claims.py` 수정
   - `claim_add`는 `--node`가 실재하는 마디인지, `--subject`가 실재하는 개체인지 확인하고, 주장이 들어가면 `close.apply`를 부른다. 닫힌 마디가 있으면 함께 알린다.
   - `reject`와, `--supersedes`가 있는 `claim_add`는 `close.reopen_affected`를 부르고 다시 열린 마디를 알린다.

## 하지 않을 것

- 모델을 부르지 않는다. `plan` 걸음과 `propose_branch`, `propose_close` 행동은 T06이다.
- 마디를 지우지 않는다. `agenda.jsonl`의 줄을 고치지 않는다.
- 모델이나 사용자의 말만으로 `answered`나 `not_found`로 닫지 않는다. 사용자가 손으로 정할 수 있는 상태는 `hold`와 `open`뿐이다.
- `limit` 상태를 매기는 멈춤 판정과 `counters` 올리기는 만들지 않는다(T07). 모양과 짝 검사만 받는다.
- 크기를 재지 않는다(T09). `size`를 읽기만 한다.
- 관계(`relations.jsonl`), 경로 조회, `resolve`·`relate` 걸음을 만들지 않는다(T12). 개체를 모델로 풀지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_agenda_*.py tests/test_notes_store.py tests/test_notes_resolve.py tests/test_ops_agenda.py tests/test_ops_claims.py
cd <임시 폴더>/demo
tele agenda add "A사의 주요 매출처는 어디에 적혀 있는가" --kind locate
tele agenda add "A사의 3분기 매출은 얼마인가" --kind value --parent a0001
tele agenda move a0002 --parent a0001 --order 1 && tele agenda drop a0002 && tele agenda reopen a0002
tele claim add --loc <doc_id>#s0002.u001 --speaker party --nature actual --node a0001
tele agenda show
```

`a0001`은 자식이 열려 있어 닫히지 않는다. 자식이 없는 `locate` 마디에 사실을 붙이면 `answered`와 `closed_by`가 나온다.

테스트에는 다음 경우가 있어야 한다.

- 저장: 같은 `node_id`의 마지막 줄이 현재이고 이전 줄이 남음. `status`와 `status_reason`의 틀린 짝 거부.
- 한도: `max_depth`, `max_children`, `max_nodes` 각각에서 추가 거부와 파일 불변. `move`로 깊이 한도를 넘기는 것 거부. 자기 후손 밑으로 옮기기 거부.
- `drop`한 마디가 파일과 `show`에 `hold`(`user_drop`)로 남고 마디 수에 듦.
- 닫기: 종류 7개마다 조건을 채운 경우와 못 채운 경우. `calc`, `match`, `absence` 줄은 테스트가 `claims.jsonl`에 직접 써서 준비한다.
- 닫기의 예외: 대상이 다른 사실만 붙은 마디는 열려 있음. `scope`의 기간 밖 사실만 붙은 마디는 열려 있음. 받아들이지 않은 `not_separable` 부재는 세지 않음. 속성이 `unknown`인 수치 사실만 있는 `value` 마디는 열려 있음. `ambiguous`인 대응만 있으면 열려 있음. 재검토 표시가 붙은 주장은 세지 않음. 승인 전 마디는 닫지 않음.
- 자식이 모두 닫히면 부모가 닫힘. 자식이 모두 보류나 한도면 부모가 `needs_info`이고 `closed_by`가 비어 있음. 그 자식 하나를 다시 열면 부모가 `open`, 그 자식이 답하면 부모가 `answered`. 자식 하나가 승인 대기면 부모가 `needs_info`가 되지 않음. `reopen`이 `needs_info` 밑의 `limit` 잎을 엶. `closed_by`의 사실을 대체하면 마디와 닫혀 있던 부모가 다시 열림. 추정을 기각하면 `options` 마디가 다시 열림.
- 표시: `internal` 개체로 찍어 낸 마디는 집합 마디와 틀이 `public`이어도 `internal`임. `internal` 부모 아래 `public` 글로 만든 자식은 `public`임. `local`에서 질문을 고친 `public` 마디가 `internal`이 됨. 표시 없는 `set_alias` 거부, `aliases_of`가 별칭마다 표시를 돌려줌.
- 집합: 대상 3개와 틀 2개에서 하위 마디 6개와 `stamp_slot`, 두 번 찍어도 6개, 남은 마디 수가 모자라면 틀이 뒤에서 줄고 `trimmed`가 남음, 틀 하나도 못 넣으면 하나도 찍지 않음, `collect`의 열과 닫히지 않은 칸.
- 개체: 이름만으로 만든 개체에 나중에 `--entity-code`를 주면 같은 번호로 식별자가 붙고, 그 번호를 대상으로 둔 마디와 주장이 그대로 맞음. 같은 이름인데 다른 식별자면 새 개체. `update_entity`로 이름·종류·표시를 바꾸려 하면 거부. 외부 식별자 → 별칭 → 정규화 이름 순의 풀기, 같은 이름으로 두 번 `ensure`해도 개체 하나, 비슷한 이름은 합쳐지지 않음, 다른 개체를 가리키는 별칭 거부, `tele add --entity`가 개체 줄을 만듦, 없는 `--subject` 거부.
- 순서: 지켜보기가 크기보다 먼저, 크기가 깊이보다 먼저, 재지 않은 마디의 자리, 같은 조건에서 `order`. 같은 입력에 항상 같은 순서.
- `scope`를 바꾸면 `not_found`인 후손이 다시 열림. `watch --off` 뒤의 순서.

이 작업에는 모델 호출이 없다. 모델이 닫자고 제안하는 길(`propose_close`)과 고장 모델의 경우는 T06, T07에서 다룬다. 이 작업은 그때 쓰일 `close.check`가 장부의 주장 없이는 어떤 마디도 닫지 않는다는 것을 고정한다(자식이 모두 멈춘 마디는 `needs_info`로 보류한다).
