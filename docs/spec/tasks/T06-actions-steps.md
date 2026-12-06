# T06. 행동과 걸음 종류

## 목표

모델이 고를 수 있는 행동을 닫힌 목록으로 등록하고, 워크스페이스 안의 행동과 걸음 종류 6개(`plan`, `choose`, `extract`, `estimate`, `propose`, `synthesize`)를 만든다. 마디 하나에서 가능한 선택지를 코드가 늘어놓게 한다.

## 만들 파일

- `src/telescope_cli/actions/__init__.py`, `actions/registry.py`, `actions/local.py`, `actions/record.py`
- `src/telescope_cli/steps/plan.py`, `choose.py`, `extract.py`, `estimate.py`, `propose.py`, `synthesize.py`
- `src/telescope_cli/loop/__init__.py`, `loop/policy.py`
- `src/telescope_cli/search/tokenize.py`
- `src/telescope_cli/ledger/absence.py`(`reads_done`, `scope_text`만. 최소 탐색 조건의 검사는 T10)
- `src/telescope_cli/report/__init__.py`, `report/check.py`(`check_text`만: 01의 보고 문장 규칙 2와 3. 나머지는 T07)
- 고치는 파일: `steps/bundle.py`(문장의 명사 토큰 번호 `L4.t1`, 마디·주장·개체·문서·구역 카드와 그 가림 카드를 함께 만드는 함수)
- `prompts/default/plan.md`, `choose.md`, `extract.md`, `estimate.md`, `propose.md`, `synthesize.md`
- `tests/fixtures/actions/`(지어낸 내부 자료 XML 하나와 공시 XML 하나. 내부 자료에는 본문, 제목, 수치, 거기에만 나오는 이름, 파일 이름에 표지 문자열을 심는다. 그 자료의 개체에 `internal` 별칭 하나를 둔다)
- `tests/test_actions_registry.py`, `test_actions_local.py`, `test_actions_record.py`, `test_loop_policy.py`, `test_search_tokenize.py`, `test_steps_plan.py`, `test_steps_choose.py`, `test_steps_extract.py`, `test_steps_estimate.py`, `test_steps_propose.py`, `test_steps_synthesize.py`, `test_prompts_default.py`, `test_report_check.py`, `test_ledger_absence.py`

## 요구 사항

1. `actions/registry.py`
   - `ActionSpec`: `name`, `args`(pydantic 모델), `blanks`(모델이 채울 수 있는 빈칸: `queries`, `text`, `kind`, `refs` 가운데), `needs`(`None`, `collect`, `auto`), `precondition(ws, node) -> 사유 | None`, `run(ws, node, args) -> ActionResult`.
   - `register(spec)`, `get(name)`. 등록되지 않은 이름은 `UnknownAction`이다. 이 작업은 아래 3, 4의 9개만 등록한다. 나머지 7개는 T08, T09, T10, T12가 같은 방식으로 더한다.
   - `signature(node_id, name, args) -> str`: 인자를 정규화(검색어의 앞뒤 공백 제거, 정렬, 중복 제거)한 뒤 해시한 앞 8자리다. `executed(ws, node_id) -> set[str]`는 `log/calls.jsonl`에서 구한다. `follow`가 `failed`이거나 `read.redo`가 비어 있지 않은 호출은 세지 않는다. 다만 같은 서명의 호출이 2건이면 소진된 것으로 본다(재시도 1번). 건너뛴 조각(`chunks_skipped`)만 남은 `read`는 횟수와 관계없이 이어 읽을 수 있다.
   - 인자가 없는 행동은 `signature_inputs(ws, node) -> 집합`을 `ActionSpec`에 두어 서명에 넣는다(01의 "행동"). `ask_user`의 서명은 `text`를 넣지 않는다.
   - `execute(ws, node, name, args, level) -> ActionResult`: 이름 → 인자 검사 → 서명 반복 → 전제 조건 → 권한 순으로 본다. 걸리면 실행하지 않고 `skipped`(`repeat`, `precondition`, `permission`)와 사유를 돌려준다.
   - `ActionResult`: `call`(02의 도구 호출 기록 한 줄), `follow`(뒤따를 걸음 종류와 그 입력, 없으면 `None`), `claim_requests`, `node_requests`, `pending`(승인 요청, 없으면 `None`), `skipped`, `note`(다음 묶음에 넣을 한 줄과 그 `label`. 표시는 거기 든 검색어, 구역, 마디 질문의 표시를 합친 값이다). 실패한 행동의 `error` 글은 `note`와 결과 한 줄에 넣지 않는다.
   - `log_call(ws, record)`: `log/calls.jsonl`에 추가하는 유일한 함수다. `run`은 이 함수를 부르지 않는다. 호출자가 뒤따른 걸음이 끝난 뒤 `follow`와 `read`의 `chunks_failed`, `chunks_skipped`, `redo`를 채워 한 번 쓴다.
