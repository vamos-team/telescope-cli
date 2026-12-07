# T10. 대응, 부재, 충돌

## 목표

서로 다른 출처나 기간의 항목이 같은 것인지 기준별로 다시 계산해 대응으로 적고, 찾지 못한 것은 실제 탐색 기록에서 코드가 범위 문장을 만들어 부재로 적는다. 같은 항목을 다르게 말하는 주장은 충돌, 변화, 기준 다름, 정정으로 갈라 양쪽을 잇는다.

선행: T09.

## 만들 파일

- `src/telescope_cli/ledger/match.py`
- `src/telescope_cli/steps/match.py`, `prompts/default/match.md`
- 고치는 파일: `ledger/absence.py`(T06의 것에 최소 탐색 조건을 더한다), `ledger/conflict.py`(T08의 빈 자리를 채운다), `ledger/verify.py`(대응과 부재의 확인), `ledger/store.py`(사실을 쓰기 전의 `find_amended`, 쓴 뒤의 `on_new_fact`와 `on_new_absence`, `accepted` 표시의 대상), `ledger/deps.py`(`corpus_rev` 재검토), `actions/record.py`(`try_match`, `record_absence`), `actions/registry.py`, `loop/policy.py`, `loop/machine.py`(연속 무소득 때의 부재 시도, 전제의 근거 잇기), `agenda/expand.py`(표 모으기), `ops/material.py`(비교 알림 보이기), `ops/claims.py`(전제의 근거 찾기와 차이 알림), `report/build.py`(비교 표와 연결의 표시)
- 멈춤 기준을 위해 고치는 파일: `loop/bounds.py`(독립 확인, 허용 차이, 반증 범위, 신호, f2·f4, 두 단계 훑기, 예산 몫), `loop/machine.py`(불일치 해소 마디, `pass`, `budget` 사건), `loop/policy.py`(신호 관문), `actions/record.py`(`draft_estimate`의 반증 범위), `report/build.py`(`held_out`, 남은 영향의 불일치 항)
- `tests/test_ledger_match.py`, `tests/test_ledger_absence.py`, `tests/test_ledger_conflict.py`, `tests/test_steps_match.py`, `tests/test_agenda_expand.py`, `tests/test_loop_bounds.py`(더한다)
- `tests/fixtures/match/source_a.xml`(내부 자료의 항목 하나), `source_b.xml`(금액이 같은 행 하나와 비슷한 행 둘), `source_b_amended.xml`, `source_b_prev.xml`(이전 기간의 같은 항목), `source_c.xml`(수치가 아닌 항목), `aggregate.xml`(합산 계정만 있는 표). 이름과 내용은 특정 과제의 모양을 따르지 않는다

## 요구 사항

### 대응 (`ledger/match.py`, `try_match`, `match` 걸음)

1. `match.criteria(ws, left, cand) -> list[기준]`: 코드가 세 기준을 계산한다.
   - `amount`: 양쪽이 `usable`한 수치일 때만 본다. 배수를 맞춘 뒤, 배수가 다르면 큰 쪽 배수로 반올림해 견준다. `detail`에 차이를 적는다. 한쪽이라도 수치가 아니거나 `unknown` 속성이 있으면 `na`다.
   - `period`: 02의 기간 문자열이 같으면 `match`다. 한쪽이 없으면 `na`다.
   - `counterparty`: 양쪽 인용(칸이면 행의 `label` 포함)에 같은 개체의 이름이나 별칭이 있으면 `match`, 서로 다른 개체가 있으면 `mismatch`, 한쪽이라도 없으면 `na`다.
