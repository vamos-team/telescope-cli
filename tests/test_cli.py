from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from telescope_cli import jsonl
from telescope_cli.cli import app
from telescope_cli.config import load_config
from telescope_cli.workspace import FOLDERS, Workspace
from tests.conftest import KEY_ENV

runner = CliRunner()


def _init(*extra: str):
    return runner.invoke(app, ["init", "--alias", "local-a", "--adapter", "openai",
                               "--base-url", "http://localhost:8000/v1", "--model", "m", *extra])


def test_init_creates_and_refuses_duplicate(config_path: Path) -> None:
    r = _init()
    assert r.exit_code == 0, r.output
    assert "local-a" in load_config().models
    r = _init()
    assert r.exit_code == 1 and "--force" in r.output
    assert _init("--force").exit_code == 0
    r = runner.invoke(app, ["init", "--alias", "api-a", "--base-url", "https://x.invalid/v1", "--model", "big", "--external"])
    assert r.exit_code == 0
    assert sorted(load_config().models) == ["api-a", "local-a"]


def test_init_refuses_key_as_env_name(config_path: Path) -> None:
    r = _init("--api-key-env", "sk-live-123456")
    assert r.exit_code == 1
    assert not config_path.exists() or "sk-live-123456" not in config_path.read_text()


def test_init_command_adapter_needs_command() -> None:
    r = runner.invoke(app, ["init", "--alias", "cmd-a", "--adapter", "command"])
    assert r.exit_code == 1 and "command" in r.output


def test_new_and_status(tmp_path: Path) -> None:
    assert _init().exit_code == 0
    demo = tmp_path / "demo"
    r = runner.invoke(app, ["new", str(demo), "--as-of", "2026-12-05", "--model", "local-a", "--mode", "external"])
    assert r.exit_code == 0, r.output
    for name in FOLDERS:
        assert (demo / name).is_dir()
    assert (demo / "tele.toml").exists() and (demo / "NOTES.md").exists()
    r = runner.invoke(app, ["--workspace", str(demo), "status"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[0] == "전송 모드: external"
    r = runner.invoke(app, ["--workspace", str(demo), "status", "--json"])
    data = json.loads(r.output)
    assert data["mode"] == "external"
    assert data["documents"] == data["claims"] == data["rejected"] == data["pending"] == 0
    assert set(data["nodes"].values()) == {0} and data["running"] is False


def test_new_without_mode_non_tty_is_external(tmp_path: Path) -> None:
    _init()
    r = runner.invoke(app, ["new", str(tmp_path / "d"), "--model", "local-a"])
    assert r.exit_code == 0, r.output
    assert Workspace(tmp_path / "d").settings.mode == "external"


def test_new_local_needs_internal_model(tmp_path: Path) -> None:
    runner.invoke(app, ["init", "--alias", "api-a", "--base-url", "https://x.invalid/v1", "--model", "big", "--external"])
    r = runner.invoke(app, ["new", str(tmp_path / "d"), "--model", "api-a", "--mode", "local"])
    assert r.exit_code == 1 and "internal" in r.output
    assert not (tmp_path / "d" / "tele.toml").exists()
    _init()
    r = runner.invoke(app, ["new", str(tmp_path / "d"), "--model", "api-a", "--mode", "local", "--internal-model", "local-a"])
    assert r.exit_code == 0, r.output
    s = Workspace(tmp_path / "d").settings
    assert s.mode == "local" and s.internal_model == "local-a"


def test_new_refuses_existing(tmp_path: Path) -> None:
    _init()
    args = ["new", str(tmp_path / "d"), "--model", "local-a", "--mode", "external"]
    assert runner.invoke(app, args).exit_code == 0
    r = runner.invoke(app, args)
    assert r.exit_code == 1 and "이미" in r.output


def test_status_finds_workspace_upward(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init()
    runner.invoke(app, ["new", str(tmp_path / "d"), "--model", "local-a", "--mode", "external"])
    sub = tmp_path / "d" / "docs"
    monkeypatch.chdir(sub)
    r = runner.invoke(app, ["status"])
    assert r.exit_code == 0 and r.output.startswith("전송 모드: external")


def test_status_counts(tmp_path: Path) -> None:
    _init()
    runner.invoke(app, ["new", str(tmp_path / "d"), "--model", "local-a", "--mode", "external"])
    ws = Workspace(tmp_path / "d")
    jsonl.append(ws.agenda_file, {"node_id": "a0001", "status": "open"})
    jsonl.append(ws.agenda_file, {"node_id": "a0001", "status": "answered"})
    jsonl.append(ws.claims_file, {"claim_id": "c000001", "supersedes": None})
    jsonl.append(ws.claims_file, {"claim_id": "c000002", "supersedes": "c000001"})
    jsonl.append(ws.pending_file, {"req_id": "p000001", "status": "pending"})
    data = json.loads(runner.invoke(app, ["--workspace", str(ws.root), "status", "--json"]).output)
    assert data["nodes"]["answered"] == 1 and data["nodes"]["open"] == 0
    assert data["claims"] == 1 and data["pending"] == 1


def test_fake_key_never_appears(tmp_path: Path, config_path: Path, fake_key: str) -> None:
    r = runner.invoke(app, ["init", "--alias", "api-a", "--base-url", "https://x.invalid/v1", "--model", "big",
                            "--external", "--api-key-env", KEY_ENV])
    assert r.exit_code == 0, r.output
    _init()
    r = runner.invoke(app, ["new", str(tmp_path / "d"), "--model", "api-a", "--internal-model", "local-a", "--mode", "external"])
    assert r.exit_code == 0, r.output
    status = runner.invoke(app, ["--workspace", str(tmp_path / "d"), "status", "--json"])
    from telescope_cli.runlog import start_run
    run = start_run(Workspace(tmp_path / "d"), root=None, roles={}, prompt_hashes={})
    for text in (config_path.read_text(), (tmp_path / "d" / "tele.toml").read_text(), status.output, run.path.read_text()):
        assert fake_key not in text
    assert KEY_ENV in config_path.read_text()  # 이름만 남는다
