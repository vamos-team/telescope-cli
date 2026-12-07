# 02. 파일 형식

01의 구조가 읽고 쓰는 파일의 모양이다. 예시의 회사와 수치는 지어낸 것이다.

## 공통 규칙

- JSONL은 UTF-8, 한 줄에 객체 하나다. **추가만 한다.** 고칠 때는 새 줄을 추가한다.
- 고치는 방식은 둘이다. 주장과 관계는 새 식별자의 줄이 `supersedes`로 이전 줄을 가리킨다. 개체, 마디, 승인 대기는 같은 식별자로 새 줄을 추가하고 마지막 줄이 현재다. 개체는 마디와 주장이 번호로 가리키므로 번호를 바꾸지 않는다. 현재 상태는 항상 파일을 접어서 구한다.
- 주장의 **현재 판**은 어떤 줄의 `supersedes`에도 나오지 않는 줄이다.
- 날짜는 `YYYY-MM-DD`, 시각은 UTC ISO 8601이다. 모든 줄은 `at`(쓴 시각)을 가진다. `at`은 마이크로초까지 적고(`2026-12-06T04:00:00.000000Z`) 한 프로세스 안에서 늘 앞의 줄보다 뒤다. 장부의 줄(주장, 탈락, 표시)은 장부 잠금 안에서 시각을 찍으므로 시각의 앞뒤가 쓴 순서다.
- 기간은 `YYYY`, `YYYYHn`, `YYYYQn`, `YYYY-MM-DD`(시점), `YYYY-MM-DD/YYYY-MM-DD`(구간) 중 하나다.
- 수는 JSON 문자열로 적은 십진수다(예: `"1234.5"`). 코드는 Decimal로 읽는다.
- 확인하지 못한 값은 `"unknown"`, 해당 없는 값은 `null`이다. 코드는 `unknown`을 추측으로 채우지 않는다.
- 표시(`label`)는 `public` 또는 `internal`이다.
- 모델이 관여한 줄은 `model`(별칭), `prompt_hash`(프롬프트 파일 sha256 앞 6자리), `run_id`, `step_id`를 가진다. 모델 없이 만든 줄은 `model`과 `prompt_hash`가 `null`이다.
- 키와 토큰, 인증 헤더는 어느 파일에도 쓰지 않는다.

## 워크스페이스 디렉토리 (고정)

```
<workspace>/
├── tele.toml                    # 워크스페이스 설정
├── NOTES.md                     # 사용자 지침. 항상 internal. 외부 전송이 아닌 호출의 system 메시지 끝에 붙는다
├── raw/<doc_id>.<ext>           # 원본. 고치지 않는다. 웹은 받은 시각의 사본
├── docs/<doc_id>/
│   ├── meta.json                # 문서 정보
│   ├── sections.jsonl           # 구역
│   ├── units.jsonl              # 문장 단위
│   ├── tables/<section_id>.jsonl  # 표의 머리행과 행
│   └── text/<section_id>.txt    # 정규화 텍스트. 대조와 검색의 대상
├── agenda.jsonl                 # 아젠다의 마디
├── .agenda.lock                 # 아젠다 쓰기 잠금
├── ledger/
│   ├── claims.jsonl             # 주장 7종
│   ├── marks.jsonl              # 재검토, 사용자 판단, 지켜보기, 주장 사이의 연결
│   ├── rejected.jsonl           # 대조 탈락
│   └── .ledger.lock             # 장부 쓰기 잠금
├── notes/
│   ├── entities.jsonl
│   ├── relations.jsonl
│   ├── aliases.json
│   └── .notes.lock              # 개체와 별칭 쓰기 잠금
├── log/calls.jsonl              # 도구 호출 기록. 부재 주장의 근거
├── pending.jsonl                # 승인 대기
├── packs/<name>.yaml            # 지식 묶음(선택)
├── runs/<run_id>.jsonl          # 실행 기록
├── reports/<report_id>.json     # 보고. 내보내면 같은 이름의 .md, .html(결과 화면)이 함께 생긴다
├── .run                         # 조사 실행 중인 프로세스 표시
└── .stop                        # 멈춤 요청 표시
```

## 설정

### tele.toml

```toml
as_of = "2026-12-05"          # 기준 시점. 이후 발행 자료는 근거가 될 수 없다
permission = "ask"            # ask | collect | auto
allow_external = true         # false면 외부 전송 별칭을 쓸 수 없고 mode는 local로 고정이다
mode = "external"             # external | local. 현재 전송 모드. tele switch가 고친다
model = "local-a"             # 기본 모델 별칭
internal_model = "local-a"    # local 모드의 모든 호출과, external 모드에서 표시로 막힌 호출을 받는 별칭. local 모드에서는 필수
packs = []                    # 쓸 지식 묶음 이름. 비어도 된다

[roles]                       # 선택. 없는 역할은 model을 쓴다
agenda = "api-a"
investigate = "api-a"
extract = "local-a"
synthesize = "api-a"

[limits]                      # 마지막 안전장치. 멈춤의 뜻은 [bounds], [sufficiency], [saturation]이 정한다
max_model_calls = 200         # 실행당 모델 호출 수(재시도 포함)
max_fetch = 30                # 실행당 수집 건수
max_cost = 0.0                # 실행당 비용. 0이면 보지 않는다
max_depth = 3                 # 아젠다의 깊이
max_children = 5              # 마디 하나의 가지 수
max_nodes = 60                # 아젠다 전체의 마디 수
node_steps = 12               # 마디 하나의 마디 주기 수
max_chunks_per_read = 4       # read 한 번이 읽는 조각 수
max_questions = 5             # 실행당 ask_user 질문 수
idle_node = 3                 # 마디에서 새 정보 열쇠 없는 걸음의 연속 상한
idle_run = 10                 # 실행 전체에서 새 정보 열쇠 없는 걸음의 연속 상한
step_failures = 3             # 마디에서 걸음 실패의 연속 상한

[absence]                     # 부재 주장의 최소 탐색 조건
min_queries = 2               # 서로 다른 검색어 수
min_read_hits = 3             # 결과가 있던 탐색마다 읽어야 하는 상위 구역 수

[bounds]                      # 멈춤 기준(01의 "멈춤 기준과 경계"). 없으면 아래 기본값. enabled = false면 크기 규칙을 모두 끈다
enabled = true
decision_entity = ""          # 판단 주체의 개체 번호. 비면 뿌리 대상(개체 하나, company). tele bound entity가 고친다
base_claim = ""               # 기준치 주장 번호. 비면 base_order 순서로 고른다. tele bound base가 고친다
base_order = ["pretax_income", "revenue", "equity", "assets"]
pct = {pretax_income = "0.05", revenue = "0.01", equity = "0.01", assets = "0.01"}
pm_ratio = "0.75"             # PM = pm_ratio × M
ct_ratio = "0.05"             # CT = ct_ratio × M
flag_factor = "0.5"           # 약화 표시 1개일 때 PM과 CT에 곱한다
event_ratio = "0.10"          # 중요 사건의 비율
measure_steps = 3             # 노출을 모를 때 측정 선택지를 앞에 두는 주기 수
pass1_steps = 4               # 1단계의 마디당 주기 수
pass1_share = "0.3"           # 1단계가 쓸 조사 예산의 몫
budget_floor = "0.25"         # 가지별 예산 몫의 바닥(가지 수로 나눈다)
branch_growth = "0.5"         # 확정 뒤 더할 수 있는 가지 수의 비율
max_rounds = 2                # 노출을 모를 때 열 수 있는 라운드
round_theta = "0.05"          # 다음 라운드를 여는 노출 비율
max_unknown_hops = 1          # 경로의 미측정 홉 상한
cum_share = "0.8"             # 너비 자르기의 누적 비중
forward_quarters = 8          # 앞쪽 시계(as_of에서 분기 수)

[sufficiency]
independent_sources = 2       # 독립 확인에 필요한 서로 다른 문서 수
strong_single = "audited"     # 강한 단독 증거가 되는 assurance 값

[saturation]                  # 비율 판정. 기본은 꺼져 있고 열쇠 기준 idle만 쓴다
ratio = false
min_base = 20
base_steps = 4
run_length = 3
new_info = "0.05"
deprioritize = false          # 한계 수익 미루기
```

- `permission`: `ask`는 워크스페이스 안의 검색과 읽기만 묻지 않고 한다. `collect`는 한도 안의 외부 검색과 자료 받기를 더한다. `auto`는 아젠다 가지 추가를 더한다.
- `mode`: `external`에서 사용자가 입력한 글은 `public` 표시를 받고, 모델 호출은 01의 "전송 모드와 가림 보기" 표대로 간다. `local`에서 입력한 글은 `internal` 표시를 받고, 모든 모델 호출이 `internal_model`로 간다. `NOTES.md`는 모드와 관계없이 `internal`이다.
- 맞지 않는 짝은 읽을 때 실패한다: `allow_external = false`인데 `mode = "external"`, `mode = "local"`인데 `internal_model`이 없거나 그 별칭이 외부 전송.
- `tele new`는 `--mode`로 받거나 묻고, 기본값은 `external`이다.
- 파일에 `mode`가 없으면 `allow_external = false`일 때 `local`, 아니면 `external`로 읽는다.
- `[limits]`와 `[absence]`의 숫자는 임의로 정한 기본값이다. `[limits]`는 예산이 아니라 마지막 안전장치다. 멈춤 기준의 규칙이 모두 꺼져도 이 숫자만으로 실행이 끝난다.
- `[bounds]`, `[sufficiency]`, `[saturation]`의 비율은 공통 규칙대로 십진수 문자열이다. 값마다의 출처 등급(규범의 예시, 실무 관찰, 설계값)은 03의 A30에 있고, `bound` 사건의 `sources`와 보고에 그대로 나온다. `tele bound set`이 이 절을 고친다.
- `decision_entity`와 `base_claim`은 실재하는 개체와 현재 판 수치 주장이어야 한다. 아니면 읽을 때 무시하고 `bound.status = unresolved`로 둔다.
- 판단 주체와 기준치의 출처는 이 절 하나다. `tele bound entity`, `base`, `set`, `off`는 이 절을 고치고, 실행 기록의 `bound` 사건은 이 값으로 정한 결과를 남긴다(01의 "중요성 기준선"). `tele bound off --node`만 이 절을 고치지 않고 `bound_override`를 적는다.