2. `name` 기준은 `item`을 `conflict.normalize_item`으로 정규화해 같으면 코드가 `match`로 둔다. `item`은 코드가 원문에서 자른 값이다(02). 모델이 쓴 이름은 보지 않는다. 다르면 `match` 걸음이 판정하고 `detail`에 모델 판정임을 적는다.
3. 통과 후보의 정의: 코드가 계산한 세 기준에 `mismatch`가 없고 `match`가 하나 이상이며, `name`이 `mismatch`가 아니다. 이 정의는 `match.passes` 한 곳에 둔다.
4. `try_match` 행동: `refs`로 왼쪽 사실 1개와 후보 사실 최대 6개를 받는다. 모두 현재 판의 사실이어야 한다. 마디에 사실이 2개 미만이면 선택지에 내지 않는다. 기준을 계산해 `match` 걸음의 묶음(왼쪽 항목, 후보, 기준별 결과)에 넣는다. `name`을 코드가 모두 가른 경우에는 걸음을 부르지 않는다.
5. 판정(`match.decide`)은 코드가 한다.

   | 통과 후보 수 | 모델의 `pick` | 결과 |
   |---|---|---|
   | 1 | 그 후보 | `confirmed`인 대응 주장 |
   | 1 | 다른 후보 | `rejected.jsonl`에 `ambiguous_match` |
   | 1 | `none` | 주장 없음 |
   | 2 이상 | 통과 후보 중 하나 | `ambiguous`인 대응 주장. 나머지 통과 후보는 `rejected_candidates`에 `failed: []`로 적는다 |
   | 0 | 후보 | `rejected.jsonl`에 `ambiguous_match`와 실패한 기준 |
   | 상관없음 | 걸음 실패 | 주장 없음. 호출 기록의 `follow`가 `failed`이고 서명을 소진하지 않는다(재시도 1번) |

6. 통과하지 못한 후보는 모두 `rejected_candidates`에 실패한 기준과 함께 남는다. 모델이 낸 `rejected.reason`은 실행 기록에만 남고 판정에 쓰지 않는다.
7. 대응의 확인: `left`, `right`, 후보가 실재하는 현재 판 사실이다. 세 기준을 다시 계산한 결과와 `decision`이 저장된 값과 같다.

### 부재 (`ledger/absence.py`, `record_absence`, `search`의 `counter`)

8. `corpus_rev`는 T02의 `search.catalog.corpus_rev`를 쓴다. `ledger/absence.py`에 따로 두지 않는다. 탐색 호출은 T06부터 이 값을 기록한다.
9. `absence.check(ws, node, calls) -> 모자란 것 목록`: 02의 최소 탐색 조건 넷을 `purpose: find`인 호출만으로 본다.
   - 서로 다른 검색어 수는 `search.tokenize.nouns`의 명사 집합이 다를 때만 다르게 센다. 조사나 띄어쓰기만 다른 검색어는 하나다.
   - 코드가 만든 기준 검색어(`absence.baseline_queries(ws, node, hints=())`: 마디 질문의 명사, 대상 개체의 이름과 별칭, 지식 묶음의 `section_hints`) 가운데 하나 이상이 탐색에 들어 있어야 한다. `loop.policy`의 기준 검색어 선택지(T06)가 이 함수를 쓰게 고친다.
   - 마디 `scope.sources`가 비어 있으면 출처 제한 없는 탐색 한 번으로 둘째 조건을 채운다.
   - 결과가 `min_read_hits`보다 적은 탐색은 결과 전부를 읽어야 한다. `redo`가 남은 읽기는 세지 않는다(T06의 `reads_done`).
   - 조건의 숫자는 인자로 받는다. 지식 묶음의 값은 T12가 넘긴다.
   - `baseline_queries`는 검색어마다 표시를 함께 돌려준다. 마디 질문의 명사는 마디의 `label`, 개체 이름은 개체의 `label`, 별칭은 별칭의 `label`, `hints`는 넘겨받은 표시(지식 묶음의 `label`)다.
