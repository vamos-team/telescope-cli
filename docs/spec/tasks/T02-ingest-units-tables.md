# T02. 적재: 구역, 문장 단위, 표

## 목표

XML 파일 하나를 넣으면 원본이 보관되고 02의 문서 모양(문서 정보, 구역, 문장 단위, 표, 정규화 텍스트)이 만들어진다. 위치 문자열로 문장과 칸의 원문을 다시 꺼내고, ripgrep 검색 결과를 위치 문자열로 받는다.

## 만들 파일

- `src/telescope_cli/ingest/__init__.py`, `shape.py`, `normalize.py`, `tables.py`, `numbers.py`, `xml_generic.py`, `xml_dart.py`, `store.py`
- `src/telescope_cli/connectors/__init__.py`, `base.py`, `local.py`
- `src/telescope_cli/search/__init__.py`, `rg.py`, `catalog.py`
- `src/telescope_cli/ops/material.py` (`add`, `docs`, `show`, `search`), `cli.py`에 같은 이름의 명령
- `tests/fixtures/generic_basic.xml`, `generic_table.xml`, `generic_table_merged.xml`, `generic_table_ragged.xml`, `generic_broken.xml`, `generic_entity.xml`, `dart_basic.xml` (모두 지어서 만든다)
- `tests/test_ingest_normalize.py`, `test_ingest_numbers.py`, `test_ingest_tables.py`, `test_ingest_xml_generic.py`, `test_ingest_xml_dart.py`, `test_ingest_store.py`, `test_ingest_shape.py`, `test_connectors_local.py`, `test_search_rg.py`, `test_search_catalog.py`, `test_ops_material.py`

## 요구 사항

1. `normalize.py`
   - `NORM_VERSION = 1`. 아래 규칙을 바꾸면 올린다.
   - `normalize(text) -> str`: 문자 참조를 풀고 연속 공백을 하나로 줄인다. 문단(블록 요소) 사이는 줄바꿈 하나로 둔다. 그 밖의 글자는 바꾸지 않는다.
   - `split_units(text) -> list[tuple[int, int]]`: 문장 단위의 `(start, end)`를 준다. 위치는 구역 텍스트 파일 안의 글자 수다. 경계는 줄바꿈과, 마침 부호(`.`, `!`, `?`) 뒤의 공백이다. 숫자 사이의 점(`1.5`, `2026.09`)과 한 글자 뒤의 점(`가.`, `1.`)에서는 자르지 않는다.
   - 결정적이다. 같은 입력은 항상 같은 결과다. 형태소 분석기와 모델을 쓰지 않는다. 단위는 서로 겹치지 않고 공백이 아닌 글자를 모두 덮는다.
2. `numbers.py` (이 작업에서는 토큰 파싱만. 단위·통화·기간 어휘는 T09)
   - `find_numbers(text, offset) -> list`: 02의 `units.jsonl`의 `numbers` 항목(`n`, `raw`, `value`, `start`, `end`)을 만든다. `start`와 `end`는 구역 텍스트 기준이다.
   - `parse_number(raw) -> str | None`: 쉼표를 빼고, 괄호 `(1,234)`와 `△`·`▲`·앞의 `-`를 음수로 읽는다. 소수점을 지킨다. 단위 낱말은 `value`에 곱하지 않는다.
   - 수로 읽히지 않는 칸(`-`, 빈 칸, 글자)은 `None`이다. 0으로 채우지 않는다.
   - 연도와 날짜의 숫자도 토큰으로 잡는다. 뜻은 여기서 가르지 않는다.
3. `tables.py`
   - `build_table(rows) -> Table | None`: 칸의 `rowspan`, `colspan`을 풀어 같은 값을 채운다. 모든 행의 칸 수가 같아지면 02의 `tables/<section_id>.jsonl` 줄(`table`, `header`, `row`)을 만든다.
   - 머리행은 `thead` 안의 행과, 표 맨 위에서 이어지는 `th`만 가진 행이다. 머리행이 없으면 `header_rows`는 0이다.
   - 행은 머리행을 뺀 순서대로 `r001`부터, 열은 `c01`부터, 머리행은 `h01`부터 붙인다. `label`은 첫 열의 글자다.
   - 세로 병합은 02의 `spans` 모양으로 원래 칸을 적는다. 가로 병합의 원래 칸은 02에 모양이 없으므로 값만 채우고 `# 미정: U27` 주석을 남긴다.
   - 병합을 풀어도 직사각형이 되지 않으면 `None`을 돌려준다. 그 표는 `kind: text` 구역으로 저장하고 표 파일을 만들지 않는다.