### 사용자 설정 (`~/.config/telescope-cli/config.toml`, 환경 변수 `TELE_CONFIG`로 경로 변경)

```toml
[models.local-a]
adapter = "openai"            # openai(OpenAI 호환 HTTP) | command(외부 명령) | claude(설치된 Claude Code. model과 external = true만 적는다)
base_url = "http://localhost:8000/v1"
model = "served-model-name"
api_key_env = ""              # 키가 든 환경 변수의 이름. 키 자체는 적지 않는다. 변수가 비었으면 같은 이름의 키체인 항목을 읽는다
external = false              # 자료가 외부로 나가는 별칭인가
max_input_tokens = 8000       # 입력 상한
chars_per_token = 2.0         # 토큰 추정 비율
prompts = "default"           # 프롬프트 묶음(prompts/<이름>/)
cost_in = 0.0                 # 입력 100만 토큰당 비용
cost_out = 0.0

[models.cmd-a]
adapter = "command"
command = ["my-model", "--stdin"]   # 표준 입력으로 메시지 JSON을 받고 표준 출력으로 글을 낸다
external = false
max_input_tokens = 4000
chars_per_token = 2.0
prompts = "default"

[connectors.dart]
api_key_env = "TELE_DART_KEY"

[connectors.web]               # 선택. search가 없으면 사용자가 준 주소만 받는다(03의 U9)
search = "naver"              # 검색 공급자 이름
id_env = "TELE_NAVER_ID"      # 공급자 키가 든 환경 변수의 이름. 키 자체는 적지 않는다
secret_env = "TELE_NAVER_SECRET"
```

## 식별자

| 대상 | 형식 | 예 |
|---|---|---|
| 문서 | `<connector>-<발행일 8자리>-<원본 sha256 앞 8자리>` | `dart-20261114-3f9c1a2b` |
| 구역 | 문서 순서대로 `s0001`부터 | `s0012` |
| 문장 단위 | 구역 안에서 `u001`부터 | `u003` |
| 수치 토큰 | 문장 안에서 `n1`부터 | `n2` |
| 표의 행, 열, 머리행 | 표 안에서 `r001`, `c01`, `h01`부터 | `r004`, `c02`, `h01` |
| 마디 | `a0001` | |
| 주장 | `c000001` | |
| 표시 줄 | `m000001` | |
| 도구 호출 | `k000001` | |
| 개체, 관계 | `e000001`, `x000001` | |
| 승인 대기 | `p000001` | |
| 실행, 걸음 | `r-0001`, `r-0001:0017` | |
| 경계 자르기(`cut` 사건) | `<run_id>:cut<4자리>`. 실행 안에서 순서대로 | `r-0001:cut0003` |
| 보고 | `rp0001` | |

### 위치 문자열

근거는 모두 위치 문자열로 적는다. 구역은 글 구역이거나 표 구역이다.

| 가리키는 것 | 형식 |
|---|---|
| 문서 | `dart-20261114-3f9c1a2b` |
| 구역 | `<doc_id>#s0012` |
| 문장 | `<doc_id>#s0012.u003` |
| 문장 범위(같은 구역, 연속 3문장까지) | `<doc_id>#s0012.u003-u005` |
| 문장 안의 수치 토큰 | `<doc_id>#s0012.u003.n2` |
| 표의 행 | `<doc_id>#s0013.r004` |
| 표의 열 | `<doc_id>#s0013.c02` |
| 표의 칸 | `<doc_id>#s0013.r004.c02` |
| 표의 머리 칸 | `<doc_id>#s0013.h01.c02` |
| 표 설명과 주석 | 표 구역의 문장 단위. `<doc_id>#s0013.u001` |

- 단위는 적재할 때 한 번 만들고 고치지 않는다. 나누는 규칙이 바뀌면 `norm_version`을 올린다. 첫 버전은 문서를 다시 적재하지 않는다. `norm_version`이 코드의 값과 다른 문서를 만나면 `tele verify`가 알린다.
- 같은 문서 안의 위치는 `#` 뒤만 적을 수 있다(예: 수치 속성의 `src`).

### 번호표

모델은 위치 문자열을 보지 않는다. 코드가 호출마다 아래 번호를 붙이고, 번호에서 실제 식별자로 가는 표를 실행 기록의 `step.handles`에 남긴다. 번호는 그 호출 안에서만 통한다.

| 번호 | 가리키는 것 | 모델에게 보이는 모양 |
|---|---|---|
| `L1`… | 문장 단위 | `[L4] 당기 매출은 1,200{n1}억원이다.` |
| `L4.n1` | 그 문장의 수치 토큰 | 위와 같음 |
| `L4.t1`, `L4.t1-t2` | 그 문장의 명사 토큰과 연속 범위. `item`과 `type_label`을 고르는 데만 쓴다 | 문장 아래에 `t1: 매출 \| t2: 증가율` |
| `R1`…, `K1`…, `H1`… | 표의 행, 열, 머리행 | `[R4] 매출액 \| K2: 1,234 \| K3: 1,100` |
| `R4.K2`, `H1.K2` | 표의 칸, 머리 칸 | |
| `S1`…, `D1`… | 구역, 문서 | 제목과 발췌 한 줄 |
| `C1`… | 주장 | 종류, 항목, 값, 발행일 |
| `E1`… | 개체 | 이름과 종류 |
| `A1`… | 마디 | 종류와 질문 |
| `F1`… | 수집 후보 | 제목, 출처, 발행일 |
| `O1`… | 선택지 | 행동과 대상 한 줄 |

### 가림 보기

`external` 모드에서 `interpret`, `plan`, `choose`의 묶음에 `internal` 항목이 있고 갈 별칭이 외부 전송이면, 코드가 그 항목을 가림 카드로 바꾼다(01의 "전송 모드와 가림 보기"). 걸음의 대상 마디가 `internal`이면 가림 보기를 쓰지 않는다. 번호는 그대로이고 `step.handles`에도 그대로 남는다.

```json
{"handle": "D2", "masked": true, "kind": "document", "size": {"sections": 12, "units": 240, "rows": 36},
 "status": null, "counts": null, "published": "2026-11"}
```

| 필드 | 값과 뜻 |
|---|---|
| `handle` | 번호표의 번호 |
| `kind` | `document`, `section`, `table`, `entity`, `node`, 주장이면 주장 종류(`fact`, `match`, `absence`, `calc`, `estimate`, `proposal`, `premise`) |
| `size` | `sections`(구역 수), `units`(문장 단위 수), `rows`(표의 행 수). 문서는 셋 모두, 구역은 `units`, 표는 `units`와 `rows`를 채운다. 그 밖의 종류는 `size`가 `null`이다 |
| `status` | 마디의 `status`, 주장의 재검토·기각 표시. 없으면 `null` |
| `counts` | 마디와 개체에 붙은 현재 판 주장의 종류별 수(예: `{"fact": 3, "calc": 1}`). 없으면 `null` |
| `published` | 문서의 발행 연월(`YYYY-MM`). 문서가 아니면 `null` |

- 넣지 않는 것: 본문, `quote`, 값, `item`, 제목, 파일 이름과 `ref`, `internal` 항목에만 나오는 개체의 이름과 별칭, `label`이 `internal`인 마디의 질문 글.
- 모델에게는 한 줄로 보인다. 예: `[D2] 가림 | document | 구역 12, 문장 240, 행 36 | 2026-11`.
- 마디 카드는 한 항목이 아니다. 마디 자신의 줄, 조상 질문 한 줄씩, 대상 개체 카드가 각자의 표시로 따로 가려진다. 개체의 별칭도 별칭마다 따로 가려진다.
- 실제 식별자(`doc_id`, 위치 문자열, `step.handles`의 값)는 가림 보기든 아니든 메시지에 넣지 않는다.
- 선택지 `O1`…의 대상이 `internal`이면 한 줄은 행동과 대상의 가림 카드다. 코드가 `internal` 재료로 채운 검색어는 개수만 보인다.
- `choose`의 최근 행동 결과 한 줄의 표시는 그 행동의 대상, 결과 항목, 검색어(`query_label`)의 표시를 합친 값이다. `internal`이면 건수만 담는다(결과 수의 합계, 추가된 주장 수, 탈락 수). 검색어 원문과 검색어별 건수는 담지 않는다. 직전 거부 사유는 사유 이름만 담는다.
- 실패한 행동의 `error` 글은 어느 묶음에도 넣지 않는다. 성공 여부만 넣는다.
- `internal`인 지식 묶음의 자리는 가림 카드 없이 뺀다.
- 가림 카드를 만들 수 없는 `internal` 항목은 가림 보기에서 뺀다. 가린 항목과 뺀 항목의 수가 `step.masked_count`다.

## 문서

### meta.json

```json
{"doc_id": "dart-20261114-3f9c1a2b", "connector": "dart", "format": "xml_dart",
 "title": "분기보고서 (2026.09)", "label": "public",
 "entity": "A사", "entity_code": "00000001", "published_date": "2026-11-14", "period": "2026Q3",
 "attrs": {"author_role": "party", "primary": true, "assurance": "reviewed", "basis": "unknown", "amends": null},
 "ref": "20261114000123", "url": null, "fetched_at": null,
 "fact_eligible": true, "ineligible_reason": null, "after_as_of": false,
 "sha256": "…", "text_sha256": "…", "norm_version": 1, "added_at": "2026-12-06T04:00:00Z"}
```

