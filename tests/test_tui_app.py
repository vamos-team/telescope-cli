"""T13 터미널 화면: Textual의 시험용 실행(run_test)과 가짜 모델. 네트워크와 실제 모델을 쓰지 않는다."""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

from telescope_cli.agenda import store as agenda_store
from telescope_cli.loop import permissions
from telescope_cli.ops import agenda as agenda_ops
from telescope_cli.ops import claims as claims_ops
from telescope_cli.ops import session
from telescope_cli.tui.app import TeleApp
from tests.fakes import CapturingAdapter
from tests.t06env import make_env, node

TUI = Path(__file__).resolve().parents[1] / "src" / "telescope_cli" / "tui"
REPORT = Path(__file__).parent / "fixtures" / "export" / "report.json"


def _env(tmp_path, **kw):
    env = make_env(tmp_path, **kw)
    root = node(env, "A사의 매출은 어디에 있나")
    child = node(env, "A사의 분기 매출은 얼마인가", parent=root.node_id)
    return env, root, child


def _log(app) -> str:
    return "\n".join("".join(seg.text for seg in strip) for strip in app.query_one("#log").lines)


def _drive(app, body):
    async def main():
        async with app.run_test(size=(160, 48)) as pilot:
            await pilot.pause()
            await body(app, pilot)
            await pilot.pause()
    asyncio.run(main())


def _no_model(alias):
    raise AssertionError("이 시험은 모델을 부르지 않는다")


def test_status_line_and_switch(tmp_path):
    env, _, _ = _env(tmp_path)
    app = TeleApp(env.ws, config=env.config, make_llm=_no_model)

    async def body(app, pilot):
        assert "모드 external" in app.status_text
        await pilot.press("m")
        await pilot.press("y")
        await pilot.pause()
        assert "모드 local" in app.status_text
        await pilot.press("slash")
        for ch in "switch external":
            await pilot.press("space" if ch == " " else ch)
        await pilot.press("enter")
        await pilot.pause()
        assert "모드 external" in app.status_text, _log(app)

    _drive(app, body)
    assert session.status(env.ws, env.config)["mode"] == "external"


def test_rejected_switch_shows_reason(tmp_path):
    env, _, _ = _env(tmp_path, internal_model=None)
    app = TeleApp(env.ws, config=env.config, make_llm=_no_model)

    async def body(app, pilot):
        before = app.status_text
        await pilot.press("m")
        await pilot.press("y")
        await pilot.pause()
        assert "실패" in _log(app) and "internal_model" in _log(app)
        assert app.status_text == before

    _drive(app, body)


def test_each_key_calls_one_op(tmp_path, monkeypatch):
    env, root, child = _env(tmp_path)
    permissions.enqueue(env.ws, {"kind": "external_query", "detail": {"query": "공개 검색어"}, "label": "public",
                                 "node_id": child.node_id})
    calls: dict[str, int] = {}

    def spy(mod, name):
        def f(*a, **k):
            calls[name] = calls.get(name, 0) + 1
            return {"path": "x", "mode": "external", "stop_reason": "user_stop", "changed": False}
        monkeypatch.setattr(mod, name, f)

    for name in ("hold", "drop", "reopen", "watch", "add", "edit"):
        spy(agenda_ops, name)
    for name in ("premise",):
        spy(claims_ops, name)
    for name in ("stop", "export", "run", "approve", "deny"):
        spy(session, name)
    app = TeleApp(env.ws, config=env.config)

    async def body(app, pilot):
        for k in ("h", "d", "o", "w", "s", "x"):
            await pilot.press(k)
        await pilot.press("a")
        for ch in "new":
            await pilot.press(ch)
        await pilot.press("enter")
        await pilot.press("p")
        await pilot.press("z", "enter")
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.query_one("#pending").focus()
        await pilot.press("y")
        await pilot.press("n")
        assert "나갈 검색어: 공개 검색어" in "\n".join(str(o.prompt) for o in app.query_one("#pending").options)

    _drive(app, body)
    assert calls == {"hold": 1, "drop": 1, "reopen": 1, "watch": 1, "stop": 1, "export": 1, "add": 1,
                     "premise": 1, "run": 1, "approve": 1, "deny": 1}


def test_hold_shows_in_tree_and_survives_close(tmp_path):
    env, root, child = _env(tmp_path)
    app = TeleApp(env.ws, config=env.config)

    async def body(app, pilot):
        await pilot.press("down")
        await pilot.press("h")
        await pilot.pause()
        line = str(app.query_one("#nodes").get_option_at_index(1).prompt)
        assert child.node_id in line and "보류" in line

    _drive(app, body)
    assert agenda_store.get(env.ws, child.node_id).status == "hold"
    assert session.status(env.ws, env.config)["nodes"]["hold"] >= 1


def test_natural_input_confirm_then_run(tmp_path):
    env, root, child = _env(tmp_path)
    reply = {"op": "agenda_hold", "target": "A2"}
    llms = {"api-a": CapturingAdapter(True, reply, alias="api-a"),
            "local-a": CapturingAdapter(False, reply, alias="local-a")}
    app = TeleApp(env.ws, config=env.config, make_llm=lambda a: llms[a])

    async def body(app, pilot):
        app.query_one("#cmd").focus()
        app.query_one("#cmd").value = "두 번째 질문 보류"
        await pilot.press("enter")
        await pilot.pause()
        assert "tele agenda hold" in _log(app)
        assert agenda_store.get(env.ws, child.node_id).status == "open"
        await pilot.press("y")
        await pilot.pause()
        assert agenda_store.get(env.ws, child.node_id).status == "hold"

    _drive(app, body)


def test_bounds_view_and_revive(tmp_path, monkeypatch):
    env, _, _ = _env(tmp_path)
    env.ws.reports_dir.mkdir(parents=True, exist_ok=True)
    env.ws.report_file("rp0001").write_text(REPORT.read_text(encoding="utf-8"), encoding="utf-8")
    got = []
    monkeypatch.setattr(agenda_ops, "add_cut", lambda ws, cut: got.append(cut) or {"node": {}})
    app = TeleApp(env.ws, config=env.config)

    async def body(app, pilot):
        await pilot.press("b")
        await pilot.pause()
        detail = str(app.query_one("#detail").render())
        assert "frontier" in detail and "e000002 ---> e000001" in detail and "r-0002:cut0001" in detail
        app.query_one("#claims").focus()
        app.query_one("#claims").highlighted = 0
        await pilot.press("enter")
        await pilot.pause()

    _drive(app, body)
    assert got == [json.loads(REPORT.read_text())["bounds"]["held_out"][0]]


def test_tui_imports_only_ops():
    for path in TUI.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.level > 0:
                mod = n.module or ""
                assert n.level == 1 or mod == "ops" or mod.startswith("ops."), (path.name, mod)
            if isinstance(n, ast.ImportFrom) and n.level == 0 and (n.module or "").startswith("telescope_cli"):
                assert n.module.startswith("telescope_cli.ops"), (path.name, n.module)
            if isinstance(n, ast.Import):
                for a in n.names:
                    assert not a.name.startswith("telescope_cli") or a.name.startswith("telescope_cli.ops")
