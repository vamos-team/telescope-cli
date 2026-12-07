# T03. 주장 장부와 대조

## 목표

장부에 들어가는 길을 `ledger.store.append` 하나로 만들고, 그 길에서 코드가 종류별 확인을 한다. 모델 없이 위치를 손으로 주어 사실을 적고, 의존 사슬과 재검토 표시를 볼 수 있다.

## 만들 파일

- `src/telescope_cli/ledger/__init__.py`, `schema.py`, `store.py`, `verify.py`, `deps.py`
- `src/telescope_cli/ops/claims.py` (`claim_add`, `claim_show`, `premise`, `accept`, `reject`, `verify_all`), `cli.py`에 `claim`, `premise`, `accept`, `reject`, `verify` 명령
- `tests/test_ledger_schema.py`, `test_ledger_store.py`, `test_ledger_verify.py`, `test_ledger_deps.py`, `test_ops_claims.py`
- 문서 fixture는 T02의 것을 쓴다. 더 필요하면 `tests/fixtures/`에 지어서 만든다.

## 요구 사항

1. `schema.py`
   - 02의 "공통 필드"와 "종류별 필드"를 pydantic 모양으로 정의한다. 주장 7종(`fact`, `match`, `absence`, `calc`, `estimate`, `proposal`, `premise`)을 `kind`로 가르는 합집합이다.
   - 요청 모양(`ClaimRequest`)과 저장 모양(`Claim`)을 나눈다. 요청은 `claim_id`, `quote`, `label`, `assumed`, `deps`, `published_date`, `at`을 갖지 않는다. 이 값은 코드가 채운다.
   - `speaker`, `nature`, 대응의 `criteria`와 `decision`, 부재의 `type`, 표시 줄의 `mark`와 `relation`, 탈락 `reason`은 02의 목록을 열거형으로 둔다. 다른 모듈은 이 이름을 문자열로 직접 쓰지 않는다.
   - `Mark`(02의 `marks.jsonl`)와 `Rejection`(02의 `rejected.jsonl`) 모양을 둔다.
   - 모양이 틀린 요청(없는 필드, 목록 밖의 값, 40자를 넘는 `item`)은 `ValueError`다. 호출한 코드의 오류이고 탈락 기록에 쓰지 않는다.
2. `store.py`
   - `append(ws, request, ctx) -> Appended | Rejected`: `verify.check`를 부른다. 통과하면 `deps.fill`로 `deps`, `label`, `assumed`를 채워 `claims.jsonl`에 추가하고, 아니면 `rejected.jsonl`에 `reason`과 `detail`을 붙여 추가한다. `ctx`는 `node_id`, `run_id`, `step_id`, `call_id`, `model`, `prompt_hash`, `bundle_label`(실제로 보낸 묶음의 표시. 실행 기록의 `step.label`과 같다)이다. 손으로 적은 주장은 이 값이 `null`이다.
   - `claims.jsonl`과 `rejected.jsonl`에 쓰는 코드는 이 함수뿐이다. 주장 요청이 되지 못한 걸음의 탈락 항목(T05의 `dropped`)은 `reject_item(ws, item, reason, ctx)`로 받아 `rejected.jsonl`에 쓴다.
   - `supersedes`가 있으면 대상이 실재하고 현재 판이며 같은 종류여야 한다. 추가한 뒤 `deps.on_supersede`를 부른다.
   - 읽기: `load(ws)`, `get(ws, claim_id)`, `current(ws)`, `is_current(ws, claim_id)`, `by_node(ws, node_id)`, `rejected(ws)`.
   - `add_mark(ws, target, mark, *, by, reason=None, cause=None, link_to=None, relation=None)`: `marks.jsonl`에 추가한다. `accepted`와 `rejected`는 추정과 제안에만, `link`는 실재하는 두 주장 사이에만 쓴다.
   - `marks_of(ws, target) -> MarkState`: 재검토, 판단, 지켜보기 묶음마다 마지막 줄을 현재로 접는다. `link`는 모두 모은다.