| 필드 | 값과 뜻 |
|---|---|
| `connector` | `local`, `dart`, `web`. 문서를 들여온 연결 장치 |
| `format` | `xml_generic`, `xml_dart`, `html`, `pdf`. 적재할 때 읽은 모양이다. 원본이 이 넷이 아닌 응답(예: 재무제표 수치의 JSON)은 원본 바이트를 `raw/`에 그대로 두고, 코드가 결정적으로 바꾼 표 XML을 `xml_generic`으로 적재한다(03의 U25). `sha256`은 원본 바이트의 것이다 |
| `label` | `public` 또는 `internal`. `local`은 넣을 때 사용자가 정한다(`tele add`와 `tele ask --file`의 `--label`. 기본값이 없고 전송 모드로 정하지 않는다). `dart`와 `web`은 `public`이다 |
| `entity`, `entity_code`, `period` | 대상 개체의 이름과 외부 식별자, 대상 기간. 없으면 `null` |
| `attrs.author_role` | 작성 주체: `party`(당사자), `auditor`, `regulator`, `third_party`, `unknown` |
| `attrs.primary` | 1차 자료면 `true`, 2차면 `false`, 모르면 `"unknown"` |
| `attrs.assurance` | `audited`, `reviewed`, `none`, `unknown` |
| `attrs.basis` | 문서 전체가 한 기준일 때 `consolidated` 또는 `separate`. 아니면 `unknown` |
| `attrs.amends` | 정정 자료면 고치는 대상의 `doc_id`. 충돌이 아니라 대체로 다룬다 |
| `ref`, `url`, `fetched_at` | 출처의 식별자(접수번호, 파일 이름), 주소, 받은 시각. `web`은 주소와 받은 시각이 필수다 |
| `fact_eligible` | 사실의 근거로 쓸 수 있는가. 글자 층이 없는 PDF는 `false`, `ineligible_reason`은 `no_text_layer` |
| `after_as_of` | 발행일이 기준 시점보다 뒤면 `true`. 근거로 쓰지 못한다 |
| `sha256`, `text_sha256` | 원본 파일의 해시, 정규화 텍스트 전체의 해시 |

출처 속성은 연결 장치가 채운다. 채우지 못한 것은 `unknown`으로 둔다.

### sections.jsonl

```json
{"section_id": "s0012", "path": "report/section[3]/item[2]", "title": "주요 매출처",
 "level": 3, "parent": "s0009", "kind": "text", "unit_count": 14, "char_count": 842}
```

- `path`는 요소의 중첩 경로다. HTML과 PDF는 제목의 단계나 쪽 번호로 만든다. `title`은 없으면 `null`이다.
- `kind`: `text` 또는 `table`. 병합 칸을 풀어도 직사각형이 되지 않는 표는 `text`로 저장하고 칸 근거로 쓰지 않는다.
- `text/<section_id>.txt`는 태그를 빼고, 문자 참조를 풀고, 연속 공백을 하나로 줄인 텍스트다. 하위 구역의 텍스트는 포함하지 않는다.
- 표 구역의 텍스트 파일은 표 설명과 주석의 문장이 먼저 오고, 이어서 행마다 한 줄(칸은 탭으로 구분)이 온다. 행의 줄은 검색용이고, 칸의 근거는 표 파일이다.

### units.jsonl

```json
{"section_id": "s0012", "unit_id": "u003", "start": 211, "end": 258,
 "numbers": [{"n": "n1", "raw": "1,200", "value": "1200", "start": 219, "end": 224}]}
```

- `start`, `end`는 `text/<section_id>.txt` 안의 글자 위치다. 문구는 따로 저장하지 않고 이 범위를 잘라 쓴다.
- 문장 나누기는 `ingest/normalize.py`의 결정적 규칙이다. 형태소 분석기를 쓰지 않는다.
- `numbers`는 문장 안의 수치 토큰이다. `raw`는 원문 표기, `value`는 쉼표와 괄호 음수, △ 표기를 푼 값이다. 단위 낱말(억, 백만 등)은 `value`에 곱하지 않는다.
- 표 구역의 문장 단위는 표 설명과 주석만 가리킨다.

### tables/<section_id>.jsonl

```json
{"rec": "table", "section_id": "s0013", "n_rows": 12, "n_cols": 4, "header_rows": 1, "caption_units": ["u001"]}
{"rec": "header", "h": "h01", "cells": [{"c": "c01", "raw": "구분"}, {"c": "c02", "raw": "당기"}, {"c": "c03", "raw": "전기"}, {"c": "c04", "raw": "증감"}]}
{"rec": "row", "r": "r004", "label": "매출액", "cells": [{"c": "c01", "raw": "매출액", "value": null}, {"c": "c02", "raw": "1,234", "value": "1234"}, {"c": "c03", "raw": "1,100", "value": "1100"}, {"c": "c04", "raw": "134", "value": "134"}], "spans": []}
```

- 첫 줄은 표 정보, 이어서 머리행, 행의 순서다. `label`은 첫 열의 글자다.
- 병합 칸은 풀어서 같은 값을 채우고 `spans`에 `{"c": "c02", "from": "r003"}`처럼 원래 칸을 적는다.
- `value`는 수로 읽히지 않으면 `null`이다.
- 단위, 통화, 기간, 연결 여부는 표 파일에 적지 않는다. 사실을 적을 때 표 설명과 머리 칸에서 위치와 함께 가져온다.

## 아젠다 (agenda.jsonl)

```json
{"node_id": "a0004", "parent": "a0001", "root": "a0001", "kind": "value",
 "question": "A사의 2026년 3분기 매출은 얼마인가", "target": {"entities": ["e000001"], "set": null},
 "status": "answered", "status_reason": "claims", "closed_by": ["c000012"],
 "stamped_from": null, "stamp_slot": null, "templates": null, "origin": "model", "basis_claims": [], "approved": true,
 "scope": {"sources": [], "period_from": null, "period_to": null},
 "size": null, "order": 2, "depth": 1, "label": "internal",
 "counters": {"steps": 4, "idle": 0, "failures": 0},
 "round": 0, "bound": {"exposure": "1234", "exposure_claim": "c000012", "bound_value": null,
                       "signals": ["size"], "flags": [], "pass": 2, "exempt": false, "label": "public"},
 "trigger": null, "run_id": "r-0001", "at": "…"}
```

| 필드 | 값과 뜻 |
|---|---|
| `kind` | `locate`(위치 찾기), `value`(값 구하기), `match`(대응 찾기), `criterion`(기준 적용), `compare`(비교), `estimate`(추정), `options`(선택지) |
| `target` | 개체 하나면 `entities`에 하나. 집합이면 `set`에 `{"name": …, "members": [개체…]}` |
| `status` | `open`(열림), `answered`(답함), `not_found`(이 범위에서 찾지 못함), `hold`(보류), `limit`(한도 도달) |
| `status_reason` | `answered`: `claims`. `not_found`: `absence`. `hold`: `user_hold`, `user_drop`, `pending`, `ask_user`, `needs_info`(추가 정보 필요. 자식이 모두 보류나 한도라 근거가 없다. 코드만 매긴다). `limit`: `node_steps`, `no_new_claims`, `step_failures`, `no_options`, `blocked_label`, 그리고 멈춤 기준의 `saturated`, `below_trivial`, `faded_out`, `ratio_unknown`, `unmeasured`, `no_signal`, `budget_share`, `material_unresolved`(01의 "멈춤 조건"). 실행 한도로 멈췄을 때 열려 있던 마디는 `open`으로 남는다 |
| `closed_by` | 마디를 닫은 주장의 번호 |
| `stamped_from`, `stamp_slot` | 집합 마디가 찍어 낸 하위 마디면 그 집합 마디의 번호와 틀의 순번(1부터). 비교 표의 열은 `stamp_slot`이다 |
| `templates` | 집합 마디만 가진다. 대상 자리(`{대상}`)를 둔 질문 틀의 목록 `[{"kind": …, "question": …}]`. 최대 `max_children`개 |
| `origin`, `basis_claims`, `approved` | 만든 쪽(`user`, `model`, `pack`, `code`), 가지 제안의 근거 주장(전제의 근거를 찾는 마디면 그 전제, 불일치 해소 마디면 어긋난 두 사실), 승인 여부. 승인 전의 마디는 조사하지 않는다. `code`는 코드가 멈춤 기준으로 만든 마디(기준치 마디, 불일치 해소 마디)이고 권한 수준과 관계없이 `approved: true`로 만든다(00의 "권한 수준"의 예외). 기준치 마디의 부모는 뿌리, 해소 마디의 부모는 어긋난 두 사실 가운데 나중에 적힌 사실이 붙은 마디다. `code`인 마디는 부모의 닫힘 판정과 개체 전파 1회의 판정에 세지 않는다(01의 "뿌리 마디와 집합 마디"). 그 `label`은 질문 글에 들어간 판단 주체 개체와 `basis_claims`의 표시를 합친다 |
| `scope` | 조사 범위. 비어 있으면 워크스페이스 전체다 |
| `size` | 크기 재기 결과 `{"claim_id": …, "ratio": "0.12"}` 또는 `null` |
| `label` | 질문 글과 근거 주장에서 물려받은 표시. 사용자가 쓴 질문 글의 표시는 입력한 때의 전송 모드가 정한다(`external`이면 `public`, `local`이면 `internal`). 모델이 만든 마디는 그 걸음 묶음의 표시도 합친다. 찍어 낸 마디는 질문 글에 대상 이름이 들어가므로 집합 마디, 틀, 그 대상 개체의 표시를 합친다. 자리에서 나온 마디(`origin: pack`)는 지식 묶음의 표시를 합친다. 부모, 조상, 대상 개체(`target`), 계기 문서의 표시는 합치지 않는다. 이들은 묶음에 따로 들어가 각자의 표시로 가려진다. 질문을 고치면 이전 표시와 새 글의 표시를 합친다 |
| `counters` | 마디 주기 수, 새 정보 열쇠 없는 연속 주기 수, 연속 걸음 실패 수 |
| `round` | 근거 주장을 거쳐 대상이 바뀐 횟수(정수). 뿌리, 기준치 마디, 계기 글에 이름이 나온 대상과 판단 주체는 0이고, 대상이 같으면 부모와 같으며, 근거 주장을 거쳐 대상이 바뀌면 부모 + 1이다. 규칙은 01의 "뿌리 마디와 집합 마디"의 표 하나다. 마디를 만들 때 코드가 적고 바꾸지 않는다. 이전 줄에 없으면 0으로 읽는다 |
| `bound` | 멈춤 기준의 마디 측정값. `exposure`(관측 노출, 십진수 문자열 또는 `unknown`), `exposure_claim`(그 값을 준 사실), `bound_value`(구조 상한 또는 `null`), `signals`(확장 신호 목록), `flags`(약화 표시 `f1`~`f5`), `pass`(1 또는 2), `exempt`(합산·재설정으로 다시 열려 면제 중인가), `label`(측정값의 표시: 기준치, 판단 주체, `exposure_claim`의 표시를 합친 값. 마디의 `label`과 따로다). 코드가 계산해 새 줄로 쓴다. 없으면 `null`이다. 묶음에 넣을 때는 값을 넣지 않고 "측정됨/미측정"만 넣는다 |
| `trigger` | 뿌리 마디만 가진다. `{"type": "question"\|"event"\|"entity"\|"document", "text": …, "doc_id": …}` |

