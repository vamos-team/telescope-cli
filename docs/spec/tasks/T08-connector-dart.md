# T08. DART 연결 장치와 수집 권한

## 목표

OpenDART에서 대상 회사의 고유번호 후보를 찾고, 공시 목록, 원문, 재무제표 수치를 찾아 받아 02의 문서 모양으로 적재한다. 에이전트의 `find_source`와 `fetch` 행동이 권한 수준, 표시 검사, 수집 한도를 거쳐서만 밖으로 나가게 한다.

선행: T07.

## 만들 파일

- `src/telescope_cli/connectors/dart.py`
- `src/telescope_cli/actions/source.py` (`find_source`, `fetch`, `lookup`)
- `src/telescope_cli/ledger/conflict.py`(`compare_new_doc`의 빈 자리만. 내용은 T10에서 채운다)
- 고치는 파일: `ops/material.py`(`fetch`), `ingest/xml_dart.py`(표본을 받았을 때만), `actions/registry.py`(두 행동 등록), `loop/policy.py`(선택지), `loop/permissions.py`(`collect` 처리, `fetch`와 `external_query` 대기), `loop/limits.py`(`max_fetch`), `loop/machine.py`(`review` 전의 식별자 찾기), `loop/bounds.py`(강한 단독 충분성, `no_material`, 신호 없는 수집), `ops/notes.py`와 `cli.py`(`tele fetch`, `tele notes code`)
- `tests/test_connectors_dart.py`, `tests/test_actions_source.py`, `tests/test_ops_material.py`, `tests/test_loop_bounds.py`(더한다)
- `tests/fixtures/dart/corpcode.zip`(지어낸 회사 몇 개의 고유번호 목록), `list.json`, `list_empty.json`, `list_error.json`, `document.zip`(XML 두 개), `document_amended.zip`, `fnltt.json`, `tests/fixtures/dart_sample.xml`(표본의 구조를 본떠 지어낸 것. 표본을 받았을 때만)

고정 자료의 회사, 접수번호, 수치는 모두 지어낸 것이다.

## 요구 사항

### 연결 장치 (`connectors/dart.py`)

1. `connectors/base.py`의 규약을 따른다. HTTP는 httpx를 쓰고, 클라이언트(전송 계층)를 인자로 받아 테스트에서 가짜 전송으로 바꾼다.
2. 키는 사용자 설정 `[connectors.dart].api_key_env`가 가리키는 환경 변수에서만 읽는다. 변수가 없으면 접속하지 않고 변수 이름을 담은 오류를 낸다.
3. `can_find(entity, scope)`는 개체의 `codes`에 고유번호가 있고(`corp_code`, 없으면 `entity_code`) 마디 `scope.sources`가 비었거나 이 연결 장치의 이름을 담을 때 참이다. `find(query: FindQuery) -> list[Candidate]`
   - 공시 목록을 조회한다. 밖으로 보내는 것은 고유번호와 날짜 범위뿐이다. `queries`는 받은 목록의 보고서 이름을 코드가 거르는 데만 쓴다.
   - 조회의 끝 날짜는 워크스페이스의 `as_of`를 넘지 않게 자른다.
   - 후보는 제목, 접수번호(`ref`), 발행일, 대상 이름, 정정 여부, 이미 적재했는지를 가진다. 쪽 나눔은 끝까지 따라가되 후보는 50개에서 자른다.
   - 고유번호는 개체의 `codes`에서만 얻는다. 없으면 `can_find`가 거짓이고 호출하지 않는다.
   - 정기보고서 후보마다 `kind: financials`인 재무제표 수치 후보를 하나씩 덧붙인다. 그 밖의 후보는 `kind: filing`이다.
   - `accepts(ref, kind=None)`: 접수번호 형식이면 `filing` 후보를 준다. `kind`가 `financials`이면 `params`에 고유번호와 기간이 있을 때만 재무제표 수치 후보를 준다. 접수번호의 형식 검사는 이 파일에만 둔다.