3. `verify.py`
   - `check(ws, request) -> Passed(filled) | Failed(reason, detail)`. 파일을 쓰지 않는다. 모델과 네트워크를 쓰지 않는다.
   - **사실**: 순서대로 확인하고 처음 걸린 사유로 탈락한다.
     1. `loc`이 풀리고 문장, 문장 범위, 수치 토큰, 표의 칸 가운데 하나다. 그 위치가 `ingest.shape.exists`로 실재한다. 아니면 `loc_not_found`이고 `detail`에 그 구역에 실제로 있는 범위를 적는다.
     2. 문서가 `fact_eligible`이다(`not_fact_eligible`). `after_as_of`가 아니다(`after_as_of`).
     3. `quote`는 `shape.text_at`으로 잘라 넣는다. 요청에 `quote`가 있으면 자른 글자와 같아야 한다(`quote_mismatch`).
     4. `loc`이 수치 토큰이거나 값이 있는 칸이면 수치인 사실이다. `num.raw`와 `num.value`를 원문에서 채우고, 요청에 값이 있으면 같아야 한다(`value_mismatch`). 속성(`unit`, `scale`, `currency`, `basis`, `period`, `restated`)은 `unknown`, `src`는 `null`로 둔다. 속성 확인은 T09다.
     5. `speaker`와 `nature`가 있다(`required_empty`).
   - 사실의 `published_date`와 `label`은 문서 정보에서 가져온다. `period`는 요청에 없으면 문서의 `period`다.
   - **사용자 전제**: `text`가 비어 있지 않다(`required_empty`). `about`이 있으면 실재한다(`ref_missing`). 내용은 확인하지 않는다. `label`은 적은 때의 전송 모드가 정한다(`labels.for_input(mode)`).
   - **추정**: `based_on`이 1개 이상이고 모두 실재하며(`ref_missing`) 현재 판이다(`ref_not_current`). `premises`, `target_time`, `falsifier`, `counter.calls`가 비어 있지 않고 `value`는 `num`, `low`·`high`, `label` 가운데 하나만 찼다(`required_empty`). `premises`의 주장 번호와 `counter.calls`의 호출 번호(`log/calls.jsonl`, `purpose`가 `counter`)가 실재한다(`ref_missing`). `like`가 있으면 현재 판의 수치 주장이어야 하고, `unit`, `scale`, `currency`, `basis`는 코드가 그 주장에서 복사한다. 없으면 넷 모두 `unknown`이다. `target_time`은 02의 기간 형식이어야 한다(`required_empty`).
   - **제안**: `based_on`이 1개 이상이고 모두 추정이며 실재한다(`ref_missing`). 현재 판이고 `rejected` 표시가 없다(`ref_not_current`). `counter.calls`가 비어 있지 않고 실재한다(`required_empty`, `ref_missing`). `unverified` 필드가 있다(빈 목록은 받는다).
   - **대응, 계산, 부재**: 모양은 `schema.py`가 받지만 확인이 아직 없다. `check`는 `NotImplementedError`를 내고 `append`는 두 파일 어디에도 쓰지 않는다. 확인은 T09(계산), T10(대응, 부재)에서 채운다.
   - 탈락한 요청을 다른 종류로 바꿔 넣지 않는다.
