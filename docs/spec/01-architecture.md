# 01. 구조

## 레포 디렉토리 (고정)

```
telescope-cli/
├── CLAUDE.md
├── .claude/settings.json       # 에이전트 기여 표기 끔
├── .github/
│   ├── CONTRIBUTING.md
│   ├── pull_request_template.md
│   └── ISSUE_TEMPLATE/task.md
├── packaging/                  # brew formula (T12)
├── README.md
├── pyproject.toml
├── docs/spec/                  # 이 명세
├── frames/
│   └── telecom.yaml            # 통신 산업 기본 틀
├── prompts/
│   └── default/
│       ├── select_candidates.md
│       ├── extract_relations.md
│       ├── revise_frame.md
│       └── write_insight.md
├── src/telescope_cli/
│   ├── __init__.py
│   ├── cli.py                  # 진입점과 하위 명령
│   ├── config.py               # 사용자 설정(~/.config/telescope-cli/config.toml)
│   ├── workspace.py            # 워크스페이스 경로 규약, tele.toml 읽기
│   ├── runlog.py               # 실행 기록
│   ├── ingest/
│   │   ├── xml_generic.py      # 자체 형식 XML → 구역과 텍스트
│   │   ├── xml_dart.py         # DART 공시 XML → 구역과 텍스트
│   │   └── meta.py             # 문서 정보
│   ├── collect/
│   │   ├── dart.py             # OpenDART 목록 조회와 원문 받기
│   │   └── queue.py            # 수집 대기열과 승인
│   ├── search/
│   │   ├── rg.py               # ripgrep 호출
│   │   ├── tokenize.py         # 한국어 용어 분리
│   │   └── spike.py            # 급증 점수
│   ├── graph/
│   │   ├── schema.py           # 노드·관계 종류
│   │   ├── store.py            # JSONL 추가와 메모리 그래프
│   │   ├── resolve.py          # 같은 개체 합치기
│   │   └── query.py            # 이웃, 경로, 시점별 조회
│   ├── extract/
│   │   ├── rules_dart.py       # 형식이 정해진 공시 항목에서 규칙으로 추출
│   │   ├── llm_extract.py      # 서술 문장에서 모델로 추출
│   │   └── verify.py           # 근거 문구를 원문과 대조
│   ├── frame/
│   │   ├── model.py            # 틀 읽기와 쓰기
│   │   └── gaps.py             # 빈자리 계산, 미분류 노드
│   ├── loop/
│   │   ├── planner.py          # 한도, 우선순위, 후보 선택
│   │   └── runner.py           # 바퀴 실행
│   ├── insight/
│   │   ├── detect.py           # 네 종류의 인사이트 후보를 코드로 찾기
│   │   └── write.py            # 요약 문장 작성과 인용 확인
│   ├── llm/
│   │   ├── base.py             # LLM 함수 모양
│   │   ├── openai_compat.py    # OpenAI 호환 어댑터
│   │   └── json_repair.py      # JSON 출력 보정
│   └── tui/
│       ├── app.py
│       ├── panes.py
│       └── commands.py
└── tests/
    ├── fixtures/
    └── test_*.py               # src의 모듈 경로를 따라 이름을 붙인다
```

## 모듈 의존 방향

아래 방향으로만 불러온다. 반대 방향은 금지다.

```
cli, tui → loop, insight → extract, frame, collect → graph, search, ingest → workspace, config, runlog
                              llm ←(loop, extract, insight만 사용)
```

- `ingest`, `search`, `graph`는 모델과 네트워크를 쓰지 않는다.
- `collect`만 OpenDART에 접속한다. `llm`만 모델 서버에 접속한다.
- `tui`는 다른 모듈의 함수를 부르기만 한다. 로직을 두지 않는다.

## 한 바퀴의 흐름

| 순서 | 하는 일 | 모듈 | 모델 사용 |
|---|---|---|---|
| 1 | 틀과 그래프를 비교해 빈자리와 미분류 노드를 계산 | frame.gaps | 없음 |
| 2 | 급증 점수 계산 | search.spike | 없음 |
| 3 | 한도 안에서 후보를 고르고 수집 작업으로 바꿈 | loop.planner | 있음(후보 선택) |
| 4 | 층이 바뀌거나 새 회사가 대상이면 사용자 승인을 받음 | collect.queue | 없음 |
| 5 | 승인된 공시를 받음 | collect.dart | 없음 |
| 6 | XML을 구역과 텍스트로 변환 | ingest | 없음 |
| 7 | 관계 추출: 규칙 먼저, 서술 문장은 모델 | extract | 있음(서술 문장만) |
| 8 | 근거 문구를 원문과 대조하고 통과한 것만 추가 | extract.verify, graph.store | 없음 |
| 9 | 새 노드를 틀의 자리에 배치, 틀 수정 제안 | frame | 있음(수정 제안) |
| 10 | 한도에 닿았거나 새로 추가된 관계가 없으면 멈춤 | loop.runner | 없음 |

실행이 끝나면 `insight.detect`가 후보를 찾고 `insight.write`가 요약 문장을 쓴다.

## 원칙

1. **코드가 검증한다.** 모델이 낸 관계와 인사이트는 근거 문구가 원문에 글자 그대로 있을 때만 받는다. 통과하지 못한 것은 `graph/rejected.jsonl`에 사유와 함께 남긴다.
2. **추가만 한다.** 그래프 파일은 덮어쓰지 않는다. 고칠 때는 새 줄을 추가하고 이전 줄을 가리킨다.
3. **한도는 코드가 정한다.** 후보 수, 수집 건수, 깊이의 상한은 `tele.toml`에 있고 모델이 넘을 수 없다. 모델이 고른 값과 이유는 실행 기록에 남긴다.
4. **요청한 것만 받는다.** 수집은 사용자가 직접 지정했거나 대기열에서 승인한 공시만 한다.
5. **규칙으로 뽑은 관계가 기준이다.** 같은 관계를 규칙과 모델이 둘 다 뽑으면 규칙의 것을 쓴다.
6. **모델은 함수 하나다.** `(messages, JSON 스키마) → JSON`. 공급자에 묶인 코드는 `llm/` 밖에 두지 않는다.
7. **자료 전송 범위를 지킨다.** 모델 별칭마다 외부 전송 여부가 있고, 워크스페이스가 외부 전송을 막으면 외부 모델 호출은 실행 전에 실패한다.
