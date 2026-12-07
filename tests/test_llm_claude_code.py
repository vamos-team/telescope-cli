from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from telescope_cli.config import ConfigError, parse_config
from telescope_cli.llm import claude_code
from telescope_cli.llm.base import LLMError, make
from telescope_cli.llm.claude_code import ClaudeCodeAdapter, clean_env

MSGS = [{"role": "system", "content": "시스템 글"}, {"role": "user", "content": "사용자 글"}]


def cfg(**kw):
    return parse_config({"models": {"cc-a": {"adapter": "claude", "model": "sonnet", "external": True, **kw}}})


def out(result="{\"a\": 1}", is_error=False, usage=None) -> bytes:
    usage = usage if usage is not None else {
        "input_tokens": 3, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 200, "output_tokens": 7}
    return json.dumps({"is_error": is_error, "result": result, "usage": usage}, ensure_ascii=False).encode()


class FakeRun:
    """subprocess.run 대역. 부른 인자를 남기고 정해 둔 결과를 돌려준다."""

    def __init__(self, stdout: bytes = b"", returncode: int = 0, exc: BaseException | None = None,
                 stderr: bytes = b"secret-ish detail"):
        self.stdout, self.returncode, self.exc, self.stderr = stdout, returncode, exc, stderr
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(stdout=self.stdout, stderr=self.stderr, returncode=self.returncode)


@pytest.fixture
def fake(monkeypatch):
    def install(**kw) -> FakeRun:
        run = FakeRun(**kw)
        monkeypatch.setattr(claude_code.subprocess, "run", run)
        return run
    return install


# ---------------------------------------------------------------- 설정

def test_config_needs_model_and_external() -> None:
    assert cfg().models["cc-a"].adapter == "claude"
    with pytest.raises(ConfigError, match="model"):
        parse_config({"models": {"cc-a": {"adapter": "claude", "external": True}}})
    with pytest.raises(ConfigError, match="external"):
        parse_config({"models": {"cc-a": {"adapter": "claude", "model": "sonnet"}}})
    with pytest.raises(ConfigError, match="external"):
        cfg(external=False)


def test_make_picks_adapter() -> None:
    llm = make("cc-a", cfg())
    assert isinstance(llm, ClaudeCodeAdapter) and llm.external is True and llm.alias == "cc-a"


# ---------------------------------------------------------------- 호출

def test_argv_stdin_and_reply(fake, monkeypatch) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    run = fake(stdout=out())
    r = make("cc-a", cfg()).complete(MSGS, {"type": "object"})
    argv, kw = run.calls[0]
    assert argv == [
        "claude", "-p", "--model", "sonnet", "--tools", "", "--system-prompt", "시스템 글",
        "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
        "--disable-slash-commands", "--output-format", "json",
    ]
    assert "--json-schema" not in argv
    assert kw["input"] == "사용자 글".encode("utf-8")
    assert kw["shell"] is False and kw["timeout"] == 300.0
    assert kw["cwd"] and "tele-claude-" in kw["cwd"]   # 작업 폴더가 아니라 빈 임시 폴더에서 돈다
    assert "CLAUDECODE" not in kw["env"]
    assert r.text == '{"a": 1}' and r.tokens_in == 213 and r.tokens_out == 7


def test_missing_usage_gives_none(fake) -> None:
    fake(stdout=json.dumps({"is_error": False, "result": "글"}).encode())
    r = make("cc-a", cfg()).complete(MSGS, {})
    assert r.text == "글" and r.tokens_in is None and r.tokens_out is None


def test_clean_env() -> None:
    env = {
        "PATH": "/bin", "HOME": "/h", "CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "x",
        "CLAUDE_CODE_OAUTH_TOKEN": "keep", "CLAUDE_AGENT_SDK_VERSION": "1", "ANTHROPIC_BASE_URL": "u",
        "ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t", "ANTHROPIC_MODEL": "m", "CLAUDE_CONFIG_DIR": "/c",
    }
    assert clean_env(env) == {
        "PATH": "/bin", "HOME": "/h", "CLAUDE_CODE_OAUTH_TOKEN": "keep", "ANTHROPIC_MODEL": "m",
        "CLAUDE_CONFIG_DIR": "/c",
    }
    assert "CLAUDECODE" in env   # 원본은 고치지 않는다


