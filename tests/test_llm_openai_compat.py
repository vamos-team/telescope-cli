from __future__ import annotations

import json

import httpx
import pytest

from telescope_cli.llm.base import LLMError, make
from telescope_cli.llm.openai_compat import OpenAICompat
from tests.conftest import FAKE_KEY
from tests.fakes import fake_transport

MSGS = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]


def ok(body=None, usage=None):
    def handler(request: httpx.Request) -> httpx.Response:
        payload = {"choices": [{"message": {"role": "assistant", "content": body or '{"a": 1}'}}]}
        if usage:
            payload["usage"] = usage
        return httpx.Response(200, json=payload)
    return handler


def test_request_body_has_only_model_and_messages(config, fake_key) -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return ok(usage={"prompt_tokens": 7, "completion_tokens": 3})(request)

    llm = make("api-a", config, transport=fake_transport(handler))
    r = llm.complete(MSGS, {"type": "object"})
    assert r.text == '{"a": 1}' and r.tokens_in == 7 and r.tokens_out == 3
    assert seen["url"] == "https://api.example.invalid/v1/chat/completions"
    assert set(seen["body"]) == {"model", "messages"}            # JSON 강제 출력, 도구, 스트리밍 없음
    assert seen["body"]["model"] == "big" and seen["body"]["messages"] == MSGS
    assert seen["auth"] == f"Bearer {FAKE_KEY}"
    assert llm.external is True


def test_no_auth_header_without_key_env(config) -> None:
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        return ok()(request)

    r = make("local-a", config, transport=fake_transport(handler)).complete(MSGS, {})
    assert seen["auth"] is None and r.tokens_in is None


@pytest.mark.parametrize("status", [400, 401, 429, 500, 503])
def test_http_errors_are_transport_without_key(config, fake_key, status) -> None:
    def handler(request):
        return httpx.Response(status, text=f"error echo {request.headers.get('authorization')}")

    with pytest.raises(LLMError) as e:
        make("api-a", config, transport=fake_transport(handler)).complete(MSGS, {})
    assert e.value.kind == "transport" and str(status) in str(e.value)
    assert FAKE_KEY not in str(e.value) and FAKE_KEY not in repr(e.value)
    assert e.value.__cause__ is None


def test_timeout_and_connect_errors(config, fake_key) -> None:
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request):
        raise httpx.ConnectError(f"refused {FAKE_KEY}", request=request)

    for handler in (timeout, refused):
        with pytest.raises(LLMError) as e:
            make("api-a", config, transport=fake_transport(handler)).complete(MSGS, {})
        assert e.value.kind == "transport" and FAKE_KEY not in str(e.value)
        assert e.value.__cause__ is None


@pytest.mark.parametrize("payload", [{"nope": 1}, {"choices": []}, {"choices": [{"message": {"content": 3}}]}])
def test_bad_body_shape(config, payload) -> None:
    llm = make("local-a", config, transport=fake_transport(lambda r: httpx.Response(200, json=payload)))
    with pytest.raises(LLMError) as e:
        llm.complete(MSGS, {})
    assert e.value.kind == "transport"


def test_not_json_body_and_empty_content(config) -> None:
    llm = make("local-a", config, transport=fake_transport(lambda r: httpx.Response(200, text="<html>")))
    with pytest.raises(LLMError) as e:
        llm.complete(MSGS, {})
    assert e.value.kind == "transport"
    llm = make("local-a", config, transport=fake_transport(ok(body="  ")))
    with pytest.raises(LLMError) as e:
        llm.complete(MSGS, {})
    assert e.value.kind == "empty"


def test_adapter_object_holds_no_key(config, fake_key) -> None:
    llm = make("api-a", config, transport=fake_transport(ok()))
    llm.complete(MSGS, {})
    assert isinstance(llm, OpenAICompat)
    assert FAKE_KEY not in repr(vars(llm)) and FAKE_KEY not in repr(llm)


def test_request_build_errors_are_transport_without_echo(config, monkeypatch) -> None:
    import os
    env = config.model("api-a").api_key_env
    monkeypatch.setenv(env, "sk-한abc")                                     # 헤더로 인코딩되지 않는 키
    with pytest.raises(LLMError) as e:
        make("api-a", config, transport=fake_transport(ok())).complete(MSGS, {})
    assert e.value.kind == "transport" and "한" not in str(e.value) and e.value.__cause__ is None
    assert os.environ[env]