마디는 지우지 않는다. 지켜보기는 `marks.jsonl`에 적는다.

## 주장 장부 (ledger/claims.jsonl)

### 공통 필드

```json
{"claim_id": "c000012", "kind": "fact", "node_id": "a0004", "subject": "e000001", "item": "매출액",
 "period": "2026Q3", "published_date": "2026-11-14", "label": "public", "assumed": false,
 "deps": [], "supersedes": null, "call_id": "k000031",
 "run_id": "r-0001", "step_id": "r-0001:0017", "model": "local-a", "prompt_hash": "3f9c1a", "at": "…"}
```

| 필드 | 값과 뜻 |
|---|---|
| `kind` | `fact`, `match`, `absence`, `calc`, `estimate`, `proposal`, `premise` |
| `node_id`, `subject`, `item` | 붙은 마디, 대상 개체, 짧은 항목 이름(40자 이하). 없으면 `null`. `item`은 모델이 쓰지 않는다. 표의 칸은 그 행의 `label`, 문장은 모델이 고른 명사 토큰 범위를 코드가 원문에서 자른 글자, 계산은 마디 질문의 명사를 이은 글이다. 손으로 적은 주장은 사용자가 준 글이다 |
| `period`, `published_date` | 대상 기간. 근거 자료 가운데 가장 늦은 발행일. 저장된 주장을 다시 보일 때 이 날짜를 기준일로 함께 보인다 |
| `label` | 코드가 계산한다. 근거 문서나 `deps` 가운데 하나라도 `internal`이면 `internal`. 추정, 제안, 계산은 그 걸음 묶음의 표시도 합치고, 계산과 부재는 마디와 검색어의 표시도 합친다(아래 "표시의 전파") |
| `assumed` | 가정 포함. 코드가 계산한다(아래 "표시의 전파") |
| `deps` | 기댄 주장의 번호. 코드가 종류별 필드에서 뽑아 채운다. 자기보다 먼저 적힌 주장만 가리킬 수 있다 |
| `supersedes` | 대체하는 이전 줄의 `claim_id` |
| `call_id` | 이 주장을 낳은 도구 호출 |

### 종류별 필드

**fact** (사실)
```json
{"loc": "dart-20261114-3f9c1a2b#s0013.r004.c02", "quote": "1,234", "speaker": "party", "nature": "actual",
 "num": {"raw": "1,234", "value": "1234", "unit": "원", "scale": "1000000", "currency": "KRW",
         "basis": "consolidated", "period": "2026Q3", "restated": "not_marked",
         "src": {"unit": "#s0013.u001", "currency": "#s0013.u001", "basis": "#s0013.u001", "period": "#s0013.h01.c02", "restated": null}}}
```
- `loc`은 문장, 문장 범위, 수치 토큰, 표의 칸 가운데 하나다. `quote`는 코드가 그 위치에서 자른 글자다.
- `speaker`: `party`, `auditor`, `regulator`, `third_party`. `nature`: `actual`(확정 실적), `term`(계약·규정 조건), `plan`(계획·목표), `outlook`(전망), `report`(보도).
- `num`은 수치인 사실만 가진다. `unit`은 표기 단위(원, %, 주, 명, 배 등), `scale`은 단위 낱말의 배수, `currency`는 통화 코드 또는 `null`(금액이 아님), `basis`는 `consolidated`\|`separate`\|`null`(해당 없음), `restated`는 `yes`(재작성 표기의 위치가 `src`)\|`not_marked`(표기를 찾지 못함, `src`는 `null`)다. `no`는 쓰지 않는다. `not_marked`는 `unknown`으로 세지 않고, 보고의 근거 줄에 "재작성 표기 없음"으로 보인다(03의 U26). 문서 단위의 정정은 `attrs.amends`와 `amended` 재검토 표시가 맡는다.
- 속성마다 `src`에 그 값이 적힌 위치를 둔다. 원문에서 확인하지 못한 속성은 값이 `"unknown"`이고 `src`는 `null`이다. `unknown`이 하나라도 있는 수치는 계산의 입력이 될 수 없다.
- 확인: 위치가 실재한다. `quote`가 그 위치의 글자와 같다. 문서가 `fact_eligible`이고 `after_as_of`가 아니다. `num.value`가 그 위치의 수치와 같다. 속성마다 `src` 위치에 그 값의 표기가 있다.

**match** (대응)
```json
{"left": "c000020", "right": "c000012", "decision": "confirmed",
 "criteria": [{"name": "amount", "result": "match", "detail": "차이 0"}, {"name": "period", "result": "match", "detail": "2026Q3"},
              {"name": "counterparty", "result": "na", "detail": ""}, {"name": "name", "result": "match", "detail": "모델 판정"}],
 "rejected_candidates": [{"claim_id": "c000013", "failed": ["period"]}]}
```
- `left`, `right`와 후보는 사실 주장의 번호다. `criteria.name`: `amount`, `period`, `counterparty`, `name`. `result`: `match`, `mismatch`, `na`.
- `name` 기준과 충돌 판정은 `item`을 정규화(공백 제거, 소문자화, 괄호 안 글 제거)한 값만 본다.
- `decision`: `confirmed` 또는 `ambiguous`. 코드가 정한다. 금액, 기간, 상대방은 코드가 다시 계산하고, 필수 기준을 모두 통과한 후보가 정확히 하나일 때만 `confirmed`다.

**absence** (부재)
```json
{"type": "not_found", "calls": ["k000031", "k000033", "k000034"], "structural_basis": null,
 "scope_text": "문서 14건에서 검색어 2개(주요 매출처, 매출처)로 찾았다. 결과 4건의 구역 3개를 읽었다. 기간 2025~2026Q3.",
 "corpus_rev": "14-5be0c1aa"}
```
- `type`: `not_found`(찾지 못함) 또는 `not_separable`(구조상 따로 드러날 수 없음). 뒤의 것은 `structural_basis`에 합산 구조를 보이는 사실의 번호가 있어야 하고, 사용자가 받아들인 뒤에만 마디를 닫는다.
- `scope_text`는 코드가 도구 호출 기록에서 만든다. 모델은 쓰지 않는다. `corpus_rev`는 `<문서 수>-<문서 식별자 목록의 sha256 앞 8자리>`다.
- 확인: `calls`가 실재한다. `[absence]`의 조건을 채웠다. 걸음이 실패한 읽기는 읽은 것으로 세지 않는다.

**calc** (계산)
```json
{"expr": "(a - b) / b * 100", "inputs": {"a": "c000012", "b": "c000015"},
 "result": {"value": "12.18", "unit": "%", "scale": "1", "currency": null, "basis": "consolidated", "period": null},
 "test": null, "aligned": true}
```
- `expr`은 `inputs`의 이름으로 쓴 산식이다. 허용: `+ - * /`, 괄호, `min`, `max`, `sum`, `abs`. 상수는 0, 1, 100만 쓸 수 있다.
- `test`는 기준 적용일 때만 가진다: `{"op": "<="|">="|"<"|">", "threshold": "c000040", "satisfied": true, "headroom": "0.35"}`.
- 확인: 다시 계산한 값이 `result.value`와 같다. 입력이 모두 현재 판이다. 입력에 `unknown` 속성이 없다. 더하기와 빼기의 입력은 단위, 통화, 연결 여부가 같다(배수는 코드가 맞춘다). 기간은 03의 U30을 따른다. 전제와 추정이 입력이면 사용자와 모델이 준 속성으로 같은 검사를 하고 결과는 항상 `assumed`다. 맞지 않으면 `aligned: false`로 탈락한다.

**estimate** (추정)
```json
{"text": "{e000001}의 연간 매출은 {c000030.value} 수준으로 본다.", "based_on": ["c000012", "c000030"],
 "premises": ["c000041", "4분기 계절성이 전년과 같다"], "value": {"num": null, "low": "480000", "high": "510000", "label": null},
 "like": "c000012", "unit": "원", "scale": "1000000", "currency": "KRW", "basis": "consolidated", "target_time": "2026", "falsifier": "4분기 매출이 전년 동기보다 10% 넘게 줄면 틀렸다고 본다",
 "counter": {"calls": ["k000052"], "claims": [], "scope_text": "…"}, "scenario": null}
```
- `premises`의 항목은 주장 번호이거나 글이다. `value`는 `num`, `low`와 `high`, `label` 가운데 하나를 채운다.
- 모델이 쓰는 수는 `value`의 수뿐이고 추정으로 표시된다. `like`는 모델이 번호표에서 고른 수치 주장이다. `unit`, `scale`, `currency`, `basis`는 코드가 그 주장에서 복사한다. `like`가 없으면 넷 모두 `unknown`이다. `target_time`은 02의 기간 형식만 받고 추정의 기간으로 쓴다.
- 계산의 입력이 될 수 있는 추정은 `value.num`이 차 있고 `like`가 있는 것뿐이다. `low`·`high`나 `label`만 있는 추정은 입력이 될 수 없다.
- `text`의 자리표시는 실제 식별자로 저장한다. `text`에는 01의 보고 문장 규칙 2와 3을 적용한다. `falsifier`, `premises`의 글은 모델의 글 그대로이고 추정 표시와 함께만 보인다.
- `counter.calls`는 반증 탐색(`purpose: counter`)의 기록이고 `scope_text`는 코드가 만든다. `scenario`는 `{"variable": …, "branch": …}` 또는 `null`.
- 확인: `based_on`이 1개 이상이고 모두 현재 판이다. `premises`, `target_time`, `falsifier`, `counter.calls`가 비어 있지 않다. 타당성은 확인하지 않는다.

