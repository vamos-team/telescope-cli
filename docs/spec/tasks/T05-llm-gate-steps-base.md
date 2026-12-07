# T05. 모델 어댑터, 전송 관문, 걸음 실행기

## 목표

모델을 `(messages, JSON 스키마) → JSON` 함수 하나로 감싸고, 호출 직전의 전송 관문과 걸음 하나를 끝까지 처리하는 실행기를 만든다. 걸음 종류는 만들지 않고, 뒤의 작업이 `StepSpec`만 더하면 되게 한다.

## 만들 파일

- `src/telescope_cli/llm/base.py`, `openai_compat.py`, `command.py`, `json_repair.py`, `gate.py`
- `src/telescope_cli/steps/__init__.py`, `steps/base.py`, `steps/bundle.py`
- `src/telescope_cli/runlog.py`에 `step` 사건 쓰기를 더한다
- `tests/fakes.py`(FakeLLM, 고장 모델 5종, 가짜 HTTP 전송, 나간 내용을 모으는 가짜 어댑터), `tests/conftest.py`
- `tests/fixtures/steps/long_section.xml`, `wide_table.xml`, `canary_internal.xml`(지어낸 자료. 뒤의 것은 본문, 제목, 수치, 거기에만 나오는 이름에 표지 문자열을 심은 내부 자료이고 파일 이름에도 표지 문자열을 둔다), `tests/fixtures/prompts/t/echo.md`(시험용 프롬프트)
- `tests/test_llm_openai_compat.py`, `test_llm_command.py`, `test_llm_json_repair.py`, `test_llm_gate.py`, `test_steps_bundle.py`, `test_steps_base.py`

## 요구 사항

1. `llm/base.py`
   - `LLM` 규약: `complete(messages, schema) -> Reply(text, tokens_in, tokens_out, seconds)`. 토큰 수를 모르면 `None`이다.
   - `LLMError(kind)`: `kind`는 `transport` 또는 `empty`다. 어댑터는 이 예외만 낸다.
   - `make(alias, config) -> LLM`: 사용자 설정의 `adapter` 값으로 어댑터를 고른다. 공급자에 묶인 코드는 `llm/` 밖에 두지 않는다.
2. `llm/openai_compat.py`
   - httpx로 `<base_url>/chat/completions`에 `model`과 `messages`만 보낸다. JSON 강제 출력, 도구 호출, 공급자의 검색 기능을 요청하지 않는다. 스키마는 프롬프트의 글로만 전달된다.
   - 키는 `api_key_env`가 가리키는 환경 변수에서 호출할 때 읽는다. 이름이 비어 있으면 인증 헤더를 보내지 않는다. 키와 헤더는 예외 문구, 기록, 반환값에 넣지 않는다.
   - httpx 전송 객체를 인자로 받아 테스트가 가짜 전송을 끼울 수 있게 한다. 시간 초과, 연결 실패, 4xx·5xx, 본문 모양 오류는 `LLMError("transport")`다.
