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
- `src/telescope_cli/bounds_vocab.yaml`(기준치 계정의 동의어. 회계 일반 계정명만, 산업·회사 이름 없음)
- 멈춤 기준을 위해 고치는 파일: `loop/bounds.py`(기준선, 노출, 사소한 가지, 합산 감시, 재설정, 측정 우선, 중요 사건, f3·f5), `loop/machine.py`(기준치 마디, `bound` 사건), `loop/policy.py`, `agenda/priority.py`, `ops/agenda.py`(`tele bound`. 범위를 다루는 조작과 함께 둔다), `report/build.py`(`baseline`, `unmeasured`, `size_scope`), `cli.py`(`tele bound`)
- `tests/test_ingest_numbers.py`, `tests/test_ledger_quantity.py`, `tests/test_ledger_calc.py`, `tests/test_steps_cells.py`, `tests/test_ops_claims.py`, `tests/test_loop_bounds.py`(더한다), `tests/test_ops_agenda_bound.py`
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

### 멈춤 기준의 크기 규칙 (`loop/bounds.py`, 01의 "중요성 기준선", "노출과 사소한 가지")

22. 판단 주체: `[bounds].decision_entity`(출처는 이것 하나다. `tele bound entity`가 이 값을 고친다), 비면 뿌리 대상이 `company` 개체 하나일 때만 그 개체다. 아니면 `bound.status = not_applicable`(`# 미정: U55`).
23. 기준치: `[bounds].base_claim`(`tele bound base`가 고친다), 아니면 `base_order` 순서로 판단 주체의 현재 판 수치 사실 가운데 `quantity.usable`이고 기간이 `as_of` 직전 회계연도인 것을 고른다. 계정 판정은 행 `label` 또는 `item`을 `conflict.normalize_item`과 같은 정규화로 바꿔 `bounds_vocab.yaml`과 정확히 일치할 때만이다(`# 미정: U52`). 지식 묶음이 더한 동의어로 고른 기준치는 M이 묶음 없이 고른 것보다 작을 때만 쓰고, 묶음 동의어로만 성립하면 `tele bound show`에 후보로만 보인다. 세전이익은 최근 3기 평균이고 부호가 바뀌었거나 |당기| < 0.5×|평균|이면 건너뛴다. 하나도 없으면 `unresolved`다. 수치 전제를 고르면 기준선이 `assumed`다.
24. 기준치 마디: `review`로 가기 전에 판단 주체가 있고 기준치가 없으면 `value` 잎 하나("{판단 주체}의 기준 수치", `origin: code`, `approved: true`, `round: 0`)를 뿌리 밑에 만든다. 판단 주체당 1개다. 권한 수준과 관계없이 만들고, 뿌리의 닫힘 판정과 개체 전파 판정에 세지 않는다(01의 "부모 판정에서 빼기"). 고르기 순서에서 지켜보기와 `material_event` 다음이고, `bounds.may_collect`가 참이다.
25. 세 문턱과 `bound` 사건: `M = pct × |base|`, `PM`, `CT`를 Decimal로 계산해 02의 `bound` 사건을 처음 정할 때, 기준치가 대체될 때, 사용자가 바꿀 때 쓴다. `sources`는 03의 A30 등급(`norm_example`, `practice`, `default`, `user`, `pack`)이다. `label`은 기준치와 판단 주체의 표시를 합친다. `tele verify`가 기준치와 설정으로 M, PM, CT를 다시 계산해 맞춘다. 장부에는 쓰지 않는다.
26. 관측 노출: `exposure(ws, node)`는 마디 대상의 사실 가운데 `assumed = false`, `nature ∈ {actual, term}`, 기준치와 `quantity.align`으로 정렬되는 것의 |값| 최대값과 그 주장이다. 모델의 산식과 `size.ratio`는 쓰지 않는다. 마디의 `bound` 필드(`exposure`, `exposure_claim`, `flags`, `label`)를 새 줄로 쓴다. 정렬되지 않으면 `unknown`이다.
27. 크기 규칙은 `value`, `estimate` 마디에만 쓴다. `criterion`은 f3만 쓴다. 약화 표시 f3(`test.headroom` ≤ `pm_ratio × pct`)과 f5(같은 대상·항목의 값이 기간 사이에 부호가 바뀜)를 장부에서 센다. 1개면 그 가지의 PM과 CT에 `flag_factor`를 곱하고, 2개 이상이면 그 가지의 잘라내기를 끈다. f1(지켜보기)도 여기서 센다.
28. 사소한 가지: 근거 주장이 있는 가지 제안의 근거 노출 < `CT`이면 `cut`(`below_trivial`, `value`, `threshold`). 열린 크기 규칙 대상 마디가 노출 < `CT`이고 닫는 조건 미달이면 `limit`/`below_trivial`. `CT ≤ E_obs < PM`이면 하위 가지 제안을 거부하고 사유 이름 `below_materiality`만 다음 `choose` 묶음에 넣는다. 그 가지에 신호가 둘 이상이면 `question` 대기("크기는 작지만 신호가 있다. 더 볼까?")를 올리고 마디를 `hold`(`ask_user`)로 둔다(신호는 T10에서 늘어난다).
29. 합산 감시: 직속 가지마다 `below_trivial`·`faded_out`·`cut`의 정렬된 노출 합 `S_def`가 `PM` 이상이면 노출이 큰 순으로 다시 연다(`revisit`, `trigger: aggregate`, `exempt: true`, 깊이 +1, `node_steps`의 절반). 입력 해시에 기준치의 판과 `S_def`를 넣는다.
30. 재설정: 기준치가 대체되면 다음 걸음 경계에서 다시 계산하고 `bound` 사건(`cause: rebase`)을 쓴다. 새 M이 작아지면 이전 M으로 멈춘 마디와 `cut`을 다시 판정해 다시 연다(`trigger: rebase`). 커지면 자동으로 닫지 않는다. 한 실행에서 이미 연 마디라 열지 못한 것은 보고의 경계 표에 `rebase_blocked`로 넣는다.
31. 측정 우선 예산: 노출이 `unknown`인 크기 규칙 대상 마디는 처음 `measure_steps`주기 동안 노출을 잴 선택지(대상의 재무 수치 구역의 `search`·`read`, 기준치 마디의 수집)를 목록 앞에 둔다. 그 뒤에도 `unknown`이면 보고의 `unmeasured`에 넣고, 한도에 닿으면 `limit`/`unmeasured`다.
32. 중요 사건: 사건·관계 가지의 거래 금액 사실 X와 그 마디 대상의 자산총계, 매출액, 부채총계 사실로 01의 비율 최대값을 구해 `event_ratio` 이상이면 `material_event`다(`# 미정: U54`). 고르기에서 지켜보기 다음, 한도에 닿으면 `limit`/`material_unresolved`. 유휴 시간에는 다시 열 대상 가운데 가장 먼저 열고, 연 뒤에는 다시 연 마디의 맨 뒤 무리 안에서 앞선다(01의 "다시 찾기").
33. 우선순위: `agenda.priority`를 01의 고르기 순서로 바꾼다. 아직 없는 재료(신호, 라운드의 공통 노출)는 건너뛴다.
34. `tele bound [show|entity|base|set|off|whatif]`(`ops/agenda.py`, 01의 명령 표): `entity`, `base`, `set`, `off`는 `tele.toml`의 `[bounds]`를 고치고 `user_op`을 남긴다. `bound` 사건(`cause: user`)은 실행 중이면 다음 걸음 경계에서, 실행 밖이면 다음 실행의 `run_start` 바로 뒤에 쓴다. `off`는 크기 규칙만 끈다(`status: off`). `off --node A`는 `tele.toml`을 고치지 않고 그 마디에 `bound_override`(`reason: user_off`)를 적는다. `whatif`는 기록하지 않고 다시 열릴 마디 수와 문턱을 보인다. 실행 중에도 받고 다음 걸음 경계에서 반영한다.
35. 보고: `bounds.baseline`(`status`, M·PM·CT, `fallback`, `sources`, `label`), `size_scope`, `unmeasured`, `defaults_only`를 채운다. `--public-only`에서는 `internal`인 값을 뺀다(T13).