**proposal** (제안)
```json
{"text": "…", "based_on": ["c000050"], "counter": {"calls": ["k000052"], "claims": ["c000047"], "scope_text": "…"},
 "unverified": ["거래 상대방의 동의 여부"]}
```
- `counter`는 추정과 같은 모양이다. `calls`는 코드가 기댄 추정들의 `counter.calls`와 이 마디의 반증 탐색 기록을 합쳐 채운다. `scope_text`는 코드가 만든다.
- 확인: `based_on`이 추정이고 현재 판이며 기각되지 않았다. `counter.calls`가 비어 있지 않다. `unverified`는 빈 목록일 수 있으나 필드는 있어야 한다. 빈 목록이면 보고의 근거 줄에 코드가 "확인하지 못한 것을 적지 않았다"를 붙인다.

**premise** (사용자 전제)
```json
{"text": "A사는 내년에 설비 투자를 줄인다고 들었다", "num": null, "about": "c000031", "like": null, "given_by": "user"}
```
- 글은 확인하지 않는다. `label`은 적은 때의 전송 모드가 정한다(`external`이면 `public`, `local`이면 `internal`). `about`이나 `like`가 `internal` 주장을 가리키면 `internal`이다. `about`은 반박하는 주장의 번호 또는 `null`이다. `like`는 속성을 복사한 수치 주장의 번호 또는 `null`이다. `deps`는 `[like]`(없으면 빈 목록)이다. `about`은 반박 대상이라 `deps`에 넣지 않는다.
- 수치인 전제의 `num`은 사실의 `num`과 같은 필드를 가진다. `src`는 모두 `null`이고 속성은 사용자가 준 값(`--like`로 가리킨 주장의 것, 또는 속성 인자)이다. `like`가 있으면 코드가 그 주장(현재 판의 수치 주장이어야 한다. 아니면 `ref_missing`, `ref_not_current`)에서 속성을 복사하고, 속성 인자를 함께 받지 않는다. 주지 않은 속성은 `unknown`이고, 그런 전제는 계산의 입력이 될 수 없다(03의 U28).
- 전제를 적으면 코드가 그 전제를 `basis_claims`로 가진 `locate` 마디(`origin: user`)를 만들어 근거를 찾게 한다.
- 같은 내용의 원문을 찾으면 사실을 새로 적고 `marks.jsonl`의 `link`로 잇는다. 전제 줄은 고치지 않는다. 수치 전제와 대상, 항목, 기간, 기준이 같은 수치 사실은 코드가 값을 견줘 `supports`나 `contradicts`로 잇는다. 그 밖에는 사용자가 `tele claim link`로 잇는다(03의 U35).

### 표시의 전파

| 표시 | 규칙 |
|---|---|
| `label` | 문서 → 문장과 칸 → 주장 → 관계, 마디, 보고 문장으로 물려받는다. 하나라도 `internal`이면 `internal` |
| `label`(사용자의 글) | 사용자가 입력한 글(계기, 전제, `say`와 `ask`의 글, 손으로 만든 마디의 질문)은 입력한 때의 `mode`가 `external`이면 `public`, `local`이면 `internal`이다. 줄에 적힌 뒤에는 모드를 바꿔도 달라지지 않는다. `NOTES.md`는 항상 `internal`이다. 손으로 적은 사실(`tele claim add`)에 사용자가 `item`을 주면 그 글도 사용자의 글이라 입력한 때의 모드의 표시를 합친다 |
| `label`(모델의 글) | 모델이 글을 쓰는 요청(추정, 제안, 마디, 개체)의 `label`은 그 걸음 묶음의 표시(`step.label`)와 근거·`deps`의 표시를 합친 값이다. 가림 보기로 부른 호출의 `step.label`은 `public`이다. `NOTES.md`를 붙인 호출의 `step.label`은 `internal`이다. 사실과 대응은 글자를 코드가 자르므로 근거와 `deps`만 본다. 계산은 근거와 `deps`에 더해 붙은 마디의 `label`(`item`이 마디 질문에서 온다)과 `step.label`(`expr`의 입력 이름을 모델이 쓴다)을 합친다. 다시 돌린 계산은 대체하는 줄의 표시도 합친다. 부재는 `deps`에 더해 `calls`가 가리키는 호출의 `query_label`(`scope_text`에 검색어 원문이 든다)과 붙은 마디의 `label`을 합친다. `not_separable`의 확인 질문도 그 부재의 표시를 가진다. 손으로 적은 줄은 묶음이 없다. `tele verify`는 실행 기록의 `step.label`, `calls.jsonl`의 `query_label`, 주장을 쓴 시각의 마디 줄로 다시 계산한다 |
| `assumed` | 계산의 입력에 추정, 사용자 전제, 성격이 `plan`·`outlook`·`report`인 사실, `assumed`인 계산이 하나라도 있으면 `true`. 추정과 제안은 항상 `true`. 사실, 대응, 부재는 `false` |
| 대체 | 새 줄이 `supersedes`로 들어오면 `deps.py`가 그 주장에 기댄 현재 판을 따라간다. 계산은 입력을 새 판으로 바꿔 다시 돌려 새 줄을 쓴다. 대응, 추정, 제안에는 `review_needed`를 붙인다 |
| 자료 추가 | 문서가 새로 적재되면 `corpus_rev`가 달라진 부재에 `review_needed`를 붙인다. 새 문서가 정정 자료(`attrs.amends`)이면 고치는 대상 문서의 현재 판 사실 모두에 `review_needed`(`amended`)를 붙인다 |
| 정정 | 정정 자료에서 같은 대상, 항목, 기간, 기준의 사실이 다시 적히면 새 줄이 `supersedes`로 이전 사실을 대체한다. 대체 대상은 쓰기 전에 코드가 찾아 한 줄로 쓴다. 이미 쓴 줄은 고치지 않는다 |
| 기각 | 기각된 추정에 기댄 제안은 보고에서 뺀다 |

`tele verify`는 모든 줄의 확인을 다시 하고, `label`과 `assumed`를 의존 사슬에서 다시 계산해 저장된 값과 견준다.

### marks.jsonl

```json
{"mark_id": "m000007", "target": "c000050", "mark": "review_needed", "by": "code",
 "reason": "superseded", "cause": "c000012", "link_to": null, "relation": null, "at": "…"}
```

| `mark` | 뜻 | 대상 |
|---|---|---|
| `review_needed`, `reviewed` | 재검토 표시와 해제. `reason`: `superseded`, `corpus_changed`, `premise_changed`, `amended`, `reingested`(예약값. 첫 버전은 다시 적재하지 않는다) | 주장 |
| `accepted`, `rejected` | 사용자 판단. `reason`에 이유(받아들일 때는 선택) | 추정, 제안, `not_separable`인 부재 |
| `watch`, `unwatch` | 지켜보기 | 개체, 마디 |
| `link` | 주장 사이의 연결. `relation`: `supports`, `contradicts`, `conflicts`, `changes`, `basis_differs`, `amends` | 주장(`link_to`에 상대 주장) |
| `bound_override` | 사용자가 잘리거나 멈춘 가지를 살리거나(`tele agenda reopen`, `tele agenda add --cut`) 마디 하나의 크기 규칙을 끔(`tele bound off --node`). 그 마디에는 크기 규칙과 신호 규칙을 쓰지 않는다. 효력은 이 줄의 `at` 뒤로 그 마디의 `agenda.jsonl` 줄이 처음 `open`이 아닌 상태가 될 때까지다. `by`는 `user`, `reason`은 살린 `cut`의 `cut_id`, 마디의 이전 사유, 또는 `user_off` | 마디 |

- 같은 대상의 같은 묶음(재검토, 판단, 지켜보기)에서는 마지막 줄이 현재다. `link`와 `bound_override`는 쌓인다.
- `conflicts`는 같은 대상, 같은 항목, 같은 기간, 같은 기준일 때만 쓴다. 기간이 다르면 `changes`, 기준이 다르면 `basis_differs`, 정정 자료면 `amends`다. 충돌은 양쪽을 모두 보인다.

### rejected.jsonl

```json
{"request": {"kind": "fact", "loc": "dart-20261114-3f9c1a2b#s0012.u099", "…": "…"}, "reason": "loc_not_found",
 "detail": "s0012에는 u014까지 있다", "node_id": "a0004", "run_id": "r-0001", "step_id": "r-0001:0017", "model": "local-a", "prompt_hash": "3f9c1a", "at": "…"}
```

`reason`: `bad_handle`, `loc_not_found`, `quote_mismatch`, `value_mismatch`, `not_fact_eligible`, `after_as_of`, `attr_unknown`, `not_aligned`, `recompute_mismatch`, `ref_missing`, `ref_not_current`, `required_empty`, `min_search_unmet`, `ambiguous_match`, `bad_expr`, `out_of_horizon`(추정의 `target_time`이 `as_of + [bounds].forward_quarters`분기를 넘음. `ledger.verify`가 `tele.toml`로 직접 판정한다). 탈락한 것은 추정으로 낮추지 않는다.

## 도구 호출 기록 (log/calls.jsonl)

```json
{"call_id": "k000031", "action": "search", "purpose": "find", "signature": "9a1f03c2",
 "args": {"scope": {"sources": ["dart"], "doc_ids": null, "entity": "e000001", "period_from": "2025", "period_to": "2026Q3"}, "target": null},
 "hits": [{"query": "주요 매출처", "count": 3}, {"query": "매출처", "count": 1}],
 "results": ["dart-20261114-3f9c1a2b#s0012", "dart-20260814-77aa0e15#s0011"],
 "read": null, "follow": null, "external": false, "query_label": "public", "approved": "n/a", "corpus_rev": "14-5be0c1aa",
 "ok": true, "error": null, "seconds": 0.1, "node_id": "a0004", "run_id": "r-0001", "step_id": "r-0001:0017", "at": "…"}
```

