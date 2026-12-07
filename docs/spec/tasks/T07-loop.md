# T07. 루프와 보고

## 목표

01의 상태 기계를 만들어 질문 하나가 아젠다 → 조사 → 장부 → 보고까지 화면 없이 돌게 한다. 멈춘 실행은 파일만 접어 이어 가고, 보고의 문장은 코드가 장부와 대조한다.

## 만들 파일

- `src/telescope_cli/loop/machine.py`, `limits.py`, `permissions.py`, `bounds.py`(멈춤 기준의 틀. 01의 "멈춤 기준과 경계" 가운데 이 작업의 범위만)
- 고치는 파일: `agenda/priority.py`(`next_node`에 다시 연 마디를 맨 뒤로 보내는 인자), `loop/policy.py`(`bounds`가 뺄 선택지와 `step.options_cut`), `agenda/schema.py`(`round`, `bound`, `origin: code`)
- `src/telescope_cli/report/build.py`, `render.py`, `report/check.py`(T06의 `check_text`에 `check_sentence`를 더한다)
- `src/telescope_cli/ops/session.py`(T01의 것에 더한다)
- `cli.py`에 `ask`, `run`, `stop`, `status`, `switch`, `pending`, `approve`, `deny`, `level`, `report` 명령
- `runlog.py`에 `action`, `claims`, `node`, `user_op`, `approval`, `mode`, `cut` 사건 쓰기
- `tests/fixtures/loop/`(지어낸 내부 자료 XML, 공시 XML, 고친 `tele.toml`, FakeLLM 대본. 내부 자료에는 본문, 제목, 수치, 거기에만 나오는 이름, 파일 이름에 표지 문자열을 심는다)
- `tests/test_loop_machine.py`, `test_loop_limits.py`, `test_loop_permissions.py`, `test_loop_bounds.py`, `test_report_build.py`, `test_report_check.py`, `test_report_render.py`, `test_ops_session.py`

## 요구 사항

1. `loop/machine.py`의 단계
   - 단계와 전환은 01의 "상태 기계" 표를 따른다. 전환마다 `stage` 사건과 이유를 쓴다. 현재 단계는 실행 기록의 마지막 `stage` 사건에서 구한다.
   - `intake`: 이 작업에서는 명령만 받는다. 자연어 해석은 T13이다.
   - `recall`: 모델 없이 `recall` 행동의 함수로 관련 주장을 발행일과 함께 보인다.
   - `agenda`: 뿌리 마디(`trigger` 포함)를 만들고 `plan` 걸음을 마디 하나씩 돌린다. 깊이, 가지, 마디 수 한도에서 멈춘다. `plan`이 실패한 마디는 잎으로 남는다.
   - 뿌리 마디의 `kind`는 `--kind`의 값이고 기본값은 `locate`다(`# 미정: U37`). `trigger.type`은 코드가 정한다: `--file`이나 `--url`이 있으면 `document`, 없으면 `question`, `--trigger event|entity`를 주면 그 값이다. 뿌리의 `plan`이 실패하면 계기 글을 질문으로 하는 잎 하나로 조사한다.
   - 대상이 집합인 마디에는 `plan`을 한 번 돌려 틀을 받고 `agenda.expand.stamp`가 대상 × 틀로 하위 마디를 찍는다. `plan`이 실패하면 집합 마디의 질문을 틀 하나로 쓴다. 찍어 낸 마디에는 `plan`을 돌리지 않는다. 줄어든 틀의 수는 실행 기록에 남긴다.
   - `plan`이 낸 개체 요청은 `notes.resolve.ensure`로 정한다. 모델 호출 한도에 닿으면 남은 마디를 잎으로 두고 `review`로 간다.
   - `review`: `--yes`가 없으면 나무를 보이고 `waiting_user`로 실행을 끝낸다. 확정하면 모든 마디에 `approved: true`인 새 줄을 쓴다.
   - `synthesize`: 잎에서 위로 마디마다 `synthesize` 걸음을 돌리고 8~10의 보고를 만든다. 모델 호출 한도에 닿은 뒤와 걸음이 실패한 마디에서는 모델을 부르지 않고 틀 문장만 쓴다.
