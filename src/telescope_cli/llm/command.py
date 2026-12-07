"""외부 명령 어댑터: 표준 입력 → 표준 출력.

설정의 `command` 목록을 셸 없이 실행한다. 표준 입력에 `{"messages": […], "schema": {…}}` 하나를 주고
표준 출력 전체를 글로 읽는다(03의 U22). 0이 아닌 종료와 시간 초과는 `transport`, 빈 출력은 `empty`다.
토큰 수는 모른다(`None`). 오류 글에는 표준 오류의 내용을 넣지 않는다.
"""

from __future__ import annotations

import json
import subprocess
import time
from typing import Any

from ..config import ModelAlias
from .base import LLMError, Reply

DEFAULT_TIMEOUT = 300.0


class CommandAdapter:
    def __init__(self, alias: str, conf: ModelAlias, *, timeout: float = DEFAULT_TIMEOUT):
        self.alias = alias
        self.external = conf.external
        self._argv = list(conf.command or [])
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"CommandAdapter({self.alias!r})"

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Reply:
        # 미정: U22 — 입력 모양과 실패 표시는 기본 동작대로 둔다
        payload = json.dumps({"messages": messages, "schema": schema}, ensure_ascii=False)
        started = time.monotonic()
        try:
            proc = subprocess.run(  # noqa: S603 - 셸 없이 목록으로 실행한다
                self._argv, input=payload.encode("utf-8"), capture_output=True, timeout=self._timeout,
                shell=False, check=False,
            )
        except subprocess.TimeoutExpired:
            raise LLMError("transport", f"{self.alias}: 시간 초과") from None
        except OSError as e:
            raise LLMError("transport", f"{self.alias}: 명령을 실행하지 못했다({type(e).__name__})") from None
        seconds = time.monotonic() - started
        if proc.returncode != 0:
            raise LLMError("transport", f"{self.alias}: 종료 코드 {proc.returncode}")
        text = proc.stdout.decode("utf-8", errors="replace")
        if not text.strip():
            raise LLMError("empty", f"{self.alias}: 빈 출력")
        return Reply(text=text, tokens_in=None, tokens_out=None, seconds=seconds)


__all__ = ["CommandAdapter"]