4. `deps.py`
   - `fill(ws, filled) -> (deps, label, assumed)`.
   - `deps`는 종류별 필드에서 뽑는다: 대응은 `left`, `right`. 부재는 `structural_basis`. 계산은 `inputs`의 값과 `test.threshold`. 추정은 `based_on`, `premises`의 주장 번호, `counter.claims`, `like`. 제안은 `based_on`, `counter.claims`. 사용자 전제는 `like`(없으면 빈 목록). 사실은 빈 목록이다.
   - `label`은 근거 문서의 표시와 `deps`의 표시를 `labels.merge`로 합친다. 추정, 제안, 계산은 `ctx.bundle_label`도 합친다. 계산과 부재는 붙은 마디의 `label`을, 부재는 `calls`가 가리키는 호출의 `query_label`도 합친다(02의 "표시의 전파"). 손으로 적은 줄은 `bundle_label`이 없다. 마디와 호출 기록은 파일에서 읽는다(`ledger`는 `agenda`를 불러오지 않는다). `assumed`는 02의 "표시의 전파" 표대로 계산한다.
   - `published_date`는 근거 문서와 `deps` 가운데 가장 늦은 날짜다. 근거가 없는 사용자 전제는 `null`이다.
   - `dependents(ws, claim_id) -> list`: 그 주장에 기댄 현재 판을 사슬 끝까지 따라간다. `tree(ws, claim_id)`: 기댄 주장을 아래로 펼친다.
   - `on_supersede(ws, old_id, new_id)`: `dependents(old_id)`의 대응, 추정, 제안에 `review_needed`(`reason: superseded`, `cause: old_id`)를 붙인다. 계산을 다시 돌리는 처리는 T09에서 더한다.
   - `recompute_flags(ws, claim) -> (label, assumed)`: 저장된 값을 보지 않고 사슬에서 다시 계산한다. 추정, 제안, 계산은 `step_id`가 가리키는 실행 기록의 `step.label`을, 계산과 부재는 주장을 쓴 시각의 마디 줄의 `label`을, 부재는 `calls.jsonl`의 `query_label`을 함께 본다.
5. `ops/claims.py`와 명령
   - `tele claim add --loc <위치> --speaker <값> --nature <값> [--node --item --subject --period --supersedes <주장>]`: 사실 요청을 만들어 `append`에 넘긴다. 통과하면 주장 번호와 잘린 인용을, 탈락하면 사유와 `detail`을 내고 종료 코드 1로 끝난다.
   - `tele claim <주장> [--tree]`: 종류, 인용과 위치, 발행일, 표시, 가정 포함, 붙은 표시 줄, 현재 판 여부와 대체한 줄을 낸다. `--tree`는 기댄 주장의 사슬을 끝까지 펼친다. 사실 옆에는 항상 인용을 함께 낸다.
   - `tele premise "<글>" [--about <주장>] [--value <수> --like <주장> | --unit --scale --currency --basis --period]`: 사용자 전제를 적는다. `--value`는 `num.value`에 넣는다. 속성은 `--like`가 가리킨 수치 주장의 것을 장부가 복사하거나(전제의 `like`에 남고 그 주장의 표시를 물려받는다) 속성 인자로 받는다. 주지 않은 속성은 `unknown`이고 `src`는 모두 `null`이다(`# 미정: U28`). `--about`이 있으면 그 주장의 내용을 함께 보인다.
   - `tele accept <주장> [--reason <글>]`, `tele reject <주장> --reason <글>`: 추정과 제안에만 받는다. 이유는 `marks.reason`에 적는다. `reject`는 그 추정에 기댄 제안(보고에서 빠질 것)의 목록을 낸다.
   - `tele verify`: `claims.jsonl`의 모든 줄에 `check`를 다시 돌리고, `recompute_flags`의 결과를 저장된 `label`, `assumed`와 견준다. 줄마다 `ok` 또는 사유를 내고, 하나라도 어긋나면 종료 코드 1이다. 파일을 고치지 않는다. `norm_version`이 코드의 `NORM_VERSION`과 다른 문서는 경고로 알린다(첫 버전은 다시 적재하지 않는다).
   - `link(ws, a, b, relation)` 함수와 `tele claim link <전제> <사실> --relation supports|contradicts` 명령을 둔다. 전제와 같은 내용의 사실을 찾았을 때 잇는 데 쓴다. 전제 줄은 고치지 않는다. 코드가 자동으로 잇는 경우와 전제의 근거를 찾는 마디는 T10이 더한다.

