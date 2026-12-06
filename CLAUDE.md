# telescope-cli

XML 문서(DART 공시와 자체 형식 내부 자료)를 적재하면서 관계 그래프를 쌓고, 그래프의 빈자리와 키워드 급증을 근거로 다음 수집 대상을 정하는 터미널 도구다. 목표는 찾기 어려운 정보를 찾는 것과, 산업·고객사·관계사·경쟁사를 함께 본 인사이트를 근거와 함께 내는 것이다.

## 항상 읽는 명세

@docs/spec/00-overview.md
@docs/spec/01-architecture.md
@docs/spec/02-data-formats.md
@docs/spec/03-decisions.md
@docs/spec/04-git-rules.md
@docs/spec/tasks/README.md

작업 파일(`docs/spec/tasks/T*.md`)은 여기서 불러오지 않는다. 작업을 시작할 때 해당 파일 하나만 읽는다.

## 작업 규칙

- 파일을 수정하기 전에 `git branch --show-current`로 브랜치를 확인한다. `main`, `develop`이거나 형식이 다르면 멈춘다(04).
- 커밋, 푸시, 이슈 등록, PR 생성은 사용자가 요청할 때만 한다. 에이전트 기여 표기를 넣지 않는다(04).
- 한 번에 작업 파일 하나만 구현한다. 선행 작업이 끝나지 않았으면 멈추고 알린다.
- 디렉토리 구조(01)와 파일 형식(02)은 고정이다. 바꿔야 하면 코드보다 명세를 먼저 고치고, 바꾼 이유를 03의 변경 기록에 적는다.
- 03의 "미정" 항목에 걸리는 구현은 추측으로 채우지 않는다. 기본값으로 구현하고 `# 미정: <항목 번호>` 주석을 남긴다.
- 모델 출력은 그대로 믿지 않는다. 그래프와 인사이트에 들어가는 모든 근거 문구는 코드가 원문과 대조한다(01의 원칙).
- 테스트는 네트워크와 실제 모델을 쓰지 않는다. OpenDART와 LLM은 가짜 응답으로 대체한다.
- 테스트용 XML은 `tests/fixtures/`에 직접 지어서 만든다. 실제 내부 자료나 실제 회사 수치를 넣지 않는다.
- 키와 토큰은 코드, 테스트, 기록 파일에 쓰지 않는다. 실행 기록에는 키를 남기지 않는다.
- 작업이 끝나면 작업 파일의 "완료 확인"을 실제로 실행하고, `docs/spec/tasks/README.md`의 상태를 고친다.

## 명령

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
.venv/bin/tele --help
```