10. `record_absence` 행동: 그 마디의 호출 기록에서 요청을 조립한다. 모델은 `kind`와 `refs`만 낸다. 조건 미달이면 `rejected.jsonl`에 `min_search_unmet`으로 남기고, 모자란 탐색(검색어 수, 출처, 읽지 않은 구역)을 다음 `choose` 묶음의 거부 사유에 넣는다. 서명에는 근거가 되는 호출 번호의 집합을 넣어, 탐색이 늘어난 뒤에는 다시 고를 수 있게 한다. 거부 사유(`note`)의 표시는 거기 든 검색어의 `query_label`, 구역의 문서 표시, 마디의 `label`을 합친 값이다.
11. `absence.scope_text(ws, calls) -> str`: 코드가 고정된 틀로 쓴다. 담는 것은 문서 수, 출처, 검색어 수와 검색어, 결과 건수, 읽은 구역 수, 읽지 못한 구역 수, 기간이다. 같은 호출 목록에서는 항상 같은 글이 나온다. "없다"는 말을 쓰지 않는다. 검색어 원문이 들어가므로 부재 주장의 `label`에는 `calls`의 `query_label`과 그 마디의 `label`이 합쳐진다(02의 "표시의 전파". 합치는 코드는 T03의 `deps.fill`이다). 12의 확인 질문도 같은 표시를 가진다. `match`의 `build`는 가림 카드를 넘기지 않는다. `internal` 항목이 든 묶음은 `internal_model`로 가거나 걸음 실패(`blocked_label`)다.
12. `not_separable`은 최소 탐색 조건에 더해 `refs`에 현재 판 사실이 1개 이상 있어야 하고, 그 사실은 마디 범위 안 문서의 것이어야 한다. 코드는 그 사실이 합산 구조를 뜻하는지는 확인하지 못한다. 그래서 주장을 적은 뒤 구조 근거의 인용을 담은 `question`을 대기열에 올리고 마디를 `hold`(`ask_user`)로 둔다. 사용자가 `tele accept <부재>`를 한 뒤에만 `agenda.close`가 그 부재로 마디를 닫는다(`# 미정: U36`). `accepted`와 `rejected` 표시의 대상에 `not_separable`인 부재를 더한다. 보고는 구조 근거의 인용을 함께 보인다.
13. 마디가 `idle_node`에 닿으면 `loop.machine`이 `kind: not_found`로 부재를 한 번 시도한다. 통과하면 마디는 `not_found`, 아니면 01대로 `limit`이다.
14. `counter` 탐색, 그 선택지, `draft_estimate`의 전제 조건, `counter.scope_text`는 T06의 것을 그대로 쓴다. 이 작업은 `counter` 탐색을 부재의 검색어 수에서 빼는 것만 더한다.
15. 문서가 새로 적재되면 `conflict.compare_new_doc`(20)이 `deps`를 불러 `corpus_rev`가 다른 현재 판 부재에 `review_needed`(`corpus_changed`)를 붙인다. 마디는 다시 열지 않고 알림에 넣는다.

### 충돌 (`ledger/conflict.py`)

16. `conflict.normalize_item(item) -> str`: 공백 제거, 소문자화, 괄호 안 글 제거. 대응의 `name` 기준과 충돌 판정이 이 함수 하나만 쓴다. `conflict.classify(ws, a, b) -> relation | None`: 현재 판의 수치 사실 둘을 본다. 대상(`subject`)과 정규화한 `item`이 같을 때만 다음 순서로 가른다.

    | 순서 | 조건 | `relation` |
    |---|---|---|
    | 1 | 한쪽 문서의 `attrs.amends`가 다른 쪽 문서이고 기간과 기준이 같다 | `amends` |
    | 2 | 기간이 다르고 값이 다르다 | `changes` |
    | 3 | 기간이 같고 연결 여부가 다르다 | `basis_differs` |
    | 4 | 기간과 기준이 같고 배수를 맞춘 값이 다르다 | `conflicts` |

    기간이나 기준이 `unknown`이면 가르지 않는다. 값이 같으면 아무것도 적지 않는다.

    사라진 항목: `not_found` 부재가 적힐 때(`on_new_absence`), 대상과 정규화한 `item`이 같고 기간이 그 부재의 기간보다 앞선 현재 판 사실이 있으면 둘을 `changes`로 잇는다(`# 미정: U34`). 수치가 아닌 사실의 충돌과 변화는 코드가 가르지 않는다(`# 미정: U33`).