2. 마디 주기는 01의 "마디 주기" 표의 순서다: `agenda.priority` → `policy.options` → `choose` → `actions.registry.execute` → 뒤따를 걸음 → `ledger.store.append` → `agenda.close`.
   - `choose`가 실패하면 실패를 기록하고 `policy.default_choice`를 쓴다. `None`이면 행동 없이 걸음을 끝낸다.
   - 표시 검사로 막힌 걸음은 01의 "멈춤 조건" 표대로 다룬다. `choose`가 `blocked_label`로 막히면(대상 마디가 `internal`이고 `internal_model`이 없음) 모델 없이 `policy.default_choice`를 쓴다. `agenda` 단계의 `plan`이 같은 사유로 막히면 그 마디를 잎으로 둔다. 뒤따른 걸음이 `blocked_label`로 실패하면 그 서명을 소진한 것으로 보고 다음 주기로 간다. `policy.options`가 표시 검사로 뺐거나 막힌 선택지가 있고 남은 선택지가 없을 때만 마디를 `limit`(`blocked_label`)로 둔다. `policy.options`가 뺀 수는 `choose`의 `step` 줄에 `options_blocked`로 남긴다.
   - `external_not_allowed`로 막힌 걸음(걸음 도중 `local`로 바뀜)은 서명과 `failures`에 세지 않고 다음 걸음 경계에서 다시 돈다.
   - 닫는 조건은 마디 주기마다 확인한다. 닫는 것은 조건을 채웠고, `propose_close`가 왔거나 그 마디에 읽지 않은 탐색 결과의 `read` 선택지가 남지 않았을 때다(01의 "닫는 시점"). 잎이 아닌 마디는 자식이 모두 열림이 아니게 되면 01의 표대로 `answered` 또는 `hold`(`needs_info`)로 판정한다(`close.apply`). 마디의 상태를 `limit`나 `hold`로 바꾸거나 다시 열 때마다 그 부모에 `close.apply`(부모가 닫혀 있으면 `close.recheck`)를 돌려 부모 사슬을 다시 판정한다.
   - 모델 호출 한도는 호출마다 호출 직전에 본다. 행동 중간에 닿으면 남은 조각을 `chunks_skipped`와 `redo`에 적고 그 주기를 끝낸다.
   - 승인이 필요한 행동은 실행하지 않고 대기열에 올린 뒤 마디를 `hold`(`pending`)로 두고 다음 마디로 간다.
   - T05의 `dropped` 항목은 사유와 함께 `ledger.store.reject_item`으로 넘긴다. 다른 길로 `rejected.jsonl`에 쓰지 않는다.
   - 걸음이 낸 요청에는 실제로 보낸 묶음의 표시(`record.label`)를 `ctx.bundle_label`로 넘긴다. 마디 요청과 개체 요청의 `label`에도 합친다.
   - 전송 모드는 걸음 경계마다 `tele.toml`에서 다시 읽어 `ctx.mode`에 둔다. 직전 걸음 때와 다르면 `mode` 사건(`from`, `to`, `at`)을 쓰고 다음 걸음부터 적용한다. 한 주기의 묶음 조립, 표시 계산, `gate.route`는 모두 `ctx.mode`를 쓰고 파일을 다시 읽지 않는다. 모드를 읽어 정하는 곳은 여기와 실행 밖 조작(`ops.session`의 `ask`, `say`)뿐이다. `local`로 바뀐 것을 걸음 도중에 막는 읽기는 `gate.send`(T05)와 `actions.source`(T08)에만 있다. 실행을 시작할 때 이전 실행에 마지막으로 적힌 모드와 다르면 `run_start` 바로 뒤에 `mode` 사건을 쓴다(`# 미정: U42`).
   - `choose`가 실패해 `policy.default_choice`를 쓸 때, 코드가 마디 질문에서 만든 검색어의 표시는 그 마디의 `label`이다.
