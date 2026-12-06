"""가짜 모델, 고장 모델, 가짜 전송. 테스트는 네트워크와 실제 모델을 쓰지 않는다."""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx

from telescope_cli.llm.base import LLMError, Reply


class FakeLLM:
    """정해 둔 응답을 차례로 낸다. 응답이 `LLMError`면 그것을 낸다. 받은 메시지를 모은다."""

    def __init__(self, script: list[Any] | None = None, *, alias: str = "local-a", external: bool = False,
                 tokens_in: int | None = None):
        self.alias = alias
        self.external = external
        self.script = list(script or [])
        self.received: list[list[dict[str, str]]] = []
        self.schemas: list[dict[str, Any]] = []
        self.tokens_in = tokens_in

    @property
    def calls(self) -> int:
        return len(self.received)

    def _next(self) -> Any:
        if not self.script:
            raise AssertionError("FakeLLM: 준비한 응답이 모자란다")
        return self.script.pop(0)

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Reply:
        self.received.append([dict(m) for m in messages])
        self.schemas.append(schema)
        out = self._next()
        if isinstance(out, LLMError):
            raise out
        if isinstance(out, dict):
            out = json.dumps(out, ensure_ascii=False)
        return Reply(text=out, tokens_in=self.tokens_in, tokens_out=None, seconds=0.0)


class _Broken(FakeLLM):
    def __init__(self, reply: Any, **kw: Any):
        super().__init__([], **kw)
        self._reply = reply

    def _next(self) -> Any:
        return self._reply


class SchemaBreaker(_Broken):
    """필수 필드가 빠진 객체를 낸다."""

    def __init__(self, **kw: Any):
        super().__init__({"unexpected": 1}, **kw)


class UnknownHandle(_Broken):
    """번호표에 없는 번호를 낸다. `field`는 번호를 넣을 필드다."""

    def __init__(self, field: str = "ref", value: str = "L999", wrap: str | None = None,
                 base: dict[str, Any] | None = None, **kw: Any):
        item = {**(base or {}), field: value}
        super().__init__({wrap: [item]} if wrap else item, **kw)


class OutOfList(_Broken):
    """닫힌 목록 밖의 값을 낸다."""

    def __init__(self, field: str = "kind", value: str = "nonsense", base: dict[str, Any] | None = None, **kw: Any):
        super().__init__({**(base or {}), field: value}, **kw)


class Repeater(_Broken):
    """항상 같은 응답을 낸다."""

    def __init__(self, reply: Any, **kw: Any):
        super().__init__(reply, **kw)


class Silent(_Broken):
    """빈 글을 낸다."""

    def __init__(self, **kw: Any):
        super().__init__("   ", **kw)


def fake_transport(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


class CapturingAdapter(FakeLLM):
    """받은 메시지 전체를 글로 모은다. 외부 전송 별칭용과 내부 별칭용을 따로 끼운다."""

    def __init__(self, external: bool, reply: Any, *, alias: str):
        super().__init__([], alias=alias, external=external)
        self._reply = reply

    def _next(self) -> Any:
        return self._reply(self) if callable(self._reply) else self._reply

    @property
    def text(self) -> str:
        return "\n".join(m["content"] for call in self.received for m in call)

    def assert_absent(self, strings: list[str]) -> None:
        found = [s for s in strings if s in self.text]
        assert not found, f"{self.alias}가 받은 내용에 표지 문자열이 있다: {found}"