17. `ledger.store.append`는 사실 요청이 `verify`를 통과한 뒤, 쓰기 전에 `conflict.find_amended(ws, 요청) -> claim_id | None`을 부른다. `amends`에 해당하는 이전 사실이 있으면 요청의 `supersedes`를 그 번호로 채워 한 줄로 쓴다. 요청이 이미 `supersedes`를 가졌으면 코드가 덮지 않는다. 이미 쓴 줄은 고치지 않고, 같은 사실을 두 번 쓰지 않는다.
18. 쓴 뒤에 `conflict.on_new_fact`가 나머지 사실과의 `relation`(`amends`, `changes`, `basis_differs`, `conflicts`)을 `marks.jsonl`의 `link`로 적는다(`by: code`). 같은 쌍의 같은 `relation`은 두 번 적지 않는다. 대체의 전파(다시 계산, 재검토)는 `deps`의 기존 길을 탄다. `conflicts`는 어느 쪽도 대체하지 않는다.
19. `report.build`는 `conflicts`가 걸린 주장을 문장에 쓸 때 상대 주장을 근거 목록에 함께 넣는다. 보이는 순서는 발행일 순이다(지식 묶음의 순서는 T12). `label`이 다른 두 쪽에는 순서를 매기지 않고 나란히 보인다.
20. 자료를 넣을 때의 비교: `conflict.compare_new_doc(ws, doc_id) -> 알림`이 적재 뒤 모델 없이 한다. `ops.material`(`tele add`, `tele fetch`)과 `actions.source.fetch`가 각각 이 함수를 부른다. `actions`는 `ops`를 불러오지 않는다.
    - 재검토가 붙은 부재(15).
    - 새 문서가 정정 자료(`attrs.amends`)이면, 고치는 대상 문서의 현재 판 사실 모두에 `review_needed`(`amended`, `cause`는 `null`)를 붙이고 알림에 넣는다. 정정 문서에서 같은 항목이 다시 적히면 17의 길로 대체된다.
    - 새 문서의 표에서 기존 수치 사실과 대상과 행 이름(`normalize_item`)이 같은 행(비교 후보, 위치와 함께). 비교 후보는 주장으로 적지 않는다.
    - 재검토가 붙은 주장으로 닫혀 있던 마디는 부른 쪽이 `agenda.close.reopen_affected`로 다시 연다(`ledger`는 `agenda`를 불러오지 않는다).

### 비교 마디의 표 (`agenda/expand.py`)

21. `expand.collect(ws, node) -> 표`: `compare` 마디가 찍어 낸 하위 마디를 대상 × 틀(`stamp_slot`)의 표로 접는다(T04). 칸은 하위 마디를 닫은 주장의 번호와 값이다. 닫히지 않았거나 `not_found`인 칸은 값 없이 하위 마디의 상태와 이유를 적는다. 표는 저장하지 않고 매번 접어 만든다.
22. 한 열의 값들이 `quantity.align`으로 정렬되지 않으면 그 열에 "기준 다름"을 표시하고 환산하지 않는다. 보고에는 칸마다 `by: code`인 틀 문장으로 들어가고, 터미널에서는 표로 그린다.

### 사용자 전제의 근거 (`ops/claims.py`, `loop/machine.py`)

23. `tele premise`는 전제를 적은 뒤 그 전제를 `basis_claims`로 가진 `locate` 마디(`origin: user`, `approved: true`)를 만든다. 부모는 `--about` 주장의 마디, 없으면 가장 최근 뿌리 마디다. 뿌리가 없거나 한도에 걸리면 마디를 만들지 않고 그렇다고 알린다. 사용자가 직접 시킨 것이므로 권한 수준 `ask`에서도 승인 없이 연다.
24. 그 마디에 사실이 붙으면 부른 쪽(`loop.machine`, `ops.claims.claim_add`)이 `conflict.link_premise(ws, 전제, 사실)`을 부른다. 수치 전제이고 대상, 항목, 기간, 기준이 같으면 값을 견줘 `supports` 또는 `contradicts`를 `link`로 적는다. 그 밖에는 적지 않고, `tele claim <전제>`가 그 마디에 붙은 사실을 후보로 보인다. 사용자가 `tele claim link`로 확정한다(`# 미정: U35`). 전제 줄은 고치지 않는다.
25. `--about`이 있으면 `classify`와 같은 비교로 차이(이전 값 → 전제 값)를 출력한다. 수치가 아니면 두 글을 나란히 보인다.

### 멈춤 기준 (`loop/bounds.py`, 01의 "증거 충분성", "두 단계 훑기와 확장 신호")

