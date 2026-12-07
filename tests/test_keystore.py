"""키 보관(keystore): 가짜 security로만 확인한다. 실제 키체인에 닿지 않는다."""

from __future__ import annotations

import subprocess

import pytest

from telescope_cli import keystore
from telescope_cli.config import read_key
from telescope_cli.ops import session

NAME = "TELE_TEST_STORE_KEY"
VALUE = "sk-test-FAKE-keystore-0123"


class FakeSecurity:
    """`/usr/bin/security`의 세 하위 명령만 흉내 낸다."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.fail_add = False
        self.raise_on_add: Exception | None = None
        self.find_error: object = None          # 예외 또는 종료 코드

    def __call__(self, args, **kw):
        assert args[0] == keystore.SECURITY
        assert kw.get("check") is False
        self.calls.append(list(args))
        sub = args[1]
        assert args[args.index("-s") + 1] == keystore.SERVICE
        name = args[args.index("-a") + 1]
        if sub == "find-generic-password":
            if isinstance(self.find_error, Exception):
                raise self.find_error
            if isinstance(self.find_error, int):
                return subprocess.CompletedProcess(args, self.find_error, stdout="", stderr="locked")
            if name in self.items:
                return subprocess.CompletedProcess(args, 0, stdout=self.items[name] + "\n", stderr="")
            return subprocess.CompletedProcess(args, 44, stdout="", stderr="not found")
        if sub == "add-generic-password":
            if self.raise_on_add is not None:
                raise self.raise_on_add
            if self.fail_add:
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="denied")
            assert "-U" in args
            self.items[name] = args[args.index("-w") + 1]
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if sub == "delete-generic-password":
            if self.items.pop(name, None) is None:
                return subprocess.CompletedProcess(args, 44, stdout="", stderr="not found")
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        raise AssertionError(sub)

    def count(self, sub: str) -> int:
        return sum(1 for c in self.calls if c[1] == sub)


@pytest.fixture
def sec(monkeypatch: pytest.MonkeyPatch) -> FakeSecurity:
    fake = FakeSecurity()
    monkeypatch.delenv(keystore.ENV_DISABLE, raising=False)
    monkeypatch.delenv(NAME, raising=False)
    monkeypatch.setattr(keystore.sys, "platform", "darwin")
    monkeypatch.setattr(keystore.os.path, "exists", lambda p: True)
    monkeypatch.setattr(keystore.subprocess, "run", fake)
    keystore.clear_cache()
    return fake


def test_conftest_turns_keychain_off(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a, **k):
        raise AssertionError("키체인에 닿았다")
    monkeypatch.setattr(keystore.subprocess, "run", boom)
    assert keystore.available() is False
    assert keystore.get(NAME) is None
    assert keystore.delete(NAME) is False
    with pytest.raises(RuntimeError):
        keystore.set(NAME, VALUE)


def test_not_darwin_is_unavailable(sec: FakeSecurity, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keystore.sys, "platform", "linux")
    assert keystore.available() is False
    assert keystore.get(NAME) is None
    with pytest.raises(RuntimeError) as e:
        keystore.set(NAME, VALUE)
    assert VALUE not in str(e.value)
    assert sec.calls == []


def test_no_security_binary_is_unavailable(sec: FakeSecurity, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keystore.os.path, "exists", lambda p: False)
    assert keystore.available() is False
    assert keystore.get(NAME) is None


def test_set_get_delete_roundtrip(sec: FakeSecurity) -> None:
    assert keystore.available() is True
    assert keystore.get(NAME) is None
    keystore.set(NAME, f"  {VALUE}\n")
    assert sec.items[NAME] == VALUE            # 앞뒤 공백과 줄바꿈을 지우고 넣는다
    assert keystore.get(NAME) == VALUE
    assert keystore.delete(NAME) is True
    assert keystore.get(NAME) is None
    assert keystore.delete(NAME) is False


def test_lookup_is_cached_per_name(sec: FakeSecurity) -> None:
    sec.items[NAME] = VALUE
    assert keystore.get(NAME) == VALUE
    assert keystore.get(NAME) == VALUE
    assert keystore.get("TELE_TEST_OTHER") is None
    assert keystore.get("TELE_TEST_OTHER") is None      # 없다는 결과도 기억한다
    assert sec.count("find-generic-password") == 2
    keystore.set("TELE_TEST_OTHER", "v2")
    assert keystore.get("TELE_TEST_OTHER") == "v2"
    assert sec.count("find-generic-password") == 2      # set이 기억을 고쳤다


@pytest.mark.parametrize("bad", ["", "lower_case", "1ABC", "A-B", "_ABC", "A B", "TELE_KEY\n", VALUE])
def test_bad_name_rejected(sec: FakeSecurity, bad: str) -> None:
    with pytest.raises(ValueError) as e:
        keystore.set(bad, VALUE)
    assert VALUE not in str(e.value)
    assert keystore.get(bad) is None
    assert keystore.delete(bad) is False
    assert sec.calls == []


def test_empty_value_rejected(sec: FakeSecurity) -> None:
    with pytest.raises(ValueError):
        keystore.set(NAME, " \n")
    assert sec.calls == []


def test_failure_does_not_leak_value(sec: FakeSecurity) -> None:
    sec.fail_add = True
    with pytest.raises(RuntimeError) as e:
        keystore.set(NAME, VALUE)
    assert VALUE not in str(e.value) and "denied" not in str(e.value)
    sec.fail_add = False
    sec.raise_on_add = subprocess.TimeoutExpired([keystore.SECURITY, "-w", VALUE], 1)
    with pytest.raises(RuntimeError) as e:
        keystore.set(NAME, VALUE)
    assert VALUE not in str(e.value)
    assert e.value.__cause__ is None and e.value.__context__ is None   # 인자가 실린 예외를 달고 가지 않는다
    assert keystore.get(NAME) is None


def test_read_key_env_first_then_keychain(sec: FakeSecurity, monkeypatch: pytest.MonkeyPatch) -> None:
    sec.items[NAME] = VALUE
    monkeypatch.setenv(NAME, " from-env \n")
    assert read_key(NAME) == "from-env"
    assert sec.calls == []                      # 환경 변수에 값이 있으면 키체인을 보지 않는다
    assert session.key_source(NAME) == "env"
    monkeypatch.setenv(NAME, "  ")
    assert read_key(NAME) == VALUE
    assert session.key_source(NAME) == "keychain"
    assert session.env_is_set(NAME) is True


def test_no_keychain_env_skips_lookup(sec: FakeSecurity, monkeypatch: pytest.MonkeyPatch) -> None:
    sec.items[NAME] = VALUE
    assert read_key(NAME) == VALUE              # 기억에 올린 뒤에도
    monkeypatch.setenv(keystore.ENV_DISABLE, "1")
    assert read_key(NAME) is None               # 끄면 보지 않는다
    assert session.key_source(NAME) is None


def test_session_store_key(sec: FakeSecurity) -> None:
    assert session.key_source(NAME) is None
    assert session.env_is_set(NAME) is False
    session.store_key(NAME, VALUE + "\n")
    assert sec.items[NAME] == VALUE
    assert session.key_source(NAME) == "keychain"
    assert read_key(NAME) == VALUE
    with pytest.raises(ValueError):
        session.store_key("not a name", VALUE)
    assert session.key_source("") is None


def test_failed_lookup_is_not_cached(sec: FakeSecurity) -> None:
    """시간 초과나 잠긴 키체인은 '없음'으로 기억하지 않는다. 풀린 뒤에는 읽힌다."""
    sec.items[NAME] = VALUE
    sec.find_error = subprocess.TimeoutExpired([keystore.SECURITY], 1)
    assert keystore.get(NAME) is None
    sec.find_error = 51
    assert keystore.get(NAME) is None
    sec.find_error = None
    assert keystore.get(NAME) == VALUE
    assert sec.count("find-generic-password") == 3