4. `fetch(candidate) -> list[Fetched]`는 후보의 `kind`로 원문과 재무제표 수치를 가른다. 규약 밖의 공개 함수를 두지 않는다. `kind: filing`:
   - 원문 묶음(zip)을 받아 안의 XML 파일마다 문서 하나로 돌려준다. 문서들의 `ref`는 같은 접수번호다. 적재는 `ingest.store`와 `ingest.xml_dart`가 한다.
   - `label`은 `public`, `connector`는 `dart`, `format`은 `xml_dart`다.
   - 출처 속성: `author_role`은 본문 파일이면 `party`, 감사보고서·검토보고서 첨부 파일이면 `auditor`(18), 그 밖의 첨부 파일은 `unknown`이다. `primary`는 `true`다. `assurance`는 보고서 종류 → 값의 대응표(상수 하나)로 정하고, 표에 없는 종류는 `unknown`이다. `basis`는 `unknown`이다.
   - 정정 공시는 제목의 정정 표기로 알아본다. 같은 `entity_code`, 같은 `period`, 정정 표기를 뺀 같은 제목의 문서가 워크스페이스에 정확히 하나 있으면 `attrs.amends`에 그 `doc_id`를 적는다. 없거나 둘 이상이면 `null`이다.
5. `kind: financials`: 연결과 별도를 각각 요청해 응답이 있는 것마다 문서 하나를 돌려준다.
   - 재무제표 수치 응답을 표 문서 하나로 적재한다. 재무제표 구분마다 표 구역 하나, 계정마다 행 하나, 당기·전기·전전기 금액이 열이다.
   - 표 설명 문장에 단위, 통화, 연결·별도 구분을 글로 적고, 머리 칸에 응답이 준 기간 표기를 넣는다. T09의 수치 속성 규칙이 이 위치를 `src`로 쓴다.
   - `attrs.basis`는 그 응답의 구분(`consolidated` 또는 `separate`)이다. `period`는 사업연도와 보고서 종류로 02의 기간 형식을 만든다. `ref`는 응답의 접수번호다.
   - 원본은 받은 응답 바이트 그대로 `raw/<doc_id>.json`에 둔다. 코드가 이를 결정적으로 자체 형식 XML로 바꿔 `Fetched.parse_data`에 담고, `ingest.store`가 `xml_generic` 경로로 적재한다(T02의 `parse_data`). `sha256`은 응답 바이트의 것이고 `format`은 `xml_generic`으로 적는다. `# 미정: U25` 주석을 남긴다.
6. `lookup(name, type) -> list[CodeCandidate]`(01의 "식별자 찾기"): 고유번호 목록 파일(zip)을 받아 워크스페이스 밖의 사용자 캐시에 둔다. 받은 날짜가 `as_of`와 상관없는 목록이므로 문서로 적재하지 않는다. 회사 이름은 밖으로 보내지 않는다. 목록에서 `notes.resolve.normalize_name`이 같거나 한쪽이 다른 쪽을 포함하는 이름을 최대 8개 후보로 낸다. 후보는 키(`corp_code`), 값, 목록의 이름, 종목 코드를 가진다. `type`이 `company`가 아니면 빈 목록이다. 캐시가 하루보다 오래되면 다시 받는다.
7. 응답의 상태가 정상이 아니거나 전송이 실패하면 예외 하나(`ConnectorError`)로 올린다. 자료 없음은 오류가 아니라 빈 후보다. 실패한 받기는 `raw/`와 `docs/`에 아무 파일도 남기지 않는다.
8. 오류 글, 예외, 기록에 들어가는 주소에서 키 값을 지운다. httpx 예외의 주소도 같다.

### 행동 (`actions/source.py`)