26. 독립 확인: `bounds.sufficient`에 01의 "독립 확인"을 더한다. 서로 다른 `doc_id`의 사실 `independent_sources`건, 둘 다 1차이거나 하나가 1차이고 다른 하나가 `auditor`·`regulator`인 1차 자료, 정렬한 값의 차이가 허용 범위 T 이내(M이 있으면 `CT`, 없으면 0)일 것. 2차 자료끼리는 세지 않는다. 약화 표시가 있으면 1건을 더 요구한다. `reviewed` 1건 + 독립 1건도 충분하다.
27. 불일치 해소 마디: 같은 대상·항목·기간·기준의 두 사실이 T를 넘게 다르면 18의 `conflicts` 연결에 더해 두 사실을 `basis_claims`로 가진 `match` 마디 하나(`origin: code`, `approved: true`)를 만든다. 권한 수준과 관계없이 만들고, 부모는 두 사실 가운데 나중에 적힌 사실이 붙은 마디, 라운드는 그 부모와 같다. 부모의 닫힘 판정에 세지 않는다. 같은 연결에 두 번 만들지 않는다. M이 있고 차이 < `CT`면 만들지 않고 `cut`(`below_tolerance`)을 쓴다. 해소 마디의 `node_steps`는 절반이고, 해소되지 않아도 두 값을 모두 보이고 닫으며 다시 시도하지 않는다. 해소 안 된 불일치의 |차이|는 남은 영향 R의 분자에 든다(T12).
28. 변화의 허용 차이: `changes`와 출처 간 불일치에서 기대치(같은 대상·항목·기준의 이전 기간 사실 또는 다른 출처 사실)와의 차이가 `PM`보다 작으면 "설명 불필요"로 적고 가지를 만들지 않는다. f2·f4가 있으면 `PM/2`다. 모델이 낸 기대치는 받지 않는다. 기준선이 없으면 이 규칙을 쓰지 않는다.
29. 반증 탐색의 범위: 기준선이 있으면 `loop.bounds`가 01의 "반증 탐색의 범위"를 정해 `draft_estimate`의 전제 검사와 `agenda.close`의 `estimate` 닫는 조건에 인자로 넘긴다(`actions`와 `agenda`는 `loop`를 불러오지 않는다). 크기는 모델이 낸 추정값이 아니라 그 마디의 관측 노출이다. 노출이 M 이상이거나 `unknown`이면 `min_queries + 1`개 검색어와 서로 다른 연결 장치 2개(1개뿐이면 `counter.scope_text`에 그렇다고 적는다), 그 밖에는 `[absence]` 기본값이다. 반증 탐색의 검색어는 `2 × min_queries`개까지다.
30. 약화 표시 f2(마디 주장에 `conflicts`, `contradicts`, `changes`, `basis_differs` 연결)와 f4(근거 문서의 `attrs.amends`, 또는 판단 주체·대상에 `as_of` 이전 5년 안의 정정 자료 3건 이상. `# 미정: U62`)를 센다.
31. 신호: `bounds.signals`에 `size`, `unmeasured`, `material_event`, `discrepancy`(f2), `gap`(지식 묶음이나 아젠다 자리에 대응하는 부재), `watched`(f1), `amended`(f4)를 채운다. `no_material`은 T08, `direct_link`는 T12다.
32. 두 단계 훑기와 신호 관문: `investigate`를 시작하면 `pass = 1`이다. 1단계는 뿌리의 직속 가지와 기준치 마디만, 마디당 `pass1_steps`주기, 깊이 확장 없이 워크스페이스 안의 행동만 한다(`bounds.may_collect`가 참인 마디는 수집도). 직속 가지가 모두 `open`이 아니거나 `pass1_share` × 조사 예산을 쓰면 끝나고, 코드가 가지마다 신호를 한 번 정해 `stage` 사건(`investigate` → `investigate`, `reason: pass1_done`)과 `node` 사건의 `signals`, 마디의 `bound.signals`·`pass: 2`에 쓴다. 신호가 없는 가지는 닫는 조건을 채웠으면 닫고 아니면 `limit`/`no_signal`이며, 워크스페이스 안의 `search`, `read`, `recall`, `outline`, `neighbors`만 할 수 있다. 신호 없는 가지 제안은 승인 대기에 올리지 않고 `cut`(`no_signal`)로 남긴다(권한 수준 `auto`여도 같다). 신호가 하나도 없으면 실행은 `synthesize`로 간다.
33. 확정 뒤 가지 추가의 상한: `review`에서 확정한 가지 수 × `branch_growth`까지만 더한다. 근거 주장의 신호에 `size`, `material_event`, `discrepancy`, `gap`, `direct_link` 가운데 하나가 있어야 한다. 넘으면 `cut`(`no_signal`)이다.
34. 가지별 예산 몫: 1단계가 끝날 때 한 번만 01의 식으로 직속 가지의 몫을 정해 `budget` 사건으로 쓴다. 노출을 모르면 균등 몫이다. 몫을 다 쓴 가지의 열린 마디는 `limit`/`budget_share`이고, 남은 몫은 유휴 시간의 다시 찾기로 간다. 이어 가기(`tele run`)는 마지막 `budget` 사건을 접어 같은 몫을 쓴다(쓴 양은 실행 기록에서 센다).
35. 보고: `bounds.held_out`(보류된 확장 후보)을 채우고, 경계 표에 `no_signal`, `below_tolerance`, `budget_share`를 넣는다.

