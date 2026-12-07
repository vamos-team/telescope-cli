"""키 보관: macOS 키체인(`/usr/bin/security`)에 키를 두고 읽는다.

사용자가 실행할 때마다 키를 넣지 않게 하려는 것이다. 읽는 순서는 `config.read_key`가 정한다
(환경 변수 → 없으면 여기). 키 값은 파일, 기록, 오류 글, 예외에 넣지 않는다.

- 항목은 서비스 `telescope-cli`, 계정은 환경 변수의 이름이다.
- darwin이 아니거나 `security`가 없거나 `TELE_NO_KEYCHAIN=1`이면 키체인을 보지 않는다.
- 조회 결과는 한 프로세스 안에서 이름별로 기억한다(없다는 결과도). `set`과 `delete`가 고친다.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

SERVICE = "telescope-cli"
SECURITY = "/usr/bin/security"
ENV_DISABLE = "TELE_NO_KEYCHAIN"
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
NOT_FOUND = 44          # security의 종료 코드: 그런 항목이 없다
TIMEOUT = 10.0          # 초. 키체인이 잠겨 묻는 창이 떠도 끝없이 기다리지 않는다

_cache: dict[str, str | None] = {}


def available() -> bool:
    """키체인을 쓸 수 있는가."""
    if os.environ.get(ENV_DISABLE) == "1":
        return False
    return sys.platform == "darwin" and os.path.exists(SECURITY)


def clear_cache() -> None:
    """기억한 조회 결과를 지운다(테스트, 다른 프로세스가 키체인을 고친 뒤)."""
    _cache.clear()


def _run(args: list[str]) -> subprocess.CompletedProcess | None:
    """`security`를 돌린다. 실패는 None이다. 예외에는 인자(값이 들 수 있다)가 실리므로 밖으로 내지 않는다."""
    try:
        return subprocess.run([SECURITY, *args], capture_output=True, text=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def get(name: str) -> str | None:
    """키체인에 든 값. 없거나 키체인을 쓸 수 없으면 None."""
    if not name or not NAME_RE.fullmatch(name) or not available():
        return None
    if name in _cache:
        return _cache[name]
    proc = _run(["find-generic-password", "-s", SERVICE, "-a", name, "-w"])
    if proc is None or proc.returncode not in (0, NOT_FOUND):
        # 시간 초과(허용 창을 기다리는 중)나 잠긴 키체인은 "없음"으로 기억하지 않는다. 다음에 다시 묻는다.
        return None
    value = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    _cache[name] = value or None
    return _cache[name]


def set(name: str, value: str) -> None:        # noqa: A001 (모듈 함수 이름이 규약이다)
    """키체인에 값을 둔다(있으면 바꾼다). 앞뒤 공백과 줄바꿈은 지운다."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ValueError("키 이름은 환경 변수 이름 규칙(대문자로 시작, 대문자·숫자·_)을 따른다")
    value = (value or "").strip()
    if not value:
        raise ValueError(f"{name}: 빈 값은 저장하지 않는다")
    if not available():
        raise RuntimeError("이 환경에서는 키체인을 쓸 수 없다(macOS의 security가 필요하다). 환경 변수로 키를 준다")
    # 값이 -w 인자로 넘어가 프로세스 목록에 잠깐 보인다. security가 표준 입력으로 값을 받는 길이
    # 안정적이지 않아 받아들인다.
    proc = _run(["add-generic-password", "-U", "-s", SERVICE, "-a", name, "-w", value])
    if proc is None or proc.returncode != 0:
        code = "실행 실패" if proc is None else f"종료 코드 {proc.returncode}"
        raise RuntimeError(f"{name}: 키체인에 저장하지 못했다({code})")       # stderr는 싣지 않는다
    _cache[name] = value


def delete(name: str) -> bool:
    """키체인의 항목을 지운다. 지웠으면 True."""
    if not name or not NAME_RE.fullmatch(name) or not available():
        return False
    proc = _run(["delete-generic-password", "-s", SERVICE, "-a", name])
    ok = proc is not None and proc.returncode == 0
    if ok or (proc is not None and proc.returncode == NOT_FOUND):
        _cache[name] = None
    else:
        _cache.pop(name, None)
    return ok