# ---------------------------------------------------------------- 실패

def test_is_error_is_transport(fake) -> None:
    fake(stdout=out(result="본문-비밀", is_error=True))
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert e.value.kind == "transport" and "본문-비밀" not in str(e.value) and "로그인" not in str(e.value)


def test_nonzero_exit_is_transport(fake) -> None:
    fake(stdout=b"", returncode=2)
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert e.value.kind == "transport" and "2" in str(e.value) and "secret-ish" not in str(e.value)


@pytest.mark.parametrize("result", ["Failed to authenticate. API Error: 401", "Not logged in · Please run claude auth login"])
@pytest.mark.parametrize("returncode", [0, 1])
def test_login_hint(fake, result, returncode) -> None:
    fake(stdout=out(result=result, is_error=True), returncode=returncode)
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert e.value.kind == "transport"
    assert "Claude Code에 로그인되어 있지 않다. 터미널에서 claude auth login 을 한 번 실행한다" in str(e.value)


def test_login_hint_from_stderr_only(fake) -> None:
    fake(stdout=b"", returncode=1, stderr=b"Please run claude auth login (detail-xyz)")
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert e.value.kind == "transport" and claude_code.LOGIN_HINT in str(e.value) and "detail-xyz" not in str(e.value)


def test_warning_lines_before_json(fake) -> None:
    fake(stdout=b"warning: something\n" + out(result="글"))
    assert make("cc-a", cfg()).complete(MSGS, {}).text == "글"


def test_no_env_secret_in_error(fake, monkeypatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "tok-do-not-leak")
    run = fake(stdout=out(result="tok-do-not-leak", is_error=True), returncode=1, stderr=b"tok-do-not-leak")
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert "tok-do-not-leak" not in str(e.value)
    assert run.calls[0][1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-do-not-leak"


@pytest.mark.parametrize("stdout", [b"not json", b"", b"[1, 2]"])
def test_not_json_is_transport(fake, stdout) -> None:
    fake(stdout=stdout)
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert e.value.kind == "transport"


@pytest.mark.parametrize("result", ["", "  \n"])
def test_empty_result(fake, result) -> None:
    fake(stdout=out(result=result))
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert e.value.kind == "empty"


def test_timeout_and_oserror(fake) -> None:
    fake(exc=subprocess.TimeoutExpired(cmd="claude", timeout=300))
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert e.value.kind == "transport" and "시간 초과" in str(e.value)
    fake(exc=FileNotFoundError("claude"))
    with pytest.raises(LLMError) as e:
        make("cc-a", cfg()).complete(MSGS, {})
    assert e.value.kind == "transport"


# ---------------------------------------------------------------- available, logged_in

def test_available(monkeypatch) -> None:
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: "/usr/local/bin/claude" if name == "claude" else None)
    assert claude_code.available() is True
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: None)
    assert claude_code.available() is False


def test_logged_in(fake, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    run = fake(stdout=json.dumps({"loggedIn": True, "authMethod": "x"}).encode())
    assert claude_code.logged_in() is True
    argv, kw = run.calls[0]
    assert argv == ["claude", "auth", "status"] and kw["timeout"] == 5.0 and kw["shell"] is False
    assert "ANTHROPIC_API_KEY" not in kw["env"]
    fake(stdout=json.dumps({"loggedIn": False}).encode(), returncode=1)
    assert claude_code.logged_in() is False


@pytest.mark.parametrize("kw", [
    {"stdout": b"not json"}, {"stdout": b"{}"}, {"stdout": b'{"loggedIn": "yes"}'},
    {"exc": subprocess.TimeoutExpired(cmd="claude", timeout=5)}, {"exc": FileNotFoundError("claude")},
])
def test_logged_in_unknown(fake, kw) -> None:
    fake(**kw)
    assert claude_code.logged_in() is None