## 하지 않을 것

- 모델을 부르지 않는다. 걸음과 행동은 T05, T06이다.
- 대조에 실패한 사실을 추정으로 낮추지 않는다. 인용을 사용자가 준 글자로 채우지 않는다.
- 수치 속성, 산식 평가, 대응 재계산, 부재 조립을 만들지 않는다(T09, T10).
- 추정의 타당성과 인용이 주장을 뒷받침하는지는 확인하지 않는다(01 원칙 12).
- `claims.jsonl`, `marks.jsonl`, `rejected.jsonl`의 줄을 고치거나 지우지 않는다.
- 마디의 실재와 닫기는 다루지 않는다. `node_id`와 `subject`는 형식만 본다. 실재 확인은 T04가 `ops`에 더한다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_ledger_*.py tests/test_ops_claims.py
cd <임시 폴더>/demo
tele claim add --loc <doc_id>#s0002.u001 --speaker party --nature actual --item 매출액
tele claim add --loc <doc_id>#s0002.u999 --speaker party --nature actual   # 탈락, 종료 코드 1
tele claim c000001 --tree && tele verify
```

테스트에는 다음 경우가 있어야 한다.

- 사실 통과: 문장, 문장 범위, 수치 토큰, 표의 칸. 인용이 원문에서 잘린 글자와 같고 수치인 사실의 속성이 `unknown`임.
- 사실 탈락: 없는 구역·문장·칸(`loc_not_found`), 요청의 `quote`가 원문과 다름(`quote_mismatch`), 값이 다름(`value_mismatch`), `fact_eligible`이 거짓인 문서, 기준 시점 이후 문서. 탈락은 `rejected.jsonl`에만 남고 `claims.jsonl`은 그대로임.
- 추정과 제안: 없는 참조, 대체된 참조, 빈 `falsifier`, 빈 `counter.calls`(추정과 제안 모두), 기각된 추정에 기댄 제안, `like`에서 복사된 속성, 기간 형식이 아닌 `target_time`.
- 전제: `--like`로 속성이 복사됨, 속성을 주지 않은 전제의 속성이 `unknown`임.
- 확인이 없는 종류(대응, 계산, 부재)의 요청은 어느 파일에도 쓰이지 않음.
- 표시: 내부 문서의 사실에 기댄 추정이 `internal`. `bundle_label`이 `internal`인 추정은 `public` 주장만 가리켜도 `internal`. 같은 조건의 사실은 `public`. 사실은 `assumed` 거짓, 추정과 제안은 참.
- 대체: 사실을 대체하면 이전 줄이 남고 현재 판이 바뀜. 그 사실에 기댄 추정과, 그 추정에 기댄 제안에 `review_needed`가 붙음. 현재 판이 아닌 줄의 대체는 거부.
- 표시 줄: 판단 묶음의 마지막 줄이 현재, `link`는 쌓임, 사실에 `accepted`를 붙이면 거부.
- `tele verify`: 정상 장부는 통과. 테스트가 텍스트 파일이나 저장된 `label`을 바꿔 놓으면 그 줄을 짚어 실패.
- 쓰는 길: `src/`에서 `claims_file`과 `rejected_file`을 쓰기로 여는 곳이 `ledger/store.py`뿐임을 소스 검사로 확인.

추정과 제안은 손으로 적는 명령이 없다. 대체와 재검토의 확인은 테스트가 `append`에 요청을 직접 넘겨서 한다.

이 작업에는 모델 호출이 없다. 모델이 없는 위치를 냈을 때의 방어선이 이 작업의 `loc_not_found`다. 스키마 위반, 없는 번호, 목록 밖의 행동, 반복, 빈 응답은 T05의 걸음 실행기가 걸러 이 함수까지 오지 않는다.
