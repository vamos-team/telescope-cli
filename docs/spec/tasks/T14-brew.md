# T14. brew 배포

## 목표

brew formula 하나로 `tele`를 설치할 수 있게 한다. 설치한 실행 파일이 프롬프트와 예시 묶음을 찾고, 깨끗한 환경에서 워크스페이스 만들기부터 보고서까지 돈다.

## 만들 파일

- `packaging/telescope-cli.rb`(formula)
- `packaging/local_formula.py`(로컬에서 만든 배포 파일의 주소와 sha256을 채운 formula 사본을 만드는 스크립트)
- 고칠 파일: `pyproject.toml`(배포 메타데이터, 자료 파일 포함), `src/telescope_cli/config.py`(자료 경로 찾기), `README.md`
- `tests/test_packaging.py`
- `tests/fixtures/packaging/`(지어낸 배포 파일 하나. 내용은 빈 글자 몇 줄이다)

## 요구 사항

1. `pyproject.toml`
   - 빌드 백엔드는 hatchling이다. 배포 이름 `telescope-cli`, 패키지 `telescope_cli`, 실행 명령 `tele = "telescope_cli.cli:app"`, `requires-python = ">=3.12"`.
   - 메타데이터를 채운다: 버전, 한 줄 설명, readme, 라이선스 항목, 의존 목록(Typer, Textual, httpx, lxml, pydantic, pyyaml, tomli-w, networkx, kiwipiepy, pypdf). 버전은 한곳(`telescope_cli/__init__.py`)에서만 읽는다.
   - 레포 루트의 `prompts/`와 `packs/`를 wheel과 sdist에 넣는다. wheel 안의 자리는 `telescope_cli/_data/prompts/`, `telescope_cli/_data/packs/`다(hatch의 `force-include`). 레포의 디렉토리 구조는 바꾸지 않는다.
   - `tests/`, `docs/`, `.claude/`, 워크스페이스 폴더는 wheel에 넣지 않는다.
2. 자료 경로(`config.py`)
   - `data_dir() -> Path`: 패키지 안에 `_data`가 있으면 그것을, 없으면 레포 루트를 돌려준다. 프롬프트 묶음과 예시 묶음을 읽는 코드는 이 함수만 거친다.
   - 사용자 설정의 `prompts`가 절대 경로면 그 경로를 쓴다. 이름이면 `data_dir()/prompts/<이름>/`이다.
   - 프롬프트 묶음에 01의 걸음 종류 13개의 파일이 모두 없으면 실행 전에 설정 오류로 끝낸다. 빠진 파일 이름을 보인다.
3. `packaging/telescope-cli.rb`
   - `include Language::Python::Virtualenv`를 쓰고 `depends_on "python@3.12"`, `depends_on "ripgrep"`을 둔다.
   - `install`은 `libexec`에 가상 환경을 만들고 패키지를 설치한 뒤 `tele` 실행 파일을 `bin`에 연결한다.
   - `test do`는 `tele --help`의 종료 코드가 0이고 출력에 `ask`가 있는지 본다. 이어서 임시 폴더에 `tele new`로 워크스페이스를 만들고 `tele.toml`이 생겼는지 본다. 모델과 네트워크를 쓰지 않는다.
   - `url`과 `sha256`은 배포할 때 채우는 자리로 둔다. tap을 둘 저장소는 정하지 않는다. `# 미정: U7` 주석을 남긴다.
   - Python 의존 패키지는 설치할 때 pip이 받는다. `# 미정: U32` 주석을 남긴다.
   - `caveats`에 첫 실행 전에 할 일을 적는다: 사용자 설정 파일의 위치, 모델 별칭 등록, 키는 환경 변수 이름으로만 적는다는 것.
   - formula에 키, 토큰, 개인 경로, 내부 주소를 넣지 않는다.
4. `packaging/local_formula.py`
   - `python packaging/local_formula.py <sdist 경로> --out <폴더>`: sdist의 sha256을 계산해 `url`을 `file://` 주소로, `sha256`을 계산한 값으로 바꾼 formula 사본을 `<폴더>`에 쓴다. `packaging/telescope-cli.rb`는 고치지 않는다.
   - 표준 라이브러리만 쓴다. 네트워크를 쓰지 않는다.