2. 행동은 모델과 어댑터를 부르지 않는다. `actions`는 어댑터 모듈, `llm.base`, `llm.gate.send`, `steps.base.run_step`을 불러오지 않는다. `actions.source`(T08)만 `llm.gate.check_label`을 불러올 수 있다.
3. `actions/local.py`
   - `search`: `queries`(최대 5), 마디의 `scope`, `purpose`(`find`\|`counter`)를 받아 `search.rg`로 구역 텍스트와 표 행을 찾고 구역 단위로 모은다. `hits`, `results`(상한 50), `corpus_rev`, `query_label`을 기록한다. `query_label`은 모델이 쓴 검색어면 그 `choose` 걸음의 `record.label`, 코드가 채운 검색어면 재료의 표시를 합친 값이다. `after_as_of`인 문서는 결과에서 뺀다.
   - `outline`: 문서 하나의 구역 목차를 낸다.
   - `read`: 구역 하나의 문장 단위를 뒤따를 `extract`의 입력으로 돌려준다. 표 구역은 표 설명과 주석의 문장만 넘긴다(칸 경로는 T09). 한 번에 `max_chunks_per_read`개 조각까지만 넘기고 나머지는 `redo`에 남긴다. 같은 구역의 다음 `read`는 `redo`의 조각만 돌린다.
   - `recall`: 개체 또는 `queries`로 장부의 현재 판 주장을 찾아 발행일과 함께 낸다. 재검토 표시가 붙은 것은 표시와 함께 낸다.
4. `actions/record.py`
   - `draft_estimate`: 이 마디에 `purpose: counter`인 탐색 기록이 없거나, 결과가 있던 반증 탐색의 상위 `min_read_hits`개 구역을 읽지 않았으면(`absence.reads_done`) 전제 조건 미달이다. 통과하면 `estimate`를 뒤따르게 한다. 서명에는 기댈 주장 번호의 집합과 이 마디의 현재 판 추정 수를 넣는다.
   - `draft_proposal`: 이 마디와 하위 마디에 기각되지 않은 현재 판 추정이 없으면 전제 조건 미달이다. 통과하면 `propose`를 뒤따르게 한다. 서명에는 기댈 추정 번호의 집합과 이 마디의 현재 판 제안 수를 넣는다.
   - `propose_branch`: `refs`가 비었거나 깊이·가지·마디 수 한도를 넘으면 거부한다. 통과하면 `approved: false`인 마디 요청과 `branch` 승인 요청을 돌려준다. 수준이 `auto`면 승인 요청 없이 `approved: true`다.
   - `propose_close`: `agenda.close`의 판정을 그대로 쓴다. 미달이면 사유를 `note`에 담는다. 닫는 것은 호출자가 한다.
   - `ask_user`: `question` 승인 요청과, 마디를 `hold`(`ask_user`)로 두는 마디 요청을 돌려준다. 이 마디에 대기 중인 질문이 있거나 실행의 질문 수가 `max_questions`에 닿았으면 전제 조건 미달이다.
   - `ledger/absence.py`: `reads_done(ws, call, min_read_hits) -> bool`(탐색 하나의 상위 구역을 읽었는가. `redo`가 남은 읽기는 세지 않는다)과 `scope_text(ws, calls) -> str`(T10의 11과 같은 고정된 틀)을 둔다. 추정과 제안의 `counter.scope_text`는 이 함수로 만든다.
