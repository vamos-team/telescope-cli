from __future__ import annotations

from pathlib import Path

import pytest
import tomli_w

from telescope_cli.config import Config
from telescope_cli.workspace import (
    FOLDERS, Workspace, WorkspaceError, create_workspace, find_workspace, parse_settings,
)


def _ws(tmp_path: Path, **kw) -> Workspace:
    return create_workspace(tmp_path / "w", as_of="2026-12-05", model="local-a", internal_model="local-a", **kw)


def test_create_makes_folders_and_files(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    for name in FOLDERS:
        assert (ws.root / name).is_dir()
    assert ws.toml_path.exists() and ws.notes_md.read_text() == ""
    s = ws.settings
    assert s.mode == "external" and s.allow_external is True and s.permission == "ask"


def test_create_refuses_existing(tmp_path: Path) -> None:
    _ws(tmp_path)
    with pytest.raises(WorkspaceError):
        _ws(tmp_path)


def test_find_walks_up(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    deep = ws.root / "docs" / "x" / "y"
    deep.mkdir(parents=True)
    assert find_workspace(deep).root == ws.root


def test_find_explicit_and_missing(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    assert find_workspace(explicit=ws.root).root == ws.root
    with pytest.raises(WorkspaceError):
        find_workspace(explicit=tmp_path)
    with pytest.raises(WorkspaceError):
        find_workspace(tmp_path)


def _write(ws: Workspace, data: dict) -> None:
    ws.toml_path.write_text(tomli_w.dumps(data))


def test_bad_permission_and_date(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    base = {"as_of": "2026-12-05", "model": "m", "allow_external": True}
    _write(ws, {**base, "permission": "everything"})
    with pytest.raises(WorkspaceError) as e:
        ws.settings
    assert "permission" in str(e.value)
    _write(ws, {**base, "as_of": "2026-13-40"})
    with pytest.raises(WorkspaceError) as e:
        ws.settings
    assert "as_of" in str(e.value)
    _write(ws, {**base, "as_of": "20261205"})
    with pytest.raises(WorkspaceError):
        ws.settings


def test_unknown_key_rejected(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _write(ws, {"as_of": "2026-12-05", "model": "m", "allow_external": True, "modle": "x"})
    with pytest.raises(WorkspaceError) as e:
        ws.settings
    assert "modle" in str(e.value)


def test_model_for_without_roles(tmp_path: Path) -> None:
    s = _ws(tmp_path).settings
    assert s.roles == {}
    assert s.model_for("extract") == "local-a"
    with pytest.raises(WorkspaceError):
        s.model_for("cooking")


def test_model_for_with_roles() -> None:
    s = parse_settings({"as_of": "2026-12-05", "model": "a", "allow_external": True, "roles": {"agenda": "b"}})
    assert s.model_for("agenda") == "b" and s.model_for("synthesize") == "a"
    with pytest.raises(WorkspaceError):
        parse_settings({"as_of": "2026-12-05", "model": "a", "allow_external": True, "roles": {"chef": "b"}})


def test_settings_roundtrip(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    s = ws.settings
    s.roles = {"agenda": "api-a"}
    s.limits.max_fetch = 7
    s.packs = ["example"]
    ws.save_settings(s)
    assert ws.settings == s


# ---- 전송 모드 ----

def test_mode_default_from_allow_external() -> None:
    s = parse_settings({"as_of": "2026-12-05", "model": "a", "allow_external": True})
    assert s.mode == "external"
    s = parse_settings({"as_of": "2026-12-05", "model": "a", "allow_external": False, "internal_model": "a"})
    assert s.mode == "local"


def test_mode_pairs_rejected() -> None:
    with pytest.raises(WorkspaceError) as e:
        parse_settings({"as_of": "2026-12-05", "model": "a", "allow_external": False, "mode": "external"})
    assert "allow_external" in str(e.value)
    with pytest.raises(WorkspaceError) as e:
        parse_settings({"as_of": "2026-12-05", "model": "a", "allow_external": True, "mode": "local"})
    assert "internal_model" in str(e.value)
    with pytest.raises(WorkspaceError):  # mode가 없고 외부 전송을 막았는데 internal_model도 없음
        parse_settings({"as_of": "2026-12-05", "model": "a", "allow_external": False})


def test_check_mode_with_config(tmp_path: Path, config: Config) -> None:
    s = parse_settings({"as_of": "2026-12-05", "model": "api-a", "allow_external": True, "mode": "local", "internal_model": "api-a"})
    with pytest.raises(WorkspaceError) as e:
        s.check_mode(config)
    assert "외부 전송" in str(e.value)
    s = parse_settings({"as_of": "2026-12-05", "model": "api-a", "allow_external": False, "internal_model": "local-a"})
    with pytest.raises(WorkspaceError):
        s.check_mode(config)
    s = parse_settings({"as_of": "2026-12-05", "model": "ghost", "allow_external": True})
    with pytest.raises(WorkspaceError) as e:
        s.check_mode(config)
    assert "ghost" in str(e.value)
    parse_settings({"as_of": "2026-12-05", "model": "api-a", "allow_external": True, "internal_model": "local-a"}).check_mode(config)


def test_paths_are_inside_root(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    paths = [
        ws.raw_path("dart-20261114-3f9c1a2b", "xml"), ws.text_file("d", "s0001"), ws.table_file("d", "s0002"),
        ws.agenda_file, ws.claims_file, ws.marks_file, ws.rejected_file, ws.calls_file, ws.pending_file,
        ws.run_file("r-0001"), ws.report_file("rp0001"), ws.run_flag, ws.stop_flag, ws.aliases_file,
    ]
    for p in paths:
        assert ws.root in p.parents
    assert ws.raw_path("d", ".pdf").name == "d.pdf"