5. 실행 환경 점검
   - `tele init`은 ripgrep 실행 파일이 경로에 없으면 설치 방법 한 줄과 함께 오류로 끝낸다. 있는 경우의 동작은 바꾸지 않는다.
   - `tele --help`는 사용자 설정이 없어도, 워크스페이스 밖에서도 돈다.
6. `README.md`
   - 설치: formula 파일로 설치하는 방법, 소스에서 설치하는 방법(가상 환경, `pip install -e ".[dev]"`).
   - 첫 실행 순서: `tele init` → 사용자 설정에 모델 별칭 등록 → `tele new <폴더>` → `tele add` 또는 `tele fetch` → `tele ask` → `tele run` → `tele report` → `tele export`.
   - 외부 전송(`allow_external`, `label`, 전송 모드 `mode`와 `tele switch`)과 권한 수준을 각각 세 줄 이내로 적는다. 자세한 것은 `docs/spec/`을 가리킨다.
   - 예시의 회사, 수치, 주소는 지어낸 것만 쓴다. 키의 값은 적지 않는다.
   - README의 수정은 같은 브랜치에서 `docs` 타입 커밋으로 따로 올린다.

## 하지 않을 것

- tap 저장소를 만들거나 formula를 어딘가에 올리지 않는다. 배포 태그를 만들지 않는다.
- 자동 갱신, 사용 통계 전송, 설치할 때의 모델 내려받기를 넣지 않는다.
- 다른 배포 수단(pipx, 단일 실행 파일, 컨테이너)을 만들지 않는다.
- 설치 과정에서 사용자 설정 파일이나 워크스페이스를 만들지 않는다.
- 배포를 위해 레포의 디렉토리 구조(01)를 바꾸지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_packaging.py
.venv/bin/python -m hatchling build
.venv/bin/python packaging/local_formula.py dist/telescope_cli-*.tar.gz --out /tmp/tele-formula
brew install --formula /tmp/tele-formula/telescope-cli.rb
brew test telescope-cli
tele --help
```

테스트에는 다음 경우가 있어야 한다. 테스트는 brew와 네트워크를 쓰지 않는다.

- formula 글에 `python@3.12`와 `ripgrep` 의존, `tele` 연결, `test do` 블록이 있음. 키나 토큰처럼 보이는 글자열과 개인 경로가 없음.
- `local_formula.py`가 지어낸 배포 파일의 sha256과 `file://` 주소를 사본에 넣고, 원래 formula는 바뀌지 않음.
- `data_dir()`가 `_data`가 있을 때와 없을 때 각각 옳은 경로를 냄. 프롬프트 파일 하나가 빠진 묶음은 실행 전에 설정 오류로 끝남.
- pyproject의 실행 명령이 `tele`이고, `force-include`가 `prompts`와 `packs`를 가리키며, 프롬프트 묶음 `default`에 걸음 종류 13개의 파일이 모두 있음.
- ripgrep이 경로에 없을 때 `tele init`이 안내와 함께 오류로 끝남. 사용자 설정 없이 `tele --help`가 종료 코드 0으로 끝남.

brew로 설치한 뒤에는 손으로 다음을 확인한다. 이 확인은 사용자가 등록한 모델 별칭으로 하고, 못 했으면 PR의 Remarks에 못 했다고 적는다.

- 깨끗한 환경(레포 밖, 가상 환경 없음)에서 `tele init`, `tele new <폴더>`가 돈다.
- 지어낸 XML 한 건을 `tele add`로 넣고 `tele ask "<질문>" --yes`, `tele run`, `tele report`, `tele export --format md`까지 돈다.
- 모델이 스키마에 어긋난 출력, 없는 번호, 목록 밖의 행동, 같은 행동의 반복, 빈 응답을 내는 경우는 T05~T07의 테스트가 이미 고정한다. 여기서는 설치한 실행 파일로 `tele verify`가 탈락 없이 끝나는지와, 보고에 모든 마디가 상태와 함께 나오는지만 본다.