5. `search/tokenize.py`: `nouns(text) -> list[str]`. kiwipiepy로 명사와 영문·숫자 토큰을 뽑고, 한 글자 낱말을 빼고, 나온 순서를 지킨다. 분석기는 처음 쓸 때 한 번만 올린다.
6. `loop/policy.py`
   - `options(ws, node, level, limits) -> list[Option]`: 지금 가능한 선택지를 `O1`부터 최대 16개 낸다. `Option`은 행동, 고정된 인자, 채울 빈칸, 모델에게 보일 한 줄을 가진다.
   - 빼는 것: 전제 조건 미달, 이미 실행한 서명(빈칸 없는 선택지), 한도 밖, 승인으로도 풀 수 없는 것. 승인으로 풀 수 있는 행동은 남긴다.
   - 뒤따를 걸음이 표시 검사로 막힐 선택지도 뺀다. 뒤따를 걸음의 종류와 대상의 표시로 `llm.gate.route`에 미리 묻고, `GateBlocked`이면(대상이 `internal`인데 `internal_model`이 없음) 목록에서 뺀다. 뺀 수를 돌려주고 호출자가 `step.options_blocked`에 남긴다.
   - `options(…, masked=True)`: 가려진 `choose`에 줄 목록이다. `queries`나 `text` 빈칸이 있는 선택지 가운데 대상이 `internal`인 것을 뺀다. 코드가 채운 기준 검색어 선택지는 남긴다.
   - 순서는 고정이다: 기준 검색어의 `search`(빈칸 없음. 마디 질문의 명사와 대상 개체의 이름·별칭을 코드가 채운다. 검색어의 표시는 마디의 `label`, 개체의 `label`, 별칭마다의 `label`을 합친 값이다) → 아직 읽지 않은 탐색 결과의 `read`(결과 순서) → `search`(`find`) → `outline` → `recall` → `search`(`counter`, 마디 종류가 `estimate`나 `options`일 때만) → `draft_estimate` → `draft_proposal` → `propose_close` → `propose_branch` → `ask_user`. 넘치면 뒤에서 자른다.
   - `Option`은 모델에게 보일 한 줄과 함께 표시와 가림 줄을 가진다. 대상(구역, 문서, 주장, 개체)이 `internal`이거나 코드가 채운 검색어의 재료가 `internal`이면 선택지의 표시는 `internal`이고, 가림 줄은 행동 이름과 대상의 가림 카드, 검색어의 개수만 담는다.
   - `default_choice(options, node) -> Option | None`: `text`, `kind`, `refs`가 필요 없는 첫 선택지를 고른다. `queries`가 필요하면 `nouns(node.question)`의 앞 5개를 쓴다. 이 검색어의 표시는 그 마디의 `label`이다. 없으면 `None`이다.
   - 같은 입력에는 같은 목록이 나온다. 시각과 난수를 쓰지 않는다.