3. `llm/command.py`: 설정의 `command` 목록을 셸 없이 실행한다. 표준 입력으로 메시지 JSON을 주고 표준 출력의 글을 받는다. 0이 아닌 종료와 시간 초과는 `transport`, 빈 출력은 `empty`다.
4. `llm/json_repair.py`: `extract_json(text) -> dict | None`. 코드 울타리와 앞뒤 설명 글을 걷어 내고, 첫 번째 균형 잡힌 객체를 찾고, 끝의 쉼표와 닫히지 않은 괄호를 고친다. 값을 지어내지 않는다. 고칠 수 없으면 `None`이다.
5. `llm/gate.py`
   - `send(bundle, alias, ws, config, llm) -> Reply`. 모델을 부르는 길은 이 함수 하나다.
   - `check_label(label, external) -> 사유 | None`: 표시가 `internal`이고 나가는 곳이 외부이면 `blocked_label`을 준다. 모델을 부르지 않는 순수 함수다. `send`가 이 함수를 쓰고, 외부로 나가는 검색어를 검사하는 `actions.source`(T08)도 같은 함수를 쓴다.
   - `route(step_type, role, bundle, mode, settings, config) -> Route(alias, masked)`: 01의 "전송 모드와 가림 보기" 표를 그대로 옮긴 순수 함수다. 파일을 읽지 않는다. 모드는 호출자가 `ctx.mode`(그 주기를 시작할 때 읽은 값)로 넘긴다. `local`이면 `internal_model`이다. `external`이면 역할의 별칭이고, 그 별칭이 외부 전송인데 묶음이 `internal`이면 다음과 같다. 걸음 종류가 `plan`, `choose`이고 걸음의 대상(`bundle.focus_label`)이 `internal`이면 가리지 않고 `internal_model`(없으면 `GateBlocked("blocked_label")`)이다(`# 미정: U45`). 걸음 종류가 `interpret`, `plan`, `choose`이고 대상이 `public`이면 `masked=True`다. 그 밖에는 `internal_model`(없으면 `GateBlocked("blocked_label")`)이다. 걸음 종류의 목록은 이 함수 한 곳에만 둔다. `loop.policy`(T06)가 뒤따를 걸음이 막힐지 미리 묻는 데도 이 함수를 쓴다.
   - `send`는 `route`가 준 별칭과 묶음(`masked`면 `bundle.masked_view()`)으로 호출 직전에 01의 세 검사를 이 순서로 한다: 별칭이 외부 전송인데 `allow_external = false`이거나 모드가 `local`(`external_not_allowed`), 묶음이 `internal`인데 별칭이 외부 전송(`blocked_label`), 추정 토큰 수가 `max_input_tokens` 초과(`over_budget`). 막히면 어댑터를 부르지 않고 `GateBlocked(reason)`을 낸다. 가림 보기의 표시가 `public`이 아니면 `blocked_label`이다. 모드는 `ctx.mode`를 쓴다. 다만 별칭이 외부 전송이면 어댑터를 부르기 직전에 `tele.toml`의 `mode`를 한 번 더 읽고, `local`이면 `external_not_allowed`로 막는다(01의 "마디 주기"). 이 읽기는 막는 데만 쓰고 별칭을 다시 정하지 않는다.
   - 다시 돌리는 것은 없다. 대체 별칭은 `route`가 한 번 정하고, 그 별칭이 검사에 막히면 그 사유로 실패한다. 실제로 쓴 별칭, `masked`, `masked_count`, 그때의 모드를 돌려준다.
   - `estimate_tokens(text, alias, run_steps=None)`: 글자 수 ÷ `chars_per_token`. 같은 실행의 `step` 사건에 실제 `tokens_in`이 있으면 그 비율의 평균으로 바꾼다. 비율은 메모리에 따로 들고 있지 않고 실행 기록에서 구한다.
6. `steps/bundle.py`
   - `Bundle`은 `add(text, label, handle=None, card=None)`로만 채운다. `label`이 없는 글은 `ValueError`다. `Bundle.label`은 `labels.py`의 합치기 규칙으로 구한다. `card`는 그 항목의 가림 카드(02의 "가림 보기")다. `Bundle.focus_label`은 걸음의 대상 항목(`plan`은 풀 마디, `choose`는 고를 마디, `interpret`는 입력 글)의 표시이고 걸음의 `build`가 정한다. 없으면 `None`이다.
   - `Bundle.masked_view() -> Bundle`: `internal` 항목을 `card`의 한 줄로 바꾸고 표시를 `public`으로 둔다. `card`가 없는 `internal` 항목은 뺀다. `public` 항목과 번호표는 그대로다. `masked_count`는 바꾸거나 뺀 항목의 수다. 원래 묶음은 고치지 않는다.
   - `mask_card(handle, kind, *, size=None, status=None, counts=None, published=None) -> dict`와 `card_line(card) -> str`: 02의 필드만 가진 가림 카드와 모델에게 보일 한 줄을 만드는 순수 함수다. 본문, 인용, 값, `item`, 제목, 파일 이름, 개체 이름과 별칭, 마디 질문을 받는 인자는 없다. 값은 호출자(T06의 걸음 `build`)가 문서 정보, 장부, 아젠다에서 구해 넘긴다. `published`는 `YYYY-MM`만 받는다.
   - `Handles`: 02의 "번호표" 표에 있는 머리글자로 번호를 낸다. `issue(prefix, real_id) -> str`, `resolve(handle) -> real_id | None`. `L4.n1`, `R4.K2`, `H1.K2` 같은 겹친 번호는 위치 문자열로 되돌린다. `as_dict()`는 `step.handles`에 그대로 들어갈 표다.
   - `number_units(ws, section_loc, handles)`, `number_rows(ws, table_loc, handles)`: 문장과 행을 02의 "모델에게 보이는 모양"으로 만든다. 수치 토큰은 `{n1}` 표기로 끼운다.
   - `budget(alias, prompt_text) -> Budget`: 01의 배분(프롬프트와 스키마 25% 이하, 마디 카드 10% 이하, 본문 55% 이상, 여유 10%)을 글자 수로 바꾼다. 프롬프트가 25%를 넘으면 `ConfigError`다.
   - `split_units(units, body_chars) -> list[chunk]`: 문장 경계에서만 자르고 조각 사이에 2문장을 겹친다. `split_table(table, body_chars)`: 행을 조각으로 나누고, 한 행이 넘치면 첫 열과 열 묶음으로 나눈다. 조각마다 다시 넣을 것(문서 카드, 구역 제목, 표 설명, 머리행, 첫 열)은 호출자가 준 머리 글로 받는다.
   - `trim_claims(cards, chars, attached_first)`: 마디에 붙은 것, 최근 것 순으로 남기고 잘린 수를 돌려준다.
   - `merge_by_loc(items)`: 겹친 조각에서 같은 위치로 나온 항목을 하나로 합친다.
