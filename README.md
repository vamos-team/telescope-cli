# telescope-cli (stella)

stella는 터미널에서 평소 말하듯 물으면 telescope의 공시·재무 데이터를 찾아 답하고, telescope 페이지에 정리해 주는 도구입니다. 페이지를 직접 고친 뒤 "지금 페이지 기준으로 다시 분석해 줘"라고 하면 그 상태로 다시 분석합니다.

## 준비

- telescope 계정 (승인된 계정)
- [Claude Code](https://claude.com/claude-code) 설치와 로그인 (`claude auth login`)
- Go 1.27 이상 (직접 빌드할 때)

## 설치

```bash
cd stella
go build -o bin/stella ./cmd/stella
```

만든 `bin/stella`를 PATH에 있는 폴더로 옮기거나 링크합니다.

## 시작하기

```bash
stella login     # 사번과 비밀번호, 사내 자료 폴더(선택)
stella           # 대화 시작
```

```
[177번 사고 영향 분석] › SKT 2025년 분기별 영업이익을 표로 보여 줘
  ✓ 주요 지표를 받습니다: SKT op

  …답과 표…

[177번 사고 영향 분석] › 방금 내용을 페이지에 정리해 줘
[177번 사고 영향 분석] › 지금 페이지 기준으로 다시 분석해 줘
```

## 명령

| 명령 | 하는 일 |
|---|---|
| `stella` | 대화를 시작합니다 |
| `stella "질문"` | 질문 하나에 답하고 끝냅니다 |
| `stella login` / `logout` / `status` | 로그인, 로그아웃, 상태 보기 |
| `stella view` | 작업 중인 페이지를 터미널 화면으로 엽니다 |
| `stella page` | 내 페이지 목록 (`*`는 작업 중인 페이지) |
| `stella page 177` | 작업할 페이지를 정합니다 |
| `stella share` | 작업 중인 페이지를 함께 쓰는 사람을 봅니다 |
| `stella share add 홍길동` | 찾아서 편집 권한으로 초대합니다 (보기 권한은 끝에 `view`) |
| `stella share remove 홍길동` | 공유 명단에서 뺍니다 |
| `stella model sonnet` | 에이전트 모델을 정합니다 (`opus`, `sonnet`, `haiku`, `default`) |
| `stella tools` | 에이전트가 쓸 수 있는 도구 목록 |

대화 안에서 `/`를 치면 쓸 수 있는 명령이 아래에 뜹니다. `/view`(페이지 화면), `/page`, `/new`(새 페이지), `/report`(보고서), `/refresh`(대화 새로 시작), `/login`, `/folder`(사내 자료 폴더와 보고서 폴더), `/model`, `/status`, `/help`, `exit`를 씁니다. 로그인하지 않은 채 `stella`를 켜도 첫 화면에서 로그인과 폴더 설정을 할 수 있습니다.

페이지 화면에서는 `↑↓`로 카드를 고르고, `/`로 표와 문서를 찾아 올리고, `a`로 고른 카드에 대해 질문하고, `d`로 지웁니다. `q`를 누르면 대화로 돌아옵니다.

## 알아 둘 것

- 한 번 로그인하면 14일 동안 유지됩니다. 기한이 지나면 `stella login`을 다시 실행합니다.
- 사내 자료 폴더의 내용은 답변에만 쓰이고, 페이지나 telescope 서버로 올라가지 않습니다.
- 조회한 내용과 페이지의 카드·메모, 그리고 에이전트가 사내 자료 폴더에서 읽은 내용은 에이전트 모델(Claude)로 전송됩니다. 사내 자료는 telescope 서버로는 보내지 않습니다.
- 숫자가 중요한 분석은 `opus`나 `sonnet`을 권합니다.

설계는 [docs/design.md](docs/design.md)에 있습니다.