7. 걸음 종류는 모듈마다 셋을 가진다: `SPEC`(T05의 `StepSpec`), `build(ws, node, …) -> Bundle | list[Bundle]`, `to_requests(result, …)`. 입력과 출력 필드는 01의 "걸음 종류" 표를 따른다. 걸음 모듈은 파일을 쓰지 않고 서로 부르지 않는다.
   - `plan`: 마디와 조상 질문, `recall` 요약(최대 10), 개체 번호표, 남은 깊이와 가지 수를 넣는다. `children`은 `max_children`까지만 받는다. `kind`가 02의 마디 종류 밖이면 그 항목만 탈락한다. 결과는 `origin: model`인 마디 요청이고, 요청의 `label`은 실제로 보낸 묶음의 표시(`record.label`)다. 가림 보기로 불렀으면 `public`, 제목을 보인 가림 호출이면 `internal`이다. `target`으로 고른 개체의 표시는 마디의 `label`에 합치지 않는다. 그 개체는 마디 카드에서 따로 가려진다. 묶음에는 풀 마디를 `focus`로 넣는다.
   - `plan`의 `target`이 새 이름이면 코드가 계기 글과 묶음에 든 주장의 인용에서 글자 그대로 찾는다. 없으면 그 항목만 탈락한다(`bad_text`). 가림 보기로 부른 호출에서는 가려지지 않은 항목에서만 찾는다. 있으면 개체 요청(이름, 종류 `other`, 실제로 보낸 묶음의 표시와 그 이름을 찾은 항목의 표시를 합친 값)을 함께 돌려주고, 호출자가 `notes.resolve.ensure`로 개체를 정한다.
   - 집합 마디의 `plan`: 묶음에 대상 목록을 넣고, `children`을 `{대상}` 자리를 둔 질문 틀로 받는다. `question`에 `{대상}`이 없는 항목은 탈락한다. 결과는 `agenda.expand.stamp`에 넘길 틀 목록과 틀의 표시(`record.label`)다. 대상 이름이 들어간 마디의 표시는 `stamp`가 합친다(T04). 찍어 낸 마디에는 `plan`을 돌리지 않는다.
   - `choose`: 마디 카드, 선택지, 최근 행동 3건의 결과 한 줄씩, 직전 거부 사유, 남은 한도를 넣는다. 결과 한 줄의 표시는 그 행동의 대상, 결과 항목, 검색어(`query_label`)의 표시를 합친 값이고, 가림 카드는 건수(결과 수의 합계, 추가된 주장 수, 탈락 수)만 담는다. 검색어 원문과 검색어별 건수는 가림 카드에 넣지 않는다. 직전 거부 사유는 `note`의 `label`을 쓰고 가림 카드는 사유 이름만 담는다. 실패한 행동은 성공 여부만 넣고 `error` 글은 넣지 않는다. 묶음에는 고를 마디를 `focus`로 넣는다. 뜻 검사: `option`이 목록에 있는가(`out_of_list`), `refs`가 번호표에 있는가(`bad_handle`), `kind`가 그 선택지의 값 목록 안인가, 빈칸을 채운 뒤의 서명이 이미 실행한 것인가(`repeat`). 결과는 인자가 채워진 선택지 하나다.
   - `extract`: `read`가 준 문장을 T05의 나누기로 조각내 조각마다 한 번 부른다. `picks`의 `units`는 같은 구역의 연속 3문장까지만 받는다. `number`는 고른 문장 안의 수치 토큰이어야 한다. `speaker`와 `nature`는 02의 값 목록 안이어야 한다. `build`는 `nouns`로 문장마다 명사 토큰에 번호(`t1`…)를 붙여 보인다. `item`은 고른 문장의 토큰 번호 하나 또는 연속 범위이고, 코드가 그 범위의 글자를 원문에서 잘라 넣는다. 40자를 넘거나 `none`이면 `item`은 `null`이다. 모델이 쓴 글자는 `item`에 들어가지 않는다. 결과는 `loc`과 잘린 `item`을 가진 사실 요청이다. `quote`와 수치는 요청에 넣지 않는다(장부가 자른다). 수치 속성은 모두 `unknown`으로 둔다(T09). `none`은 실패가 아니라 "관련 없음"이다. 겹친 조각의 결과는 위치로 합친다.
   - `estimate`: 기댈 주장(최대 15), 반증 탐색 결과, 사용자 전제를 넣는다. `based_on`, `premises`의 주장, `counter`의 주장, `like`는 번호표에서만 받는다. 모델이 쓰는 수는 `value` 또는 `low`·`high`뿐이다. `unit`, `scale`, `currency`, `basis`는 받지 않는다(장부가 `like`에서 복사한다). `target_time`은 02의 기간 형식이어야 한다. `counter.calls`와 `counter.scope_text`는 코드가 이 마디의 `counter` 탐색 기록으로 채운다. 결과는 추정 요청 하나다.
   - `propose`: 기각되지 않은 추정과 반대 근거를 넣는다. `counter.calls`는 코드가 기댄 추정들의 `counter.calls`와 이 마디의 `counter` 탐색 기록을 합쳐 채운다. 결과는 제안 요청 하나다.
   - `estimate`와 `propose`의 `text`에는 뜻 검사에서 01의 보고 문장 규칙 2와 3(`report.check.check_text`)을 적용한다. 어긋나면 `bad_text`다. 통과하면 자리표시의 번호를 실제 식별자로 바꿔 요청에 담는다.
   - `synthesize`: 마디 카드, 그 마디의 현재 판 주장, 하위 마디의 통과한 문장을 넣는다. 결과는 문장 후보(`text`, `claims`, `tag`) 목록이다. 문장 검사는 하지 않는다(T07).