3. 원자적 기록: 걸음 하나의 결과는 확인이 모두 끝날 때까지 메모리에만 둔다. 쓰는 순서는 `calls.jsonl` → 장부 → `agenda.jsonl` → `pending.jsonl` → 실행 기록(`step`, `action`, `claims`, `node`)으로 고정한다. 중단된 걸음은 `outcome: aborted`인 `step` 사건만 남긴다. 재개할 때 `step` 사건이 없는 `step_id`의 줄을 찾으면 `aborted`로 적고 그 걸음을 다시 돌리지 않는다.
4. 계수기와 멈춤
   - 다시 찾기(01): 열린 마디가 없어 `all_closed`로 멈추려 할 때, 실행 한도가 남았으면 `hold`(`needs_info`) 마디 밑의 `limit` 잎을 다시 열고(`counters`를 0으로) 조사를 잇는다. 한 실행에서 같은 마디는 한 번만 연다. 사용자가 보류한 마디와 답을 기다리는 마디는 열지 않는다. 다시 연 마디는 `agenda.priority`의 순서에서 지켜보기 표시와 관계없이 맨 뒤로 보낸다(`exclude`가 아니라 뒤로 미루는 인자). 대상은 T04의 `ops.agenda.revisit_targets`로 구한다. 다시 연 마디의 `search`와 `read`는 같은 서명이라도 마지막 호출의 `corpus_rev`가 지금과 다르면 다시 고를 수 있다(01의 "다시 찾기"). 열린 마디가 없고 승인 대기와 다시 찾을 잎이 함께 있으면 `waiting_user`로 멈추기 전에 먼저 다시 찾는다. `revisit` 사건(`node_ids`, `trigger: idle`)을 쓴다. `--revisit`은 실행을 시작할 때 같은 일을 하고 `trigger: user`로 쓴다. 다시 열 대상이 없을 때만 `all_closed`다.
   - 마디의 `counters`는 마디 주기마다 새 줄로 올린다. `node_steps`는 주기의 수이고 `max_model_calls`는 재시도를 포함한 호출 수다. 새 정보 열쇠(12)가 하나라도 생기면 `idle`을 0으로 돌린다. 새 주장이 들어가도 열쇠가 모두 이미 있던 것이면 `idle`을 올린다. 걸음 실패는 `failures`를 올리고 성공하면 0으로 돌린다.
   - 01의 "멈춤 조건" 표의 조건과 이유를 모두 만든다. 마디의 `idle_node`에서는 부재 조건을 채웠는지 `agenda.close`에 묻고, 아니면 `limit`(`no_new_claims`)다.
   - 실행이 끝나면 `run_end`에 `stop_reason`, `counts`, `cost`를 쓴다. 한도로 멈춘 실행도 `synthesize`를 거친다. `waiting_user`와 `user_stop`은 `paused`로 가고 보고를 만들지 않는다.
5. `loop/limits.py`: `Counters.from_run(ws, run_id)`가 실행 기록을 접어 모델 호출 수(재시도 포함), 수집 건수, 질문 수(`max_questions`), 비용(토큰 수 × 별칭의 `cost_in`, `cost_out`)을 구한다. `agenda`, `investigate`, `synthesize` 단계와 `tele report`가 같은 계수기를 본다. `exceeded() -> stop_reason | None`. `max_cost`가 0이면 비용을 보지 않는다. 계수는 실행 단위이고, 이어 가기는 `resumed_from`을 가진 새 실행이다(`# 미정: U39`).
6. `loop/permissions.py`
   - `allowed(action_needs, level) -> bool`. 수준은 `ask` < `collect` < `auto`다. `allow_external`은 수준으로 풀리지 않는다.
   - `enqueue(ws, request)`, `fold(ws)`, `decide(ws, req_id, approved)`: 02의 `pending.jsonl` 모양으로 같은 `req_id`의 새 줄을 추가한다. 이 작업은 `branch`와 `question`을 다룬다(`fetch`, `external_query`는 T08).
   - `branch`를 승인하면 마디에 `approved: true`를, 거절하면 `hold`(`user_drop`)를 쓴다. `question`은 승인하면 `done`으로 닫고 마디를 다시 연다. 마디를 다시 열 때도 부모 사슬을 다시 판정한다(`needs_info`인 조상은 `open`이 된다). 질문의 답은 사용자가 `tele premise`로 적는다.
7. 실행 표시: 조사를 시작할 때 `.run`에 프로세스 번호를 쓰고 끝나면 지운다. `.run`이 있고 그 프로세스가 살아 있으면 두 번째 조사는 시작하지 않는다. 죽은 프로세스의 `.run`은 치우고 이어 간다. `.stop`은 걸음 경계마다 확인하고, 있으면 지운 뒤 `user_stop`으로 멈춘다. Ctrl-C 한 번은 `.stop`과 같고, 두 번이면 걸음을 `aborted`로 끝낸다.
8. `report/check.py`: `check_sentence(sentence, ledger, entities) -> (통과한 문장 | None, 사유)`. 01의 "보고 문장 규칙" 1~4를 순서대로 본다.
   - 가리킨 주장이 없거나, 현재 판이 아니거나, `review_needed`나 `rejected` 표시가 있으면 버린다. 기각된 추정에 기댄 제안도 버린다.
   - 자리표시(`{C3.value}`, `{C3.period}`, `{E2}`)를 장부와 개체의 값으로 채운다. 채우기 전의 문장에 숫자가 남아 있으면 버린다.
   - 자리표시 밖의 고유명사는 `search.tokenize`로 뽑아 가리킨 주장의 인용이나 개체 이름에 있는지 본다.
   - 한 문장의 주장이 01의 세 묶음 가운데 둘 이상에 걸치면 버린다. `tag`는 모델의 값을 쓰지 않고 코드가 주장의 종류와 `assumed`로 정한다.
   - 성격이 `plan`, `outlook`, `report`인 사실을 가리키는 문장은 `actual`·`term` 사실과 섞였으면 버린다. 아니면 코드가 "{말한 주체}가 {발행일}에 밝힌 {계획|전망|보도}" 머리말을 붙이고 `tag`를 `fact_stated`로 단다(01의 규칙 8).
   - 규칙 2와 3의 검사는 T06의 `check_text`를 그대로 쓴다.