| 필드 | 값과 뜻 |
|---|---|
| `action` | 01의 행동 이름. 실행한 행동은 모두 한 줄씩 남는다. 모델이 고르지 않는 코드의 조회는 `lookup`(식별자 찾기)이다 |
| `purpose` | `find` 또는 `counter`(반증 탐색). 탐색이 아닌 행동은 `null` |
| `signature` | (마디, 행동, 정규화한 인자) 해시의 앞 8자리. 반복 거르기에 쓴다. 다시 연 마디에서는 같은 서명의 `search`, `read`라도 이 줄의 `corpus_rev`가 지금과 다르면 다시 실행할 수 있다(01의 "다시 찾기") |
| `hits`, `results` | 검색어별 결과 건수, 결과의 위치나 수집 후보(상한 50) |
| `read` | `read` 행동만 가진다: `{"chunks": 3, "chunks_failed": 0, "chunks_skipped": 0, "redo": []}`. `redo`는 실패했거나 건너뛴 조각의 순번이다. 비어 있지 않으면 읽은 것으로 세지 않고 서명도 소진하지 않는다 |
| `follow` | 뒤따른 걸음의 결과(`ok`, `partial`, `failed`) 또는 `null`. `failed`인 호출은 서명을 소진하지 않는다 |
| `external`, `query_label`, `approved` | 외부로 나갔는가, 검색어의 표시, 승인(`auto`, `user`, `n/a`). `query_label`은 워크스페이스 안의 탐색에도 적는다. 모델이 쓴 검색어는 그 걸음의 `step.label`, 코드가 채운 검색어는 재료의 표시를 합친 값이다. `query_label`이 `internal`이거나 전송 모드가 `local`일 때 나간 검색어는 `approved`가 항상 `user`다 |
| `ok`, `error` | 성공 여부와 오류 글. `error`는 기록에만 남고 모델 호출의 묶음에 넣지 않는다 |

부재 주장은 이 기록의 `call_id`로만 근거를 댄다. 최소 탐색 조건은 넷이다: 서로 다른 검색어가 `min_queries`개 이상이다(명사 집합이 다를 때만 다른 검색어로 센다). 마디 `scope`의 출처마다 탐색이 한 번 이상 있다. 결과가 있던 탐색마다 상위 `min_read_hits`개 구역을 읽은 기록이 있다. 코드가 만든 기준 검색어(마디 질문의 명사, 대상 개체의 이름과 별칭, 지식 묶음의 `section_hints`) 가운데 하나 이상이 탐색에 들어 있다. 지식 묶음은 이 숫자를 올릴 수 있다. 반증 탐색(`purpose: counter`)에도 읽기 조건을 적용한다.

## 관계 노트

`notes/entities.jsonl`
```json
{"entity_id": "e000001", "type": "company", "name": "A사", "codes": {"corp_code": "00000001"},
 "code_labels": {"corp_code": "public"},
 "code_candidates": [{"key": "corp_code", "value": "00000001", "name": "A사", "call_id": "k000002", "status": "confirmed"},
                     {"key": "corp_code", "value": "00000009", "name": "A사홀딩스", "call_id": "k000002", "status": "rejected"}],
 "attrs": {}, "label": "public", "first_claim": "c000003", "run_id": "r-0001", "at": "…"}
```

`notes/relations.jsonl`
```json
{"rel_id": "x000004", "type": "supplies", "type_label": null, "src": "e000001", "dst": "e000007",
 "attrs": {"거래 비중": {"value": "12%", "claim_id": "c000021"}}, "claims": ["c000019"],
 "period": "2026Q3", "label": "public", "supersedes": null, "run_id": "r-0001", "at": "…"}
```

- 개체 종류: `company`, `business`, `org`, `person`, `market`, `other`. `first_claim`은 없으면 `null`이다. 개체 줄은 `tele add`의 `--entity`, 사용자가 준 대상, `plan`의 새 이름, `resolve` 걸음에서 코드가 규칙(`notes.resolve` → 없으면 추가)으로 만든다. 모델이 낸 이름으로 만든 개체의 `label`은 그 걸음 묶음의 표시다. 개체의 `label`은 이름 글자의 표시다. `internal`로 만들어진 개체는 뒤에 `public` 자료에서 같은 이름이 확인되어도 표시를 다시 매기지 않는다(03의 U44).
- 개체를 고칠 때는 같은 `entity_id`로 새 줄을 쓰고 마지막 줄이 현재다(마디와 같다). 고칠 수 있는 것은 `codes`, `code_labels`, `code_candidates`, `attrs`, `first_claim`이다. `name`, `type`, `label`은 바꾸지 않는다. 다만 종류를 모르고 만든 개체(`other`)는 식별자가 확정될 때 한 번 그 종류로 고친다. 두 개체를 합치는 길은 첫 버전에 없다.
- `codes`는 확정된 외부 식별자다. 들어오는 길은 셋이다: 사용자가 준 것(`tele add --entity-code`, `tele notes code --set`), 사용자가 후보에서 고른 것(`--pick`, 승인 대기 `code`), 코드가 확정한 것(정규화한 이름이나 별칭이 같은 후보가 정확히 하나). 모델이 쓴 글에서 오는 길은 없다.
- `code_labels`는 식별자마다 그 값을 준 쪽의 표시다. 없는 키는 개체의 `label`로 본다. 식별자가 외부 조회의 인자가 될 때 이 표시와 개체의 `label`을 합친다.
  - 사용자가 친 식별자(`tele notes code --set`): 입력한 때의 전송 모드의 표시.
  - `tele add --entity-code`: 문서의 표시와 입력한 때의 전송 모드의 표시를 합친 값. 같은 명령의 `--entity`로 만든 개체 이름의 표시도 같다.
  - 조회에서 온 식별자(코드가 확정한 것): 조회 결과의 표시, 개체의 `label`, 맞춰 본 이름과 별칭의 표시를 합친 값. 내부 자료에서만 나온 이름으로 확정한 식별자는 `internal`이다.
  - 사용자가 후보에서 고른 것(`--pick`): 위의 조회 규칙에 고른 때의 전송 모드의 표시를 합친 값.
- 이름만으로 풀 때(`notes.resolve`의 ③) 정규화한 이름이 같은 개체가 여럿이면 번호가 앞선 개체다. 같은 이름의 다른 대상은 개체 번호나 식별자로 가리킨다. 이런 이름에는 식별자 찾기가 후보를 자동으로 확정하지 않는다.
- `code_candidates`는 식별자 찾기(01의 "뿌리 마디와 집합 마디")의 결과다. `call_id`는 그 후보를 낸 `calls.jsonl`의 줄이다. `status`는 `candidate`, `confirmed`, `rejected`다. 같은 키에 확정된 값이 생기면 나머지 후보는 `rejected`가 된다.
- `resolve.ensure`가 식별자와 함께 이름으로 기존 개체를 찾았을 때, 그 개체에 같은 키가 없으면 같은 번호로 식별자를 더한다. 같은 키에 다른 값이 있으면 이름만 같은 다른 대상으로 보고 새 개체를 만든다.
- 관계 종류 기본값: `supplies`(공급자 → 고객), `owns`(보유자 → 대상), `affiliate`, `competes`(방향 없음, src < dst 순), `regulates`(기관 → 대상), `operates`(회사 → 사업), `in_market`(회사·사업 → 시장). 그 밖은 `other`로 두고 `type_label`에 이름을 적는다. `type_label`은 근거 사실의 인용에서 코드가 자른 글자다.
- 관계는 인용을 따로 갖지 않는다. `claims`는 장부의 사실이나 확정된 대응을 1개 이상 가리켜야 한다. `attrs`의 값도 주장을 가리킨다. 가리키지 못하면 쓰지 않는다.
- 같은 관계가 다른 문서에서 나오면 새 줄을 추가한다. 합치지 않는다.
- `notes/aliases.json`: `{"별칭": {"entity_id": "e000001", "label": "public"}}`. 사용자가 확정한 것과 외부 식별자가 같은 것만 넣는다. 별칭의 `label`은 그 별칭을 준 쪽의 표시다. 사용자가 확정한 별칭은 확정한 때의 전송 모드가 정하고(`external`이면 `public`, `local`이면 `internal`), 외부 식별자로 정한 별칭은 그 별칭이 나온 문서의 표시다. 개체 카드와 기준 검색어에는 별칭마다 이 표시를 가진 항목으로 넣는다.

## 승인 대기 (pending.jsonl)

```json
{"req_id": "p000003", "kind": "fetch", "detail": {"connector": "dart", "title": "사업보고서 (2025.12)", "ref": "20260315000456", "entity": "B사"},
 "label": "public", "node_id": "a0006", "call_id": null, "status": "pending", "run_id": "r-0001", "at": "…"}
```

- `kind`: `code`(식별자 후보 고르기. `detail`에 개체와 후보 목록. 후보 목록을 받기 전이면 `detail.need`가 `list`이고 후보가 없다. 승인하면 목록을 받아 기다리던 개체의 식별자 찾기를 다시 한다. 목록 받기는 문서가 아니므로 적재하지 않고 `max_fetch`에 세지 않으며, 마디를 `hold`로 두지 않는다), `fetch`(자료 받기), `external_query`(외부로 나갈 검색어. `detail.query`에 원문. 표시가 `internal`이거나 전송 모드가 `local`이면 권한 수준과 관계없이 올린다), `branch`(가지 추가. `detail`에 마디 내용과 근거 주장), `question`(`ask_user`의 질문).
- `status`: `pending`, `approved`, `denied`, `done`, `failed`. 상태가 바뀌면 같은 `req_id`로 새 줄을 추가한다. 실행한 뒤에는 `call_id`를 채운다.
- `tele approve --all`은 `label`이 `internal`인 `external_query`와, 전송 모드가 `local`일 때의 모든 `external_query`를 승인하지 않고 건너뛴다. 이런 요청은 원문을 보고 하나씩 승인한다. 후보가 있는 `code`도 건너뛴다. 후보가 있는 `code`는 `tele approve <요청> --pick <순번>`으로만 승인하고, `--pick` 없이 승인하면 실패한다. `tele deny`는 그 개체의 후보를 모두 `rejected`로 적는다.

## 지식 묶음 (packs/<name>.yaml, 선택)

```yaml
name: example
version: 1
label: public                    # public | internal. 필수. 묶음에 적은 글의 표시
slots:
  - id: company.customers
    applies_to: company          # 개체 종류
    kind: locate                 # 찍어 낼 마디의 종류
    question: 주요 고객은 누구인가
    attrs: [거래 비중, 계약 기간]   # 관계나 항목에서 볼 속성
    relation_types: [supplies]
    section_hints: [주요 매출처, 주요 고객]
    min_count: 1                 # 닫는 조건에 더하는 주장 수
source_priority:                 # 주제별로 우선하는 출처 속성의 순서
  figure: [assurance, primary, published_date]
  event: [primary, published_date]
  contract: [primary, author_role]
  regulation: [author_role, published_date]
  plan: [author_role, published_date]
relation_types: []               # 더할 관계 종류
absence: {min_queries: 3}        # [absence]보다 엄격하게만 바꿀 수 있다
bounds:                          # 멈춤 기준. 탐색을 넓히는 쪽으로만 바꿀 수 있다(아래 표)
  ct_ratio: "0.03"
  max_rounds: 3
  vocab:                         # 기준치 계정 동의어를 더한다(bounds_vocab.yaml에 더해짐)
    revenue: [영업수익]
```

