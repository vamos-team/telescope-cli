# T09. 수치와 계산

## 목표

표의 칸과 문장 속 수치를 단위, 통화, 기간, 연결 여부와 함께 사실로 적고, 속성이 맞는 수치만으로 계산을 만들어 다시 돌릴 수 있게 한다. 입력이 바뀌면 계산이 새 판으로 다시 나오고 이전 판은 남는다.

선행: T08.

## 만들 파일

- `src/telescope_cli/ledger/quantity.py`, `ledger/calc.py`
- `src/telescope_cli/steps/pick_cells.py`, `steps/read_attrs.py`, `steps/calc.py`
- `prompts/default/pick_cells.md`, `read_attrs.md`, `calc.md`
- `src/telescope_cli/ops/claims.py`에 `set_value`, `whatif`
- 고치는 파일: `ingest/numbers.py`(어휘), `ledger/verify.py`(수치 사실과 계산의 확인), `ledger/deps.py`(다시 계산), `actions/local.py`(`read`의 표 경로), `actions/record.py`(`compute`), `actions/registry.py`, `loop/policy.py`, `cli.py`(`tele set`, `tele whatif`)
- `tests/test_ingest_numbers.py`, `tests/test_ledger_quantity.py`, `tests/test_ledger_calc.py`, `tests/test_steps_cells.py`, `tests/test_ops_claims.py`
- `tests/fixtures/numbers/statement_a.xml`(단위와 기준이 표 설명에 있는 표), `statement_b.xml`(단위가 다른 표), `no_unit.xml`(단위 표기가 없는 표), `terms.xml`(조건 문장)

## 요구 사항

### 어휘와 속성 (`ingest/numbers.py`, `ledger/quantity.py`)

1. `numbers.py`에 표기 → 값의 어휘를 상수 표로 둔다: 단위(원, %, 주, 명, 배 등), 배수 낱말(천, 만, 백만, 억, 조와 영문 표기), 통화, 연결·별도, 재작성 표기, 기간 표기(연도, 반기, 분기, 날짜, 구간 → 02의 기간 형식). `find_marks(text) -> list[(속성, 값, start, end)]`가 글에서 표기를 찾는다. 산업이나 계정 이름에 묶인 어휘는 넣지 않는다.
2. `quantity.find_attrs(ws, loc) -> (값, src)`: 수치 위치 하나의 속성을 규칙으로 찾는다. 찾는 순서는 칸의 글 → 그 열의 머리 칸 → 표 설명과 주석 문장 → 구역 제목이다. 문장 속 수치는 수치 토큰 바로 뒤의 낱말 → 같은 문장 → 구역 제목이다. 가까운 위치가 이긴다.
3. 같은 거리에서 값이 둘 이상 나오면 그 속성은 `unknown`이다. 문서 정보만으로는 속성을 채우지 않는다. 예외는 둘이다. 당기를 뜻하는 표기는 문서의 `period`가 있을 때 그 값으로 읽고 `src`는 그 표기의 위치다. 전기를 뜻하는 표기는 문서의 `period`가 연도일 때만 전년으로 읽는다.
4. 금액이 아닌 단위(%, 명, 배 등)는 `currency`와 `basis`가 `null`이고 `src`도 `null`이다. `restated`는 재작성 표기를 찾으면 `yes`와 그 위치, 못 찾으면 `not_marked`와 `null`이다. `no`는 쓰지 않는다(`# 미정: U26`).
5. `quantity.check_num(ws, 요청) -> 사유 | None`: `num.value`가 그 위치의 값과 같은지, 속성마다 `src` 위치가 실재하고 그 값의 표기가 거기 있는지 본다. `ledger.verify`가 수치 사실마다 부른다(`value_mismatch`, `loc_not_found`).
6. `quantity.usable(주장) -> bool`: 속성에 `unknown`이 없을 때만 참이다. `not_marked`는 `unknown`이 아니다. 사용자 전제와 추정은 사용자와 모델이 준 속성(02의 premise, estimate)으로 같은 판정을 한다. 추정은 `value.num`이 차 있을 때만 참이고 기간은 `target_time`이다. `quantity.align(주장들, 연산) -> 맞춘 값 | 사유`: 배수를 곱해 값을 맞춘다. 더하기, 빼기, `min`, `max`, `sum`의 입력은 단위, 통화, 연결 여부가 같아야 한다. 기간은 더하기, `sum`, `min`, `max`에서 같아야 하고, 빼기는 달라도 받는다. 이 판정은 `same_period` 함수 하나에 두고 `# 미정: U30` 주석을 남긴다.

