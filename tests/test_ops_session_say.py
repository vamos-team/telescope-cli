"""T13 `say`: 해석한 명령을 보이고 확인 뒤에만 실행한다. `--yes`는 조회 조작에만 통한다."""

from __future__ import annotations

from telescope_cli import jsonl, runlog
from telescope_cli.agenda import store as agenda_store
from telescope_cli.ops import session
from tests.fakes import CapturingAdapter
from tests.t06env import CANARIES, make_env, node


def _env(tmp_path):
    env = make_env(tmp_path)
    root = node(env, "A사의 매출은 어디에 있나")
    child = node(env, "A사의 분기 매출은 얼마인가", parent=root.node_id)
    runlog.start_run(env.ws, root=root.node_id, roles={}, prompt_hashes={}, config=env.config)
    return env, root, child


def _llms(reply):
    ext = CapturingAdapter(True, reply, alias="api-a")
    loc = CapturingAdapter(False, reply, alias="local-a")
    return ext, loc, {"api-a": ext, "local-a": loc}


def _say(env, llms, text, **kw):
    return session.say(env.ws, text, config=env.config, make_llm=lambda a: llms[a], **kw)


def test_shows_command_and_waits_for_confirm(tmp_path):
    env, root, child = _env(tmp_path)
    _, _, llms = _llms({"op": "agenda_hold", "target": "A2"})
    before = env.ws.agenda_file.read_bytes()
    out = _say(env, llms, "두 번째 질문은 보류해 줘")
    assert out["command"] == f"tele agenda hold {child.node_id}" and not out["executed"]
    assert env.ws.agenda_file.read_bytes() == before
    out = _say(env, llms, "두 번째 질문은 보류해 줘", confirm=lambda c: False)
    assert out["declined"] and not out["executed"] and env.ws.agenda_file.read_bytes() == before
    out = _say(env, llms, "두 번째 질문은 보류해 줘", confirm=lambda c: True)
    assert out["executed"] and agenda_store.get(env.ws, child.node_id).status == "hold"
    ops = runlog.events(env.ws, runlog.run_ids(env.ws)[-1], "user_op")
    assert ops[-1]["interpreted_from"] == "두 번째 질문은 보류해 줘" and ops[-1]["op"] == "agenda_hold"
    steps = runlog.events(env.ws, runlog.run_ids(env.ws)[-1], "step")
    assert [s["type"] for s in steps] == ["interpret"] * 3


def test_yes_only_for_read_ops(tmp_path):
    env, _, _ = _env(tmp_path)
    _, _, llms = _llms({"op": "premise", "text": "설비 투자를 줄인다고 들었다"})
    before = env.ws.claims_file.read_bytes() if env.ws.claims_file.exists() else b""
    out = _say(env, llms, "설비 투자를 줄인다고 들었다", yes=True)
    assert not out["executed"] and out["command"].startswith("tele premise")
    assert (env.ws.claims_file.read_bytes() if env.ws.claims_file.exists() else b"") == before
    _, _, llms = _llms({"op": "status"})
    out = _say(env, llms, "지금 상태 보여 줘", yes=True)
    assert out["executed"] and out["result"]["mode"] == "external"


def test_failed_step_does_nothing(tmp_path):
    env, _, _ = _env(tmp_path)
    _, _, llms = _llms({"op": "premise", "text": "모델이 지어낸 글"})
    before = env.ws.claims_file.read_bytes() if env.ws.claims_file.exists() else b""
    out = _say(env, llms, "이건 사실이 아니야", confirm=lambda c: True)
    assert out["interpreted"] is None and out["fail_reason"] == "bad_text" and not out["executed"]
    assert out["commands"] and (env.ws.claims_file.read_bytes() if env.ws.claims_file.exists() else b"") == before


def test_local_premise_never_reaches_external(tmp_path):
    env, _, _ = _env(tmp_path)
    session.switch(env.ws, "local", config=env.config)
    ext, loc, llms = _llms({"op": "premise", "text": "ZQXLOCALPREMISE 설비를 줄인다"})
    out = _say(env, llms, "ZQXLOCALPREMISE 설비를 줄인다", confirm=lambda c: True)
    assert out["input_label"] == "internal" and out["executed"] and ext.calls == 0 and loc.calls == 1
    assert out["result"]["claim"]["label"] == "internal"
    session.switch(env.ws, "external", config=env.config)
    ext, loc, llms = _llms({"op": "status"})
    out = _say(env, llms, "상태를 보여 줘", yes=True)
    assert out["input_label"] == "public" and ext.calls == 1
    ext.assert_absent(["ZQXLOCALPREMISE", *CANARIES])
    assert all("ZQXLOCALPREMISE" not in m["content"] for m in ext.received[0])
    # interpreted_from은 기록에만 있다
    assert any(r.get("interpreted_from") for r in jsonl.read(env.ws.run_file(runlog.run_ids(env.ws)[-1])))


def test_say_without_run_opens_one_and_records_external_call(tmp_path):
    env = make_env(tmp_path)
    assert runlog.run_ids(env.ws) == []
    ext, _, llms = _llms({"op": "status"})
    out = _say(env, llms, "상태 보여 줘", yes=True)
    assert out["executed"] and ext.calls == 1
    rids = runlog.run_ids(env.ws)
    assert len(rids) == 1
    assert runlog.events(env.ws, rids[0], "run_start")[0]["root"] is None
    steps = runlog.events(env.ws, rids[0], "step")
    assert len(steps) == 1 and steps[0]["type"] == "interpret" and steps[0]["external"] is True
    ops = runlog.events(env.ws, rids[0], "user_op")
    assert ops and ops[-1]["interpreted_from"] == "상태 보여 줘"
