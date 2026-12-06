# T01. 뼈대, 설정, 워크스페이스

## 목표

패키지가 설치되고 `tele` 명령이 실행된다. 사용자 설정과 워크스페이스 폴더를 만들 수 있다.

## 만들 파일

- `pyproject.toml`, `README.md`
- `src/telescope_cli/__init__.py`, `cli.py`, `config.py`, `workspace.py`
- 01의 나머지 디렉토리와 빈 `__init__.py`
- `tests/test_config.py`, `tests/test_workspace.py`

## 요구 사항

1. `pyproject.toml`
   - 배포 이름 `telescope-cli`, 패키지 `telescope_cli`. Python 3.12 이상. 진입점 `tele = "telescope_cli.cli:main"`.
   - 의존성: typer, textual, httpx, lxml, pyyaml, tomli-w, networkx, kiwipiepy.
   - 선택 의존성 `dev`: pytest.
2. `config.py`: 사용자 설정 `~/.config/telescope-cli/config.toml`을 읽고 쓴다. 환경 변수 `TELE_CONFIG`가 있으면 그 경로를 쓴다.
   ```toml
   [keys]
   opendart = "…"

   [models.local-a]
   base_url = "http://localhost:8000/v1"
   model = "…"
   api_key_env = ""        # 키를 담은 환경 변수의 이름. 키 자체는 파일에 쓰지 않는다
   external = false        # 자료가 사용자 컴퓨터 밖으로 나가는지
   json_schema = true      # JSON 스키마 강제 출력을 지원하는지
   ```
3. `tele init`: 질문을 차례로 해서 위 파일을 만든다. 이미 있으면 덮어쓸지 묻는다. `--non-interactive`와 인자로도 만들 수 있다.
4. `workspace.py`
   - `Workspace(path)`: 02의 디렉토리 규약에 따른 경로를 돌려주는 속성과 함수.
   - `tele.toml`을 읽어 검증한다. 필수 값이 없거나 형식이 틀리면 어느 값인지 밝혀 실패한다.
   - 현재 폴더에서 위로 올라가며 `tele.toml`을 찾아 워크스페이스를 정한다. `--workspace`로 직접 지정할 수 있다.
   - 식별자 발급 함수: 파일의 마지막 번호 다음 값을 준다(`n000001` 등).
5. `tele new <이름> --as-of <날짜> --industry telecom --target <고유번호>...`
   - 02의 디렉토리를 만들고 `tele.toml`, 빈 `NOTES.md`를 쓴다.
   - `frames/<industry>.yaml`이 있으면 `frame.yaml`로 복사한다. 없으면 경고하고 빈 틀을 둔다.
6. 다른 하위 명령은 이름만 등록하고 "아직 구현되지 않음"을 출력한 뒤 종료 코드 2로 끝낸다.

## 하지 않을 것

- 키를 설정 파일에 저장하지 않는다. OpenDART 키만 예외로 저장하고 파일 권한을 600으로 둔다.
- 화면(Textual)은 만들지 않는다.

## 완료 확인

```bash
.venv/bin/pip install -e ".[dev]" && .venv/bin/pytest -q
TELE_CONFIG=/tmp/tele-test.toml .venv/bin/tele init --non-interactive --opendart-key x
cd /tmp && tele new demo --as-of 2026-12-05 --industry telecom --target 00000001 && ls demo
```
`demo` 아래에 02의 디렉토리와 `tele.toml`이 있어야 한다.