### 걸음과 행동

7. `read`의 표 경로: 표 구역이면 행·열·머리행에 번호를 매기고 01의 표 나누기 규칙으로 조각을 만든 뒤 `pick_cells` 걸음을 돌려준다. 읽음 기록(`read.chunks`, `chunks_failed`)을 남긴다.
8. `pick_cells`: 모델은 `R4.K2` 같은 번호만 낸다. 코드가 번호를 위치로 바꾸고 칸의 `raw`와 `value`를 표 파일에서 가져와 사실 요청을 만든다. 수로 읽히지 않는 칸은 `num` 없는 사실이 된다. 사실의 `item`은 모델이 내지 않고 코드가 그 행의 `label`(40자까지)로 넣는다.
9. `pick_cells`와 `extract`가 고른 수치마다 코드가 `find_attrs`를 먼저 돌린다. `unknown`이 남은 속성이 있을 때만 `read_attrs` 걸음을 부른다. 수치마다 부르지 않고 같은 표의 같은 열, 또는 같은 문장의 수치들에 한 번 부르며 결과를 그 범위의 수치에 나눠 쓴다. 묶음에는 남은 속성과 속성별 값 목록, 번호 매긴 주변 위치만 넣는다.
10. `read_attrs`의 답은 값이 목록 안이고, 가리킨 위치에 그 값의 표기가 있을 때만 받는다. 아니면 그 속성은 `unknown`으로 남는다. 걸음이 실패해도 사실은 `unknown` 속성과 함께 적는다.
11. `compute` 행동: 마디에 붙은 현재 판 수치 주장(수치 사실, 계산, 수치인 사용자 전제, `value.num`이 찬 추정) 가운데 `usable`인 것을 `C1`… 번호표로 낸다(값, 단위, 기간, 연결 여부, 종류). 쓸 수 없어 뺀 수를 마디 카드에 적는다. 쓸 수 있는 주장이 없으면 전제 조건 미달로 선택지에 내지 않는다. 서명에는 번호표에 오른 주장 번호의 집합을 넣어, 새 수치가 생긴 뒤에는 다시 고를 수 있게 한다.
12. `calc` 걸음: 모델은 `expr`, `inputs`, `test`만 낸다. 숫자와 결과 단위는 내지 않는다. `item`은 코드가 마디 질문의 명사를 이어 만든다(40자까지). `test`는 연산자와 기준값 주장의 번호다. 계산 요청의 `label`에는 입력의 표시에 더해 그 마디의 `label`과 `ctx.bundle_label`이 합쳐진다(02의 "표시의 전파". 합치는 코드는 T03의 `deps.fill`이다). `pick_cells`, `read_attrs`, `calc`의 `build`는 가림 카드를 넘기지 않는다. `internal` 항목이 든 묶음은 `internal_model`로 가거나 걸음 실패(`blocked_label`)다.
13. `as_size`인 `compute`의 결과는 단위가 `배` 또는 `%`일 때만 받는다. 통과하면 마디에 새 줄을 추가해 `size`를 붙인다.

### 계산 (`ledger/calc.py`, `ledger/verify.py`, `ledger/deps.py`)

