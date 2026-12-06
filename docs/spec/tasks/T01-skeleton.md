# T01. 뼈대, 설정, 워크스페이스

## 목표

패키지가 설치되고 `tele` 명령이 실행된다. 사용자 설정과 워크스페이스 폴더를 만들고, 뒤의 모든 작업이 쓰는 식별자, 추가 전용 JSONL, 표시, 실행 기록의 바탕 함수를 둔다.

## 만들 파일

- `pyproject.toml`
- `src/telescope_cli/__init__.py`, `cli.py`, `config.py`, `workspace.py`, `ids.py`, `jsonl.py`, `labels.py`, `runlog.py`
- `src/telescope_cli/ops/__init__.py`, `ops/session.py` (이 작업에서는 `init`, `new`, `status`만. `switch`는 T07)
- `tests/test_config.py`, `tests/test_workspace.py`, `tests/test_ids.py`, `tests/test_jsonl.py`, `tests/test_labels.py`, `tests/test_runlog.py`, `tests/test_cli.py`
- `tests/fixtures/` (빈 폴더와 `.gitkeep`)

01의 다른 폴더는 그 폴더를 쓰는 작업에서 만든다. 빈 모듈을 미리 만들지 않는다.

## 요구 사항

1. `pyproject.toml`
   - 빌드 백엔드는 hatchling이다. 배포 이름 `telescope-cli`, 패키지 `telescope_cli`, Python 3.12 이상.
   - 진입점은 `tele = "telescope_cli.cli:app"`이다.
   - 의존성: typer, pydantic, pyyaml, tomli-w, httpx, lxml, networkx, kiwipiepy, textual. 선택 의존성 `dev`: pytest.
   - pytest 설정에서 `tests/`를 테스트 경로로 둔다.
2. `config.py` (사용자 설정)
   - 경로는 `~/.config/telescope-cli/config.toml`이고, 환경 변수 `TELE_CONFIG`가 있으면 그 경로를 쓴다.
   - `load_config() -> Config`: 02의 "사용자 설정" 모양을 pydantic으로 검증한다. 모델 별칭은 `adapter`, `external`, `max_input_tokens`, `chars_per_token`, `prompts`, `cost_in`, `cost_out`, `api_key_env`를 가진다. `adapter`가 `openai`면 `base_url`과 `model`이, `command`면 `command`가 필수다.
   - 틀린 값은 별칭과 필드 이름을 밝혀 실패한다. 모르는 `adapter` 값은 거부한다.
   - `Config.model(alias) -> ModelAlias`: 없는 별칭이면 등록된 별칭 목록과 함께 실패한다.
   - `Config.connector(name) -> dict`: `[connectors.<name>]`을 돌려준다. 없으면 빈 설정이다.
   - `read_key(env_name) -> str | None`: 부를 때마다 환경 변수에서 읽는다. 값을 객체에 저장하지 않고, `Config`의 `repr`과 직렬화 결과에 넣지 않는다.
   - `save_config(config)`: tomli-w로 쓴다. `api_key_env`는 환경 변수의 이름만 받는다. 이름 규칙(`[A-Z_][A-Z0-9_]*`)에 맞지 않는 값은 키로 보고 쓰기를 거부한다.
3. `workspace.py`
   - `Workspace(path)`: 02의 "워크스페이스 디렉토리"에 있는 모든 경로를 속성과 함수로 준다(`raw_path(doc_id, ext)`, `doc_dir(doc_id)`, `agenda_file`, `claims_file`, `marks_file`, `rejected_file`, `calls_file`, `pending_file`, `run_file(run_id)`, `report_file(report_id)`, `run_flag`, `stop_flag` 등). 다른 모듈은 경로 문자열을 직접 조립하지 않는다.
   - `find_workspace(start) -> Workspace`: 현재 폴더에서 위로 올라가며 `tele.toml`을 찾는다. 전역 옵션 `--workspace`가 있으면 그 폴더를 쓴다. 찾지 못하면 실패한다.
   - `Workspace.settings -> Settings`: `tele.toml`을 읽어 검증한다. 대상은 `as_of`, `permission`, `allow_external`, `mode`, `model`, `internal_model`, `packs`, `[roles]`, `[limits]`, `[absence]`다. 형식이 틀리면 어느 값인지 밝혀 실패한다.
   - `mode`가 없으면 `allow_external = false`일 때 `local`, 아니면 `external`로 읽는다.
   - `mode`는 `external` 또는 `local`이다. 맞지 않는 짝은 어느 값인지 밝혀 실패한다: `allow_external = false`인데 `mode = "external"`, `mode = "local"`인데 `internal_model`이 없음. `internal_model`의 별칭이 외부 전송인지는 사용자 설정을 함께 볼 수 있는 `Settings.check_mode(config)`가 본다.
   - `Settings.model_for(role) -> str`: 역할(`agenda`, `investigate`, `extract`, `synthesize`)의 별칭을 준다. `[roles]`에 없으면 `model`이다.
   - `Workspace.save_settings(settings)`: tomli-w로 `tele.toml`을 다시 쓴다. 설정 파일은 JSONL이 아니므로 덮어쓴다.
   - `create_workspace(path, as_of, model, mode="external", internal_model=None, ...) -> Workspace`: 02의 폴더(`raw`, `docs`, `ledger`, `notes`, `log`, `packs`, `runs`, `reports`)와 `tele.toml`, 빈 `NOTES.md`를 만든다. JSONL 파일은 처음 쓸 때 생긴다. 폴더에 이미 `tele.toml`이 있으면 실패한다.