9. `report/build.py`: `build(ws, run_id, root, node=None) -> Report`.
   - 아젠다의 **모든** 마디를 나무 순서로 `nodes`에 넣는다. `answered`가 아닌 마디는 `unanswered`에 넣고 상태 줄을 코드가 쓴다.
   - 부재 문장은 장부의 `scope_text`로 코드가 쓴다(`by: code`). 마디를 닫은 주장 가운데 통과한 문장에 쓰이지 않은 것은 틀 문장(항목, 값, 주장 번호)으로 덧붙인다. 틀 문장도 `check_sentence`의 규칙 2, 3, 8을 거친다.
   - 이후 자료 확인(01의 규칙 9): 이번 실행보다 앞선 실행에서 적힌 주장마다 `freshness(ws, run_id, claim) -> bool`을 구해 `evidence.freshness_checked`에 넣고, 거짓이면 "{발행일} 기준. 이후 자료는 확인하지 않았다"를 `by: code`로 붙인다. `recall` 단계의 출력도 같은 함수를 쓴다.
   - 제안의 `unverified`가 빈 목록이면 근거 줄에 "확인하지 못한 것을 적지 않았다"를 붙인다. `restated`가 `not_marked`인 수치의 근거 줄에는 "재작성 표기 없음"을 붙인다.
   - `evidence`에는 문장이 가리킨 주장과 그 `deps`를 끝까지 따라가 담는다. `counts`에 걸음 수, 걸음 실패 수, 대조 탈락 수, 버린 문장 수, 한도에 닿은 마디 수를 넣는다.
   - `reports/<report_id>.json`을 02의 모양으로 새 번호에 쓴다. 이전 보고 파일은 고치지 않는다.
10. `report/render.py`: `to_terminal(report)`와 `to_json(report)`. 터미널 출력은 문장 끝에 주장 번호와 종류 표시를, 사실 아래에 인용 줄과 발행일을 보인다. 답하지 못한 질문과 집계, 기준 시점을 끝에 붙인다. Markdown은 T13이다.
11. `ops/session.py`와 명령. 명령은 함수와 일대일이고 `cli.py`에는 로직을 두지 않는다.
    - `tele ask "<글>" [--file F --label public|internal] [--kind K] [--trigger T] [--yes]`: `--file`은 먼저 적재한다(T02). `--file`이 있으면 `--label`이 필수이고, 없으면 적재하지 않고 실패한다. 파일의 표시를 전송 모드로 정하지 않는다. 뿌리 마디의 `label`은 계기 글의 표시이고 계기 문서의 표시는 합치지 않는다(`# 미정: U48`). 계기 문서는 묶음에 문서 카드로 따로 들어간다. 이미 아는 것과 아젠다 초안을 보인다. `--yes`면 조사와 보고까지 간다.
    - `tele run [--node A] [--steps N] [--revisit]`: `review`에서는 확정으로 보고 조사한다. `paused`에서는 파일을 접어 이어 간다. `--steps`는 이번 실행의 걸음 수 상한이다. `--revisit`은 아래 "다시 찾기"의 사용자 요청이다.
    - `tele switch [external|local]`(`ops.session.switch`): 인자가 없으면 현재 모드, 이후 입력 글의 표시, 호출이 가는 별칭을 보인다. 인자가 있으면 검사한 뒤 `tele.toml`의 `mode`만 고친다. `allow_external = false`에서 `external`은 거부한다. `internal_model`이 없거나 그 별칭이 외부 전송이면 `local`은 거부한다. 거부는 이유와 고칠 설정 이름을 밝히고 아무것도 바꾸지 않는다. 같은 모드로 바꾸면 아무것도 쓰지 않는다. 조사가 돌고 있어도 받을 수 있고, 루프가 다음 걸음 경계에서 반영한다. `user_op` 사건은 다른 조작과 같이 남는다. `internal_model`이 없고 `internal` 문서가 있으면 `switch`, `status`, 조사를 시작할 때의 첫 진행 줄이 "내부 자료는 읽지 않는다"는 경고 한 줄을 낸다.
    - `tele ask`의 계기 글과 손으로 만든 줄의 표시는 그 명령을 받은 때의 모드로 정한다(`labels.for_input`). 명령 하나는 모드를 한 번만 읽는다.
    - `tele approve --all`은 `external_query`를 원문 없이 한꺼번에 승인하지 않는다. 건너뛰는 규칙과 알림은 T08이 더한다.
    - `tele stop`, `tele status`(현재 전송 모드, 단계, 멈춘 이유, 마디 상태별 수, 한도 사용량, 대기 중 승인 수), `tele pending`, `tele approve <요청|--all>`, `tele deny <요청>`, `tele level <수준>`(`tele.toml`의 `permission`을 고친다), `tele report [--node A]`(어느 단계에서든 현재 상태로 종합한다).
    - 조사 중에는 걸음마다 한 줄(전송 모드, 마디, 행동, 추가된 주장 수, 탈락 수)을 낸다. 가림 보기로 부른 걸음은 그 줄에 가린 수를 함께 낸다. 모든 명령은 `--json`을 받는다.