14. `calc.parse(expr, names)`: Python `ast`로 읽고 허용 목록만 통과시킨다. 허용은 이름(`inputs`에 있는 것), 상수 0·1·100, `+ - * /`, 괄호, 위치 인자만 받는 `min`·`max`·`sum`·`abs`다. 그 밖의 마디(속성 접근, 거듭제곱, 비교, 문자열, 단항 연산 등)는 `bad_expr`다. `eval`과 `exec`를 쓰지 않는다.
15. `calc.evaluate(ast, 맞춘 값) -> Decimal`: 정밀도를 고정한 Decimal 문맥에서 계산한다. 0으로 나누면 `bad_expr`다. 저장하는 `result.value`는 소수 여섯째 자리로 반올림(은행가 반올림)하고 뒤의 0을 뗀다. 화면의 자릿수는 보고가 정한다.
16. 결과 속성은 코드가 정한다. 더하기류는 입력의 단위를 잇는다. 같은 단위끼리 나누면 `배`, 그 값에 상수 100을 곱한 꼴이면 `%`, 다른 단위끼리 나누면 `<분자>/<분모>`다. 곱하기는 한쪽이 `배`나 `%`일 때만 받는다. 통화, 연결 여부, 기간은 입력이 모두 같으면 그 값이고 아니면 `null`이다.
17. `test`: 결과와 기준값을 `align`으로 맞춘 뒤 `satisfied`를 계산한다. `headroom`은 `<=`와 `<`에서 (기준값 − 결과) ÷ |기준값|, `>=`와 `>`에서 (결과 − 기준값) ÷ |기준값|이다. 기준값이 0이면 `null`이다. 기준값 주장도 `deps`에 든다.
18. 계산의 확인(02의 calc): 입력과 기준값이 실재하고 현재 판이다(`ref_missing`, `ref_not_current`). `unknown` 속성이 없다(`attr_unknown`). 정렬된다(`not_aligned`). 다시 계산한 값이 같다(`recompute_mismatch`). `assumed`는 02의 전파 표대로 코드가 계산한다. 전제나 추정이 입력이면 결과는 항상 `assumed`다.
19. `deps.recompute(ws, 대체된 주장)`: 대체된 주장을 입력으로 쓰는 현재 판 계산을 의존 순서대로 다시 돌려 `supersedes`가 있는 새 줄을 쓴다. 새 줄의 `model`과 `prompt_hash`는 `null`이다. 새 줄의 `label`은 입력의 표시, 마디의 `label`, 대체하는 줄의 표시를 합친 값이다. 다시 돌린 계산이 확인을 통과하지 못하면 새 줄을 쓰지 않고 탈락 기록을 남기며 이전 판에 `review_needed`를 붙인다. `size`를 준 계산이 새 판이 되면 마디의 `size`도 새 줄로 고친다.

### 명령 (`ops/claims.py`)

20. `tele set <주장> [--value <수>] [--like <주장> | --unit --scale --currency --basis --period]`: 사용자 전제와 추정의 값과 속성만 바꾼다. 바뀐 것만 다른 새 줄이 이전 줄을 대체하고, `recompute`가 돌며, 기댄 추정과 제안에 `review_needed`(`premise_changed`)가 붙고, 영향받는 마디가 다시 열린다. 사실에는 쓰지 못한다. 사실에 쓰면 `tele premise --about`을 안내하고 끝낸다.
21. `tele whatif <주장>=<값> …`: 같은 계산을 메모리에서만 돌려 이전 → 새 값과, 재검토가 붙을 추정·제안을 보인다. 어떤 파일에도 쓰지 않는다.

## 하지 않을 것