7. `steps/base.py`
   - `StepSpec`: `type`(프롬프트 파일 이름), `role`, `schema`(pydantic 모델), `list_field`(항목 단위로 볼 목록 필드 또는 `None`), `check(item, handles, ctx) -> fail_reason | None`(뜻 검사).
   - `load_prompt(alias, type) -> (text, prompt_hash)`: `prompts/<묶음>/<type>.md`를 읽는다. 해시는 02의 규칙이다.
   - `run_step(spec, bundle, ctx) -> StepResult`. 순서는 01의 "걸음의 공통 처리"와 같다: `gate.route`로 별칭과 가림 보기 여부 정하기 → 관문 → 호출 → `extract_json` → 스키마 검사 → 뜻 검사 → 항목 단위 수용 → 재시도 → 결과.
   - 메시지는 system 하나와 user 하나다. system은 프롬프트, 스키마 설명, 비어 있지 않은 `NOTES.md` 순이다. `NOTES.md`는 항상 `internal`이고 묶음의 항목이 아니다. `route`가 정한 별칭이 외부 전송이면 붙이지 않는다. 붙인 호출의 `record.label`은 `internal`이다(`# 미정: U41`).
   - 프롬프트는 `route`가 정한 별칭의 묶음에서 읽는다. `record`에는 `mode`, `masked`, `masked_count`를 넣는다. 가림 보기로 부른 호출의 `record.label`은 `public`이고 `record.messages`에는 가림 카드만 남는다. 실제 식별자(`doc_id`, 위치 문자열)는 어느 호출의 메시지에도 넣지 않는다.
   - 뜻 검사의 공통 규칙: 다른 것을 가리키는 값은 번호표에 있어야 한다(`bad_handle`). 닫힌 목록의 값은 목록 안이어야 한다(`out_of_list`). 길이 상한을 넘은 목록은 앞에서부터 상한까지만 본다. `spec.check`가 `repeat`을 돌려줄 수 있다.
   - `list_field`가 있으면 유효한 항목은 받고 무효 항목은 `dropped`(항목, 사유)에 담는다. 받은 것과 버린 것이 함께 있으면 `outcome`은 `partial`이다.
   - 빈 응답, JSON 아님, 스키마 위반, 전체 무효일 때만 사유를 user 메시지 끝에 붙여 **한 번** 다시 부른다. 붙이는 사유는 `fail_reason`의 이름과 항목 순번뿐이다. 뜻 검사의 `detail`, 실제 식별자, 위치 문자열은 넣지 않는다. 두 번째도 같으면 `failed`와 마지막 `fail_reason`이다. 전송 오류와 관문 차단은 다시 부르지 않고 바로 `failed`다.
   - `StepResult`: `outcome`, `fail_reason`, `items`(번호를 실제 식별자로 되돌린 것), `dropped`, `calls`(실제 호출 수), `model`, `prompt_hash`, `record`(02의 `step` 사건 한 줄).
   - `failed`인 결과의 `items`는 비어 있지만, 호출자는 `outcome`으로 실패와 "관련 없음"을 구분한다. `run_step`은 실패를 빈 성공으로 바꾸지 않는다.
   - `run_step`은 파일을 쓰지 않는다. `record`는 호출자가 `runlog.write_step`으로 쓴다.
8. `runlog.write_step(ws, run_id, record)`: 02의 `step` 사건을 추가한다. `messages`, `output`, `handles`를 그대로 남긴다. 키는 어댑터 안에서만 다루므로 `record`에 들어갈 수 없다.
9. `tests/fakes.py`
   - `FakeLLM(script)`: 정해 둔 응답을 차례로 내고 받은 메시지를 모은다.
   - 고장 모델 5종: `SchemaBreaker`(필수 필드 빠짐), `UnknownHandle`(번호표에 없는 번호), `OutOfList`(목록 밖 값), `Repeater`(항상 같은 응답), `Silent`(빈 글).
   - `fake_transport(handler)`: httpx `MockTransport`를 만든다.
   - `CapturingAdapter(external)`: 받은 메시지 전체를 글로 모으는 가짜 어댑터다. `assert_absent(strings)`로 모은 내용에 표지 문자열이 없는지 본다. 외부 전송 별칭용과 내부 별칭용을 따로 끼운다.