9. `find_source(connector, entity, period, queries)`
   - `loop.policy`는 등록된 연결 장치마다 `can_find(개체, scope)`를 물어 참인 것만 선택지로 낸다. `loop/`와 `ops/`에 연결 장치의 이름이나 식별자 형식을 쓰지 않는다.
   - 밖으로 나가는 인자의 표시는 그 인자를 낸 묶음의 표시다. `llm.gate.check_label`을 그대로 쓴다. `internal`이면 권한 수준과 관계없이 `pending.jsonl`에 `external_query`를 올린다. `detail.query`에는 나갈 인자를 원문 그대로 적는다. 전송 모드가 `local`이면 표시가 `public`이어도 같은 길로 간다. 코드가 채운 인자(기준 검색어, 개체의 이름과 식별자)의 표시는 그 재료의 표시를 합친 값이다. 재료는 마디 질문(마디의 `label`), 개체 이름(개체의 `label`), 별칭(별칭마다 `aliases.json`의 `label`), 개체의 외부 식별자(`notes.store.code_label`의 표시. 식별자만 보내도 개체의 `label`을 함께 합친다), 지식 묶음의 `section_hints`(묶음의 `label`)다.
   - 모드는 `ctx.mode`를 쓴다. 다만 승인 없이 내보내기 직전에 `tele.toml`의 `mode`를 한 번 더 읽고, `local`이면 내보내지 않고 `external_query`로 올린다(01의 "마디 주기").
   - `external` 모드에서 `public`이면 `collect` 이상에서 바로 실행하고, `ask`에서는 `external_query`를 올린다.
   - 결과 후보는 `calls.jsonl`의 `results`에 남고, 다음 묶음에서 `F1`… 번호로 선택지에 오른다. 이미 적재한 후보는 선택지에서 뺀다.
10. `fetch(후보)`
   - `collect` 이상이면 한도 안에서 바로 받는다. `ask`면 `pending.jsonl`에 `fetch`를 올린다(`detail`에 연결 장치, 제목, `ref`, 대상).
   - 받은 뒤 적재하고, 문서마다 `ledger.conflict.compare_new_doc(ws, doc_id)`를 부른다. 이 작업은 빈 알림을 돌려주는 자리만 만들고 내용은 T10에서 채운다. `actions`는 `ops`를 불러오지 않는다. 여기서는 적재 요약(문서, 구역 수, 표 수, `after_as_of`)만 돌려준다.
   - 적재한 문서의 대상은 `notes.resolve.ensure`로 개체에 잇는다(식별자는 `codes.corp_code`).
   - sha256이 같은 원본은 다시 적재하지 않고 기존 `doc_id`를 돌려준다. 수집 건수로 세지 않는다.