4. `ids.py`
   - `next_id(kind, last) -> str`: 02의 "식별자" 표에 있는 형식과 자릿수로 다음 번호를 만든다. `kind`는 `node`, `claim`, `mark`, `call`, `entity`, `relation`, `pending`, `run`, `report`, `section`, `unit`, `number`, `row`, `col`, `header`다.
   - `step_id(run_id, n)`, `doc_id(connector, published_date, sha256)`를 만든다.
   - `Loc` 값 객체와 `parse_loc(text, doc_id=None) -> Loc`, `format_loc(loc) -> str`: 02의 "위치 문자열" 표의 모든 형식을 만들고 푼다. `Loc.kind`는 `doc`, `section`, `unit`, `unit_range`, `number`, `row`, `col`, `cell`, `header_cell` 중 하나다.
   - `#` 뒤만 적은 짧은 형식은 `doc_id`를 함께 줄 때만 푼다. 문장 범위는 같은 구역의 연속 3문장까지만 받는다.
   - 형식이 틀리면 `ValueError`를 낸다. `format_loc(parse_loc(x)) == x`가 성립한다.
5. `jsonl.py`
   - `append(path, record)`: 한 줄을 추가한다. 파일 잠금(`fcntl.flock`)을 잡고, 줄 전체와 줄바꿈을 한 번에 쓴 뒤 닫는다. `at`이 없으면 UTC 시각으로 채운다.
   - `append_new(path, id_field, kind, record) -> str`: 같은 잠금 안에서 파일의 마지막 번호를 읽고 다음 식별자를 붙여 추가한다. 두 프로세스가 같은 번호를 받지 않는다.
   - `append_many(path, records)`: 한 파일에 여러 줄을 한 번의 잠금으로 추가한다.
   - `read(path) -> list[dict]`: 파일이 없으면 빈 목록이다. 마지막 줄이 줄바꿈 없이 끊겨 있으면 그 줄은 버리고 경고한다.
   - `fold_last(records, id_field) -> dict`: 같은 식별자의 마지막 줄만 남긴다(마디, 승인 대기).
   - `current(records, id_field) -> list[dict]`: 어떤 줄의 `supersedes`에도 나오지 않는 줄만 남긴다(주장, 관계). 개체, 마디, 승인 대기는 `fold_last`로 같은 식별자의 마지막 줄을 쓴다(02의 공통 규칙).
   - 덮어쓰기, 줄 삭제, 줄 수정 함수는 두지 않는다. 수는 02의 규칙대로 문자열로 쓰고 Decimal로 읽는 도우미를 둔다.
6. `labels.py` (순수 함수)
   - `Label`은 `public`과 `internal`뿐이다. `merge(labels) -> Label`: 하나라도 `internal`이면 `internal`이다.
   - `for_input(mode) -> Label`: 사용자가 입력한 글의 표시다. `external`이면 `public`, `local`이면 `internal`이다. 그 밖의 값은 `ValueError`다. `NOTES` 상수는 `internal`이다.
   - 빈 목록을 합치면 `ValueError`다. 표시 없는 것을 `public`으로 보지 않는다.
7. `runlog.py`
   - `start_run(ws, *, root, roles, prompt_hashes, resumed_from=None) -> Run`: `runs/`의 마지막 번호 다음 `run_id`로 파일을 열고 02의 `run_start` 줄을 쓴다. `as_of`, `permission`, `mode`, `limits`는 설정에서 가져온다.
   - `Run.stage(from_, to, reason)`, `Run.end(stop_reason, counts, cost, seconds)`: 02의 `stage`, `run_end` 줄을 쓴다. `stop_reason`은 02의 목록 안의 값만 받는다.
   - `Run.event(name, **fields)`: 뒤의 작업이 `step`, `action`, `claims`, `node`, `user_op`, `approval`, `mode` 사건을 더할 때 쓰는 공통 쓰기다. 이 작업에서는 세 사건만 모양을 검증한다.
   - 쓰기 직전에 값 전체를 훑어, 설정에 등록된 `api_key_env`들의 현재 값과 같은 문자열이 있으면 실패한다.
