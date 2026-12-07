"""모델 규약: (messages, JSON 스키마) → 글. 하네스가 모델에 기대는 것은 이것뿐이다(00).

어댑터는 `LLMError`만 낸다. 오류 글에는 키, 인증 헤더, 응답 본문을 넣지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from ..config import Config

ERROR_KINDS = ("transport", "empty")


@dataclass(frozen=True)
class Reply:
    text: str
    tokens_in: int | None = None
    tokens_out: int | None = None
    seconds: float = 0.0


class LLMError(Exception):
    """어댑터가 내는 유일한 예외. `kind`는 `transport` 또는 `empty`다."""

    def __init__(self, kind: str, message: str = ""):
        if kind not in ERROR_KINDS:
            raise ValueError(f"모르는 LLMError 종류다: {kind!r}")
        super().__init__(message or kind)
        self.kind = kind


class LLM(Protocol):
    alias: str
    external: bool

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Reply: ...


def make(alias: str, config: Config, **kwargs: Any) -> LLM:
    """사용자 설정의 `adapter`로 어댑터를 고른다. `kwargs`는 어댑터에 그대로 넘긴다(테스트의 가짜 전송 등)."""
    conf = config.model(alias)
    if conf.adapter == "openai":
        from .openai_compat import OpenAICompat
        return OpenAICompat(alias, conf, **kwargs)
    if conf.adapter == "command":
        from .command import CommandAdapter
        return CommandAdapter(alias, conf, **kwargs)
    if conf.adapter == "claude":
        from .claude_code import ClaudeCodeAdapter
        return ClaudeCodeAdapter(alias, conf, **kwargs)
    raise ValueError(f"모르는 어댑터다: {conf.adapter!r}")   # pragma: no cover - 설정 검증이 먼저 막는다


__all__ = ["ERROR_KINDS", "LLM", "LLMError", "Reply", "make"]