11. 승인 대기에 올린 마디는 `hold`(`pending`)로 두고 루프는 다른 마디로 간다. 승인되면 다음 걸음 경계에서 실행하고 같은 `req_id`로 `done` 또는 `failed`와 `call_id`를 추가한 뒤 마디를 다시 연다. 거절되면 `denied`를 추가하고 마디를 다시 열되 그 서명은 다시 내지 않는다. 마디를 `hold`로 두거나 다시 열 때마다 부모 사슬을 다시 판정한다(T07의 2). `tele approve --all`은 `label`이 `internal`인 `external_query`와, 전송 모드가 `local`일 때의 모든 `external_query`를 건너뛰고 건너뛴 수와 요청 번호를 알린다. 이런 요청은 `tele approve <요청>`으로 원문을 보고 하나씩 승인한다.
12. 수집 건수는 접수번호 하나, 재무제표 응답 하나를 1건으로 센다. `max_fetch`에 닿으면 두 행동을 선택지에서 빼고, 실행은 01의 `limit_fetch` 조건을 따른다.
13. 식별자 찾기 (`actions/source.lookup`, `loop/machine.py`, `ops/notes.py`)
    - 루프는 `agenda` 단계 끝(`review`로 가기 전)과 `tele run`을 시작할 때 대상 개체(`target.entities`와 집합의 `members`) 가운데 `codes`가 비었고 그 개체를 인자로 한 `lookup` 호출 기록이 없는 것마다 `lookup`을 부른다. 모델을 부르지 않고 선택지에도 오르지 않는다. 호출은 `calls.jsonl`에 `action: lookup`으로 남는다(밖으로 나간 인자는 없으므로 `query_label`은 `public`).
    - 권한은 `find_source`와 같다. 캐시가 있으면 밖으로 나가지 않으므로 묻지 않는다. 캐시가 없고 `ask`이면 `pending.jsonl`에 `code`(`detail.need: "list"`, 기다리는 개체 번호들, 후보 없음)를 올리고 개체는 그대로 둔다. 승인하면 목록을 받고 기다리던 개체마다 식별자 찾기를 다시 한다. 목록 받기는 적재하지 않고 `max_fetch`에 세지 않으며 마디를 `hold`로 두지 않는다. 모드가 `local`이거나 `allow_external = false`이면 캐시가 있을 때만 찾고, 없으면 건너뛰고 `tele status`에 알린다.
    - 결과는 개체의 새 줄(같은 `entity_id`)에 `code_candidates`(`status: candidate`, `call_id`)로 적는다. 정규화한 이름이나 별칭이 개체와 같은 후보가 정확히 하나이고 워크스페이스에 그 정규화한 이름의 개체가 하나뿐이면 `notes.store.add_code`로 `codes`에 넣고 `confirmed`, 나머지를 `rejected`로 적는다. 확정한 식별자의 `code_labels`는 조회 결과의 표시(`public`), 개체의 `label`, 맞춰 본 이름과 별칭의 표시를 합친 값이다(02). 확정한 후보에 종목 코드가 있으면 `stock_code`도 함께 넣는다. 그 밖에 같은 후보가 있으면 `pending.jsonl`에 `code`(`detail`에 개체 번호와 후보 목록)를 올린다. 하나도 같지 않으면 후보만 남긴다.
    - `tele notes code <개체>`: 식별자와 후보를 보인다. `--lookup`은 바로 찾는다(권한 규칙 같음). `--pick <후보 순번>`은 그 후보를 확정한다. `--set <키>=<값>`은 사용자가 준 값을 확정한다(`code_labels`는 입력한 때의 모드의 표시). 승인 대기 `code`를 `tele approve <요청> --pick <순번>`으로 처리해도 같다(고른 식별자의 표시는 조회 규칙에 고른 때의 모드의 표시를 합친 값). `--pick` 없는 `approve`는 실패하고, `approve --all`은 `code`를 건너뛰며, `deny`는 후보를 모두 `rejected`로 적는다. 이미 확정된 같은 키를 바꾸려면 `--set`만 쓰고, 이전 값은 후보에 `rejected`로 남는다.
14. 실행한 호출은 `calls.jsonl`에 `external: true`, `query_label`, `approved`(`auto` 또는 `user`)와 함께 한 줄씩 남는다. 실패한 호출도 `ok: false`와 키가 지워진 `error`로 남는다.

### 명령 (`ops/material.py`, `cli.py`)

15. `tele fetch <식별자> [--kind <후보 종류>]`: 사용자가 직접 시킨 받기다. `ops.material.fetch`는 등록된 연결 장치에 차례로 `accepts`를 물어 처음 받는 것으로 보낸다. 아무도 받지 않으면 오류다. `--kind financials`는 같은 `ref`로 적재된 문서의 `entity_code`와 `period`를 후보의 `params`에 담아 넘기고, 그런 문서가 없으면 원문을 먼저 받으라고 알린다. 승인 대기를 거치지 않고 `approved: user`로 기록한다. `allow_external`과는 무관하다(모델 호출이 아니다). 적재 요약과 `compare_new_doc`의 알림을 보인다.
16. 발행일이 `as_of`보다 뒤인 문서는 적재하되 `after_as_of: true`로 두고 요약에 근거로 쓰지 못한다고 적는다.
17. 사용자가 실제 공시 표본을 주면 태그 구조를 확인해 `ingest/xml_dart.py`의 구역, 제목, 표 규칙을 채우고 03의 U4를 닫는다. 테스트 자료는 표본을 그대로 쓰지 않고 구조만 본떠 지어낸다. 표본이 없으면 `xml_dart.py`를 그대로 두고 완료 보고에 적는다.

### 멈춤 기준 (`loop/bounds.py`, 01의 "증거 충분성", "두 단계 훑기와 확장 신호")

