# 02. 파일 형식

모든 JSONL은 UTF-8, 한 줄에 객체 하나다. 날짜는 `YYYY-MM-DD`, 기간은 `YYYYQn`이다. 시각은 UTC ISO 8601이다.

## 워크스페이스 디렉토리 (고정)

```
<workspace>/
├── tele.toml             # 워크스페이스 설정
├── NOTES.md              # 사용자가 쓰는 지침. 모델 호출의 시스템 메시지 끝에 붙인다
├── frame.yaml            # 이 워크스페이스의 틀. frames/의 기본 틀을 복사해 시작
├── raw/<doc_id>.xml      # 원본. 고치지 않는다
├── docs/<doc_id>/
│   ├── meta.json
│   ├── sections.jsonl
│   └── text/<section_id>.txt
├── graph/
│   ├── nodes.jsonl
│   ├── edges.jsonl
│   ├── aliases.json
│   └── rejected.jsonl
├── queue.jsonl           # 수집 대기열
├── memos.jsonl
├── insights/<run_id>.jsonl
└── runs/<run_id>.jsonl
```

## tele.toml

```toml
as_of = "2026-12-05"          # 기준 시점. 이후 발행 문서는 쓰지 않는다
industry = "telecom"
targets = ["00000001"]        # 대상 회사의 DART 고유번호
model = "local-a"             # 사용자 설정에 등록한 모델 별칭
prompts = "prompts/default"
allow_external = false        # false면 외부 전송 모델을 쓸 수 없다

[limits]
max_candidates_per_round = 20
max_fetch_per_run = 30
max_depth = 2                 # 대상 회사에서 몇 단계 떨어진 회사까지 수집할지
max_rounds = 5
```

## 문서

`doc_id`: `<source>-<발행일 숫자 8자리>-<원본 sha256 앞 8자리>`. 예: `dart-20261114-3f9c1a2b`.

`docs/<doc_id>/meta.json`
```json
{"doc_id": "dart-20261114-3f9c1a2b", "source": "dart", "format": "dart",
 "title": "분기보고서 (2026.09)", "company": "A사", "corp_code": "00000001",
 "published_date": "2026-11-14", "period": "2026Q3", "rcept_no": "20261114000123",
 "sha256": "…", "added_at": "2026-12-06T04:00:00Z"}
```
- `source`: `dart` 또는 `internal`. `format`: `dart` 또는 `generic`.
- `internal`은 `rcept_no`가 없다. `corp_code`와 `period`는 없으면 `null`.

`docs/<doc_id>/sections.jsonl`
```json
{"section_id": "s0012", "path": "report/section[3]/item[2]", "title": "주요 매출처",
 "level": 3, "parent": "s0009", "is_table": false, "char_count": 842}
```
- `section_id`는 문서 순서대로 `s0001`부터 붙인다.
- `path`는 요소의 중첩 경로다. 태그 이름과 같은 이름 형제 중의 순번으로 쓴다.
- `title`은 찾지 못하면 `null`이다.
- 구역의 텍스트는 `text/<section_id>.txt`에 있다. 태그를 빼고, 문자 참조를 풀고, 연속 공백을 하나로 줄인다. 하위 구역의 텍스트는 포함하지 않는다.

## 그래프

노드 종류: `company`, `business`(사업부·제품), `org`(규제·감독 기관), `person`, `market`(산업·시장).

관계 종류와 방향:

| type | src → dst | 뜻 |
|---|---|---|
| `supplies` | 공급자 → 고객 | src가 dst에 제품이나 서비스를 판다 |
| `owns` | 보유자 → 대상 | src가 dst의 지분을 가진다. `attrs.ratio`에 지분율 |
| `affiliate` | 회사 ↔ 회사 | 같은 기업집단. 방향 없음. src < dst 순으로 저장 |
| `competes` | 회사 ↔ 회사 | 같은 시장에서 경쟁. 방향 없음 |
| `regulates` | 기관 → 회사·시장 | src가 dst를 규제하거나 감독한다 |
| `operates` | 회사 → 사업 | src가 dst 사업을 한다 |
| `in_market` | 회사·사업 → 시장 | src가 dst 시장에 속한다 |

`graph/nodes.jsonl`
```json
{"node_id": "n000001", "type": "company", "name": "A사", "corp_code": "00000001",
 "first_doc": "dart-20261114-3f9c1a2b", "run_id": "r-0001", "created_at": "…"}
```

