"""T14: formula, 로컬 formula 사본, 자료 경로, pyproject, 실행 환경 점검. brew와 네트워크를 쓰지 않는다."""

from __future__ import annotations

import hashlib
import importlib.util
import re
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from telescope_cli import config as cfg
from telescope_cli.cli import app
from telescope_cli.config import ConfigError, parse_config
from telescope_cli.llm import gate

REPO = Path(__file__).resolve().parents[1]
FORMULA = REPO / "packaging" / "telescope-cli.rb"
SDIST = REPO / "tests" / "fixtures" / "packaging" / "telescope_cli-0.0.0.tar.gz"


def _local_formula():
    spec = importlib.util.spec_from_file_location("local_formula", REPO / "packaging" / "local_formula.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- formula


def test_formula_has_deps_link_and_test_block():
    text = FORMULA.read_text(encoding="utf-8")
    assert "include Language::Python::Virtualenv" in text
    assert 'depends_on "python@3.12"' in text
    assert 'depends_on "ripgrep"' in text
    assert re.search(r'bin\.install_symlink\s+libexec/"bin/tele"', text)
    assert re.search(r"^\s*test do\b", text, re.MULTILINE)
    assert "def caveats" in text
    assert "# 미정: U7" in text and "# 미정: U32" in text


def test_formula_has_no_secrets_or_personal_paths():
    text = FORMULA.read_text(encoding="utf-8")
    assert not re.search(r"\bsk-[A-Za-z0-9_-]{8,}", text)
    assert not re.search(r"(?i)(api[_-]?key|token|secret|password)\s*[=:]\s*\"[^\"]+\"", text)
    assert not re.search(r"(?i)bearer\s+[A-Za-z0-9._-]{8,}", text)
    assert not re.search(r"/Users/|/home/|C:\\\\", text)
    assert not re.search(r"\b(10|192\.168|172\.(1[6-9]|2\d|3[01]))\.\d+\.\d+", text)


def test_local_formula_fills_url_and_sha(tmp_path: Path):
    before = FORMULA.read_bytes()
    out = tmp_path / "out"
    assert _local_formula().main([str(SDIST), "--out", str(out)]) == 0
    copy = (out / "telescope-cli.rb").read_text(encoding="utf-8")
    digest = hashlib.sha256(SDIST.read_bytes()).hexdigest()
    assert f'sha256 "{digest}"' in copy
    assert f'url "{SDIST.resolve().as_uri()}"' in copy
    assert copy.count('url "file://') == 1
    assert FORMULA.read_bytes() == before


# ---------------------------------------------------------------- 자료 경로


def test_data_dir_prefers_bundled_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pkg = tmp_path / "site" / "telescope_cli"
    pkg.mkdir(parents=True)
    fake_file = pkg / "config.py"
    monkeypatch.setattr(cfg, "__file__", str(fake_file))
    # _data가 없으면 레포 루트(패키지의 두 단계 위)
    assert cfg.data_dir() == tmp_path
    (pkg / "_data").mkdir()
    assert cfg.data_dir() == pkg / "_data"


def test_data_dir_in_source_tree_is_repo_root():
    assert cfg.data_dir() == REPO
    assert cfg.prompts_root() == REPO / "prompts"


def test_prompt_bundle_dir_name_or_absolute(tmp_path: Path):
    assert cfg.prompt_bundle_dir("default") == REPO / "prompts" / "default"
    assert cfg.prompt_bundle_dir(str(tmp_path)) == tmp_path


def test_missing_prompt_file_is_config_error_before_run(tmp_path: Path):
    bundle = tmp_path / "mine"
    bundle.mkdir()
    for t in cfg.PROMPT_FILES:
        if t != "choose":
            (bundle / f"{t}.md").write_text("x", encoding="utf-8")
    conf = parse_config({"models": {"a": {"adapter": "command", "command": ["true"], "prompts": str(bundle)}}})
    with pytest.raises(ConfigError, match="choose.md"):
        cfg.check_prompts(conf, ["a"])


def test_missing_prompt_stops_loop_before_run(tmp_path: Path):
    from telescope_cli.loop import machine
    from telescope_cli.workspace import create_workspace

    bundle = tmp_path / "half"
    bundle.mkdir()
    (bundle / "plan.md").write_text("x", encoding="utf-8")
    conf = parse_config({"models": {"a": {"adapter": "command", "command": ["true"], "prompts": str(bundle)}}})
    ws = create_workspace(tmp_path / "ws", as_of="2026-01-01", model="a", mode="external",
                          internal_model="a", allow_external=True, config=conf)
    with pytest.raises(ConfigError, match="interpret.md"):
        machine.open_run(ws, machine.LoopIO(config=conf), None)
    assert not list(ws.runs_dir.glob("*.jsonl"))


# ---------------------------------------------------------------- pyproject


def test_pyproject_script_and_force_include():
    data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["name"] == "telescope-cli"
    assert data["project"]["scripts"]["tele"] == "telescope_cli.cli:app"
    assert data["project"]["requires-python"] == ">=3.12"
    assert data["tool"]["hatch"]["version"]["path"] == "src/telescope_cli/__init__.py"
    fi = data["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert fi["prompts"] == "telescope_cli/_data/prompts"
    assert fi["packs"] == "telescope_cli/_data/packs"


def test_default_prompt_bundle_is_complete():
    assert tuple(cfg.PROMPT_FILES) == tuple(gate.STEP_TYPES)
    cfg.check_prompt_bundle(REPO / "prompts" / "default")
    assert len(list((REPO / "prompts" / "default").glob("*.md"))) >= 13


# ---------------------------------------------------------------- 실행 환경


def test_init_without_ripgrep_fails_with_hint(monkeypatch: pytest.MonkeyPatch, config_path: Path):
    import shutil
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None if name == "rg" else real(name, *a, **k))
    res = CliRunner().invoke(app, ["init", "--alias", "a", "--adapter", "command", "--command", "true"])
    assert res.exit_code == 1
    assert "brew install ripgrep" in res.output
    assert not config_path.exists()


def test_help_without_user_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TELE_CONFIG", str(tmp_path / "none" / "config.toml"))
    monkeypatch.chdir(tmp_path)
    res = CliRunner().invoke(app, ["--help"])
    assert res.exit_code == 0
    assert "ask" in res.output
