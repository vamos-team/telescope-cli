from __future__ import annotations

from pathlib import Path

import pytest

from telescope_cli.config import (
    Config, ConfigError, config_path as resolve_config_path, load_config, parse_config, read_key, save_config,
)
from tests.conftest import FAKE_KEY, KEY_ENV


def test_tele_config_env_is_used(config_path: Path) -> None:
    assert resolve_config_path() == config_path


def test_missing_file_is_empty_config(config_path: Path) -> None:
    assert not config_path.exists()
    assert load_config().models == {}


def test_roundtrip(config: Config, config_path: Path) -> None:
    save_config(config)
    again = load_config()
    assert again == config
    assert oct(config_path.stat().st_mode & 0o777) == "0o600"


def test_unknown_alias_lists_known(config: Config) -> None:
    with pytest.raises(ConfigError) as e:
        config.model("nope")
    assert "api-a" in str(e.value) and "local-a" in str(e.value)


def test_unknown_adapter_rejected() -> None:
    with pytest.raises(ConfigError) as e:
        parse_config({"models": {"x": {"adapter": "grpc", "base_url": "u", "model": "m"}}})
    assert "models.x.adapter" in str(e.value)


def test_command_adapter_requires_command() -> None:
    with pytest.raises(ConfigError) as e:
        parse_config({"models": {"cmd-a": {"adapter": "command"}}})
    assert "cmd-a" in str(e.value) and "command" in str(e.value)


def test_openai_adapter_requires_base_url_and_model() -> None:
    with pytest.raises(ConfigError) as e:
        parse_config({"models": {"o": {"adapter": "openai"}}})
    assert "base_url" in str(e.value) and "model" in str(e.value)


def test_connector_lookup(config: Config) -> None:
    assert config.connector("dart") == {"api_key_env": "TELE_TEST_DART_KEY"}
    assert config.connector("web") == {}


def test_key_like_env_name_rejected_on_write(config: Config) -> None:
    data = config.model_dump()
    data["models"]["local-a"]["api_key_env"] = FAKE_KEY
    with pytest.raises(ConfigError) as e:
        parse_config(data)
    assert FAKE_KEY not in str(e.value)
    # 검증을 건너뛰고 만든 객체도 쓰기에서 다시 걸린다
    bad = Config.model_construct(models=config.models, connectors={"dart": {"api_key_env": "sk-abc"}})
    with pytest.raises(ConfigError):
        save_config(bad)


def test_key_value_never_stored(config: Config, config_path: Path, fake_key: str) -> None:
    assert read_key(KEY_ENV) == fake_key
    save_config(config)
    assert fake_key not in config_path.read_text()
    assert fake_key not in repr(load_config())
    assert fake_key not in load_config().model_dump_json()


def test_read_key_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV, raising=False)
    assert read_key(KEY_ENV) is None
    assert read_key("") is None


def test_key_env_names(config: Config) -> None:
    assert config.key_env_names() == sorted([KEY_ENV, "TELE_TEST_DART_KEY"])


def test_read_key_strips_pasted_whitespace(monkeypatch):
    from telescope_cli.config import read_key
    monkeypatch.setenv("TELE_TEST_PASTED", "  abc123\n")
    assert read_key("TELE_TEST_PASTED") == "abc123"
    monkeypatch.setenv("TELE_TEST_PASTED", " \n")
    assert read_key("TELE_TEST_PASTED") is None
