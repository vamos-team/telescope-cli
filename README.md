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

## 첫 실행

```bash
# 1. 사용자 설정 확인(ripgrep이 없으면 여기서 안내와 함께 끝난다)과 모델 별칭 등록
#    설정 파일: ~/.config/telescope-cli/config.toml (TELE_CONFIG로 바꾼다)
#    키는 적지 않는다. 키가 든 환경 변수의 이름만 --api-key-env로 적는다.
tele init --alias local-a --base-url http://localhost:8000/v1 --model served-model-name
tele init --alias api-a --base-url https://api.example.invalid/v1 --model big --external --api-key-env MY_API_KEY_ENV

# 2. 워크스페이스
tele new ./ws-sample --model api-a --internal-model local-a --mode external
cd ./ws-sample

# 3. 자료 넣기(파일) 또는 받기(주소, 출처의 식별자)
tele add ./sample-report.xml --date 2026-11-14 --label public --entity "가나상사" --period 2026Q3
tele fetch https://example.invalid/news/1

# 4. 질문하고 조사하고 보고한다
tele ask "가나상사의 2026년 3분기 주요 매출처는 어디인가" --yes
tele run
tele report
tele export --format md
```

예시의 회사, 주소, 수치는 지어낸 것이다.

## 외부 전송

- 문서마다 `label`(`public` | `internal`)이 있다. `tele add`는 `--label`이 필수이고, `dart`와 `web`으로 받은 문서는 `public`이다. 내부 표시는 거기서 나온 주장과 글로 물려받는다.
- 워크스페이스의 `allow_external = false`면 외부 전송 별칭을 쓰지 않는다. 내부 표시가 든 입력은 외부로 나가는 모델 호출과 검색어에 들어가지 않는다.
- 전송 모드 `mode`(`external` | `local`)는 `tele switch`로 바꾸고 항상 화면에 보인다. `local`에서는 모든 호출이 `internal_model`로 가고 입력한 글은 `internal`이 된다.

## 권한 수준

- `tele level ask|collect|auto`로 바꾼다. 기본 `ask`는 워크스페이스 안의 검색과 읽기만 묻지 않고 한다.
- `collect`는 한도 안의 외부 검색과 자료 받기를, `auto`는 아젠다 가지 추가를 더한다. 그 밖은 승인 대기(`tele pending`, `tele approve`)로 간다.
- 권한 수준으로 외부 전송 제한을 풀 수는 없다. 자세한 것은 `docs/spec/00-overview.md`와 `01-architecture.md`를 본다.
