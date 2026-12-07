# T11. 웹과 PDF 연결 장치

## 목표

사용자가 준 웹 주소 하나를 받아 그 시각의 사본을 원본으로 보관하고, HTML과 PDF를 XML과 같은 문서 모양(구역, 문장 단위, 표)으로 적재한다. 루프와 장부는 고치지 않는다.

선행: T08.

## 만들 파일

- `src/telescope_cli/connectors/web.py`
- `src/telescope_cli/ingest/html.py`, `ingest/pdf.py`
- 고치는 파일: `ingest/store.py`(형식 가르기), `connectors/local.py`(PDF와 HTML 파일), `ops/material.py`, `ops/session.py`(`ask --url`), `cli.py`, `pyproject.toml`(pypdf)
- `tests/test_connectors_web.py`, `tests/test_ingest_html.py`, `tests/test_ingest_pdf.py`
- `tests/fixtures/web/article_a.html`(제목 단계, 문단, 표, 발행일 표기), `no_heading.html`, `ragged_table.html`, `scripted.html`
- `tests/fixtures/pdf/text_layer.pdf`, `no_text_layer.pdf`, `encrypted.pdf` (손으로 만든 최소 PDF. 내용은 지어낸 것이다)

## 요구 사항

### 웹 연결 장치 (`connectors/web.py`)

1. `connectors/base.py`의 규약을 따른다. httpx 클라이언트를 인자로 받아 테스트에서 가짜 전송으로 바꾼다.
2. `accepts(ref, kind=None)`는 `http`나 `https`로 시작하는 주소를 `kind: url`인 후보로 바꾼다. `fetch(candidate) -> list[Fetched]`는 그 후보 하나를 받아 문서 하나를 돌려준다.
   - `http`와 `https`만 받는다. 넘겨 가기는 5번까지 따라간다. 응답 종류가 HTML이나 PDF가 아니면 거부한다. 크기 상한(상수 하나)을 넘으면 거부한다.
   - 루프백, 사설 대역, 링크 로컬 주소로 풀리는 주소는 거부한다. 넘겨 간 주소에도 같은 검사를 한다. 내부망의 자료는 `tele add --label internal`로 넣는다.
   - 받은 바이트를 그대로 `raw/<doc_id>.html` 또는 `.pdf`에 둔다. 이것이 원본이고 다시 받지 않는다. `sha256`은 이 바이트의 것이다.
   - `connector`는 `web`, `label`은 `public`, `url`은 마지막으로 닿은 주소, `ref`는 사용자가 준 주소, `fetched_at`은 받은 시각이다.
   - 출처 속성은 모두 `unknown`으로 둔다(`amends`는 `null`). 쪽의 글에서 작성 주체를 짐작하지 않는다.
3. 발행일은 다음 순서로 정한다: 명령의 `--date` → 문서 안의 발행일 표기(HTML은 고정된 메타 태그 목록, PDF는 문서 정보의 작성일) → 받은 날짜. 받은 날짜로 둔 문서는 `as_of`가 그보다 앞이면 `after_as_of: true`가 되어 근거로 쓰지 못한다. 적재 요약에 발행일을 어디서 얻었는지 적는다. `# 미정: U38` 주석을 남긴다.
4. `find`는 지원하지 않는다. `can_find`는 항상 거짓이고 `find`는 빈 후보를 돌려준다. `loop.policy`는 `can_find`만 묻고 연결 장치의 이름으로 가르지 않으므로 `find_source` 선택지가 생기지 않는다. `# 미정: U9` 주석을 남긴다.
5. 쪽 안의 링크, 그림, 스크립트, 스타일은 받지 않는다. 받는 것은 주소 하나의 응답뿐이다.
6. 전송 실패, 거부, 적재 실패는 `raw/`와 `docs/`에 아무 파일도 남기지 않는다. 호출은 `calls.jsonl`에 `external: true`, `ok: false`로 남는다.

### HTML 적재 (`ingest/html.py`)

7. lxml의 HTML 파서로 읽는다. 스크립트를 실행하지 않고 외부 자원을 풀지 않는다. `script`, `style`, `noscript`, `template`, 주석은 버린다. 글자 집합은 응답 머리, 문서의 선언 순으로 정한다.
8. 구역은 제목 요소(`h1`~`h6`)로 나눈다. `level`은 제목의 단계, `path`는 제목 단계와 같은 단계 안의 순번으로 만든다. 첫 제목 앞의 글과 제목이 하나도 없는 문서는 `title`이 문서 제목인 구역 하나가 된다.
9. 문단, 목록 항목, 인용 요소의 글을 `ingest.normalize`에 넘겨 정규화 텍스트와 문장 단위를 만든다. 문장 나누기와 수치 토큰은 XML과 같은 함수, 같은 `norm_version`을 쓴다.
10. `table` 요소는 `ingest.tables`로 넘겨 표 구역으로 만든다. 표의 `caption`은 표 설명 문장이 된다. 직사각형이 되지 않는 표와 표 안의 표는 `kind: text`로 저장한다.

### PDF 적재 (`ingest/pdf.py`)

11. pypdf로 쪽마다 글자를 뽑는다. 쪽 하나가 구역 하나다. `path`는 쪽 번호로 만들고 `title`은 `null`이다. 표는 찾지 않으며 모든 구역은 `kind: text`다.
12. 글자 층 검사: 뽑은 글자가 없거나 쪽당 평균 글자 수가 기준(상수 하나)보다 적으면 `fact_eligible: false`, `ineligible_reason: no_text_layer`로 적재한다. 문서는 목록에 남고 `tele docs`에 그 사유가 보인다. 글자 인식(OCR)은 하지 않는다.
13. 암호가 걸렸거나 읽을 수 없는 PDF는 적재하지 않고 오류를 낸다. 파일을 남기지 않는다.