`graph/edges.jsonl`
```json
{"edge_id": "e000001", "type": "supplies", "src": "n000001", "dst": "n000007", "attrs": {},
 "evidence": {"doc_id": "dart-20261114-3f9c1a2b", "section_id": "s0012", "quote": "원문에 있는 그대로의 문구"},
 "published_date": "2026-11-14", "period": "2026Q3", "source": "dart",
 "method": "rule", "model": null, "prompt_hash": null, "run_id": "r-0001",
 "supersedes": null, "created_at": "…"}
```
- `method`: `rule` 또는 `llm`. `llm`이면 `model`과 `prompt_hash`를 채운다.
- 같은 `(type, src, dst)`가 다른 문서에서 나오면 새 줄로 추가한다. 합치지 않는다.
- 줄을 고칠 때는 새 줄을 추가하고 `supersedes`에 이전 `edge_id`를 적는다.

`graph/aliases.json`: `{"별칭": "node_id"}`. 사용자가 확정한 것과 규칙으로 정한 것만 넣는다.

`graph/rejected.jsonl`: 관계 줄과 같은 모양에 `reason`(`quote_not_found`, `unknown_type`, `unresolved_entity`, `after_as_of`)을 더한다.

## 틀 (frame.yaml)

```yaml
industry: telecom
slots:
  - id: company.customers
    level: company
    question: 주요 고객은 누구인가
    edge_types: [supplies]
    role: src              # 대상 회사가 관계의 어느 쪽인지
    min_count: 1
    section_hints: [주요 매출처, 주요 고객]
```
- `level`: `industry`, `company`, `aspect` 중 하나.
- `role`: `src`, `dst`, `either` 중 하나. 방향 없는 관계는 `either`를 쓴다.
- 자리가 채워졌는지는 대상 노드가 `role` 쪽에 있고 `edge_types`에 속하는 관계의 수로 판단한다.

## 수집 대기열 (queue.jsonl)

```json
{"task_id": "q000001", "kind": "dart_filing", "corp_code": "00000002", "rcept_no": null,
 "reason": {"slot": "company.customers", "term": "B사", "score": 4.2},
 "depth": 1, "status": "pending", "run_id": "r-0001", "created_at": "…"}
```
`status`: `pending`, `approved`, `rejected`, `done`, `failed`. 상태가 바뀌면 같은 `task_id`로 새 줄을 추가한다. 마지막 줄이 현재 상태다.

## 메모 (memos.jsonl)

```json
{"memo_id": "m000001", "text": "마케팅비 감소가 일회성인지 확인", "target": {"node_id": "n000001"}, "created_at": "…"}
```
`target`은 `node_id`, `edge_id`, `doc_id` 중 하나이거나 `null`이다.

## 인사이트 (insights/<run_id>.jsonl)

```json
{"insight_id": "i000001", "kind": "hidden_link", "summary": "한 문장 요약",
 "path": ["e000001", "e000014"],
 "citations": [{"doc_id": "…", "section_id": "s0012", "quote": "…"}],
 "run_id": "r-0001", "model": "local-a", "prompt_hash": "3f9c1a"}
```
`kind`: `hidden_link`, `unfilled_gap`, `change`, `conflict`. `unfilled_gap`은 `path`가 비고 `slot`과 `node_id`를 가진다.

## 실행 기록 (runs/<run_id>.jsonl)

`run_id`: `r-0001`부터 워크스페이스 안에서 증가한다. 첫 줄은 실행 정보, 이후는 사건이다.

```json
{"event": "run_start", "run_id": "r-0001", "model": "local-a", "prompt_hashes": {"extract_relations": "3f9c1a"}, "limits": {…}, "at": "…"}
{"event": "llm_call", "step": "select_candidates", "round": 1, "messages": […], "output": {…}, "tokens_in": 0, "tokens_out": 0, "seconds": 0.0, "retried": false}
{"event": "candidates", "round": 1, "chosen": 12, "threshold": 3.1, "reason": "…"}
{"event": "edges_added", "round": 1, "added": 9, "rejected": 2}
{"event": "run_end", "rounds": 2, "stop_reason": "no_new_edges", "seconds": 0.0}
```
`prompt_hash`는 프롬프트 파일 내용의 sha256 앞 6자리다.
