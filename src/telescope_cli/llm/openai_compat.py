"""OpenAI 호환 HTTP 어댑터.

`<base_url>/chat/completions`에 `model`과 `messages`만 보낸다. JSON 강제 출력, 도구 호출, 스트리밍,
공급자의 검색 기능을 요청하지 않는다. 스키마는 프롬프트의 글로만 전달된다(`schema` 인자는 보내지 않는다).
키는 `api_key_env`가 가리키는 환경 변수에서 호출할 때마다 읽고, 오류 글과 반환값에 넣지 않는다.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from ..config import ModelAlias, read_key
from .base import LLMError, Reply

DEFAULT_TIMEOUT = 120.0


class OpenAICompat:
    def __init__(self, alias: str, conf: ModelAlias, *, transport: httpx.BaseTransport | None = None,
                 timeout: float = DEFAULT_TIMEOUT):
        self.alias = alias
        self.external = conf.external
        self._conf = conf
        self._transport = transport
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"OpenAICompat({self.alias!r})"

    def _url(self) -> str:
        return str(self._conf.base_url).rstrip("/") + "/chat/completions"

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Reply:  # noqa: ARG002
        body = {"model": self._conf.model, "messages": [{"role": m["role"], "content": m["content"]} for m in messages]}
        headers = {"Content-Type": "application/json"}
        key = read_key(self._conf.api_key_env)
        if key:
            headers["Authorization"] = f"Bearer {key}"
        started = time.monotonic()
        try:
            with httpx.Client(transport=self._transport, timeout=self._timeout) as client:
                resp = client.post(self._url(), json=body, headers=headers)
        except httpx.TimeoutException:
            raise LLMError("transport", f"{self.alias}: 시간 초과") from None
        except httpx.HTTPError as e:
            raise LLMError("transport", f"{self.alias}: 연결 실패({type(e).__name__})") from None
        except Exception as e:  # noqa: BLE001 - 헤더 인코딩, 주소 형식 등. 오류 글에 키나 주소가 실릴 수 있어 이름만 남긴다
            raise LLMError("transport", f"{self.alias}: 요청을 만들지 못했다({type(e).__name__})") from None
        finally:
            key = None
            headers.pop("Authorization", None)
        seconds = time.monotonic() - started
        if resp.status_code >= 400:
            raise LLMError("transport", f"{self.alias}: HTTP {resp.status_code}")
        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError("transport", f"{self.alias}: 응답 본문의 모양이 틀렸다") from None
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise LLMError("transport", f"{self.alias}: 응답 본문의 모양이 틀렸다")
        if not content.strip():
            raise LLMError("empty", f"{self.alias}: 빈 응답")
        usage = data.get("usage") if isinstance(data, dict) else None
        return Reply(text=content, tokens_in=_int(usage, "prompt_tokens"), tokens_out=_int(usage, "completion_tokens"),
                     seconds=seconds)


def _int(usage: Any, key: str) -> int | None:
    if not isinstance(usage, dict):
        return None
    v = usage.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


__all__ = ["OpenAICompat"]