## 하지 않을 것

- 걸음 종류(`plan`, `choose`, `extract` 등)와 그 프롬프트를 만들지 않는다(T06).
- `run_step`과 `bundle`이 장부, 아젠다, 도구 호출 기록에 쓰지 않는다.
- 공급자의 JSON 강제 출력, 도구 호출, 스트리밍을 쓰지 않는다.
- 한도 계수와 비용 합산을 하지 않는다. `calls`와 토큰 수만 돌려준다(T07).
- 실제 모델 서버와 네트워크에 접속하는 테스트를 만들지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_llm_openai_compat.py tests/test_llm_command.py tests/test_llm_json_repair.py \
  tests/test_llm_gate.py tests/test_steps_bundle.py tests/test_steps_base.py
```

손으로 볼 명령은 없다. 테스트에는 다음 경우가 있어야 한다.

- 어댑터: 요청 본문에 JSON 강제 출력과 도구 항목이 없음, 키가 예외 문구와 `record`에 없음, 5xx와 시간 초과가 `transport`, 외부 명령의 0이 아닌 종료.
- 보정: 코드 울타리, 앞뒤 설명 글, 끝의 쉼표, 닫히지 않은 괄호, 고칠 수 없는 글.
- 관문: `check_label`의 네 조합, 세 사유 각각에서 어댑터가 불리지 않음, 실제 토큰 수로 비율이 바뀜.
- 전송 모드: `route`가 01의 표 여섯 줄 각각에서 정한 별칭과 `masked`. `route`가 파일을 읽지 않음(모드를 인자로만 받음). 대상이 `internal`인 `plan`과 `choose`는 가리지 않고 `internal_model`로 가고, 없으면 `blocked_label`. `ctx.mode`가 `external`이어도 `tele.toml`이 `local`로 바뀌어 있으면 `send`가 외부 어댑터를 부르지 않고 `external_not_allowed`. `external`에서 가림 대상이 아닌 걸음의 `internal` 묶음이 `internal_model`로 가고, `internal_model`이 없으면 `blocked_label`. `local`에서 역할의 별칭이 외부 전송이어도 외부 어댑터가 한 번도 불리지 않음. `local`인데 `internal_model`의 별칭이 외부 전송이면 `external_not_allowed`.
- 가림 보기: `masked_view`의 표시가 `public`, 번호표가 그대로, `card` 없는 `internal` 항목이 빠짐, `masked_count`.
- 표지 문자열: `canary_internal.xml`을 `internal`로 적재한 묶음을 `external` 모드에서 걸음 종류마다 보낸다. 외부 전송 별칭의 가짜 어댑터가 받은 내용 어디에도 본문, 제목, 수치, 그 자료에만 나오는 이름의 표지 문자열이 없다. 비어 있지 않은 `NOTES.md`의 글도 없다. 실행 기록의 `masked: true`인 `step` 줄의 `messages`에도 없다. 내부 자료의 파일 이름과 `doc_id`도 없다. 뜻 검사에 걸려 다시 부른 호출의 메시지에도 표지 문자열, 위치 문자열, 실제 식별자가 없다. 이 작업에는 걸음 종류가 없으므로 가림 대상 걸음과 그 밖의 걸음을 대역 `StepSpec` 하나씩으로 본다. 걸음 종류마다의 확인은 그 걸음을 만드는 작업(T06, T09, T10, T12, T13)이 한다.
- 묶음: 표시 없는 글 거부, `internal` 항목 하나로 묶음이 `internal`, `NOTES.md`를 붙인 호출의 `record.label`이 `internal`, 번호 발급과 되돌리기(겹친 번호 포함), 2문장 겹침과 위치로 합치기, 넓은 표의 열 나누기, 프롬프트 25% 초과 거부.
- 걸음: 정상(`ok`), 일부 항목만 유효(`partial`과 `dropped`), 재시도 뒤 성공(`retried: true`).
- 고장 모델 5종: 스키마 위반은 재시도 뒤 `failed`·`schema`, 없는 번호는 `bad_handle`, 목록 밖 값은 `out_of_list`, 같은 응답 반복은 재시도 뒤 `failed`·`repeat`, 빈 응답은 `failed`·`empty`. 어느 경우에도 호출 수는 2를 넘지 않고 `items`는 통과한 것만 담는다.