4. `xml_generic.py` (태그의 뜻을 모른다고 가정한다)
   - `parse(data: bytes) -> ParsedDoc`: 메모리 안에서만 만든다. 파일을 쓰지 않는다.
   - 자식 요소를 가진 요소는 구역이다. 글자만 가진 요소는 부모 구역의 문단이다. 문장 안에 낀 요소(앞뒤에 글자가 있는 요소)는 나누지 않고 글자를 잇는다.
   - `path`는 `태그[순번]`을 `/`로 잇는다. 같은 이름의 형제가 하나면 순번을 뺀다. 이름공간 접두어는 뺀다. 주석과 처리 명령은 버린다.
   - `title`은 구역의 첫 자식이 글자만 가진 요소이고 이름이 `title`, `name`, `heading`, `제목` 중 하나일 때 그 글자다. 아니면 `null`이다.
   - 이름이 `table`인 요소(대소문자 무시)는 표 구역이다. 행은 `tr`, 칸은 `td`와 `th`다. `caption`과, 행이 아닌 글자 자식은 표 설명과 주석으로 보고 문장 단위로 만든다.
   - 표 구역의 텍스트는 설명과 주석의 문장이 먼저 오고, 이어서 머리행을 뺀 행마다 한 줄(칸은 탭)이 온다.
   - lxml 파서는 `resolve_entities=False`, `no_network=True`, `load_dtd=False`로 만든다. 깨진 XML은 줄 번호를 담은 `IngestError`를 낸다.
5. `xml_dart.py`: `parse(data) -> ParsedDoc`. 실제 태그 구조를 표본으로 확인하기 전에는 `xml_generic.parse`를 그대로 부르고 `# 미정: U4` 주석을 남긴다(01의 기본값).
6. `store.py`
   - `ingest(ws, data, *, connector, fmt, ext, title, label, published_date, entity=None, entity_code=None, period=None, attrs=None, ref=None, url=None, fetched_at=None, parse_data=None) -> IngestResult`.
   - `parse_data`를 주면 그 바이트를 파싱한다. `sha256`, `doc_id`, `raw/`의 파일은 항상 `data`(받은 원본)의 것이다. 원본이 적재 형식이 아닌 응답(T08의 재무제표 수치)을 위한 자리다.
   - 순서: sha256 계산 → 같은 `sha256`의 문서가 있으면 그 `doc_id`를 돌려주고 아무것도 쓰지 않음 → 파싱 → 임시 폴더에 `meta.json`, `sections.jsonl`, `units.jsonl`, `tables/`, `text/`를 씀 → `raw/<doc_id>.<ext>` 저장 → 임시 폴더를 `docs/<doc_id>/`로 이름 바꿈.
   - 어느 단계든 실패하면 임시 폴더와 원본 사본을 지우고 예외를 낸다. `docs/`와 `raw/`에 반쪽 문서가 남지 않는다.
   - `meta.json`은 02의 필드를 모두 채운다. `after_as_of`는 발행일이 `as_of`보다 뒤일 때 `true`다. 그런 문서도 저장한다. `fact_eligible`은 이 작업의 두 형식에서 `true`다. `attrs`에서 받지 못한 항목은 `unknown`, `amends`는 `null`이다.
   - `text_sha256`은 구역 순서대로 이은 텍스트의 해시다. `norm_version`을 적는다.
   - `raw/`의 파일은 쓴 뒤 고치지 않는다.
7. `shape.py` (읽기만 한다. T03의 대조가 이 함수를 쓴다)
   - `load_meta(ws, doc_id)`, `list_sections(ws, doc_id)`, `load_units(ws, doc_id, section_id)`, `load_table(ws, doc_id, section_id)`.
   - `exists(ws, loc) -> bool`, `text_at(ws, loc) -> str`: 문장과 문장 범위는 단위의 `start`~`end`를 텍스트 파일에서 자른다. 수치 토큰은 `raw`, 칸과 머리 칸은 표 파일의 `raw`를 준다.
   - `value_at(ws, loc) -> str | None`: 수치 토큰과 칸의 `value`를 준다.
   - `context(ws, loc, around=2)`: 앞뒤 문장, 또는 칸의 행 `label`과 머리 칸을 함께 준다.
8. `connectors/base.py`, `local.py`
   - `Connector` 규약은 넷이고 모든 연결 장치가 같은 모양을 따른다. 규약 밖의 공개 함수를 두지 않는다.
     - `can_find(entity, scope) -> bool`: 이 개체와 범위로 목록 조회를 할 수 있는가.
     - `find(query: FindQuery) -> list[Candidate]`: `FindQuery`는 `entity_code`, `period_from`, `period_to`, `queries`를 가진다.
     - `accepts(ref, kind=None) -> Candidate | None`: 사용자가 준 식별자나 주소가 이 연결 장치의 것이면 후보로 바꾼다.
     - `fetch(candidate: Candidate) -> list[Fetched]`: 후보 하나가 문서 여럿이 될 수 있다.
   - `Candidate`는 `connector`, `kind`(`filing`, `financials`, `url`, `file`), `ref`, `title`, `published_date`, `params`를 가진다. `Fetched`는 원본 바이트, 확장자, 형식, 제목, 발행일, 표시, 대상 개체, 기간, 출처 속성, `ref`, `url`, `fetched_at`, 그리고 선택으로 파싱할 바이트(`parse_data`)를 가진다. 연결 장치는 워크스페이스에 쓰지 않는다. 쓰는 것은 `ingest.store`다.
   - `register(connector)`, `registered() -> list[Connector]`: 연결 장치의 목록이다. `loop`와 `ops`는 이 목록에 `can_find`와 `accepts`를 물을 뿐, 연결 장치의 이름이나 식별자 형식으로 가르지 않는다.
   - `local.py`: `accepts`는 있는 파일의 경로를 `kind: file`인 후보로 바꾼다. `fetch`는 파일을 읽어 `Fetched` 하나를 만든다. 표시는 사용자가 준 값이고 `ref`는 파일 이름이다. `can_find`는 거짓이고 `find`는 빈 목록이다.