`bounds`의 파라미터별 허용 방향은 다음과 같다. 반대 방향의 값은 무시하고 경고를 낸다. 좁히는 변경은 사용자가 `tele bound set`으로만 한다.

| 파라미터 | 묶음이 바꿀 수 있는 방향 |
|---|---|
| `pct`, `pm_ratio`, `ct_ratio`, `round_theta` | 낮춤 |
| `max_rounds`, `max_unknown_hops`, `forward_quarters`, `independent_sources`, `measure_steps` | 높임 |
| `vocab` | 동의어 더하기만. 묶음 동의어로 고른 기준치는 M이 묶음 없이 고른 M보다 작을 때만 쓴다. 묶음 없이 `unresolved`이면 후보로만 보이고 사용자가 `tele bound base`로 고른다(01의 "중요성 기준선") |
| 그 밖의 `[bounds]`, `[saturation]` 값, `enabled`, `decision_entity`, `base_claim` | 바꾸지 못함 |

- `label`은 필수이고 기본값이 없다. 없으면 읽을 때 실패한다(03의 U47). 자리의 `question`, `attrs`, `section_hints`는 이 표시를 가진 항목으로 묶음에 들어간다. 자리에서 나온 마디(`origin: pack`)와 `section_hints`가 든 검색어는 이 표시를 합친다. `internal`인 묶음의 자리는 가림 보기에서 뺀다.
- `slots`는 `plan` 걸음의 입력과 빈자리의 기준으로 쓴다. `attrs`는 `relate` 걸음의 입력이다.
- `source_priority`는 충돌을 보일 때의 순서에만 쓴다. 충돌의 한쪽을 숨기지 않는다. 묶음이 없으면 발행일 순으로 보인다.
- 묶음이 없어도 루프는 같은 방식으로 돈다. 묶음에 걸음, 행동, 주장의 종류를 더하는 항목은 없다.

## 실행 기록 (runs/<run_id>.jsonl)

모델을 부르는 명령은 실행 하나를 연다. 첫 줄은 `run_start`다.

```json
{"event": "run_start", "run_id": "r-0001", "root": "a0001", "as_of": "2026-12-05", "permission": "ask", "mode": "external", "limits": {…}, "roles": {"agenda": "api-a", "extract": "local-a"}, "prompt_hashes": {"extract": "3f9c1a"}, "resumed_from": null, "at": "…"}
{"event": "stage", "from": "review", "to": "investigate", "reason": "confirmed", "at": "…"}
{"event": "step", "step_id": "r-0001:0017", "type": "extract", "role": "extract", "node_id": "a0004", "model": "local-a", "external": false, "prompt_hash": "3f9c1a", "label": "public", "mode": "external", "masked": false, "masked_count": 0, "options_blocked": null, "handles": {"L1": "dart-20261114-3f9c1a2b#s0012.u001"}, "messages": […], "output": {…}, "tokens_in": 0, "tokens_out": 0, "seconds": 0.0, "retried": false, "outcome": "ok", "fail_reason": null, "at": "…"}
{"event": "action", "step_id": "r-0001:0017", "name": "read", "call_id": "k000032", "skipped": null, "at": "…"}
{"event": "claims", "step_id": "r-0001:0017", "added": ["c000012"], "rejected": 1, "at": "…"}
{"event": "node", "node_id": "a0004", "from": "open", "to": "answered", "reason": "claims", "at": "…"}
{"event": "user_op", "op": "premise", "args": {…}, "interpreted_from": null, "at": "…"}
{"event": "approval", "req_id": "p000003", "decision": "approved", "at": "…"}
{"event": "mode", "from": "external", "to": "local", "at": "…"}
{"event": "revisit", "node_ids": ["a0007"], "trigger": "idle", "input_hash": "5be0c1aa", "exempt": false, "at": "…"}
{"event": "bound", "decision_entity": "e000001", "base": "c000012", "base_item": "pretax_income", "base_value": "…", "pct": "0.05", "M": "…", "PM": "…", "CT": "…", "status": "set", "fallback": false, "sources": {"pct": "norm_example", "pm_ratio": "practice", "ct_ratio": "practice"}, "cause": "initial", "label": "public", "at": "…"}
{"event": "cut", "cut_id": "r-0001:cut0003", "step_id": "r-0001:0033", "node_id": "a0004", "rule": "no_signal", "proposed": {"kind": "value", "question": "…", "target": "e000019"}, "basis": ["c000044"], "value": null, "threshold": null, "label": "public", "at": "…"}
{"event": "budget", "shares": {"a0002": "40", "a0003": "25"}, "pool": "65", "label": "public", "at": "…"}
{"event": "run_end", "stop_reason": "all_closed", "stop_kind": "answered", "bounds": {"residual": {"R": null, "undetermined_because": "no_baseline"}, "…": "…"}, "counts": {"steps": 41, "steps_failed": 2, "claims": 23, "rejected": 5, "nodes_open": 0}, "cost": "0", "seconds": 0.0, "at": "…"}
```

| 필드 | 값 |
|---|---|
| `run_start.mode` | 실행을 시작할 때의 전송 모드 |
| `revisit` 사건 | 루프가 다시 찾기로 연 마디(`node_ids`)와 계기(`trigger`: `idle`은 유휴 시간, `user`는 `tele run --revisit`, `aggregate`는 합산 감시, `rebase`는 기준치 재설정). `input_hash`는 자동 다시 열기의 입력 해시(기준치 주장의 판, 직속 가지의 `S_def`, `corpus_rev`의 sha256 앞 8자리)이고 `user`면 `null`이다. 같은 마디를 같은 `input_hash`로 다시 연 줄이 어느 실행에든 있으면 자동으로 다시 열지 않는다. `exempt`는 `aggregate`·`rebase`로 열어 `below_trivial`·`faded_out` 판정에서 면제했는가. 실행 밖의 `tele agenda reopen`은 이 사건을 쓰지 않는다 |
| `stage.reason` | 단계 전환의 이유. `investigate` 안에서 1단계가 끝나면 `from`과 `to`가 모두 `investigate`이고 `reason`이 `pass1_done`인 줄을 쓴다 |
| `node` 사건의 멈춤 기준 필드 | `reason`에 `sufficient`(충분성으로 닫음), `deprioritized`(한계 수익 미루기), `fixed_point`(라운드 고정점, `round` 필드에 번호)를 더한다. 1단계가 끝날 때 `signals`(확장 신호 목록)를 적는다. 측정값(노출, R, 등급)을 적으면 기준치·판단 주체·근거 주장의 표시를 합친 `label`을 함께 적는다 |
| `bound` 사건 | 중요성 기준선. 처음 정할 때, 기준치가 대체될 때, 사용자가 바꿀 때 한 줄씩 쓴다. `status`: `set`, `not_applicable`, `unresolved`, `off`. `base_item`: `base_order`의 이름. `fallback`: 자산 기준으로 내려왔는가. `sources`의 값: `norm_example`, `practice`, `regulation_unverified`, `default`, `user`, `pack`, `calibrated`(예약). `cause`: `initial`, `rebase`, `user`. `label`: 기준치 주장과 판단 주체 개체의 표시를 합친 값. M, PM, CT는 `tele verify`가 기준치와 설정으로 다시 계산해 맞춘다. 장부에 쓰지 않는다 |
| `cut` 사건 | 만들지 않았거나 잘라 낸 가지. `cut_id`는 사건마다 하나이고(한 걸음이 여럿을 내도 다르다), 보류된 확장 후보와 경계 표, `bound_override`, `tele agenda add --cut`이 이 번호로 가리킨다. `step_id`는 그 `cut`을 낸 걸음이고, 걸음 밖의 코드 판정(1단계 끝, 기준치 재설정, 너비 자르기)이면 `null`이다. `rule`: `below_trivial`, `below_materiality`, `below_tolerance`, `faded_out`, `ratio_unknown`, `tail_share`, `already_propagated`, `no_signal`, `out_of_horizon`. `proposed`: 만들려던 마디(종류, 질문, 대상) 또는 `tail_share`면 `{"entity": …, "count": …, "share": …}`. `basis`: 근거 주장. `value`, `threshold`: 비교한 값과 문턱(없으면 `null`). `label`: 근거 주장, 만들려던 질문 글, 기준선의 표시를 합친 값. 마디가 아니라 사건이라 `max_nodes`를 세지 않는다. 보고의 경계 표와 보류된 확장 후보는 이 사건을 접어 만든다 |
| `budget` 사건 | 1단계가 끝날 때 한 번 쓰는 가지별 예산 몫(모델 호출 수). `shares`는 직속 가지 번호 → 몫, `pool`은 조사 예산 잔량. 이미 쓴 양을 깎지 않는다 |
| `step.options_cut` | `choose`의 줄만 가진다. `loop.bounds`가 뺀 선택지의 사유별 수(`sufficient`, `already_propagated`, `faded_out`, `no_signal`, `out_of_horizon`). 그 밖의 걸음은 `null` |
| `mode` 사건 | 전송 모드가 바뀐 것. `from`, `to`, `at`. 실행 중에 바뀌면 루프가 다음 걸음 경계에서 쓴다. 실행 밖에서 바뀐 것은 다음 실행이 `run_start` 바로 뒤에 쓴다(이전 실행에 마지막으로 적힌 모드와 다를 때) |
| `step.mode`, `step.masked`, `step.masked_count` | 그 호출 때의 전송 모드, 가림 보기로 불렀는가, 가리거나 뺀 항목의 수. `masked`가 `true`인 줄의 `label`은 `public`이고 `messages`에는 가림 카드만 남는다. `mode`는 그 주기를 시작할 때 읽은 모드다 |
| `step.options_blocked` | `choose`의 줄만 가진다. 뒤따를 걸음이 표시 검사로 막혀 선택지 목록에서 뺀 수. 그 밖의 걸음은 `null` |
| `step.outcome` | `ok`, `partial`(일부 항목만 받음), `failed`, `aborted` |
| `step.fail_reason` | `empty`, `not_json`, `schema`, `bad_handle`, `out_of_list`, `bad_text`(자리표시 밖의 숫자나 근거 없는 이름, 입력 글에 없는 글자), `repeat`, `transport`, `blocked_label`, `external_not_allowed`, `over_budget` |
| `action.skipped` | `null`, `repeat`, `permission`, `limit`, `precondition` |
| `run_end.stop_reason` | `all_closed`, `materiality_bounded`, `limit_calls`, `limit_fetch`, `limit_cost`, `no_new_claims`, `waiting_user`, `user_stop`. `no_new_claims`는 새 정보 열쇠가 없는 걸음이 이어진 것이다 |
| `run_end.stop_kind` | `answered`, `bounded`, `frontier`, `budget`, `waiting`, `user`. 01의 "남은 영향과 멈춤의 종류" 표대로 코드가 정한다. 표의 마지막 행이 나머지를 모두 받으므로 늘 값이 있다 |
| `run_end.bounds` | `loop.bounds`가 이 실행을 끝낼 때 계산한 보고의 `bounds` 블록(아래 "보고")과 같은 값. 남은 영향 R과 그 재료를 실행 단위로 남기고, `tele verify`가 다시 계산해 맞춘다 |
| `user_op.interpreted_from` | 자연어로 한 조작이면 입력 글. 기록에만 남고 모델 호출의 묶음에 넣지 않는다 |