8. `prompts/default/*.md`: 걸음마다 하는 일, 출력 필드, "번호표의 번호만 쓴다, 문구와 수치를 옮겨 적지 않는다"는 규칙을 적는다. 회사, 사건, 산업의 이름과 과제의 단계 순서를 넣지 않는다. 예시는 `A사` 같은 자리 이름만 쓴다.
9. 각 걸음의 묶음은 표시를 가진 항목으로만 조립한다. 주장 카드는 그 주장의 `label`을 쓴다. 개체 카드는 이름과 종류를 개체의 `label`로, 별칭은 별칭마다 `aliases.json`의 `label`로 따로 넣는다. 문서와 구역 카드는 문서의 `label`을 쓴다.
   - 마디 카드는 한 항목이 아니다(01의 "예산과 나누기"). 마디 자신의 줄은 그 마디의 `label`로, 조상 질문은 조상마다 한 줄씩 그 조상의 `label`로, 대상은 개체 카드로 따로 `Bundle.add`한다. 항목마다 자기 가림 카드를 붙인다.
   - `plan`과 `choose`의 `build`는 `internal` 항목마다 `Bundle.add`에 가림 카드(`mask_card`)를 함께 넘긴다. 카드의 값은 02의 "가림 보기"대로 채운다: 마디는 종류·상태·붙은 주장의 종류별 수, 주장은 종류와 재검토·기각 표시, 개체는 붙은 주장의 종류별 수, 문서는 구역 수·문장 단위 수·행 수와 발행 연월, 구역은 문장 단위 수, 표는 문장 단위 수와 행 수. `internal`인 별칭에는 가림 카드를 붙이지 않는다(가림 보기에서 빠진다). 가릴지와 어느 별칭으로 갈지는 걸음이 정하지 않는다(`gate.route`).
   - 그 밖의 네 걸음(`extract`, `estimate`, `propose`, `synthesize`)의 `build`는 가림 카드를 넘기지 않는다. `internal` 묶음은 `internal_model`로 가거나 걸음 실패다.
   - 가림 보기로 부른 호출에서도 모델이 낸 번호는 같은 번호표로 되돌리고 같은 뜻 검사를 한다. `to_requests`가 담는 `bundle_label`은 `record.label` 하나다. 가림 보기면 `public`, 제목을 보인 가림 호출이나 `NOTES.md`를 붙인 호출이면 `internal`이다. 추정, 제안, 마디, 개체의 `label`에 합쳐진다(02의 "표시의 전파").

## 하지 않을 것

- `find_source`, `fetch`(T08), `compute`와 표 읽기(T09), `try_match`, `record_absence`(T10), `note_relation`, `neighbors`(T12), `interpret`(T13)을 만들지 않는다.
- 마디 주기, 한도 계수, 승인 대기열 파일 쓰기, 보고 문장 검사를 만들지 않는다(T07).
- 행동이 `claims.jsonl`, `rejected.jsonl`, `agenda.jsonl`, `pending.jsonl`에 직접 쓰지 않는다. 요청만 돌려준다.
- 마디 종류나 과제에 따라 갈라지는 프롬프트와 걸음을 만들지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_actions_registry.py tests/test_actions_local.py tests/test_actions_record.py \
  tests/test_loop_policy.py tests/test_search_tokenize.py tests/test_steps_plan.py tests/test_steps_choose.py \
  tests/test_steps_extract.py tests/test_steps_estimate.py tests/test_steps_propose.py tests/test_steps_synthesize.py \
  tests/test_prompts_default.py tests/test_report_check.py tests/test_ledger_absence.py