12. 멈춤 기준의 첫 구현(`loop/bounds.py`, 01의 "멈춤 기준과 경계", 03의 D24). 이 작업은 구조 규칙과 보고의 구분만 넣는다. 크기 규칙(기준선, 노출, 충분성, 신호, 페이드아웃)은 T08~T12다. 그 자리는 함수 틀만 두고 "기준선 없음"으로 판정한다.
    - `bounds.py`는 순수 함수만 둔다. 장부, 아젠다, `calls.jsonl`, 실행 기록을 읽어 판정과 사건 줄을 돌려주고, 쓰기는 `loop.machine`이 3의 원자적 기록 순서로 한다. 모델과 네트워크를 쓰지 않는다.
    - **정보 열쇠**: `info_key(claim) -> tuple | None`를 01의 열쇠 표대로 만든다. 수치 사실의 열쇠에는 값을 넣지 않고, 파생 주장(대응, 부재, 계산, 추정, 제안)은 `None`(새 정보로 세지 않음)이다. 걸음이 낸 사실 가운데 이 워크스페이스에 처음 나온 열쇠가 있거나, 같은 열쇠의 값이 허용 범위(기준선이 없으므로 T = 0)를 넘게 다르면 "새 정보"다. `idle_node`와 `idle_run`은 새 열쇠가 없는 걸음을 센다. 사유 이름은 `no_new_claims` 그대로다. 포화의 비율 판정과 한계 수익 미루기는 만들지 않고 `[saturation].ratio`가 거짓이라고 본다(`# 미정: U58`).
    - **개체 전파 1회**: `propagated(ws, entity_id) -> bool`을 모든 실행의 `calls.jsonl`(`neighbors`)과 `agenda.jsonl`(그 개체가 대상인 마디 밑에 다른 대상의 하위 마디)을 접어 구한다. 참인 개체의 `neighbors` 선택지와 그 개체로 새 라운드를 만드는 `propose_branch`를 `policy.options`에서 뺀다(`already_propagated`). `find_source`는 (개체, 연결 장치, 기간)마다 워크스페이스 전체에서 한 번으로 거른다(반증 탐색과 `origin: user` 마디는 예외. `ok: true`인 호출만 센다). `origin: code` 마디는 전파 판정에 세지 않는다. `neighbors`와 `find_source` 행동이 아직 없어도 판정 함수와 거르기는 이 작업에서 만든다.
    - **라운드**: 마디를 만들 때 01의 라운드 표대로 `round`를 적는다. 관계 노트가 없으므로 대상이 부모와 다른 마디의 근거는 `basis_claims`와 `plan`이 새 이름을 받은 인용의 주장뿐이다(01의 "구현 순서"). 라운드가 0보다 큰 가지에는 전파 1회, `max_rounds`, 시계를 검사한다. `plan`은 `agenda` 단계에서만 부른다.
    - **시계**: `propose_branch`의 질문 기간이 `as_of + forward_quarters`분기를 넘으면 `cut`(`out_of_horizon`)으로 남긴다. 추정의 `target_time`이 넘으면 `ledger.verify`가 `tele.toml`로 판정해 `rejected.jsonl`에 `out_of_horizon`으로 남긴다(`ledger`는 `loop`를 불러오지 않는다. `horizon_end`는 `ledger`에 두고 `loop.bounds`가 불러 쓴다). 과거 쪽, 사용자가 만든 마디, 계기 문서의 기간은 보지 않는다.
    - **`cut` 사건**: 가지 제안이 위 규칙으로 막히면 마디를 만들지 않고 02의 `cut` 사건(`cut_id`, `rule`, `proposed`, `basis`, `label`)을 쓴다. 승인 대기에 올리지 않는다. `max_nodes`를 세지 않는다. 선택지에서 뺀 수는 `choose`의 `step` 줄에 `options_cut`(사유별 수)으로 남긴다.
    - **종합 예약분**: 조사 단계는 `max_model_calls`에서 `agenda` 사용분과 마디 수 × 1을 뺀 만큼만 쓴다. 남은 몫에 닿으면 `limit_calls`로 `synthesize`에 간다.
    - **입력 해시 기반 다시 열기**: 4의 다시 찾기(`trigger: idle`)는 01의 입력 해시(기준선이 없으므로 `corpus_rev`만 든다)를 `revisit` 사건의 `input_hash`에 적는다. 어느 실행에서든 같은 마디를 같은 `input_hash`로 연 줄이 있으면 자동으로 다시 열지 않는다. `--revisit`(`trigger: user`)는 이 제한을 받지 않고 `input_hash`가 `null`이다.
    - **`stop_kind`와 경계 보고**: `run_end`에 `stop_kind`를 01의 표대로 위에서부터 처음 맞는 것으로 적는다(이 작업에서는 `answered`, `frontier`, `budget`, `waiting`, `user`만 나온다. `frontier`는 열쇠 기준 idle로 멈춘 마디와 실행의 `no_new_claims`에서 나온다). 블록은 `loop.bounds`가 계산해 `report.build`에 인자로 넘기고 `run_end.bounds`에도 남긴다. `report`는 `loop`를 불러오지 않는다. 끝난 실행 없이 `tele report`로 만든 보고의 `stop_kind`는 `user`다. 블록에는 02의 `bounds` 블록 가운데 `stop_kind`, `baseline`(`status: not_applicable` 또는 `unresolved`), `residual`(`R: null`, `undetermined_because: no_baseline`, `may_change: true`), `boundary`(`cut` 사건과 코드 경계로 멈춘 마디), `held_out`, `size_scope`, `defaults_only`를 채운다. 보고의 첫 줄은 `stop_kind`, 이어서 "기준치 미확정: 크기 기반 판정을 쓰지 않았다. 멈춤은 구조 조건(전파 1회, 라운드, 포화)과 횟수 상한에 따른 것이다"와 "남은 조사로 결론이 바뀔 수 있다"를 코드가 쓴다. `budget`인 실행이 답한 실행처럼 보이지 않게 한다.
    - 크기 규칙의 함수(`baseline`, `exposure`, `sufficient`, `signals`, `fade`, `residual`)는 이름과 반환 모양만 두고 "판정 불가"를 돌려준다. 뒤의 작업이 채운다.

