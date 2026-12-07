"""T07 세션 조작: switch, ask의 인자 검사, status, level, approve --all, report, 명령 줄."""

from __future__ import annotations

import pytest

from telescope_cli import runlog
from telescope_cli.ops import session
from telescope_cli.workspace import WorkspaceError
from tests.loopenv import brains, loop_env
from tests.t06env import FIX


def test_switch_rules(tmp_path):
    env = loop_env(tmp_path, internal_model=None)
    before = env.ws.toml_path.read_text()
    with pytest.raises(WorkspaceError):
        session.switch(env.ws, "local", config=env.config)
    assert env.ws.toml_path.read_text() == before
    s = env.ws.settings
    env.ws.save_settings(s.model_copy(update={"allow_external": False, "mode": "local", "internal_model": "local-a",
                                              "model": "local-a"}))
    with pytest.raises(WorkspaceError):
        session.switch(env.ws, "external", config=env.config)
    out = session.switch(env.ws, None, config=env.config)
    assert out["mode"] == "local" and out["input_label"] == "internal" and not out["changed"]


def test_switch_ok_and_status(tmp_path):
    env = loop_env(tmp_path)
    out = session.switch(env.ws, "local", config=env.config)
    assert out["changed"] and set(out["routes"].values()) == {"local-a"}
    st = session.status(env.ws, env.config)
    assert st["mode"] == "local" and st["stage"] is None


def test_ask_file_requires_label(tmp_path):
    env = loop_env(tmp_path)
    n = len(env.ws.doc_ids())
    with pytest.raises(ValueError):
        session.ask(env.ws, "질문", file=FIX / "disclosure.xml", config=env.config)
    assert len(env.ws.doc_ids()) == n


def test_ask_run_report_level_flow(tmp_path):
    env = loop_env(tmp_path)
    _, _, llms = brains()
    out = session.ask(env.ws, "A사의 매출은 어디에 적혀 있나", config=env.config, make_llm=lambda a: llms[a])
    assert out["stage"] == "review"
    st = session.status(env.ws, env.config)
    assert st["stage"] == "review" and st["stop_reason"] == "waiting_user"
    res = session.run(env.ws, config=env.config, make_llm=lambda a: llms[a])
    assert res["stop_reason"] == "all_closed"
    rep = session.report(env.ws, config=env.config, make_llm=lambda a: llms[a])
    assert rep["report_id"] != res["report"]["report_id"]
    assert runlog.last_stage(env.ws, res["run_id"]) == "done"
    assert session.level(env.ws, "auto", config=env.config)["permission"] == "auto"
    with pytest.raises(WorkspaceError):
        session.level(env.ws, "nope")
    assert session.approve(env.ws, all_=True, config=env.config) == {"approved": [], "skipped": 0, "skipped_ids": []}
    assert session.stop(env.ws)["stop_requested"]


def test_ask_with_file_is_document_trigger(tmp_path):
    from telescope_cli.agenda import store as agenda_store
    env = loop_env(tmp_path)
    _, _, llms = brains()
    out = session.ask(env.ws, "이 자료에서 매출은", file=FIX.parent / "loop" / "extra.xml", label="public",
                      config=env.config, make_llm=lambda a: llms[a])
    root = agenda_store.get(env.ws, out["root"])
    assert root.trigger.type == "document" and root.trigger.doc_id


def test_cli_commands_registered():
    from typer.testing import CliRunner

    from telescope_cli.cli import app
    res = CliRunner().invoke(app, ["--help"])
    for cmd in ("ask", "run", "stop", "switch", "pending", "approve", "deny", "level", "report"):
        assert cmd in res.output
