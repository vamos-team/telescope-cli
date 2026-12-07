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


def test_nothing_written_after_run_end(tmp_path):
    """끝난 실행 뒤에는 줄을 쓰지 않는다: 보고 다시 하기는 새 실행을 열어 닫고, 자연어 해석은 뿌리 없는 새 실행에
    남긴다. 상태는 루프를 돈 마지막 실행을 보이고, 보고의 걸음 수는 조사 걸음과 이번 종합 걸음이다."""
    from tests.fakes import CapturingAdapter

    env = loop_env(tmp_path)
    _, _, llms = brains()
    out = session.ask(env.ws, "A사의 매출은 어디에 적혀 있나", yes=True, config=env.config,
                      make_llm=lambda a: llms[a])
    rid = out["run_id"]
    first = out["report"]
    n_lines = len(runlog.events(env.ws, rid))
    rep = session.report(env.ws, config=env.config, make_llm=lambda a: llms[a])
    assert len(runlog.events(env.ws, rid)) == n_lines
    new = runlog.run_ids(env.ws)[-1]
    assert new != rid and rep["run_id"] == new
    assert runlog.events(env.ws, new, "run_start")[0]["resumed_from"] == rid
    assert runlog.events(env.ws, new, "run_end")[-1]["stop_reason"] == first["stop_reason"]
    assert rep["counts"]["steps"] == first["counts"]["steps"]
    assert rep["evidence"] and all(e["freshness_checked"] for e in rep["evidence"])   # 조사 실행을 이번 실행으로 본다
    st = session.status(env.ws, env.config)
    calls = st["usage"]["model_calls"]
    # 자연어 해석: 끝난 실행 둘 다에 걸음을 붙이지 않는다
    reply = {"op": "status"}
    say_llms = {a: CapturingAdapter(a == "api-a", reply, alias=a) for a in ("api-a", "local-a")}
    session.say(env.ws, "지금 상태 보여 줘", yes=True, config=env.config, make_llm=lambda a: say_llms[a])
    session.say(env.ws, "지금 상태 보여 줘", yes=True, config=env.config, make_llm=lambda a: say_llms[a])
    for r in (rid, new):
        assert not [e for e in runlog.events(env.ws, r, "step") if e["type"] == "interpret"]
    talk = runlog.run_ids(env.ws)[-1]
    assert talk not in (rid, new) and runlog.events(env.ws, talk, "run_start")[0]["root"] is None
    assert [s["type"] for s in runlog.events(env.ws, talk, "step")] == ["interpret", "interpret"]
    st2 = session.status(env.ws, env.config)
    assert st2["run_id"] == new and st2["usage"]["model_calls"] == calls


# ---------------------------------------------------------------- Claude Code 자동 연결


def test_autoconnect_adds_claude_and_switches_workspace(tmp_path, monkeypatch):
    from telescope_cli.config import load_config, save_config
    from telescope_cli.llm import claude_code
    from telescope_cli.ops import session as s
    env = loop_env(tmp_path)
    data = env.config.model_dump(exclude_none=True)
    for conf in data["models"].values():                 # 쓰는 별칭을 키 없는 외부 API로 만든다
        conf.update(adapter="openai", base_url="https://api.example.test/v1", model="m", api_key_env="TELE_X_KEY",
                    external=True)
        conf.pop("command", None)
    from telescope_cli.config import parse_config
    save_config(parse_config(data, source="t"))
    monkeypatch.delenv("TELE_X_KEY", raising=False)
    monkeypatch.setattr(claude_code, "available", lambda: True)
    monkeypatch.setattr(claude_code, "logged_in", lambda: False)
    out = s.autoconnect(env.ws)
    assert out["added"] and out["switched"] and out["logged_in"] is False
    conf = load_config().models["claude"]
    assert conf.adapter == "claude" and conf.external and conf.model == "sonnet"
    from telescope_cli.workspace import Workspace
    assert s.open_workspace(env.ws.root).settings.model == "claude"
    again = s.autoconnect(s.open_workspace(env.ws.root))    # 두 번째에는 바꿀 것이 없다
    assert not again["added"] and not again["switched"]


def test_autoconnect_leaves_working_setup_alone(tmp_path, monkeypatch):
    from telescope_cli.llm import claude_code
    from telescope_cli.ops import session as s
    from telescope_cli.config import load_config, save_config
    env = loop_env(tmp_path)
    save_config(env.config)
    monkeypatch.setattr(claude_code, "available", lambda: True)
    before = env.ws.settings.model
    out = s.autoconnect(env.ws)
    assert not out["added"] and not out["switched"]
    assert "claude" not in load_config().models and env.ws.settings.model == before
