from __future__ import annotations

import json
import sys

import pytest

from telescope_cli.config import parse_config
from telescope_cli.llm.base import LLMError, make
from telescope_cli.llm.command import CommandAdapter

MSGS = [{"role": "system", "content": "시스템"}, {"role": "user", "content": "사용자"}]


def cfg(code: str, **kw):
    return parse_config({"models": {"cmd-a": {"adapter": "command", "command": [sys.executable, "-c", code], **kw}}})


ECHO = (
    "import sys, json; d = json.load(sys.stdin); "
    "print(json.dumps({'n': len(d['messages']), 'roles': [m['role'] for m in d['messages']], "
    "'schema': d['schema'], 'user': d['messages'][1]['content']}, ensure_ascii=False))"
)


def test_stdin_json_and_stdout_text() -> None:
    llm = make("cmd-a", cfg(ECHO))
    assert isinstance(llm, CommandAdapter) and llm.external is False
    r = llm.complete(MSGS, {"type": "object"})
    out = json.loads(r.text)
    assert out == {"n": 2, "roles": ["system", "user"], "schema": {"type": "object"}, "user": "사용자"}
    assert r.tokens_in is None and r.tokens_out is None


def test_nonzero_exit_is_transport() -> None:
    llm = make("cmd-a", cfg("import sys; sys.stderr.write('secret-ish detail'); sys.exit(3)"))
    with pytest.raises(LLMError) as e:
        llm.complete(MSGS, {})
    assert e.value.kind == "transport" and "3" in str(e.value) and "secret-ish" not in str(e.value)


def test_empty_output_is_empty() -> None:
    with pytest.raises(LLMError) as e:
        make("cmd-a", cfg("print('   ')")).complete(MSGS, {})
    assert e.value.kind == "empty"


def test_timeout_and_missing_program() -> None:
    llm = CommandAdapter("cmd-a", cfg("import time; time.sleep(5)").model("cmd-a"), timeout=0.2)
    with pytest.raises(LLMError) as e:
        llm.complete(MSGS, {})
    assert e.value.kind == "transport"
    conf = parse_config({"models": {"cmd-a": {"adapter": "command", "command": ["/nonexistent/tele-model"]}}})
    with pytest.raises(LLMError) as e:
        make("cmd-a", conf).complete(MSGS, {})
    assert e.value.kind == "transport"


def test_no_shell() -> None:
    # 셸을 거치면 `;` 뒤가 실행된다. 목록으로 실행하므로 인자 하나로 넘어간다.
    llm = make("cmd-a", cfg("import sys; print(sys.argv[1:])"))
    llm._argv.append("x; echo injected")
    assert json.loads(llm.complete(MSGS, {}).text.replace("'", '"')) == ["x; echo injected"]
