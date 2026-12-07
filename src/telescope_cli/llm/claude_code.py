"""Claude Code CLI 어댑터: 로그인된 `claude -p`를 모델로 쓴다(API 키 없음).

system 글은 `--system-prompt`로, user 글은 표준 입력으로 준다. 도구, 설정 파일, MCP, 세션 저장,
슬래시 명령을 모두 꺼서 "메시지를 주면 글이 온다"만 남긴다. 스키마는 프롬프트에 이미 들어 있으므로
`--json-schema`는 쓰지 않는다. 표준 출력은 JSON 하나(`is_error`, `result`, `usage`)다.

다른 Claude 세션 안에서 불려도 사용자의 CLI 로그인을 쓰도록, 부모 환경에서 세션 표시와
API 접속 변수를 뺀 사본을 넘긴다. 자료가 밖으로 나가므로 이 어댑터의 별칭은 `external = true`여야 한다.
오류 글에는 키, 표준 오류, 응답 본문을 넣지 않는다. 표준 오류는 로그인 문제인지 가리는 데만 본다.
호출은 빈 임시 폴더에서 실행한다(작업 폴더의 CLAUDE.md 같은 지침 파일이 프롬프트에 섞이지 않게).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from typing import Any, Mapping

from ..config import ModelAlias
from .base import LLMError, Reply

DEFAULT_TIMEOUT = 300.0
STATUS_TIMEOUT = 5.0
EXECUTABLE = "claude"

#: 이 머리로 시작하는(또는 같은) 환경 변수는 넘기지 않는다
_DROP_PREFIXES = (
    "CLAUDECODE", "CLAUDE_CODE_", "CLAUDE_AGENT_SDK_",
    "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
)
#: 위 규칙에 걸려도 남기는 변수(사용자가 일부러 준 CLI 로그인 토큰)
_KEEP = ("CLAUDE_CODE_OAUTH_TOKEN",)

LOGIN_HINT = "Claude Code에 로그인되어 있지 않다. 터미널에서 claude auth login 을 한 번 실행한다"
_LOGIN_MARKS = ("authenticate", "auth login")
_USAGE_IN = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def clean_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """부모 환경에서 Claude 세션 표시와 API 접속 변수를 뺀 사본. `CLAUDE_CODE_OAUTH_TOKEN`은 남긴다."""
    src = os.environ if env is None else env
    return {k: v for k, v in src.items() if k in _KEEP or not k.startswith(_DROP_PREFIXES)}


def available() -> bool:
    """`claude` 실행 파일이 PATH에 있는가."""
    return shutil.which(EXECUTABLE) is not None


def logged_in() -> bool | None:
    """`claude auth status`의 `loggedIn`. 실행하지 못했거나 읽지 못하면 None이다."""
    try:
        proc = subprocess.run(  # noqa: S603, S607 - 셸 없이 목록으로 실행한다
            [EXECUTABLE, "auth", "status"], capture_output=True, timeout=STATUS_TIMEOUT,
            shell=False, check=False, env=clean_env(),
        )
        data = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None
    value = data.get("loggedIn") if isinstance(data, dict) else None
    return value if isinstance(value, bool) else None


def _parse(stdout: bytes) -> Any:
    """표준 출력의 JSON. 앞에 경고 줄이 섞였으면 마지막 줄만 다시 읽는다. 못 읽으면 None이다."""
    text = stdout.decode("utf-8", errors="replace").strip()
    for candidate in (text, text.rsplit("\n", 1)[-1]):
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return None


def _message(messages: list[dict[str, str]], role: str) -> str:
    return "\n\n".join(m.get("content", "") for m in messages if m.get("role") == role)


def _count(usage: Any, names: tuple[str, ...]) -> int | None:
    if not isinstance(usage, dict):
        return None
    values = [usage.get(n) for n in names]
    values = [v for v in values if isinstance(v, int) and not isinstance(v, bool) and v >= 0]
    return sum(values) if values else None


class ClaudeCodeAdapter:
    def __init__(self, alias: str, conf: ModelAlias, *, timeout: float = DEFAULT_TIMEOUT):
        self.alias = alias
        self.external = conf.external
        self._model = conf.model or ""
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"ClaudeCodeAdapter({self.alias!r})"

    def _argv(self, system: str) -> list[str]:
        return [
            EXECUTABLE, "-p", "--model", self._model, "--tools", "", "--system-prompt", system,
            "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
            "--disable-slash-commands", "--output-format", "json",
        ]

    #: 폴더 안의 파일을 읽고 찾는 도구를 쓸 수 있다(`loop.dig`가 본다)
    can_browse = True

    def browse(self, system: str, user: str, cwd: str, *, timeout: float = 900.0) -> Reply:
        """`cwd` 안에서 읽기·찾기 도구만 쓰게 하고 마지막 글을 돌려준다. 쓰기와 실행 도구는 주지 않는다."""
        argv = [EXECUTABLE, "-p", "--model", self._model, "--tools", "Read,Grep,Glob",
                "--allowedTools", "Read,Grep,Glob", "--system-prompt", system, "--setting-sources", "",
                "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands",
                "--output-format", "json"]
        started = time.monotonic()
        try:
            proc = subprocess.run(  # noqa: S603 - 셸 없이 목록으로 실행한다
                argv, input=user.encode("utf-8"), capture_output=True, timeout=timeout, shell=False, check=False,
                env=clean_env(), cwd=cwd)
        except subprocess.TimeoutExpired:
            raise LLMError("transport", f"{self.alias}: 시간 초과") from None
        except OSError as e:
            raise LLMError("transport", f"{self.alias}: 명령을 실행하지 못했다({type(e).__name__})") from None
        data = _parse(proc.stdout)
        if proc.returncode != 0 or not isinstance(data, dict) or data.get("is_error"):
            raise LLMError("transport", f"{self.alias}: 종료 코드 {proc.returncode}")
        text = data.get("result") if isinstance(data.get("result"), str) else ""
        if not text.strip():
            raise LLMError("empty", f"{self.alias}: 빈 출력")
        usage = data.get("usage")
        return Reply(text=text, tokens_in=_count(usage, ("input_tokens", "cache_creation_input_tokens",
                                                         "cache_read_input_tokens")),
                     tokens_out=_count(usage, ("output_tokens",)), seconds=time.monotonic() - started)

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Reply:
        system = _message(messages, "system")
        user = _message(messages, "user")
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="tele-claude-") as cwd:
                proc = subprocess.run(  # noqa: S603 - 셸 없이 목록으로 실행한다
                    self._argv(system), input=user.encode("utf-8"), capture_output=True, timeout=self._timeout,
                    shell=False, check=False, env=clean_env(), cwd=cwd,
                )
        except subprocess.TimeoutExpired:
            raise LLMError("transport", f"{self.alias}: 시간 초과") from None
        except OSError as e:
            raise LLMError("transport", f"{self.alias}: claude 명령을 실행하지 못했다({type(e).__name__})") from None
        seconds = time.monotonic() - started

        data = _parse(proc.stdout or b"")
        result = data.get("result") if isinstance(data, dict) else None
        result = result if isinstance(result, str) else ""
        is_error = bool(data.get("is_error")) if isinstance(data, dict) else False

        if proc.returncode != 0 or is_error:
            # result의 글은 오류 글에 옮기지 않는다. 로그인 문제인지만 가린다.
            # JSON 없이 표준 오류로만 알리는 경우도 있어 표준 오류도 본다(글은 옮기지 않는다).
            low = result.lower() + "\n" + (proc.stderr or b"").decode("utf-8", errors="replace").lower()
            hint = f". {LOGIN_HINT}" if any(m in low for m in _LOGIN_MARKS) else ""
            what = f"종료 코드 {proc.returncode}" if proc.returncode != 0 else "CLI가 오류를 알렸다"
            raise LLMError("transport", f"{self.alias}: {what}{hint}")
        if not isinstance(data, dict):
            raise LLMError("transport", f"{self.alias}: 출력이 JSON 객체가 아니다")
        if not result.strip():
            raise LLMError("empty", f"{self.alias}: 빈 출력")
        usage = data.get("usage")
        return Reply(text=result, tokens_in=_count(usage, _USAGE_IN),
                     tokens_out=_count(usage, ("output_tokens",)), seconds=seconds)


__all__ = ["ClaudeCodeAdapter", "LOGIN_HINT", "available", "clean_env", "logged_in"]
