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


FIXTURES = Path(__file__).parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture
def ws(tmp_path: Path):
    from telescope_cli.workspace import create_workspace
    return create_workspace(tmp_path / "w", as_of="2026-12-05", model="local-a", internal_model="local-a")


@pytest.fixture
def ingest_fixture(ws):
    """지어낸 자료 하나를 적재하고 IngestResult를 돌려준다."""
    from telescope_cli.ingest import store

    def _ingest(name: str, *, fmt: str = "xml_generic", date: str = "2026-11-28", label: str = "public", **kw):
        return store.ingest(ws, fixture_bytes(name), connector="local", fmt=fmt, ext="xml", title=name,
                            label=label, published_date=date, ref=name, **kw)

    return _ingest