외부로 나간 모델 호출은 `step.external`이 `true`인 줄로, 외부로 나간 검색어는 `calls.jsonl`의 `external`이 `true`인 줄로 남는다.

## 보고 (reports/<report_id>.json)

```json
{"report_id": "rp0001", "run_id": "r-0001", "root": "a0001", "as_of": "2026-12-05", "generated_at": "…",
 "models": {"agenda": "api-a", "extract": "local-a"}, "prompt_hashes": {"extract": "3f9c1a"}, "contains_internal": false,
 "nodes": [{"node_id": "a0004", "parent": "a0001", "kind": "value", "question": "…", "status": "answered", "status_reason": "claims"}],
 "sentences": [{"node_id": "a0004", "text": "A사의 2026년 3분기 매출은 1,234백만원이다.", "template": "{E1}의 {C1.period} 매출은 {C1.value}이다.",
                "claims": ["c000012"], "tag": "fact", "by": "model"}],
 "evidence": [{"claim_id": "c000012", "kind": "fact", "quote": "1,234", "loc": "dart-20261114-3f9c1a2b#s0013.r004.c02",
               "doc_title": "분기보고서 (2026.09)", "published_date": "2026-11-14", "author_role": "party", "assurance": "reviewed",
               "freshness_checked": true}],
 "unanswered": ["a0007"],
 "counts": {"steps": 41, "steps_failed": 2, "rejected": 5, "sentences_dropped": 1, "nodes_limit": 1},
 "bounds": {
   "stop_kind": "frontier",
   "baseline": {"status": "set", "decision_entity": "e000001", "base": "c000012", "base_item": "pretax_income",
                "M": "…", "PM": "…", "CT": "…", "fallback": false,
                "sources": {"pct": "norm_example", "pm_ratio": "practice", "ct_ratio": "practice"}, "calibrated": false, "label": "public"},
   "residual": {"R": null, "undetermined_because": "unmeasured_bound", "may_change": true},
   "size_scope": {"size_nodes": 7, "all_nodes": 18},
   "boundary": [
     {"node_id": "a0012", "round": 2, "path": ["e000001", "e000007", "e000019"], "exposure": "…",
      "ratios": ["c000031", "unmeasured"], "rule": "faded_out", "threshold": "CT", "exempt": false, "label": "public"},
     {"cut": "r-0001:cut0003", "rule": "no_signal", "proposed": "…", "basis": ["c000044"], "label": "public"},
     {"entity": "e000007", "rule": "tail_share", "share": "0.17", "count": 9, "label": "public"},
     {"node_id": "a0009", "rule": "rebase_blocked", "label": "public"}
   ],
   "held_out": ["r-0001:cut0003"],
   "rounds": [{"round": 0, "nodes": 5, "exposure_sum": "…"}, {"round": 1, "nodes": 6, "exposure_sum": "…"}],
   "leakage": {"out_of_scope_share": "0.08", "claims": ["c000051"]},
   "unmeasured": ["a0009", "a0010"],
   "sufficiency_off_docs": 3,
   "defaults_only": true,
   "graph": {"nodes": [{"entity_id": "e000001", "name": "A사", "round": 0, "label": "public"}],
             "edges": [{"rel_id": "x000004", "src": "e000001", "dst": "e000007", "type": "supplies", "ratio": "c000031", "ratio_value": "0.12",
                        "claims": ["c000019"], "boundary": null, "label": "public"}]}
 }}
```

- `nodes`에는 아젠다의 모든 마디가 상태와 함께 들어간다. `unanswered`는 `answered`가 아닌 마디다. `needs_info`인 마디는 "추가 정보 필요"로 보인다.
- `sentences.tag`: `fact`, `fact_stated`(성격이 `plan`·`outlook`·`report`인 사실. 코드가 말한 주체와 발행일의 머리말을 붙인다), `match`, `absence`, `calc`, `calc_assumed`, `estimate`, `proposal`, `premise`. `by`는 `model` 또는 `code`(틀 문장, 부재 문장)다.
- `text`는 자리표시를 채운 문장, `template`은 채우기 전의 문장이다.
- `evidence`는 문장이 가리킨 주장과 그 주장이 기댄 주장을 모두 담는다. 계산은 `expr`, `inputs`, `result`를, 추정은 `premises`, `falsifier`, `counter.scope_text`를, 부재는 `scope_text`를 함께 담는다.
- `evidence.freshness_checked`: 이번 실행보다 앞선 실행에서 적힌 주장에 대해, 이번 실행에서 발행일 이후를 덮는 탐색이 있었으면 `true`다. `false`이면 코드가 "{발행일} 기준. 이후 자료는 확인하지 않았다"를 붙인다. 이번 실행의 주장은 `true`다.
- Markdown으로 내보낸 파일도 같은 내용을 담는다: 문장 끝의 주장 번호와 종류 표시, 사실 아래의 인용 줄, 근거 목록, 답하지 못한 질문, 걸음 실패 수와 대조 탈락 수, 기준 시점, 역할별 모델 별칭과 프롬프트 해시.
- `--public-only`로 내보내면 `label`이 `internal`인 주장을 가리키는 문장과 근거를 빼고, 뺀 수를 적는다.
- 웹 자료의 근거는 인용 문구와 주소만 낸다. 사본은 내보내지 않는다.
- `bounds` 블록은 `loop.bounds`가 실행 기록(`bound`, `cut`, `budget`, `node`, `revisit`), 아젠다, 장부, 관계 노트를 접어 계산하고 `report.build`에 인자로 넘긴다. `report`는 `loop`를 불러오지 않는다. 끝난 실행의 보고는 `run_end.bounds`와 같은 값이다. 끝난 실행 없이(조사 전, 실행 중) `tele report`로 만들면 그때의 상태로 계산하고 `stop_kind`는 `user`다. 모든 문장은 코드가 쓴다(01의 보고 문장 규칙 5).
  - `stop_kind`: 보고의 첫 줄. `answered`, `bounded`, `frontier`, `budget`, `waiting`, `user`.
  - `baseline`: 기준선. `status`가 `set`이 아니면 M, PM, CT는 `null`이고 첫 줄 다음에 "기준치 미확정: 크기 기반 판정을 쓰지 않았다…"를 적는다. `fallback`이 참이면 "대체 기준(자산)"을 적는다.
  - `residual`: 남은 영향 비율 `R`(십진수 문자열) 또는 `null`과 `undetermined_because`(`no_baseline`, `unaligned`, `unmeasured_bound`, `no_size_nodes`). `may_change`가 참이면(R ≥ 1이거나 판정 불가) "남은 조사로 결론이 바뀔 수 있다"를 붙인다. `stop_kind`가 `bounded`면 01의 고정 머리말을 붙인다.
  - `size_scope`: 크기 판정 대상 마디 수와 전체 마디 수.
  - `boundary`(경계 표): 잘리거나 멈춘 가지마다 규칙 하나, 비교한 값과 문턱, 근거 주장. 한 줄에 규칙을 여럿 적지 않는다. `rule`은 `cut.rule`과 마디의 멈춤 사유, `rebase_blocked`다.
  - `held_out`(보류된 확장 후보): `cut` 사건 가운데 `no_signal`, `below_trivial`, `below_materiality`, `already_propagated`, `out_of_horizon`인 것의 `cut_id`. 사용자가 `tele agenda add --cut <cut_id>`로 살릴 수 있다.
  - `rounds`(라운드 표): 라운드별 마디 수와 노출 합. "직접 효과 / 파급 효과"로 읽는다.
  - `leakage`(누출 몫), `unmeasured`(크기 미측정 마디), `sufficiency_off_docs`(`assurance`나 `primary`가 `unknown`이라 충분성에 쓰지 못한 문서 수), `defaults_only`(문턱이 모두 기본값이면 참이고 "멈춤 기준은 보정되지 않은 기본값이다"를 적는다).
  - 값마다 `label`을 가진다. `--public-only`로 내보내면 `label`이 `internal`인 값과 줄을 빼고 뺀 수를 적는다.
  - `graph`: 보고를 만들 때 관계 노트의 현재 판 관계 가운데 아젠다의 대상 개체에서 닿는 것을 접어 둔 것이다. 개체마다 이름과 라운드(`label`은 개체의 표시), 관계마다 종류, 전달 비율의 근거 주장(없으면 `unmeasured`)과 값(`ratio_value`, 없으면 `null`), 근거 주장, 경계 규칙(`faded_out`, `ratio_unknown`, `tail_share`, `already_propagated` 또는 `null`), `label`을 가진다.
  - 관계망과 경계의 시각화(T13)는 이 블록만 읽어 그린다.