18. 출처 속성 채우기: 충분성은 `assurance`와 `primary`가 `unknown`인 문서를 쓰지 않으므로 연결 장치가 둘을 채운다. 4의 보고서 종류 → `assurance` 대응표는 감사를 받는 보고서(`audited`), 검토를 받는 보고서(`reviewed`), 그 밖(`none`)을 가른다. 감사보고서·검토보고서 첨부 파일은 `author_role: auditor`, `assurance`는 그 보고서의 값이다. 재무제표 수치 문서(5)는 그 응답의 보고서 종류로 같은 표를 쓰고 `primary`는 `true`다. 대응표는 이 파일의 상수 하나이고, 표에 없는 종류만 `unknown`이다.
19. 강한 단독 증거: `bounds.sufficient(ws, node)`에 01의 "강한 단독 증거"(`assurance = audited`, `primary = true`, `nature = actual`, `unknown` 속성 없음)를 채운다. 독립 확인은 T10이다. 충분해진 `value`·`locate` 마디는 `purpose: find`인 `search`, `find_source`, `fetch`와 안 읽은 구역의 `read` 선택지를 서명이 달라도 뺀다(`options_cut`의 `sufficient`). 닫는 시점에 충분성을 더하고 `node` 사건의 `reason`에 `sufficient`를 적는다. 상태 사유는 `answered`/`claims` 그대로다.
20. `no_material` 신호: `bounds.signals`에 "워크스페이스에 그 대상의 `fact_eligible` 문서가 0건"을 넣는다. 다른 신호와 신호 관문은 T10이 채운다.
21. 신호 없는 수집: 뿌리 대상, 판단 주체(T09 전에는 뿌리 대상), 기준치 마디(T09)는 신호와 관계없이 `find_source`·`fetch`를 선택지에 낼 수 있게 `bounds.may_collect(ws, node) -> bool`을 둔다. 권한 규칙과 표시 검사는 그대로다. T10의 신호 관문이 이 함수를 먼저 본다.
22. 보고의 `bounds.sufficiency_off_docs`에 `assurance`나 `primary`가 `unknown`이라 충분성에 쓰지 못한 문서 수를 넣는다.

## 하지 않을 것

