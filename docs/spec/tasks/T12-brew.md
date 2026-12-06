# T12. brew 배포

## 목표

다른 사람의 컴퓨터에서 brew 명령으로 설치하고 실행한다.

## 만들 파일

- `packaging/telescope-cli.rb` (formula)
- `packaging/README.md` (tap에 올리는 절차)
- `README.md`의 설치와 첫 실행 부분

## 요구 사항

1. formula
   - `depends_on "python@3.12"`, `depends_on "ripgrep"`.
   - Python 패키지는 formula 전용 가상환경에 설치한다(`Language::Python::Virtualenv`).
   - 의존 패키지를 `resource`로 모두 적는다. 목록은 도구로 생성하고, 생성에 쓴 명령을 `packaging/README.md`에 적는다.
   - 컴파일된 확장이 있는 패키지(lxml, kiwipiepy 등)가 있으므로, 소스에서 빌드할 때 필요한 것이 있으면 `depends_on`에 넣는다. 설치가 오래 걸리거나 실패하면 그 사실과 원인을 `packaging/README.md`에 적는다.
   - `frames/`와 `prompts/`가 설치본에 포함되어야 한다. 패키지 데이터로 넣고, T06의 `load_prompt`와 T01의 틀 복사가 설치본에서도 찾을 수 있는지 확인한다.
   - `test do` 블록: `tele --help`와, 임시 폴더에서 `tele new`를 실행해 `tele.toml`이 생기는지 확인한다.
2. `packaging/README.md`
   - 버전 올리기, 배포본 만들기, sha256 계산, formula 갱신, tap 저장소에 올리기의 순서.
   - tap 저장소는 정해지지 않았다(03의 U7). 저장소 이름이 들어갈 자리를 표시해 둔다.
3. `README.md`: 설치, `tele init`, `tele new`, `tele add`, `tele fetch`, `tele run`, `tele insights`, `tele`(화면)의 순서로 첫 사용 흐름을 적는다.

## 하지 않을 것

- 공식 homebrew-core에 올리지 않는다.
- tap 저장소를 만들거나 올리는 일은 하지 않는다. 파일과 절차만 준비한다.

## 완료 확인

```bash
brew install --build-from-source ./packaging/telescope-cli.rb
brew test telescope-cli
tele --help
```
macOS에서만 확인할 수 있다. 확인하지 못한 환경이면 그 사실을 `docs/spec/tasks/README.md`의 상태에 적는다.
