# T03. OpenDART 수집과 대기열

## 목표

회사의 공시 목록을 보고 고른 것만 받아 적재한다. 수집 작업은 대기열에 쌓이고 승인된 것만 실행된다.

## 만들 파일

- `src/telescope_cli/collect/dart.py`, `queue.py`
- `cli.py`에 `fetch`, `queue` 명령
- `tests/test_collect_dart.py`, `tests/test_queue.py`

## 요구 사항

1. `dart.py`
   - `filings(corp_code, start, end, key) -> list[dict]`: OpenDART 공시 목록. 쪽 넘김을 끝까지 따라간다.
   - `fetch_document(rcept_no, key) -> bytes`: 공시 원문 묶음(zip)을 받아 본문 XML을 꺼낸다. 묶음에 XML이 여러 개면 가장 큰 것을 본문으로 쓰고 나머지 이름을 기록한다.
   - `company(corp_code, key) -> dict`: 회사 개황(이름, 종목 코드, 업종 코드).
   - OpenDART의 오류 상태 코드를 예외로 바꾼다. 요청 한도 초과와 일시 오류는 구분한다.
   - 요청 사이에 간격을 두고, 시간 제한을 건다. 키는 예외 메시지와 기록에 남기지 않는다.
   - 엔드포인트와 응답 필드는 OpenDART 개발 가이드를 확인해서 쓴다. telescope의 `collectors/dart_xbrl.py`, `dart_document.py`는 동작 참고용이며 코드를 복사하지 않는다(03의 A1, U3).
2. 받은 원문은 T02의 적재를 거친다. `source: dart`, `format: dart`, `rcept_no`, `corp_code`, `published_date`(접수일), `period`를 채운다. `period`는 보고서 이름의 기준 연월에서 계산하고, 계산할 수 없으면 `null`.
3. `tele fetch <고유번호 또는 회사 이름> [--from] [--to]`
   - 목록을 번호와 함께 출력하고, 받을 번호를 입력받는다. `--rcept-no`로 직접 지정하면 묻지 않는다.
   - `as_of` 이후에 접수된 공시는 목록에서 표시만 하고 고를 수 없다.
   - 이미 받은 접수번호는 다시 받지 않는다.
4. `queue.py` (02의 `queue.jsonl`)
   - `add(task)`, `list(status)`, `set_status(task_id, status)`, `next_approved()`.
   - 상태 변경은 새 줄 추가다. 현재 상태는 `task_id`별 마지막 줄이다.
   - 같은 `(kind, corp_code, rcept_no)`가 `pending`, `approved`, `done` 상태로 이미 있으면 추가하지 않는다.
5. `tele queue list|approve <task_id>...|reject <task_id>...|run`
   - `run`은 `approved` 작업만 실행하고 `done` 또는 `failed`로 바꾼다. `tele.toml`의 `max_fetch_per_run`을 넘으면 멈춘다.
   - `rcept_no`가 없는 작업(회사만 정해진 작업)은 실행할 때 그 회사의 최근 정기보고서 한 건을 고른다.

## 하지 않을 것

- XBRL 재무 수치를 받지 않는다.
- 승인 없이 받지 않는다. 사용자가 `fetch`로 직접 고른 것은 승인된 것으로 본다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_collect_dart.py tests/test_queue.py
```
테스트는 httpx의 가짜 전송 계층으로 목록 쪽 넘김, 오류 상태 코드, zip에서 본문 꺼내기, 중복 방지, 한도 초과 시 멈춤을 확인한다. 실제 키가 있으면 `tele fetch`를 한 번 손으로 실행해 본다.
