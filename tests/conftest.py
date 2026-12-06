from __future__ import annotations

from pathlib import Path

import pytest

from telescope_cli.config import Config, parse_config

FAKE_KEY = "sk-test-FAKE-0123456789abcdef"
KEY_ENV = "TELE_TEST_FAKE_KEY"


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """테스트마다 사용자 설정을 임시 경로로 돌린다. 실제 ~/.config는 건드리지 않는다."""
    path = tmp_path / "cfg" / "config.toml"
    monkeypatch.setenv("TELE_CONFIG", str(path))
    return path


@pytest.fixture
def config_path(_isolated_config: Path) -> Path:
    return _isolated_config


@pytest.fixture
def fake_key(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    return FAKE_KEY


@pytest.fixture
def config() -> Config:
    return parse_config(
        {
            "models": {
                "local-a": {"adapter": "openai", "base_url": "http://localhost:8000/v1", "model": "m"},
                "api-a": {
                    "adapter": "openai", "base_url": "https://api.example.invalid/v1", "model": "big",
                    "external": True, "api_key_env": KEY_ENV,
                },
            },
            "connectors": {"dart": {"api_key_env": "TELE_TEST_DART_KEY"}},
        }
    )