- 통화 환산, 기간 환산(분기 → 연간), 연결과 별도의 변환을 하지 않는다. 맞지 않으면 탈락이다.
- `unknown` 속성을 주변 값이나 문서 정보로 채우지 않는다.
- 사실과 계산에 모델이 낸 숫자를 넣지 않는다. 모델이 쓰는 수는 추정의 `value`뿐이고 추정으로 표시된다.
- 대응, 부재, 충돌의 처리를 만들지 않는다(T10).
- 02의 `num`, `calc` 모양에 필드를 더하지 않는다. 문서 단위의 정정(`attrs.amends`)은 `restated`로 옮기지 않는다(T10).

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_ingest_numbers.py tests/test_ledger_quantity.py tests/test_ledger_calc.py tests/test_steps_cells.py tests/test_ops_claims.py
.venv/bin/tele verify                      # 모든 계산이 같은 값으로 재현되는지
.venv/bin/tele set <전제> --value <수> && .venv/bin/tele claim <계산> --tree
.venv/bin/tele whatif <주장>=<값>
```

테스트에는 다음 경우가 있어야 한다.

- 어휘: 쉼표, 괄호 음수, △, 배수 낱말, 통화, 기간 표기 각각의 파싱. 같은 거리의 표기가 둘이면 `unknown`.
- 속성: 표 설명의 단위와 머리 칸의 기간이 `src` 위치와 함께 붙음. 단위 표기가 없는 표의 수치는 `unknown`이고 계산 입력에서 빠짐. 재작성 표기가 없으면 `not_marked`이고 계산에 쓸 수 있음. 같은 열의 수치 셋에 `read_attrs`가 한 번만 불림. 칸에서 온 사실의 `item`이 행의 `label`임. `src` 위치에 표기가 없는 요청은 탈락.
- 산식: 허용 목록 밖의 마디 각각(속성 접근, 호출 이름, 거듭제곱, 허용되지 않은 상수, 모르는 이름)이 `bad_expr`. 0으로 나누기.
- 정렬: 배수가 다른 두 금액의 합이 맞춰짐. 통화, 연결 여부, 단위, 기간이 다른 합은 `not_aligned`. 기간이 다른 두 값의 빼기는 받고 결과의 기간은 `null`.
- 기준 적용: `test`의 `satisfied`와 `headroom`이 양쪽 방향에서 맞음.
- 가정 포함: 속성을 준 전제, `like`가 있는 추정, `plan` 성격의 사실이 든 계산과 그것을 쓰는 계산에 `assumed`가 이어짐. 속성을 주지 않은 전제와 `low`·`high`만 있는 추정은 번호표에 오르지 않음.
- 재현: `tele verify`가 저장된 값을 손으로 바꾼 계산 줄을 `recompute_mismatch`로 잡음.
- 대체: `tele set` 뒤 계산이 두 단계에 걸쳐 새 판으로 나오고 이전 줄이 파일에 남음. 다시 계산이 실패하면 이전 판에 재검토 표시가 붙음. `whatif` 뒤 워크스페이스의 파일이 바이트 단위로 같음.
- 크기: `as_size` 결과가 마디의 `size.ratio`가 되고 우선순위가 바뀜.
- 표시: `internal` 질문의 마디에서 `public` 수치만으로 만든 계산이 `internal`임. `tele verify`가 그 표시를 다시 계산해 맞음. 다시 돌린 계산이 이전 줄의 `internal`을 잇음.
- 전송 모드(나간 내용을 모으는 가짜 어댑터): `external` 모드에서 `internal` 항목이 든 `pick_cells`, `read_attrs`, `calc`의 묶음은 외부 어댑터를 부르지 않고 `internal_model`로 가며, 없으면 `blocked_label`임. `local` 모드에서 외부 어댑터가 불리지 않음. 표지 문자열이 외부 별칭이 받은 내용에 없음.
- 고장 모델(`pick_cells`, `read_attrs`, `calc`, `choose` 각각): 스키마에 어긋난 출력, 번호표에 없는 칸·위치·주장 번호, 목록 밖의 속성값이나 행동, 같은 `compute`의 반복, 빈 응답. 걸음은 `partial` 또는 `failed`로 남고, 장부에는 확인을 통과한 줄만 있으며, 모델이 쓴 숫자는 어디에도 들어가지 않음.