- 회사 이름을 OpenDART로 보내는 조회를 만들지 않는다. 이름 대조는 받은 고유번호 목록 안에서 한다.
- 모델이 낸 글에서 식별자를 받지 않는다.
- 공시 본문에서 관계나 수치를 규칙으로 뽑지 않는다. 읽기는 걸음이 한다.
- 실제 OpenDART에 접속하는 테스트를 만들지 않는다.
- 웹 주소 받기를 만들지 않는다(T11). 비교 알림과 정정의 대체 처리를 만들지 않는다(T10).
- 02의 문서 모양과 대기열 모양을 바꾸지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_connectors_dart.py tests/test_actions_source.py tests/test_ops_material.py tests/test_loop_bounds.py
TELE_DART_KEY=<키> .venv/bin/tele fetch <접수번호>     # 손으로 확인. 키는 기록에 남지 않아야 한다
.venv/bin/tele docs && .venv/bin/tele pending
```

테스트에는 다음 경우가 있어야 한다.

- 식별자 찾기: 이름이 같은 후보가 하나면 같은 개체 번호로 `codes`가 채워지고 마디의 대상과 주장의 `subject`가 그대로 맞음. 후보가 둘이면 `code` 대기가 생기고 `--pick`으로 확정됨. 같은 후보가 없으면 후보만 남음. `lookup` 요청에 회사 이름이 없음(가짜 전송으로 확인). 확정 뒤 `can_find`가 참이 되어 `find_source` 선택지에 오름.
- 목록 조회: 쪽 나눔, 자료 없음(빈 후보), 오류 상태, `as_of`로 끝 날짜 자르기, `queries`가 밖으로 나가지 않음.
- 규약: `find`를 구현한 가짜 연결 장치를 등록하면 `loop/`와 `ops/`를 고치지 않고 `find_source` 선택지와 `tele fetch`에 오름. `connectors/` 밖의 소스에 연결 장치 이름으로 가르는 분기가 없음(소스 검사).
- 원문 받기: zip 안의 XML 두 개가 문서 둘로 적재되고 `ref`가 같음. 깨진 zip과 깨진 XML은 아무 파일도 남기지 않음. 같은 원본을 두 번 받아도 문서가 늘지 않음.
- 정정 공시: 원본이 하나 있으면 `attrs.amends`가 채워지고, 없거나 둘이면 `null`.
- 재무제표 수치: 표 구역, 행, 열이 생기고 `tele show`로 칸과 표 설명 문장을 다시 볼 수 있음. `raw/`의 파일이 응답 바이트와 같고 그 sha256이 `meta.json`과 같음. 연결과 별도 응답이 문서 둘이 되고 수집 건수는 1건임.
- 권한: `ask`에서 `fetch`가 대기로 가고 마디가 `hold`가 됨. 승인 뒤 실행되고 `done`과 `call_id`가 붙음. 거절 뒤 같은 서명이 다시 나오지 않음. `collect`에서 한도 안에서 바로 실행됨.
- 표시: `internal` 묶음에서 나온 인자는 `collect`와 `auto`에서도 `external_query`로 가고 `detail.query`에 원문이 보임. `local` 모드에서는 `public` 인자도 `auto`에서 `external_query`로 감. `internal` 문서에 심은 표지 문자열이 승인 없이 나간 호출의 인자 어디에도 없음(가짜 전송이 받은 요청으로 확인). `internal` 별칭이 든 기준 검색어와 `internal` 지식 묶음의 `section_hints`가 든 검색어는 `auto`에서도 `external_query`로 감.
- 모드를 오간 뒤: `local`에서 입력한 계기와 내부 자료로 만든 마디에서 `external`로 돌아온 뒤, 코드가 채운 기준 검색어와 `default_choice`의 검색어가 `auto`에서도 `external_query`로 감. 가림 보기 `choose`가 고른 `find_source`에서 가짜 전송이 받은 인자에 표지 문자열과 `local`에서 입력한 글이 없음. 모드를 `external` → `local` → `external`로 오간 뒤에도 같음.
- 걸음 도중의 전환: `ctx.mode`가 `external`이어도 `tele.toml`이 `local`로 바뀌어 있으면 `public` 인자가 나가지 않고 `external_query`로 감. `approve --all`이 `internal` 표시의 `external_query`를 건너뛰고 수를 알리며, `local` 모드에서는 모든 `external_query`를 건너뜀.
- 한도: `max_fetch`에 닿으면 선택지에서 빠지고 실행이 `limit_fetch`로 끝난 뒤에도 보고가 만들어짐.
- 기준 시점: `after_as_of` 문서의 위치로 사실을 적으면 `rejected.jsonl`에 `after_as_of`로 남음.
- 키: 워크스페이스의 모든 파일과 예외 글에 키 값이 없음(전송 실패 포함). 환경 변수가 없으면 접속 시도가 없음.
- 멈춤 기준(18~22): 감사받은 재무제표 수치 문서의 사실 1건이 붙은 `value` 마디는 충분성으로 닫히고(`reason: sufficient`), 그 뒤 그 마디의 `find_source`·`fetch`·`search(find)`가 선택지에 없으며 `options_cut`에 `sufficient`로 셈. 검토만 받은 문서의 사실 1건으로는 충분하지 않음. `assurance`가 `unknown`인 문서는 충분성에 쓰이지 않고 `sufficiency_off_docs`에 셈. 대상의 `fact_eligible` 문서가 없으면 `no_material` 신호. 뿌리 대상의 수집 선택지가 신호 없이도 남음(`may_collect`).
- 고장 모델(`choose` 걸음, 가짜 LLM): 스키마에 어긋난 출력, 번호표에 없는 `F` 번호나 선택지 번호, 목록 밖의 행동 이름, 같은 `find_source`의 반복, 빈 응답. 어느 경우에도 승인 없는 외부 호출이 일어나지 않고, 걸음 실패나 건너뜀이 기록되며, 실행이 정해진 `stop_reason`으로 끝남.
