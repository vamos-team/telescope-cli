# telescope-cli (stella)

> **"말하듯 물으면, 근거가 달린 답과 정리된 페이지가 남습니다."**
>
> 사용자가 평소 말하듯 물으면 에이전트(Claude Code)가 [telescope](https://github.com/vamos-team/telescope)의 공시·재무·문서 데이터와 내 컴퓨터의 사내 자료를 찾아 **근거 번호가 달린 답**을 내고, 그 내용을 **telescope 페이지 또는 내 컴퓨터 페이지**에 카드와 메모로 정리하는 **재무·회계·경영 판단 보조 터미널 도구**입니다. 사용자가 페이지를 고치면 그 상태를 읽고 다시 분석합니다.

---

## 1. 서비스 소개

### 서비스 목적

telescope는 공시·IR·뉴스를 수집·파싱·적재하고, 함께 쓰는 페이지(캔버스)를 제공합니다. 다만 매번 웹 화면에서 자료를 찾고 카드를 올리는 일은 손이 많이 가고, 사내 자료는 서버에 올리기 어렵습니다.

**stella**는 이 사이를 잇는 **얇은 터미널 도구**입니다.

- **telescope가 하는 일을 다시 만들지 않음**: 수집·파싱·적재·검색은 telescope가 하고, stella는 공개 API(`/api/v1/...`)를 사용자 토큰으로 부르기만 합니다. DB나 내부 경로에는 붙지 않습니다.
- **찾고 판단하는 일은 에이전트가**: 설치된 Claude Code를 화면 없이 부르고, stella는 조회·페이지·계산·보고서 도구를 MCP 서버로 쥐여 줄 뿐입니다. 에이전트의 행동을 코드로 묶는 단계나 멈춤 기준을 두지 않습니다.
- **사내 자료는 내 컴퓨터에서만**: 사용자가 지정한 폴더에서만 읽고, 그 내용은 답변·보고서·내 컴퓨터 페이지(번호가 `L`로 시작)에만 씁니다. telescope 서버로는 보내지 않습니다.

### 핵심 기능

- **근거 번호가 달린 답**: 답의 숫자와 사실에 근거 번호를 붙이고, 답 아래에 그 근거(어느 표의 어느 계정과 값, 어느 문서의 몇 쪽)를 telescope에서 다시 읽어 보여 줌
- **페이지 정리**: 공시 표·문서·지표·메모·계산 카드를 작업 중인 페이지에 올리고 잇기. 내 컴퓨터 페이지에는 공시 원문·IR 자료 안의 표(원문 표 카드)와 원문에서 확인한 구절을 담은 문서 카드도 올림. 질문에서 시작한 분석은 질문 메모를 묶음 맨 앞에 둠
- **사용자가 고친 페이지 다시 읽기**: 사용자가 페이지를 고치면 그 변경(`canvas_changes`)을 읽고 다시 분석
- **계산은 도구가**: 값의 출처와 식만 에이전트가 정하고, 증감률·전년 대비·차이·연평균 성장률·합계·평균·비중은 `calculate`가 회사·기간마다 계산해 "1조 732억원", "6.3%" 같은 표기와 근거를 함께 돌려줌
- **세 가지 화면**: 대화 화면, 터미널 페이지 화면(`/view`), 내 컴퓨터 페이지의 브라우저 화면(`/open`)
- **보고서**: `/report`로 그림·표·근거 표시가 든 HTML 파일 하나를 만들어 브라우저에 띄움. 밖에서 받아 오는 것이 없어 망이 막힌 곳에서도 열림
- **모델 기반 참고 의견**: 실적·전망 질문에는 예측모델(Jupeter)의 애널리스트 의견을 읽어 답 끝에 참고 의견으로 붙임(근거로 쓰지 않음)

```mermaid
flowchart LR
    Q["1. 질문<br/>대화 화면에서<br/>평소 말하듯 묻기"] --> S["2. 조회<br/>telescope 공개 API<br/>사내 자료 폴더(읽기만)"]
    S --> A["3. 답<br/>근거 번호 · 근거 목록<br/>모델 기반 참고 의견"]
    A --> P["4. 페이지 정리<br/>telescope 페이지<br/>내 컴퓨터 페이지(L)"]
    P --> C["5. 계산 · 비교 · 시각화<br/>calculate · 계산 카드"]
    C --> R["6. 보고서<br/>HTML 한 파일<br/>근거 표시 · 그림"]
    P -.->|"사용자가 고친 페이지 → 다시 분석"| S
```

### 이름

- **stella**: telescope의 브랜드 캐릭터 스텔라(Stella)에서 온 이름입니다. 망원경으로 별 하나(사실 근거)를 짚는 캐릭터처럼, 답의 숫자마다 근거를 짚습니다.
- **예전 이름 stela**: telescope는 페이지 변경의 출처를 `stela`로 기록하므로(telescope #561), 이름을 바꾼 뒤에도 `X-Client-Source: stela`를 그대로 보냅니다. 예전 이름의 설정 폴더와 키체인 값은 처음 켤 때 새 이름으로 옮깁니다.

---

## 2. 서비스 사용 과정 (화면별)

> 아래 화면은 모두 실제 telescope 서버에 연결해 찍었습니다. 답과 보고서는 에이전트가 실제로 만든 것이고, 사용자 이름은 「홍길동」으로, 사내 자료는 견본 회의록 한 개로 바꿨습니다.

### Step 1. 대화 화면 — 시작과 질문

<table>
  <tr>
    <th width="50%">대화 첫 화면</th>
    <th width="50%">질문과 답</th>
  </tr>
  <tr>
    <td><img src="docs/assets/screenshots/01-chat-home.png" alt="대화 첫 화면" width="100%" /></td>
    <td><img src="docs/assets/screenshots/02-chat-answer.png" alt="질문과 근거 번호가 달린 답" width="100%" /></td>
  </tr>
  <tr valign="top">
    <td>
      <ul>
        <li>연결 상태와 로그인 유지 기한, 사내 자료 폴더 표시</li>
        <li>작업 중인 페이지 상자: 이름과 카드 구성(메모·표·사내·지표·계산), 내 컴퓨터 페이지면 "이 컴퓨터에만 저장"</li>
        <li>이어서 할 수 있는 일(<code>/open</code>, <code>/view</code>, <code>/page</code>, <code>/new</code>)을 번호로 고르기</li>
        <li>입력 칸 아래 줄에 작업 중인 페이지 이름 표시</li>
      </ul>
    </td>
    <td>
      <ul>
        <li>에이전트가 부르는 도구를 한 줄씩(<code>✓ 주요 지표를 받습니다</code>, <code>문서 본문을 읽습니다</code> 등) 표시</li>
        <li>답의 사실에 근거 번호 <code>[1]</code>~<code>[4]</code>, 답 아래 근거 목록(어느 실적발표의 몇 쪽)</li>
        <li>확인하지 못한 것은 따로 적음</li>
        <li>끝에 "모델 기반 참고 의견(Jupeter)"과 답한 모델 이름</li>
      </ul>
    </td>
  </tr>
</table>

로그인하지 않은 채 켜면 첫 화면에서 바로 `/login`과 `/folder`(목록을 펼쳐 가며 고름)로 설정할 수 있습니다.

---

### Step 2. 터미널 페이지 화면 (`/view`)

<p><img src="docs/assets/screenshots/03-view.png" alt="터미널 페이지 화면" width="100%" /></p>

- **왼쪽 카드 목록**: 메모마다 이어진 근거 카드(표·계산·사내 자료·메모)를 묶어 보여 주고, 메모에 이어지지 않은 카드는 따로 모읍니다.
- **오른쪽 내용**: 고른 카드의 내용을 보여 줍니다. 그림은 계산 카드 「3사 영업이익률」의 식, 연도별 표, 계산에 쓴 값과 그 출처(공시 표 번호)입니다.
  - 표 카드는 고른 행을 칠해 보이고, 사내 자료 카드는 정한 줄 범위를 줄 번호와 함께 보여 줍니다.
- **키**: `↑↓` 이동, `Enter` 내용, `a` 고른 카드로 질문, `d` 지우기, `r` 다시 읽기, `/` 표와 문서를 낱말로 찾아 올리기, `o` 브라우저로 열기, `?` 도움말, `q` 대화로 돌아가기

---

### Step 3. 브라우저 화면 — 내 컴퓨터 페이지

<p><img src="docs/assets/screenshots/04-web-board.png" alt="내 컴퓨터 페이지 브라우저 화면" width="100%" /></p>

- **판 (`/open`, `stella page open`, `/view`에서 `o`)**: 이 컴퓨터(127.0.0.1)에서만, 켤 때마다 새로 만드는 열쇠로 열리고 stella를 끄면 닫힙니다.
  - 그림의 카드: 질문 메모(질문과 만든 사람), SKT·KT 공시 표(고른 행), 계산 카드, stella 요약 메모, KT 지표 그림, 사용자 메모와 사내 자료 카드(파일 경로와 줄 번호)
  - 카드를 옮기고 카드의 점을 끌어 잇기. 선은 다른 카드를 비켜 가는 곡선
  - 사용자 메모마다 파스텔 색 하나를 정해 그 메모에 이어진 카드에 같은 색 띠를 붙임
  - 왼쪽 도구줄: 메모, 재무제표 조회, 비교, 시각화, 정리, 묶음 테두리, 다시 읽기, 도움말
  - 오른쪽 아래 보기 묶음: 단위, 카드 보기(카드·자동·자세히·요약), 확대, 전체 보기
  - 고친 것은 사용자가 고친 것으로 남아 에이전트가 `canvas_changes`로 읽음

<table>
  <tr>
    <th width="50%">재무제표 조회</th>
    <th width="50%">비교</th>
  </tr>
  <tr>
    <td><img src="docs/assets/screenshots/05-web-lookup.png" alt="재무제표 조회 창" width="100%" /></td>
    <td><img src="docs/assets/screenshots/06-web-compare.png" alt="비교 창" width="100%" /></td>
  </tr>
  <tr valign="top">
    <td>
      <ul>
        <li>「KT 26 영업이익」 검색: 검색어의 "26"을 2026년으로 읽어 기간을 거르고(맞는 표 6개, 뺀 표 14개) 회사·기간·분기 칩으로 다시 좁히기</li>
        <li>결과 표를 펼쳐 행(영업이익)과 기간 열을 고른 뒤 "고른 행을 판에 올리기"</li>
        <li>"주요 지표" 탭에서는 회사 지표를 연간·분기로 보고 칸을 눌러 근거 표 열기</li>
      </ul>
    </td>
    <td>
      <ul>
        <li>Shift로 공시 표 두 장을 고르면 아래 띠에 비교하기·그림으로 보기·잇기·지우기·고르기 풀기</li>
        <li>비교 창에서 "비율"로 3사 영업이익 ÷ 매출(영업수익, 2022~2025)을 미리 계산: 선 그림, 표, 식, 계산에 쓴 값과 출처</li>
        <li>견주는 방식은 비율·차이·비중·증감률·전년 대비·연평균 성장률. "판에 올리기"로 계산 카드가 됨</li>
      </ul>
    </td>
  </tr>
</table>

<table>
  <tr>
    <th width="50%">계산 카드 펼치기</th>
    <th width="50%">정리 미리 보기</th>
  </tr>
  <tr>
    <td><img src="docs/assets/screenshots/07-web-viz.png" alt="계산 카드를 펼친 화면" width="100%" /></td>
    <td><img src="docs/assets/screenshots/08-web-arrange.png" alt="정리 미리 보기" width="100%" /></td>
  </tr>
  <tr valign="top">
    <td>
      <ul>
        <li>계산 카드를 누르면 그 자리에서 펼침. 저장한 식(<code>op / rev * 100</code>)을 열 때마다 다시 계산해 선 그림, 연도별 표, 계산에 쓴 값과 출처를 보임</li>
        <li>펼친 카드 위 강조 펜(형광펜·굵게·지우개)과 잇기</li>
        <li>"시각화" 창은 고른 값을 선·막대로 미리 그려 계산 카드로 올림(그림에는 없음)</li>
      </ul>
    </td>
    <td>
      <ul>
        <li>카드 보기 「요약」에서 "정리"를 누른 화면: 연결 기준 · 줄 맞추기 · 보통 간격으로 미리 놓음</li>
        <li>메모별 묶음 테두리와 이름(메모 · 3사 수익성 비교 · 3장, 이어지지 않은 지표 등)</li>
        <li>기준(연결·회사·종류)·모양·간격을 바꾸면 바로 다시 놓고, "이대로 저장" 또는 "되돌리기". 저장하면 에이전트에게 한 줄로 알림</li>
      </ul>
    </td>
  </tr>
</table>

---

### Step 4. 보고서 (`/report`)

<p><img src="docs/assets/screenshots/09-report.png" alt="보고서 첫 화면" width="100%" /></p>

- **혼자 열리는 HTML 파일 하나**: 에이전트는 글과 구성만 정하고, 그림과 표의 숫자는 도구가 telescope에서 받아 정해진 틀에 채웁니다.
  - 그림: 제목, 작성일과 바탕 페이지, "사내 자료 포함 · 밖으로 보내기 전에 확인이 필요합니다" 표시, 결론 요약, 본문 문장의 근거 고리(근거 1, 근거 2)
  - 근거 1: SKT 연결 손익계산서에서 본문이 말한 행(영업수익·영업이익·당기순이익)을 칠하고, 몇 행 가운데 몇 행을 실었는지와 표 번호·기준일·접수일을 적음
  - 원문의 구절도 칠해 보이고(원문에 없는 구절은 받지 않음), 그림은 telescope가 주는 10종과 stella가 계산한 계산 칸. 끝에 바탕이 된 페이지의 메모와 실린 카드를 붙임
  - 내 컴퓨터 페이지를 바탕으로 만든 보고서에는 늘 "사내 자료 포함"이 붙음. `/reports`로 지난 보고서를 골라 다시 엶

---

## 3. 설치와 시작

### 준비

- telescope 계정(승인된 계정)
- [Claude Code](https://claude.com/claude-code) 설치와 로그인(`claude auth login`)
- macOS(토큰을 macOS 키체인에 둡니다)
- 직접 빌드할 때 Go 1.27 이상(표준 라이브러리만 씁니다)

### 설치

```bash
# Homebrew
brew install yongmaengee/tap/telescope-cli
brew upgrade telescope-cli      # 새 판으로 올리기

# 소스에서 빌드
cd stella
go build -o bin/stella ./cmd/stella
```

소스에서 빌드했다면 만든 `bin/stella`를 PATH에 있는 폴더로 옮기거나 링크합니다.

### 지우기

```bash
stella uninstall
```

키체인의 로그인 정보와 API 키, 설정과 내 컴퓨터 페이지(휴지통 포함), 캐시를 지웁니다. Homebrew로 설치했으면 프로그램(`brew uninstall telescope-cli`)까지 지웁니다. 보고서와 Claude Code에 남은 stella 대화 기록은 따로 묻습니다. telescope 서버의 페이지와 공유는 남으니, 지우려면 먼저 `stella page delete`로 지웁니다. `brew uninstall`만 하면 이 자료들이 컴퓨터에 남습니다.

### 처음 켜기

```bash
stella login     # 사번과 비밀번호, 사내 자료 폴더(선택). 한 번 하면 14일 동안 유지됩니다
stella           # 대화 시작
```

기한이 지나면 `stella login`을 다시 실행합니다. 숫자가 중요한 분석은 `opus`나 `sonnet` 모델을 권합니다.

### 터미널 명령

| 명령 | 하는 일 |
|---|---|
| `stella` | 대화를 시작합니다 |
| `stella "질문"` | 질문 하나에 답하고 끝냅니다 |
| `stella --page 통신 "질문"` | 그 페이지로 바꿔서 질문합니다 |
| `stella --model haiku "질문"` | 이번 한 번만 그 모델로 답합니다 |
| `stella login` / `logout` / `status` | 로그인, 로그아웃, 로그인과 연결 상태 보기 |
| `stella login --server <주소>` | 다른 telescope 서버에 로그인합니다 |
| `stella page` | 내 페이지 목록(`*`가 작업 중인 페이지) |
| `stella page 통신` / `stella page none` | 이름의 일부나 번호로 작업할 페이지를 정합니다 / 비웁니다 |
| `stella page open` | 작업 중인 페이지를 브라우저에서 엽니다 |
| `stella page rename 통신 "새 이름"` | 페이지 이름을 바꿉니다(보기 권한만 있으면 못 바꿈) |
| `stella page quarter 통신 2026년 3분기` | 페이지의 기준 분기를 바꿉니다(만든 사람만) |
| `stella page delete 통신 [--yes]` | 페이지를 지웁니다(만든 사람만). 카드 수와 함께 쓰는 사람 수를 보인 뒤 이름을 그대로 입력받습니다. telescope 페이지는 되돌릴 수 없고, 내 컴퓨터 페이지는 `pages/.trash`로 옮깁니다. 터미널이 아니면 `--yes`가 있어야 지웁니다 |
| `stella view` | 작업 중인 페이지를 터미널 화면으로 엽니다 |
| `stella share` / `share add 홍길동 [view]` / `share remove 홍길동` | 함께 쓰는 사람 보기, 초대(기본 편집 권한), 빼기 |
| `stella model [opus\|sonnet\|haiku\|default]` | 에이전트 모델 보기와 정하기(`default`는 Claude Code 기본값) |
| `stella tools` | 에이전트가 쓸 수 있는 도구 목록 |
| `stella uninstall [--yes]` | 이 컴퓨터에서 stella를 지웁니다(키체인, 설정, 캐시, Homebrew로 설치한 프로그램). 보고서와 대화 기록은 따로 묻고, 지우기 전에 "지우기"를 그대로 입력받습니다. 터미널이 아니면 `--yes`가 있어야 하고, 그때는 모두 지웁니다 |

### 대화 화면 명령

대화 안에서 `/`를 치면 쓸 수 있는 명령이 아래에 뜹니다.

| 명령 | 하는 일 |
|---|---|
| `/view` | 터미널에서 페이지 보기(카드 보기, 표·문서 찾아 올리기, 지우기) |
| `/open [이름]` | 작업 중인 페이지를 브라우저에서 열기. 이름의 일부나 번호를 붙이면 그 페이지로 바꾼 뒤 엶 |
| `/page [이름]` | 작업할 페이지 고르기. 목록에서 `r`은 이름 바꾸기, `d`는 지우기 |
| `/page rename [이름]` · `/page delete [이름]` | 페이지를 골라 이름 바꾸기, 지우기(이름을 그대로 입력해 확인) |
| `/page quarter 통신 2026년 3분기` | 페이지의 기준 분기 바꾸기(만든 사람만) |
| `/new` | 새 페이지 만들기(telescope 페이지, 내 컴퓨터 페이지, 지금 페이지를 내 컴퓨터로 복사) |
| `/report` | 페이지 내용으로 보고서 만들기 |
| `/reports` | 지난 보고서를 골라 열기(`/reports 폴더`는 보고서 폴더를 엶) |
| `/share` | 이 페이지를 함께 쓰는 사람 보기(telescope 페이지만) |
| `/model [이름]` | 지금 모델 보기와 바꾸기 |
| `/refresh` | 대화 새로 시작(페이지는 그대로) |
| `/folder` | 사내 자료 폴더와 보고서 저장 폴더 정하기 |
| `/login` · `/status` · `/help` | 로그인, 상태, 도움말 |
| `/logout` · `/exit` | 로그아웃하고 끝내기, 끝내기 |

### 브라우저 화면 단축키

입력 칸에 글을 쓰는 중이거나 정리 미리 보기 중에는 작동하지 않습니다.

| 키 | 하는 일 |
|---|---|
| `N` | 메모 |
| `F` | 재무제표 조회 |
| `C` | 비교 |
| `V` | 시각화 |
| `0` | 전체 보기 |
| `Esc` | 한 단계 닫기 |
| `Shift` + 누르기·끌기 | 여러 장 고르기(아래 띠에서 비교, 그림, 잇기, 지우기) |

---

## 4. 데이터와 보안

| 대상 | 가는 것 | 지키는 방식 |
|---|---|---|
| **telescope 서버** | 공개 API(`/api/v1/...`) 호출, telescope 페이지의 카드·메모 | 사용자 토큰으로만 부름. DB·`/internal`·`/mcp`에 붙지 않음. 페이지 조작은 로그인한 사용자 권한으로 기록됨 |
| **사내 자료** | 답변, 보고서, 내 컴퓨터 페이지(`L…`)에만 | 지정한 폴더 안의 파일만 읽기. telescope 페이지와 서버로는 보내지 않음. 숨김 파일(`.env`, `.git` 등)은 읽지 않음 |
| **에이전트 모델(Claude)** | 조회한 내용, 페이지의 카드·메모, 에이전트가 읽은 사내 자료 | Claude Code에 stella 도구와 읽기 도구만 주고, 파일 쓰기·명령 실행·웹 접근은 막음 |
| **실시간 뉴스 검색** | 검색어(telescope를 거쳐 네이버로) | 사내 자료의 말을 검색어에 넣지 않음. 적재 전 기사는 근거로 쓰지 않음 |
| **비밀 값** | 토큰 | macOS 키체인에만 둠. 코드·설정 파일·로그에 쓰지 않음. 설정은 `~/.config/stella/config.json` |
| **브라우저 화면** | 내 컴퓨터 페이지 | `127.0.0.1`에서만 듣고, 켤 때마다 새 열쇠를 만듦. telescope 토큰은 화면에 넘기지 않음 |
| **보고서 파일** | 그림·표·근거가 든 HTML 한 파일 | 정해진 보고서 폴더(기본 `~/Documents/stella`)에만 씀. 밖에서 받아 오는 것이 없음 |

---

## 5. 디렉토리 구조 및 주요 문서

### 디렉토리 구조

- `stella/` — Go CLI(표준 라이브러리만)
  - `cmd/stella/` — 실행 파일과 터미널 명령
  - `internal/chat/` — 대화 화면(입력, 도구 진행 줄, 근거 목록, `/` 명령)
  - `internal/view/` — 터미널 페이지 화면, 세 화면이 함께 쓰는 카드 종류·메모 색 규칙
  - `internal/web/` — 내 컴퓨터 페이지의 브라우저 화면(127.0.0.1)
  - `internal/agent/` — Claude Code를 화면 없이 부르기
  - `internal/mcp/`, `internal/tool/` — 에이전트에게 내주는 표준 입출력 MCP 서버와 도구 틀
  - `internal/telescope/` — 조회 도구(공시 표, 문서, 지표, 뉴스)
  - `internal/canvas/` — 페이지 도구(telescope 페이지와 내 컴퓨터 페이지)
  - `internal/calc/` — 계산(증감률, 비중 등)과 읽기 좋은 금액 표기
  - `internal/report/` — HTML 보고서
  - `internal/analyst/` — 예측모델(Jupeter) 애널리스트 의견 읽기
  - `internal/picked/` — 실시간 검색에서 고른 기사 번호 기억
  - `internal/api/`, `internal/auth/` — telescope 공개 API 호출과 로그인·토큰 갱신
  - `internal/local/` — 사내 자료 폴더 읽기
  - `internal/config/`, `internal/keychain/` — 설정 파일과 키체인
- `docs/` — 설계와 규칙 문서, README 스크린샷(`docs/assets/screenshots/`)

### 주요 문서

| 문서 | 경로 | 내용 |
|---|---|---|
| 설계 (한 쪽) | [docs/design.md](docs/design.md) | 목적, 구조, 화면, 도구 목록, 작업 중인 페이지, 하지 않는 것, telescope에 기대는 것 |
| Git 규칙 | [docs/git-rules.md](docs/git-rules.md) | 브랜치, 작업 영역, 커밋·이슈·PR 형식 |
| 작업 규칙 | [CLAUDE.md](CLAUDE.md) | 에이전트가 이 저장소에서 지킬 것과 빌드·시험 명령 |
| telescope | [vamos-team/telescope](https://github.com/vamos-team/telescope) | 수집·파싱·적재·검색과 함께 쓰는 페이지를 맡는 본 서비스 |

## 만든 사람

stella 는 **SK AX SKALA 4기 판교캠퍼스 팀 VAMOS**가 만들었습니다. 고객사는 **SK텔레콤**, 지원은 **SK AX** 입니다.

| 맡은 일 | 이름 |
|---|---|
| PM | 김준영 |
| Backend | 윤혜정 |
| AI / Infra | 주윤겸 |
| AI / Data | 안중범 |
| Full Stack Helper | 성민기 |
| AI | 임진섭 |

터미널에서 `stella about`, 대화 화면에서 `/about` 으로도 볼 수 있습니다.

> 🏆 **2026.12.17 최우수상 수상** 🏆

GitHub: [김준영](https://github.com/zzumuchi) · [윤혜정](https://github.com/hjyoon99) · [주윤겸](https://github.com/yuni-ju) · [안중범](https://github.com/yongmaengee) · [성민기](https://github.com/wannagola) · [임진섭](https://github.com/ljs65626)