### 행동과 명령

14. `tele fetch <주소> [--date YYYY-MM-DD]`: `ops.material.fetch`는 T08과 같이 등록된 연결 장치의 `accepts`에 물어 보낸다. 주소나 식별자의 형식을 `ops`에서 가르지 않는다. 사용자가 직접 시킨 받기이므로 대기를 거치지 않고 `approved: user`로 기록한다. 적재 요약과 T10의 비교 알림을 보인다.
15. `tele ask "<글>" --url <주소>`: 조사 전에 그 주소를 받아 적재하고 뿌리 마디의 `trigger.doc_id`에 넣는다. `trigger.type`은 `document`다. 받기가 실패하면 실행을 열지 않고 오류를 보인다.
16. `tele add <파일>`: 확장자와 파일 머리로 형식을 정하고 `--format html|pdf`로 덮을 수 있다. `connector`는 `local`이고 `label`은 사용자가 준 값이다. 적재 길은 웹과 같다.
17. `actions.source.fetch`는 후보의 `connector`로 연결 장치를 찾아 `fetch(candidate)`를 부를 뿐 연결 장치를 가리지 않는다. 이 작업에서 이 파일에 연결 장치별 분기를 더하지 않는다. 검색 수단이 없어 루프가 스스로 웹 후보를 만들 길은 없고(U9), 웹 후보는 사용자가 준 주소에서만 생긴다. 후보가 있을 때의 받기는 T08과 같은 권한 처리(`ask`면 `pending`의 `fetch`), 같은 `max_fetch` 계수, 같은 `calls.jsonl` 기록을 탄다. 밖으로 나가는 검색어의 표시 검사와 `external_query` 대기도 연결 장치와 무관하게 한 함수에서 한다.
18. 터미널 보고에서 웹 자료의 근거는 인용 문구와 주소(`meta.url`), 받은 시각으로 보인다. 사본의 글은 인용 범위 밖으로 내지 않는다.
19. HTML과 PDF에서 나온 구역은 `tele search`, `tele show <위치>`, `read`와 `extract` 걸음에서 XML 구역과 같은 방식으로 다뤄진다. 형식에 따라 갈라지는 코드는 `ingest`와 `connectors` 밖에 두지 않는다.

## 하지 않을 것

- 검색 API를 붙이지 않는다(00의 미정). 문서 안의 링크를 따라가지 않는다.
- 스크립트를 실행하거나 브라우저를 띄우지 않는다. 로그인이 필요한 쪽을 받지 않는다.
- OCR, PDF의 표 인식, 쪽 머리글과 바닥글 지우기를 하지 않는다.
- 글자 층이 없는 PDF의 내용을 추정으로 낮춰 쓰지 않는다.
- 02의 문서 정보에 필드를 더하지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_connectors_web.py tests/test_ingest_html.py tests/test_ingest_pdf.py
.venv/bin/tele add tests/fixtures/pdf/text_layer.pdf --date 2026-01-01 --label internal
.venv/bin/tele fetch <주소> --date <발행일> && .venv/bin/tele docs
.venv/bin/tele ask "<공시, 내부 자료, 웹 사본을 넘나드는 질문>" --yes && .venv/bin/tele report
```

테스트에는 다음 경우가 있어야 한다.

- 웹 받기: 사본 바이트와 `sha256`의 일치, `url`·`ref`·`fetched_at` 채움, 넘겨 가기, 허용하지 않는 응답 종류와 크기 초과의 거부, 사설·루프백 주소(넘겨 간 뒤 포함)의 거부, 전송 실패 뒤 파일이 남지 않음. 같은 사본을 두 번 받아도 문서가 늘지 않음.
- 발행일: `--date`, 메타 태그, 받은 날짜의 세 길. 받은 날짜가 `as_of`보다 뒤면 그 위치의 사실이 `after_as_of`로 탈락.
- HTML: 제목 단계에 따른 구역과 `parent`, 제목 없는 문서, 스크립트와 스타일 글의 제거, 표의 행·열과 병합 칸, 직사각형이 아닌 표의 `text` 저장, 문자 참조와 글자 집합. `tele show`로 문장과 칸을 다시 봄.
- PDF: 쪽별 구역과 문장 단위. 글자 층 없는 PDF가 `fact_eligible: false`로 적재되고 그 위치의 사실 요청이 `rejected.jsonl`에 `not_fact_eligible`로 남음. 암호 걸린 PDF의 거부.
- 같은 모양: XML, HTML, PDF에서 온 같은 문장이 같은 정규화 텍스트와 같은 문장 단위 경계를 가짐.
- 규약: `connectors/` 밖의 소스에 주소 형식(`http`)이나 연결 장치 이름으로 가르는 분기가 없음(소스 검사). 웹의 `can_find`가 거짓이라 `find_source` 선택지가 없음.
- 권한과 표시: `find`가 `kind: url` 후보를 내는 가짜 연결 장치를 끼웠을 때 `ask`에서 루프가 낸 받기가 `pending`으로 가고 승인 뒤 실행됨. 같은 가짜 연결 장치에서 `internal` 묶음의 검색어가 `collect`에서도 `external_query`로 가고 원문이 보임. `max_fetch`에 웹 받기가 함께 세어짐.
- 고장 모델(`choose`, `extract`, 가짜 LLM): 스키마에 어긋난 출력, 번호표에 없는 문장·후보 번호, 목록 밖의 행동, 같은 받기의 반복, 빈 응답. 승인 없는 외부 접속이 일어나지 않고, 웹 사본에서 나온 사실도 대조를 통과한 것만 장부에 남으며, 실행은 정해진 상태로 끝남.