## 하지 않을 것

- 통화 환산, 기간 환산(분기 → 연간), 연결과 별도의 변환을 하지 않는다. 맞지 않으면 탈락이다.
- `unknown` 속성을 주변 값이나 문서 정보로 채우지 않는다.
- 사실과 계산에 모델이 낸 숫자를 넣지 않는다. 모델이 쓰는 수는 추정의 `value`뿐이고 추정으로 표시된다.
- 대응, 부재, 충돌의 처리를 만들지 않는다(T10).
- 02의 `num`, `calc` 모양에 필드를 더하지 않는다. 문서 단위의 정정(`attrs.amends`)은 `restated`로 옮기지 않는다(T10).

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_ingest_numbers.py tests/test_ledger_quantity.py tests/test_ledger_calc.py tests/test_steps_cells.py tests/test_ops_claims.py \
  tests/test_loop_bounds.py tests/test_ops_agenda_bound.py
.venv/bin/tele verify                      # 모든 계산이 같은 값으로 재현되는지
.venv/bin/tele bound show && .venv/bin/tele bound whatif ct_ratio=0.02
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
- 기준선(22~35): 판단 주체가 회사 하나일 때 `bound` 사건이 `set`이고, 집합 뿌리면 `not_applicable`, 계정이 없으면 `unresolved`이며 기준치 마디가 하나만 생김. 동의어와 정확히 일치하지 않는 행 이름은 기준치가 되지 않음. 세전이익의 부호가 바뀌면 매출로 내려감. 자산까지 내려가면 `fallback`이 참. `tele verify`가 M·PM·CT를 다시 계산해 맞춤.
- 크기 규칙: 노출이 `CT` 바로 위·아래인 근거의 가지 제안(아래는 `cut`의 `below_trivial`, 위는 생성), `CT ≤ E_obs < PM`에서 하위 가지 거부, 노출 `unknown`이면 잘라내지 않고 측정 선택지가 앞에 옴. 모델이 작은 분자의 `as_size` 계산을 내도 노출과 잘라내기가 그대로임. `criterion` 마디는 잘리지 않고 f3만 붙음. 약화 표시 2개인 가지는 잘라내기가 꺼짐.
- 합산과 재설정: 직속 가지 밑의 사소한 것 합이 `PM`을 넘으면 큰 순으로 `aggregate`로 다시 열리고 면제됨. 기준치가 대체되어 M이 작아지면 `rebase`로 다시 열리고, 커지면 아무것도 닫히지 않음. 같은 입력 해시로는 다음 실행에서 다시 열리지 않음.
- 표시: 기준치가 `internal`이면 `bound` 사건과 마디의 `bound.label`이 `internal`이고, `external` 모드의 `choose` 묶음에 M·노출 값과 표지 문자열이 없음(마디 카드에는 "측정됨/미측정"만).
- `tele bound`: `set`이 `tele.toml`만 고치고 `user_op`을 남김. `whatif` 뒤 파일이 바이트 단위로 같음. `off` 뒤 크기 규칙만 꺼지고 실행이 횟수 상한과 구조 규칙으로 끝남.
- 고장 모델(`pick_cells`, `read_attrs`, `calc`, `choose` 각각): 스키마에 어긋난 출력, 번호표에 없는 칸·위치·주장 번호, 목록 밖의 속성값이나 행동, 같은 `compute`의 반복, 빈 응답. 걸음은 `partial` 또는 `failed`로 남고, 장부에는 확인을 통과한 줄만 있으며, 모델이 쓴 숫자는 어디에도 들어가지 않음.
