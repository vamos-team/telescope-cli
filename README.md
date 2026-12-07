# telescope-cli

재무·회계·경영 판단을 위한 조사 에이전트 하네스다. 터미널에서 묻고 시키면 에이전트가 공개 자료(DART 공시, IR, 뉴스·웹)와 내부 자료를 찾아 읽고 저장하고, 사실·계산·추정을 구분해 근거와 함께 답한다. 장부에는 코드의 대조를 통과한 주장만 들어간다.

설계는 `docs/spec/`에 있다(00 개요, 01 구조, 02 파일 형식, 03 결정 사항).

## 설치

### formula 파일로 (brew)

tap 저장소는 아직 없다. 소스에서 배포 파일을 만들고, 그 파일을 가리키는 formula 사본으로 설치한다.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m hatchling build
.venv/bin/python packaging/local_formula.py dist/telescope_cli-*.tar.gz --out /tmp/tele-formula
brew install --formula /tmp/tele-formula/telescope-cli.rb
brew test telescope-cli
tele --help
```

formula는 `python@3.12`와 `ripgrep`에 기대고, Python 의존 패키지는 설치할 때 pip이 받는다. 설치는 사용자 설정과 워크스페이스를 만들지 않는다.

### 소스에서

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
.venv/bin/tele --help
```

ripgrep(`rg`)이 경로에 있어야 한다(`brew install ripgrep`).

## 시작하기

```bash
brew install --formula ./telescope-cli.rb   # 위 "설치"의 formula 파일
export TELE_LLM_KEY=<키>          # 키는 환경 변수로만 넣는다(설정 파일에는 변수 이름만 적힌다)
tele
```

처음 `tele`을 치면 화면 안에서 몇 가지만 묻는다. Enter는 기본값이다.

```
╭─ telescope-cli · 처음 설정 ─╮
  1) OpenAI 호환 API(외부 전송)   2) 사내·로컬 OpenAI 호환 서버   3) 외부 명령
어느 쪽을 쓸까? [1]
API 주소 [https://api.openai.com/v1]
모델 이름 [gpt-4o-mini]
키가 든 환경 변수 이름(-=키 없음) [TELE_LLM_KEY]
웹·뉴스 검색에 네이버 검색 API를 쓸까? [y/N]
DART 공시 키가 든 환경 변수(-=쓰지 않음) [TELE_DART_KEY]
```

- 설정은 `~/.config/telescope-cli/config.toml`(`TELE_CONFIG`로 바꾼다)에 적힌다. 키 값은 묻지 않고 적지 않는다. 변수가 비었으면 무엇을 `export`할지 알려 주고, 그 전에도 둘러보기와 명령은 쓸 수 있다.
- 워크스페이스 밖에서 열면 묻지 않고 기본 워크스페이스 `~/.local/share/telescope-cli/default`(`XDG_DATA_HOME`을 따른다)를 연다. 기준 시점은 오늘, 전송 모드는 `external`, 권한 수준은 `collect`다. 조사 건마다 따로 두려면 `/new <폴더>`, 옮기려면 `/open <폴더>`. 워크스페이스 안에서 열면 그 워크스페이스를 연다.

```
[external] default › 안녕
(안내: 무엇을 어떻게 물으면 되는지. 장부에는 아무것도 적지 않는다)
[external] default › 가나상사의 2026년 3분기 주요 매출처는 어디인가
해석: tele ask '가나상사의 2026년 3분기 주요 매출처는 어디인가'
(아젠다 초안 → Enter 한 번이면 조사 → 진행 줄 → 근거 번호가 붙은 보고 → 승인 대기를 y/n으로 정한다. e는 아젠다 고치기)
[external] default › /add ./sample-report.xml --date 2026-11-14 --label internal
[external] default › /export md
```

- 사실은 저장한 원문에서만 가져와 주장 번호와 인용을 붙인다. 모델이 기억으로 아는 내용은 답으로 내지 않는다.
- 프롬프트 앞의 `[external]`·`[local]`이 지금의 전송 모드다. `/mode local`로 바꾼다.
- `/help`가 명령 목록이다. `/status`, `/agenda`, `/pending`, `/claim c000001`, `/report` 등은 같은 이름의 `tele` 하위 명령과 같다.
- 조사 중 Ctrl-C 한 번은 다음 걸음에서 멈추고, 두 번은 걸음을 중단한다. `/run`으로 이어 간다. `exit`, `/quit`, Ctrl-D로 끝낸다.
- 모델 키가 틀렸거나(HTTP 401) 서버에 닿지 않으면 고칠 방법을 한 줄로 알려 준다.
- 내부 자료를 함께 쓰려면 온프레미스 별칭을 더 등록하고(`tele init --alias … --base-url …`) `tele new … --internal-model <별칭>`을 준다.
- 화면 없이 쓰려면 하위 명령(`tele init`, `tele new`, `tele ask "<질문>" --yes`, `tele run`, `tele report`, `tele export`)을 그대로 쓴다.

예시의 회사, 주소, 수치는 지어낸 것이다.

## 외부 전송

- 문서마다 `label`(`public` | `internal`)이 있다. `tele add`는 `--label`이 필수이고, `dart`와 `web`으로 받은 문서는 `public`이다. 내부 표시는 거기서 나온 주장과 글로 물려받는다.
- 워크스페이스의 `allow_external = false`면 외부 전송 별칭을 쓰지 않는다. 내부 표시가 든 입력은 외부로 나가는 모델 호출과 검색어에 들어가지 않는다.
- 전송 모드 `mode`(`external` | `local`)는 `tele switch`로 바꾸고 항상 화면에 보인다. `local`에서는 모든 호출이 `internal_model`로 가고 입력한 글은 `internal`이 된다.

## 권한 수준

- `tele level ask|collect|auto`로 바꾼다. 기본 `ask`는 워크스페이스 안의 검색과 읽기만 묻지 않고 한다.
- `collect`는 한도 안의 외부 검색과 자료 받기를, `auto`는 아젠다 가지 추가를 더한다. 그 밖은 승인 대기(`tele pending`, `tele approve`)로 간다.
- 권한 수준으로 외부 전송 제한을 풀 수는 없다. 자세한 것은 `docs/spec/00-overview.md`와 `01-architecture.md`를 본다.