9. `search/rg.py`, `catalog.py`
   - `rg.search(ws, queries, scope=None, include_after_as_of=False) -> SearchResult`: `rg --json --fixed-strings`로 `docs/*/text/*.txt`를 찾는다. 검색어별 건수와 적중 목록을 준다.
   - 적중은 위치 문자열로 바꾼다. 글 구역은 적중 글자를 덮는 문장 단위, 표 구역의 행 줄은 그 행(`#s0013.r004`), 표 설명 줄은 문장 단위다. 바이트 위치를 글자 위치로 바꿔 맞춘다.
   - `scope`는 문서 식별자 목록, 연결 장치, 발행일 구간으로 거른다. 기준 시점 이후 문서는 기본으로 뺀다.
   - `rg`가 없으면 설치 안내와 함께 실패한다. 빈 결과와 실행 실패를 구분한다.
   - `catalog.list_docs(ws, **filters)`, `list_sections`, `list_tables`, `corpus_rev(ws) -> str`(02의 형식. 정렬한 문서 식별자를 줄바꿈으로 이어 해시한다).
10. 명령
    - `tele add <파일> --date <발행일> --label public|internal [--entity --entity-code --period --title --format xml_generic|xml_dart]`: `local.fetch` → `store.ingest`. `--label`은 기본값이 없다. `--entity`와 `--entity-code`는 문서 정보에만 적는다. 개체 줄을 만드는 것은 T04가 더한다. `--format`의 기본값은 `xml_generic`이다. 구역, 문장 단위, 표, `text`로 떨어진 표의 수를 낸다. 중복과 기준 시점 이후는 알린다.
    - `tele docs`, `tele show <위치>`(원문과 주변), `tele search <검색어…> [--doc --source --from --to]`. 모두 `--json`을 받는다.

## 하지 않을 것

- PDF와 HTML을 받지 않는다(T11). `tele add`는 두 XML 형식 밖의 파일을 거부한다.
- 단위, 통화, 기간, 연결 여부를 읽지 않는다(T09). 표 파일에 그 값을 적지 않는다.
- 주장을 만들지 않는다. 기존 장부와의 비교 알림은 T10이다.
- 외부 개체 참조를 풀지 않는다. 네트워크에 접속하지 않는다.
- 이미 적재한 문서의 `docs/<doc_id>/`를 고치지 않는다. 다시 적재하는 명령은 만들지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_ingest_*.py tests/test_connectors_local.py tests/test_search_*.py tests/test_ops_material.py
cd <임시 폴더>/demo
tele add <레포>/tests/fixtures/generic_table.xml --date 2026-11-28 --label internal --entity A사 --period 2026Q3
tele docs && tele search 매출액 && tele show <검색 결과의 위치>
```

`docs/<doc_id>/` 아래에 02의 다섯 가지 파일이 있고, `tele show`가 문장과 칸의 원문을 그대로 낸다. 테스트는 설치된 `rg`를 쓴다.

테스트에는 다음 경우가 있어야 한다.

- 문장 나누기: 숫자 사이의 점, 목록 번호, 마침 부호 없는 문단, 같은 입력의 두 번 실행 결과 일치, 모든 단위의 `text[start:end]`가 공백 없이 시작하고 끝남.
- 수치: 쉼표, 괄호 음수, `△`, 소수, `-`만 있는 칸은 `None`, 단위 낱말을 곱하지 않음.
- 구역: 중첩 구역, 문장 안에 낀 요소, 같은 이름 형제의 순번, 제목 없는 구역, 하위 구역의 텍스트가 상위에 들어가지 않음.
- 표: 머리행 인식, 세로 병합 풀기와 `spans`, 가로 병합 풀기, 직사각형이 안 되는 표가 `text`로 저장되고 표 파일이 없음, 표 설명이 문장 단위가 됨.
- 저장: 깨진 XML에서 `raw/`와 `docs/`가 비어 있음, 같은 파일 두 번 넣기, 기준 시점 이후 문서의 `after_as_of`, 외부 개체가 든 XML에서 개체가 풀리지 않음.
- 읽기: 02의 위치 형식마다 `text_at`, 없는 구역·문장·칸에서 `exists`가 거짓.
- 검색: 글 구역 적중이 문장 위치로, 표 행 적중이 행 위치로 바뀜. 한글 검색어의 글자 위치 변환. 범위 거르기. 기준 시점 이후 문서 제외.

이 작업에는 모델 호출이 없다.