```

손으로 볼 명령은 없다(루프는 T07). 테스트에는 다음 경우가 있어야 한다.

- 구조: 행동을 실행해도 FakeLLM의 `complete`가 한 번도 불리지 않음, `actions`가 `llm.base`와 어댑터 모듈을 불러오지 않음, 걸음의 `build`와 `to_requests`를 돌린 뒤 워크스페이스의 파일이 그대로임.
- 등록: 없는 행동 이름 거부, 인자 검사, 같은 서명의 두 번째 실행이 `repeat`, 검색어 순서만 다른 `search`가 같은 서명. 뒤따른 걸음이 실패한 호출은 한 번 더 실행되고 세 번째는 `repeat`. 실패한 조각이 있는 `read`는 그 조각만 다시 돎. `text`만 다른 `ask_user`가 같은 서명.
- 행동: 기준 시점 이후 문서가 `search` 결과에 없음, 반증 탐색 없이 `draft_estimate` 거부, 반증 탐색의 결과를 읽지 않은 `draft_estimate` 거부, 대기 중인 질문이 있는 마디의 `ask_user` 거부, `max_chunks_per_read`를 넘는 구역이 두 번의 `read`로 나뉨, 근거 주장 없는 `propose_branch` 거부, 깊이 한도 초과 거부, 수준 `ask`에서 `propose_branch`가 승인 요청을 냄, 조건 미달 `propose_close`가 사유를 냄.
- 선택지: 같은 상태에서 같은 목록과 순서, 16개 상한, 기준 검색어의 `search`가 맨 앞에 한 번만 나옴, 읽은 구역의 `read`가 빠짐, `ask_user`가 목록 끝에 나옴, `default_choice`가 빈칸이 필요한 선택지를 건너뜀.
- 가림 보기(`external` 모드, 역할의 별칭이 외부 전송, 나간 내용을 모으는 가짜 어댑터): `internal` 마디·주장·개체·구역이 든 `plan`과 `choose`가 외부 별칭으로 가고 `record.masked`가 참이며 `masked_count`가 가린 수와 같음. 나간 내용에 표지 문자열(본문, 제목, 수치, 내부 자료에만 나오는 이름), `internal` 마디의 질문 글, `internal` 재료로 채운 검색어가 없음. 가려진 `choose`가 목록 안의 선택지를 돌려주고 가림 카드의 대상을 고른 `read`가 그대로 실행됨. 가려진 `plan`이 낸 마디 요청의 `label`이 `public`임. 최근 행동 결과 한 줄에 건수만 있음. 같은 묶음의 `extract`, `estimate`, `propose`, `synthesize`는 외부 어댑터를 부르지 않고 `internal_model`로 가며, 없으면 `blocked_label`임. `local` 모드에서는 `plan`과 `choose`도 가리지 않고 `internal_model`로 감.
- 마디 카드와 표시(같은 조건, 나간 내용 전체에서 찾는다): `internal`인 뿌리(`local`에서 입력한 질문) 아래 `public` 자식의 `plan`과 `choose`에서 조상 질문 글이 외부 내용에 없음. `internal` 개체를 `target`으로 가진 `public` 마디의 `choose`에서 그 개체 이름이 없음. `internal` 개체로 찍어 낸 마디가 `internal`이고 그 질문 글이 없음. `public` 개체에 붙은 `internal` 별칭이 개체 카드와 기준 검색어 선택지의 줄에 없음. `local`에서 쓴 검색어로 찾은 결과가 `public` 구역뿐이어도 `external`로 돌아온 뒤 `choose`의 결과 한 줄에 검색어 원문과 검색어별 건수가 없음. 실패한 행동의 오류 글과 내부 자료의 파일 이름이 없음.
- 대상이 `internal`인 마디: `internal_model`이 있으면 `plan`과 `choose`가 가리지 않고 그 별칭으로 가고 외부 어댑터가 불리지 않음. 없으면 모델이 불리지 않고 `plan`은 잎을, `choose`는 `default_choice`를 냄. 가려진 `choose`의 목록에 대상이 `internal`인 빈칸 선택지가 없음.
- 막힐 선택지: `internal_model`이 없을 때 `internal` 구역의 `read`가 선택지에 없고 뺀 수가 나옴. `public` 구역의 `read`는 남음.
- 걸음: `plan`의 가지 수 상한과 목록 밖 `kind` 탈락, 계기 글과 인용에 없는 새 이름의 탈락, 집합 마디의 틀과 `{대상}` 없는 틀의 탈락, `extract`의 조각 나누기와 겹친 결과 합치기, `extract`의 요청에 `quote`가 없음, `item`이 원문에서 잘린 글자임, `none`과 실패의 구분, `estimate`의 `counter.calls`를 코드가 채움, `estimate`가 낸 단위가 요청에 들어가지 않음, 자리표시 밖에 숫자가 있는 `text`가 `bad_text`, 저장될 `text`의 자리표시가 실제 식별자임.
- 고장 모델 5종(`choose`와 `extract`에서): 스키마 위반과 빈 응답은 걸음 `failed`, 없는 번호는 그 항목만 `bad_handle`로 탈락, 목록 밖 선택지는 `out_of_list`, 이미 실행한 선택의 반복은 `repeat`. 어느 경우에도 주장 요청은 통과한 항목에서만 나오고, `choose` 실패 뒤 `default_choice`가 정해진 선택지를 낸다.
- 프롬프트: 6개 파일이 모두 있고 01의 출력 필드 이름을 담고 있으며, 본문이 기본 별칭 입력 상한의 25%를 넘지 않음.
