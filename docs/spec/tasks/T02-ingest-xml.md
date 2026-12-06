# T02. XML 적재

## 목표

XML 파일 하나를 넣으면 원본이 보관되고, 구역 목록과 구역별 텍스트가 만들어진다.

## 만들 파일

- `src/telescope_cli/ingest/xml_generic.py`, `xml_dart.py`, `meta.py`
- `cli.py`에 `add` 명령
- `tests/fixtures/internal_sample.xml`, `dart_sample.xml` (직접 지어서 만든다)
- `tests/test_ingest_generic.py`, `tests/test_ingest_dart.py`

## 요구 사항

1. 공통 출력은 02의 `meta.json`, `sections.jsonl`, `text/<section_id>.txt`다.
2. `xml_generic.py` (자체 형식, 태그의 뜻을 모른다고 가정)
   - 자식 요소를 가진 요소를 구역으로 본다. 글자만 가진 요소는 부모 구역의 텍스트에 넣는다.
   - 문장 안에 끼어 있는 요소(앞뒤에 글자가 있는 요소)는 구역으로 나누지 않고 글자만 이어 붙인다.
   - `path`는 `태그[순번]`을 `/`로 이은 것이다. 같은 이름의 형제가 하나뿐이면 순번을 생략한다.
   - `title`: 구역의 첫 자식이 글자만 가진 짧은 요소이고 이름이 `title`, `name`, `heading`, `제목` 중 하나이면 그 글자를 쓴다. 아니면 `null`.
   - 이름공간 접두어는 `path`에서 뺀다. 주석과 처리 명령은 버린다.
3. `xml_dart.py` (DART 공시 원문)
   - 장·절 제목 요소를 기준으로 구역을 나누고 `title`을 채운다. 표는 `is_table: true`인 구역으로 두고, 행마다 한 줄, 칸은 탭으로 구분한 텍스트로 푼다.
   - 실제 태그 이름은 공시 표본으로 확인해 정한다(03의 U4). 표본을 받을 수 없는 환경이면 `xml_generic`과 같은 방식으로 처리하고, 제목으로 보이는 요소만 추가로 인식한다.
4. 텍스트 정리: 문자 참조를 풀고, 연속 공백과 줄바꿈을 하나의 공백으로 줄인다. 구역 사이 내용은 섞지 않는다.
5. `tele add <파일> --date <발행일> [--company <이름>] [--corp-code <고유번호>] [--period <기간>] [--title <제목>] [--format generic|dart]`
   - `source`는 `internal`이다. `--format` 기본값은 `generic`이다.
   - `doc_id`를 만들고 `raw/`에 복사한 뒤 변환한다. 같은 sha256의 문서가 이미 있으면 다시 넣지 않고 알린다.
   - `--date`가 `tele.toml`의 `as_of`보다 뒤면 넣되 경고한다. 이후 단계는 이 문서를 쓰지 않는다.
6. XML이 깨져 있으면 어느 줄에서 실패했는지 밝히고 아무 파일도 남기지 않는다.

## 하지 않을 것

- 표를 행과 열 구조로 저장하지 않는다(03의 U5).
- 관계 추출을 여기서 하지 않는다.
- 외부 개체 참조를 풀지 않는다. lxml 파서는 `resolve_entities=False`, `no_network=True`로 만든다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_ingest_generic.py tests/test_ingest_dart.py
cd /tmp/demo && tele add <레포>/tests/fixtures/internal_sample.xml --date 2026-11-28 --company A사
cat docs/*/sections.jsonl | head; ls docs/*/text | head
```
테스트에는 다음 경우가 있어야 한다: 중첩 구역, 문장 안에 낀 요소, 같은 이름 형제의 순번, 제목 없는 구역, 깨진 XML, 같은 파일 두 번 넣기.