## 하지 않을 것

- 모델의 판단만으로 대응을 확정하지 않는다. 금액의 근사 일치(허용 오차)를 임의로 넓히지 않는다.
- 부재를 "없다"로 쓰지 않는다. 모델이 범위 문장을 쓰게 하지 않는다.
- 충돌의 한쪽을 숨기거나 자동으로 고르지 않는다. 내부 자료와 공개 자료 사이에 순위를 두지 않는다.
- 수치가 아닌 사실의 충돌과 변화를 코드나 모델이 자동으로 가르지 않는다. 모델의 판단만으로 `not_separable` 부재가 마디를 닫게 하지 않는다.
- 관계 노트와 지식 묶음을 만들지 않는다(T12). 02의 주장, 표시 줄, 보고 모양에 필드를 더하지 않는다(멈춤 기준의 필드는 02에 이미 있다).

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_ledger_match.py tests/test_ledger_absence.py tests/test_ledger_conflict.py tests/test_steps_match.py tests/test_agenda_expand.py \
  tests/test_loop_bounds.py
.venv/bin/tele ask "<서로 다른 문서의 두 항목이 같은 것인가>" --kind match --yes && .venv/bin/tele report
.venv/bin/tele claim <대응> --tree && .venv/bin/tele claim <부재> && .venv/bin/tele verify
```

테스트에는 다음 경우가 있어야 한다.

- 대응: 금액·기간이 맞는 유일한 후보의 확정. 같은 항목의 기간 간 대응(금액은 다르고 이름이 같음)과 수치가 아닌 항목의 대응을 하나씩 둔다. `match` 걸음 실패 뒤 같은 `try_match`를 한 번 더 고를 수 있음. 통과 후보가 둘이면 `ambiguous`이고 `match` 마디가 닫히지 않음. 모델이 탈락 후보를 고르면 `ambiguous_match`로 탈락. 배수가 다른 금액의 일치. `unknown` 속성의 `na`. 입력 사실이 대체되면 대응에 재검토 표시.
- 부재: 검색어 하나, 조사만 다른 검색어 둘, 기준 검색어가 하나도 없는 탐색, 출처 하나 누락, 읽지 않은 상위 구역, 실패한 읽기 각각이 `min_search_unmet`이고 모자란 것이 다음 묶음에 들어감. `not_separable`은 받아들이기 전에는 마디를 닫지 않고 질문이 대기열에 오르며, `tele accept` 뒤에 `not_found`로 닫힘. 조건을 채우면 `scope_text`가 호출 기록과 숫자까지 같음. 구조 근거 없는 `not_separable` 거부. 문서 추가 뒤 `corpus_changed`. `tele verify`가 호출을 가리키지 못하는 부재를 잡음.
- 표시: `internal` 검색어(`query_label`)로 찾은 부재는 근거 문서가 모두 `public`이어도 `internal`이고, `internal` 질문의 마디에 붙은 부재도 `internal`임. `tele verify`가 `calls.jsonl`의 `query_label`로 다시 계산해 맞음. 그 부재의 `scope_text`와 모자란 탐색의 거부 사유가 `external` 모드의 `choose`에서 외부 별칭이 받은 내용에 없음.
- 전송 모드(나간 내용을 모으는 가짜 어댑터): `external` 모드에서 `internal` 항목이 든 `match`의 묶음은 외부 어댑터를 부르지 않고 `internal_model`로 가며, 없으면 `blocked_label`임. `local` 모드에서 외부 어댑터가 불리지 않음. 표지 문자열이 외부 별칭이 받은 내용에 없음.
- 반증: `counter` 탐색 없이는 `draft_estimate`가 선택지에 없음. `counter` 탐색은 부재의 검색어 수에 들지 않음.
- 충돌: 네 `relation` 각각과, 값이 같을 때·속성이 `unknown`일 때의 무기록. 정정이 이전 사실을 대체하고 기댄 계산이 새 판으로 나옴. 정정 뒤 `claims.jsonl`의 기존 줄이 바이트 단위로 그대로이고 새 사실은 한 줄뿐임. 정정 문서 적재 뒤 옛 문서의 사실(다시 뽑히지 않은 것)에 `amended` 재검토가 붙고 그 사실을 가리킨 문장이 보고에서 빠짐. 이전 기간의 사실과 이후 기간의 부재가 `changes`로 이어짐. 수치가 아닌 사실 둘은 값이 달라도 무기록.
- 전제: `tele premise` 뒤 근거 찾기 마디가 생김. 같은 항목의 수치 사실이 붙으면 값에 따라 `supports`와 `contradicts`. 수치가 아닌 사실은 후보로만 보이고 `tele claim link` 뒤에 이어짐. `--about`의 차이 출력.
- 층: `actions`가 `ops`를 불러오지 않음(불러오기 검사). `tele add`와 `fetch` 행동이 같은 `compare_new_doc` 알림을 냄. 같은 연결이 두 번 적히지 않음. 내부와 공개의 충돌이 양쪽 다 보고에 나옴.
- 비교: 대상 셋 가운데 하나가 `not_found`, 하나가 `limit`인 표의 빈 칸 표기. 단위가 다른 열의 "기준 다름".
- 충분성(26): 서로 다른 1차 문서 두 건의 같은 값이 마디를 충분하게 만들고 그 뒤 탐색 선택지가 빠짐. 공시를 옮긴 2차 자료(`primary: false`)와의 일치는 세지 않음. 차이가 `CT` 이내면 일치, 넘으면 불일치. 약화 표시가 있으면 1건을 더 요구함.
- 불일치(27, 28): 차이가 T를 넘는 두 사실에 `conflicts`와 해소 마디 하나가 생기고, 같은 쌍에 두 번 생기지 않음. 차이 < `CT`면 `cut`(`below_tolerance`). 해소 마디가 절반의 걸음에서 멈추고 두 값을 모두 보임. 이전 기간과의 차이가 `PM` 미만이면 가지가 생기지 않음.
- 반증 범위(29): M 이상인 추정은 검색어 3개와 연결 장치 2개가 없으면 `draft_estimate`가 거부됨. 연결 장치가 하나뿐이면 `scope_text`에 그렇다고 적힘.
- 두 단계(32~34): 직속 가지 셋 가운데 신호가 있는 하나만 2단계에서 깊이 확장되고, 나머지는 `no_signal`로 멈추거나 닫힘. 신호 없는 가지 제안이 대기열에 오르지 않고 `cut`과 보고의 보류된 확장 후보에 나옴. `stage` 사건의 `pass1_done`이 한 번만 있음. `budget` 사건이 한 번만 쓰이고, 몫을 다 쓴 가지가 `budget_share`로 멈추며, `tele run`으로 이어도 몫이 다시 정해지지 않음. 확정 뒤 가지 추가가 `branch_growth`를 넘지 않음.
- 고장 모델(`match`, `choose` 각각): 스키마에 어긋난 출력, 번호표에 없는 후보·주장 번호, 목록 밖의 `kind`나 행동, 같은 `try_match`와 `record_absence`의 반복, 빈 응답. 어느 경우에도 `confirmed` 대응과 부재는 코드 조건을 통과한 것만 장부에 있고, 실행은 정해진 상태로 끝남.