## 하지 않을 것

- 외부 수집과 `fetch`·`external_query` 승인을 만들지 않는다(T08). `tele ask --url`은 T11이다.
- 계산, 대응, 부재 주장을 만드는 행동을 더하지 않는다(T09, T10). 부재가 필요한 닫기는 이 작업에서 `limit`로 끝난다.
- `tele say`, Markdown 내보내기, 터미널 화면을 만들지 않는다(T13).
- 멈춤 기준의 크기 규칙(기준선, 노출, 충분성, 신호와 두 단계 훑기, 페이드아웃, `materiality_bounded`)과 `tele bound`를 만들지 않는다(T08~T12). 멈춤 판정에 모델이 쓴 산식이나 `size.ratio`를 쓰지 않는다.
- 프로세스 메모리에만 있는 상태를 두지 않는다. 마디 종류나 과제 이름으로 갈라지는 흐름을 두지 않는다.
- 탈락한 사실을 추정으로 낮추지 않는다. 걸음 실패를 빈 결과로 세지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_loop_machine.py tests/test_loop_limits.py tests/test_loop_permissions.py tests/test_loop_bounds.py \
  tests/test_report_build.py tests/test_report_check.py tests/test_report_render.py tests/test_ops_session.py
```

손으로 볼 것(모델 별칭을 등록한 뒤):

```bash
tele new ws && cd ws
tele add 내부자료.xml --date 2026-11-01 --label internal
tele add 공시.xml --date 2026-11-14 --label public
tele ask "A사의 주요 고객은 어디에 적혀 있는가"
tele run --steps 5; tele status
tele run && tele report
```

테스트에는 다음 경우가 있어야 한다.

- 다시 찾기: 자식이 모두 한도에 닿은 마디가 `needs_info`가 되고 보고에 "추가 정보 필요"로 나옴. 같은 실행의 유휴 시간에 그 잎이 한 번만 다시 열리고, 그 사이 적재된 자료로 사실이 붙으면 위 마디가 `answered`가 됨. `--revisit`이 `trigger: user`로 바로 엶. 사용자가 보류한 잎은 열리지 않음.
- 끝까지 돌기: FakeLLM 대본으로 질문 하나가 `all_closed`로 끝나고, 보고의 모든 내용 문장이 실재하는 주장 번호를 가진다.
- 모델을 바꿔도 같은 절차: 같은 fixture 워크스페이스와 같은 질문을 FakeLLM 대본 둘(가지와 고르기를 많이 내는 대본, 가지 하나와 `none`·빈 응답이 섞인 대본)로 돌린다. 두 실행 모두 `stage` 사건의 순서가 01의 전환 표 안에 있고, `tele verify`가 통과하고, 보고에 모든 마디가 상태와 함께 나오고, 내용 문장이 모두 주장 번호를 가진다. 달라지는 것은 주장 수, 마디 수와 깊이, `counts`뿐임을 단언한다. 같은 대본을 외부 명령 어댑터(T05)로도 한 번 돌려 결과 모양이 같음을 본다.
- 아젠다: `--kind`가 없는 뿌리가 `locate`, `--file`이 있으면 `trigger.type`이 `document`, 뿌리의 `plan` 실패 뒤 잎 하나로 조사, 집합 마디에서 `plan`이 한 번만 불리고 찍어 낸 마디에는 불리지 않음, `agenda` 단계에서 호출 한도에 닿으면 `review`로 감.
- 닫기: 조건을 채웠어도 읽지 않은 탐색 결과가 남았으면 열려 있고 `propose_close` 뒤에 닫힘. 대상이 다른 사실 하나로는 닫히지 않음.
- 재개: `--steps`로 멈춘 뒤 새 프로세스에서 이어 가도 같은 서명의 행동을 다시 실행하지 않는다. `.stop`으로 멈춤, 죽은 프로세스의 `.run` 치우기, 중단된 걸음이 부분 결과를 남기지 않음.
- 멈춤: `node_steps`, `no_new_claims`, `step_failures`, `no_options`, `blocked_label`, `limit_calls`, `waiting_user` 각각의 상태와 이유. `internal_model`이 없을 때 `internal` 구역의 읽기가 막혀도 `public` 구역의 선택지가 남아 있으면 마디가 계속 조사되고, 남은 선택지가 없을 때만 `blocked_label`임. `options_blocked`가 `step` 줄에 남고 경고 한 줄이 나옴. 한도로 멈춘 뒤에도 보고가 나오고 모델은 더 불리지 않음. 긴 구역을 읽는 중에 호출 한도에 닿으면 남은 조각이 `chunks_skipped`로 남음. 마디마다 `ask_user`를 고르는 대본에서도 질문은 마디당 1건, 실행당 `max_questions`건을 넘지 않고 다른 마디는 계속 조사됨.
- 권한: 수준 `ask`에서 가지 제안이 대기열로 가고 다른 마디는 계속 조사됨, 승인 뒤 그 마디가 조사됨, 거절하면 `hold`로 남음.
- 고장 모델 5종(스키마 위반, 없는 번호, 목록 밖 행동, 같은 행동 반복, 빈 응답)을 모든 걸음에 끼워도 실행이 `run_end`와 정해진 `stop_reason`으로 끝남. `claims.jsonl`에는 `tele verify`를 통과하는 줄만 있고, 실패와 탈락의 수가 보고의 `counts`와 맞음.
- 보고: 아젠다의 모든 마디가 상태와 함께 나옴, 자리표시 밖에 숫자가 남은 문장 버림, 없는 주장 번호 버림, 사실과 추정이 섞인 문장 버림, 재검토 표시가 붙은 주장을 가리킨 문장 버림, 쓰이지 않은 닫는 주장의 틀 문장, 버린 문장 수. `outlook` 사실을 단정문으로 쓴 문장에 머리말과 `fact_stated`가 붙음, `actual` 사실과 섞은 문장 버림. 이전 실행의 주장을 쓴 문장에 이후 탐색이 있을 때와 없을 때의 `freshness_checked`와 문구.
- 전송 모드: `local`로 바꾸는데 `internal_model`이 없으면 실패하고 `tele.toml`이 그대로임. `allow_external = false`에서 `external`로 바꾸면 실패함. `--steps`로 끊어 가며 걸음 경계에서 `external` → `local` → `external`로 바꾸면 `mode` 사건이 두 번 남고, 각 `step` 줄의 `mode`가 그때의 값이며, `local` 구간에서는 외부 전송 별칭의 어댑터가 한 번도 불리지 않음. 실행 밖에서 바꾼 모드는 다음 실행의 `run_start` 뒤에 `mode` 사건으로 남음. `status`와 진행 줄에 현재 모드가 있음. 걸음 도중(묶음을 만든 뒤, 호출 전)에 `local`로 바꾸면 그 걸음의 외부 어댑터가 불리지 않고 `external_not_allowed`로 남으며, 서명과 `failures`가 그대로이고 다음 걸음이 `internal_model`로 돎. `--file`이 있는데 `--label`이 없는 `ask`는 실패하고 아무것도 적재하지 않음.
- 표지 문자열: 표지 문자열을 심은 내부 자료와 공시로 질문 하나를 끝까지 돌린다(`external` 모드, 역할의 별칭은 외부 전송, `internal_model`은 내부 별칭, 나간 내용을 모으는 가짜 어댑터). 외부 별칭이 받은 내용 어디에도 표지 문자열이 없다. 모드를 `local`과 `external`로 오가며 돌린 뒤에도 없고, `local`에서 입력한 계기 글과 전제의 글도 `external`로 돌아온 뒤 외부 별칭이 받은 내용에 없다. 가려진 `choose`가 목록 안의 선택지를 내고 조사가 이어진다(나가는 검색어는 T08에서 본다). 심는 곳을 넓혀 같은 실행에서 함께 본다: `local`에서 입력한 뿌리 아래 가려진 `plan`이 만든 `public` 자식의 `plan`과 `choose`에 조상 질문 글이 없음, 가려진 `plan`이 가림 카드의 개체를 `target`으로 고른 마디의 `choose`에 그 개체 이름이 없음, `internal` 개체로 찍어 낸 마디의 질문 글이 없음, `local`에서 나온 검색어 원문이 `external`로 돌아온 뒤의 결과 한 줄에 없음, `internal` 질문의 마디에서 나온 계산의 `item`과 부재의 `scope_text`가 없음(T09, T10 뒤에 더한다), 내부 파일 이름과 실패한 행동의 오류 글이 없음.
- 멈춤 기준(12): 같은 값을 다른 문서에서 다시 자르는 고장 대본이 열쇠 기준 `idle_node`로 멈추고 `node_steps`까지 돌지 않음. 순환 관계(A → B → A)를 `basis_claims`로 잇는 가지를 내는 대본이 유한 걸음에 끝나고, `tele run`으로 이어 가도 같은 개체를 다시 펼치지 않음(`already_propagated`의 `cut`). 같은 (개체, 연결 장치, 기간)의 `find_source`가 두 번째 마디에서 빠짐. 시계 밖의 가지 제안이 `cut`(`out_of_horizon`)으로 남고 마디 수가 늘지 않음. `--steps`로 끊어 `tele run`을 되풀이해도 같은 잎이 같은 `input_hash`로 두 번 열리지 않고, 문서를 적재해 `corpus_rev`가 바뀌면 다시 열림. 조사 예산이 떨어져도 종합 예약분으로 `synthesize`가 모델로 돎. 예산으로 멈춘 실행의 보고 첫 줄이 `budget`이고 "결론이 바뀔 수 있다"가 붙음. 모든 `cut` 사건이 보고의 경계 표나 보류된 확장 후보에 나옴. 모델이 작은 분자의 `as_size` 계산을 내도 멈춤 판정이 바뀌지 않음. 입력 조합만 바꾼 계산이나 `scenario` 글만 바꾼 추정을 내는 대본이 열쇠 기준 `idle_node`로 멈춤. 열쇠 기준 idle로만 멈춘 실행의 `stop_kind`가 `frontier`이고, `step_failures`가 섞이면 `budget`임. 시계 밖의 추정이 `rejected.jsonl`에 `out_of_horizon`으로 남음.
- 표시: `internal` 문서에서 나온 주장이 든 묶음은 가림 보기가 아니면 외부 전송 별칭으로 나가지 않고, `internal_model`이 있으면 그쪽으로 돈다. `internal` 항목이 든 묶음에서 나온 추정은 `public` 주장만 가리켜도 `internal`이고, 그 추정이 든 묶음은 외부 전송 별칭으로 나가지 않는다(`--public-only` 내보내기는 T13에서 본다).