8. `ops/session.py`와 `cli.py`
   - `cli.py`는 Typer 앱과 전역 옵션 `--workspace`만 가진다. 하위 명령은 `ops`의 함수 하나를 부르고 결과를 출력한다. 로직을 두지 않는다. `--json`을 주면 JSON으로 낸다.
   - `tele init [--alias --adapter --base-url --model --api-key-env --external --max-input-tokens]`: 사용자 설정 파일을 만든다. 이미 있으면 별칭만 더하고, 같은 별칭이 있으면 `--force` 없이는 실패한다.
   - `tele new <폴더> [--as-of <날짜>] [--model <별칭>] [--mode external|local] [--internal-model <별칭>]`: `create_workspace`를 부른다. `--as-of`의 기본값은 오늘이다. `--mode`가 없으면 터미널에서는 묻고, 터미널이 아니면 `external`이다. `local`이면 `internal_model`이 있어야 한다. `--internal-model`이 없으면 `--model`의 별칭이 외부 전송이 아닐 때 그것을 쓰고, 아니면 이유를 밝혀 실패한다. `allow_external`은 `true`로 만든다(`# 미정: U43`). 나머지는 02의 기본값이다.
   - `tele status`: 첫 줄에 현재 전송 모드를 낸다. 이어서 설정 요약(기준 시점, 권한 수준, 외부 전송, 역할별 별칭, `internal_model`)과 문서 수, 상태별 마디 수, 현재 판 주장 수, 탈락 수, 승인 대기 수, `.run` 유무를 낸다. 없는 파일은 0으로 센다.
   - 아직 구현하지 않은 하위 명령은 등록하지 않는다.

## 하지 않을 것

- 키, 토큰, 인증 헤더를 설정 파일, 워크스페이스, 실행 기록에 쓰지 않는다. `init`은 키를 묻지 않는다.
- 모델 어댑터, 연결 장치, 적재를 만들지 않는다.
- 식별자와 위치 문자열의 형식을 02와 다르게 만들지 않는다.
- 터미널 화면(Textual)을 만들지 않는다.

## 완료 확인

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q tests/test_config.py tests/test_workspace.py tests/test_ids.py tests/test_jsonl.py tests/test_labels.py tests/test_runlog.py tests/test_cli.py
TELE_CONFIG=<임시 경로>/config.toml .venv/bin/tele init --alias local-a --adapter openai --base-url http://localhost:8000/v1 --model m
.venv/bin/tele new <임시 폴더>/demo --as-of 2026-12-05 --model local-a --mode external
.venv/bin/tele --workspace <임시 폴더>/demo status
```

`demo` 아래에 02의 폴더와 `tele.toml`, `NOTES.md`가 있고 `status`가 전송 모드 `external`과 함께 모든 수를 0으로 낸다.

테스트에는 다음 경우가 있어야 한다.

- 설정: `TELE_CONFIG` 경로 사용, 없는 별칭, 모르는 `adapter`, `command` 어댑터의 필수 항목 누락.
- 키: `api_key_env`에 키처럼 보이는 값을 넣으면 쓰기 거부. 환경 변수에 넣은 가짜 키 값이 설정 파일, `tele.toml`, 실행 기록, `status` 출력 어디에도 나오지 않음.
- 워크스페이스: 하위 폴더에서 위로 찾기, `tele.toml`의 틀린 `permission`과 틀린 날짜 거부, `[roles]`가 없을 때 `model_for`, 설정을 쓰고 다시 읽었을 때 같은 값, 이미 있는 워크스페이스에 `new` 거부.
- 전송 모드: `--mode`가 없고 터미널이 아니면 `external`, `--mode local`에서 `internal_model`이 정해지지 않으면 실패, `allow_external = false`와 `mode = "external"`의 짝 거부, `internal_model` 없는 `mode = "local"` 거부, `mode`가 없는 파일이 `allow_external`에 따라 `local`과 `external`로 읽힘, `status` 출력에 현재 모드가 있음.
- 식별자: 종류별 첫 번호와 다음 번호, 02의 위치 문자열 형식 전부의 왕복, 짧은 형식, 4문장 범위 거부, 다른 구역에 걸친 범위 거부.
- JSONL: 두 프로세스가 동시에 `append_new`를 불러도 번호가 겹치지 않고 줄이 깨지지 않음, 끊긴 마지막 줄 버리기, `fold_last`, `supersedes`가 두 번 이어진 사슬의 `current`.
- 표시: 섞인 목록은 `internal`, 빈 목록은 오류. `for_input`이 `external`에서 `public`, `local`에서 `internal`.
- 실행 기록: `run_id` 증가, 첫 줄이 `run_start`, 목록 밖의 `stop_reason` 거부, 키 값이 든 사건 거부.

이 작업에는 모델 호출이 없다. 고장 모델의 경우는 T05부터 다룬다.
