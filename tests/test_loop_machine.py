"""T07 루프: 끝까지 돌기, 재개, 멈춤, 다시 찾기, 표지 문자열, 고장 모델. 가짜 모델만 쓴다."""

from __future__ import annotations

import os

import pytest

from telescope_cli import jsonl, runlog
from telescope_cli.agenda import store as agenda_store
from telescope_cli.ledger import store as ledger_store
from telescope_cli.loop import machine
from telescope_cli.ops import claims as claim_ops
from telescope_cli.ops import session
from tests.fakes import OutOfList, Repeater, SchemaBreaker, Silent, UnknownHandle
from tests.loopenv import CANARIES, Brain, brains, io_for, loop_env
from tests.t06env import set_limit

Q = "A사의 매출은 어디에 적혀 있나"


def _stages(ws, rid):
    return [(e["from"], e["to"]) for e in runlog.events(ws, rid, "stage")]


def _ask(env, llms, **kw):
    lines: list[str] = []
    out = machine.start(env.ws, io_for(env, llms, lines), text=kw.pop("text", Q), label=kw.pop("label", "public"),
                        **{"yes": True, **kw})
    return out, lines


def _assert_report_ok(env, rep):
    tree = agenda_store.load(env.ws)
    assert {n["node_id"] for n in rep["nodes"]} == {n.node_id for n in [tree.need(rep["root"]),
                                                                          *tree.descendants(rep["root"])]}
    assert all(n["status"] for n in rep["nodes"])
    view = ledger_store.view(env.ws)
    for s in rep["sentences"]:
        assert s["claims"] and all(view.get(c) is not None for c in s["claims"])


def test_end_to_end_all_closed(tmp_path):
    env = loop_env(tmp_path)
    ext, loc, llms = brains()
    out, lines = _ask(env, llms)
    assert out["stop_reason"] == "all_closed"
    rid = out["run_id"]
    st = _stages(env.ws, rid)
    assert st[0] == (None, "intake") and st[-1] == ("synthesize", "done")
    assert all(machine.transition_ok(a, b) for a, b in st)
    rep = out["report"]
    assert rep["sentences"]
    _assert_report_ok(env, rep)
    assert claim_ops.verify_all(env.ws)["ok"]
    assert runlog.events(env.ws, rid, "run_end")[0]["stop_reason"] == "all_closed"
    assert any("[external]" in l for l in lines)
    assert not env.ws.run_flag.exists()
    # 표지 문자열은 외부 별칭으로 나가지 않는다
    assert [c for c in CANARIES if c in ext.text] == []
    assert env.ws.report_file(rep["report_id"]).exists()


def test_two_scripts_same_procedure(tmp_path):
    """가지를 많이 내는 대본과 가지 하나·빈 응답이 섞인 대본: 절차는 같고 수만 다르다."""
    outs = []
    for i, kw in enumerate([
        {"children": [{"kind": "locate", "question": "A사의 매출 위치는 어디인가"},
                      {"kind": "locate", "question": "A사의 위험 요인은 어디에 있는가"}]},
        {"children": [{"kind": "locate", "question": "매출은 어디에 있는가"}], "pick_word": "없는낱말", "synth": False},
    ]):
        env = loop_env(tmp_path / str(i))
        _, _, llms = brains(**kw)
        out, _ = _ask(env, llms)
        assert out["stop_reason"] in ("all_closed", "no_new_claims")
        assert all(machine.transition_ok(a, b) for a, b in _stages(env.ws, out["run_id"]))
        assert claim_ops.verify_all(env.ws)["ok"]
        _assert_report_ok(env, out["report"])
        outs.append(out["report"])
    assert set(outs[0]) == set(outs[1])        # 같은 모양


def test_review_then_run_resumes(tmp_path):
    env = loop_env(tmp_path)
    _, _, llms = brains()
    out, _ = _ask(env, llms, yes=False)
    assert out["stage"] == "review" and out["stop_reason"] == "waiting_user"
    tree = agenda_store.load(env.ws)
    assert not tree.need(out["root"]).approved
    assert tree.need(out["root"]).kind == "locate"
    assert tree.need(out["root"]).trigger.type == "question"
    res = machine.resume(env.ws, io_for(env, llms))
    assert _stages(env.ws, res["run_id"])[:2] == [(None, "review"), ("review", "investigate")]
    assert res["stop_reason"] == "all_closed" and res["report"]


def test_steps_pause_and_resume_without_repeating(tmp_path):
    env = loop_env(tmp_path)
    _, _, llms = brains()
    out, _ = _ask(env, llms, max_steps=2)
    assert out["stop_reason"] == "user_stop" and out["report"] is None
    assert runlog.last_stage(env.ws, out["run_id"]) == "paused"
    res = machine.resume(env.ws, io_for(env, llms))
    assert _stages(env.ws, res["run_id"])[:2] == [(None, "paused"), ("paused", "investigate")]
    assert res["stop_reason"] == "all_closed"
    sigs = [(c["node_id"], c["signature"]) for c in jsonl.read(env.ws.calls_file) if c.get("ok")]
    assert len(sigs) == len(set(sigs))         # 같은 서명의 행동을 다시 하지 않는다


def test_stop_file_and_stale_run_flag(tmp_path):
    env = loop_env(tmp_path)
    _, _, llms = brains()
    env.ws.run_flag.write_text("999999")       # 죽은 프로세스
    session.stop(env.ws)
    out, _ = _ask(env, llms)
    assert out["stop_reason"] == "user_stop"
    assert not env.ws.stop_flag.exists() and not env.ws.run_flag.exists()


def test_busy_run_flag(tmp_path):
    env = loop_env(tmp_path)
    _, _, llms = brains()
    env.ws.run_flag.write_text(str(os.getppid()))
    with pytest.raises(machine.RunBusy):
        _ask(env, llms)


def test_aborted_step_marked(tmp_path):
    env = loop_env(tmp_path)
    _, _, llms = brains()
    out, _ = _ask(env, llms, max_steps=1)
    rid = out["run_id"]
    # 기록되지 않은 걸음 번호가 calls에 남은 것처럼 꾸민다
    jsonl.append(env.ws.calls_file, {"call_id": "k999999", "action": "search", "step_id": f"{rid}:0999",
                                     "run_id": rid, "ok": True})
    machine.mark_aborted(env.ws, env.config)
    steps = {e["step_id"]: e for e in runlog.events(env.ws, rid, "step")}
    assert steps[f"{rid}:0999"]["outcome"] == "aborted"


def test_limit_calls_still_reports(tmp_path):
    env = loop_env(tmp_path)
    set_limit(env.ws, max_model_calls=4)
    ext, loc, llms = brains()
    out, _ = _ask(env, llms)
    assert out["stop_reason"] == "limit_calls"
    rep = out["report"]
    assert rep["bounds"]["stop_kind"] == "budget"
    n = ext.calls + loc.calls
    assert n <= 4
    _assert_report_ok(env, rep)


def test_root_plan_failure_single_leaf(tmp_path):
    env = loop_env(tmp_path)
    _, _, llms = brains(fail={"PlanOut"})
    out, _ = _ask(env, llms)
    tree = agenda_store.load(env.ws)
    assert tree.children(out["root"]) == []
    assert out["report"] is not None


def test_branch_waits_at_ask_level(tmp_path):
    env = loop_env(tmp_path)
    _, _, llms = brains(prefer=("propose_branch", "read", "search"))
    for b in llms.values():
        b.children = []
    # 가지 제안의 빈칸을 채운다
    orig = Brain._next

    def nxt(self):
        out = orig(self)
        if isinstance(out, dict) and "option" in out and self.titles[-1] == "ChooseOut":
            user = self.received[-1][-1]["content"]
            if f"[{out['option']}] propose_branch" in user:
                import re
                cs = re.findall(r"\[(C\d+)\]", user)
                out.update(text="매출의 변화는 어떤가", kind="locate", refs=cs[:1])
        return out

    for b in llms.values():
        b._next = nxt.__get__(b)
    out, _ = _ask(env, llms)
    pend = session.pending(env.ws)["pending"]
    assert pend and pend[0]["kind"] == "branch"
    assert out["stop_reason"] == "waiting_user"
    parent = agenda_store.get(env.ws, pend[0]["node_id"])
    assert (parent.status, parent.status_reason) == ("hold", "pending")
    req = pend[0]
    child = req["detail"]["child"]
    assert not agenda_store.get(env.ws, child).approved
    session.approve(env.ws, req["req_id"], config=env.config)
    assert agenda_store.get(env.ws, child).approved
    assert runlog.events(env.ws, out["run_id"], "approval")[0]["decision"] == "approved"
    res = machine.resume(env.ws, io_for(env, llms))
    assert res["stop_reason"] in ("all_closed", "waiting_user", "no_new_claims")
    assert any(c.get("node_id") == child for c in jsonl.read(env.ws.calls_file))   # 승인 뒤 그 마디가 조사됨
    # 거절하면 hold로 남는다
    more = session.pending(env.ws)["pending"]
    if more:
        session.deny(env.ws, more[0]["req_id"], config=env.config)
        c2 = agenda_store.get(env.ws, more[0]["detail"]["child"])
        assert (c2.status, c2.status_reason) == ("hold", "user_drop")


@pytest.mark.parametrize("broken", [
    lambda a, e: SchemaBreaker(alias=a, external=e),
    lambda a, e: UnknownHandle(field="option", value="O99", base={"option": "O99", "reason": "r"}, alias=a, external=e)
    if "base" in UnknownHandle.__init__.__code__.co_varnames else SchemaBreaker(alias=a, external=e),
    lambda a, e: OutOfList(alias=a, external=e),
    lambda a, e: Repeater({"option": "O99", "reason": "r"}, alias=a, external=e),
    lambda a, e: Silent(alias=a, external=e),
])
def test_broken_models_end_cleanly(tmp_path, broken):
    env = loop_env(tmp_path)
    llms = {"api-a": broken("api-a", True), "local-a": broken("local-a", False)}
    out, _ = _ask(env, llms)
    assert out["stop_reason"] in runlog.STOP_REASONS
    assert runlog.events(env.ws, out["run_id"], "run_end")
    assert claim_ops.verify_all(env.ws)["ok"]
    _assert_report_ok(env, out["report"])


def test_needs_info_and_idle_revisit(tmp_path):
    """자식이 모두 한도에 닿으면 needs_info. 유휴 시간에는 입력 해시가 바뀐 때만 한 번 다시 연다."""
    env = loop_env(tmp_path)
    set_limit(env.ws, node_steps=1)
    _, _, llms = brains(prefer=("search",), queries=["없는낱말"])
    out, _ = _ask(env, llms)
    tree = agenda_store.load(env.ws)
    root = tree.need(out["root"])
    assert root.status == "hold" and root.status_reason == "needs_info"
    assert any("추가 정보 필요" in (l.get("text") or "") or l.get("status_reason") == "needs_info"
               for l in out["report"]["status_lines"] + out["report"]["nodes"])
    # 유휴 다시 찾기는 한 실행에서 한 번
    ev = runlog.events(env.ws, out["run_id"], "revisit")
    assert len(ev) == 1 and ev[0]["trigger"] == "idle"
    # 같은 입력 해시로는 다음 실행에서도 다시 열지 않는다
    res = machine.resume(env.ws, io_for(env, llms))
    assert runlog.events(env.ws, res["run_id"], "revisit") == []
    # 자료가 적재되어 corpus_rev가 바뀌면 다시 연다
    from telescope_cli.ops import material
    from pathlib import Path
    material.add(env.ws, Path(__file__).parent / "fixtures" / "loop" / "extra.xml", date="2026-11-01", label="public")
    res = machine.resume(env.ws, io_for(env, llms))
    ev = runlog.events(env.ws, res["run_id"], "revisit")
    assert ev and ev[0]["trigger"] == "idle"
    # 사용자 요청은 바로 연다
    res = machine.resume(env.ws, io_for(env, llms), revisit=True)
    ev = runlog.events(env.ws, res["run_id"], "revisit")
    assert ev and ev[0]["trigger"] == "user"


def test_user_hold_not_revisited(tmp_path):
    from telescope_cli.ops import agenda as agenda_ops
    env = loop_env(tmp_path)
    set_limit(env.ws, node_steps=1)
    _, _, llms = brains(prefer=("search",), queries=["없는낱말"])
    out, _ = _ask(env, llms)
    tree = agenda_store.load(env.ws)
    leaves = [n for n in tree.descendants(out["root"]) if not tree.children(n.node_id)]
    agenda_ops.hold(env.ws, leaves[0].node_id)
    res = machine.resume(env.ws, io_for(env, llms), revisit=True)
    opened = [i for e in runlog.events(env.ws, res["run_id"], "revisit") for i in e["node_ids"]]
    assert leaves[0].node_id not in opened


def test_mode_switch_between_runs(tmp_path):
    env = loop_env(tmp_path)
    ext, loc, llms = brains()
    out, _ = _ask(env, llms, max_steps=1)
    session.switch(env.ws, "local", config=env.config)
    before = ext.calls
    res = machine.resume(env.ws, io_for(env, llms), max_steps=2)
    assert ext.calls == before                       # local 구간에서 외부 별칭은 불리지 않는다
    ev = runlog.events(env.ws, res["run_id"], "mode")
    assert ev and (ev[0]["from"], ev[0]["to"]) == ("external", "local")
    assert all(s["mode"] == "local" for s in runlog.events(env.ws, res["run_id"], "step"))
    session.switch(env.ws, "external", config=env.config)
    machine.resume(env.ws, io_for(env, llms))
    assert [c for c in CANARIES if c in ext.text] == []


def test_local_trigger_text_never_leaves(tmp_path):
    env = loop_env(tmp_path)
    ext, loc, llms = brains()
    session.switch(env.ws, "local", config=env.config)
    out, _ = _ask(env, llms, text="ZQXLOCALQ A사의 매출은 어디에", label="internal", max_steps=2)
    session.switch(env.ws, "external", config=env.config)
    machine.resume(env.ws, io_for(env, llms))
    assert "ZQXLOCALQ" not in ext.text


def test_blocked_without_internal_model(tmp_path):
    """internal_model이 없으면 internal 구역 읽기가 빠지고 public 구역으로 계속 조사한다. 경고 한 줄이 나온다."""
    env = loop_env(tmp_path, internal_model=None)
    ext, _, llms = brains()
    out, lines = _ask(env, llms)
    assert any(machine.WARN_INTERNAL in l for l in lines)
    assert out["stop_reason"] in ("all_closed", "no_new_claims")
    steps = runlog.events(env.ws, out["run_id"], "step")
    assert any((s.get("options_blocked") or 0) > 0 for s in steps if s["type"] == "choose")
    assert ledger_store.current(env.ws)        # public 사실은 붙었다
    assert [c for c in CANARIES if c in ext.text] == []


def _branching(llms, text):
    orig = Brain._next

    def nxt(self):
        out = orig(self)
        if isinstance(out, dict) and "option" in out and self.titles[-1] == "ChooseOut":
            user = self.received[-1][-1]["content"]
            if f"[{out['option']}] propose_branch" in user:
                import re
                cs = re.findall(r"\[(C\d+)\]", user)
                out.update(text=text, kind="locate", refs=cs[:1])
        return out

    for b in llms.values():
        b.children = []
        b._next = nxt.__get__(b)


def test_branch_beyond_horizon_is_cut(tmp_path):
    """시계 밖의 가지 제안은 마디를 만들지 않고 cut(out_of_horizon)으로 남으며 승인 대기에도 오르지 않는다."""
    env = loop_env(tmp_path)
    _, _, llms = brains(prefer=("propose_branch", "read", "search"))
    _branching(llms, "2035년 매출의 변화는 어떤가")
    out, _ = _ask(env, llms)
    tree = agenda_store.load(env.ws)
    assert len(tree.nodes) == 1 + len(tree.descendants(out["root"]))
    assert all("2035" not in n.question for n in tree.nodes.values())
    cuts = runlog.events(env.ws, out["run_id"], "cut")
    assert cuts and cuts[0]["rule"] == "out_of_horizon"
    assert cuts[0]["cut_id"] == f"{out['run_id']}:cut0001" and cuts[0]["label"] in ("public", "internal")
    assert not [p for p in session.pending(env.ws)["pending"] if p["kind"] == "branch"]
    end = runlog.events(env.ws, out["run_id"], "run_end")[-1]
    assert end["bounds"]["stop_kind"] == end["stop_kind"]
    assert any(r.get("cut") == cuts[0]["cut_id"] for r in end["bounds"]["boundary"])
    assert cuts[0]["cut_id"] in end["bounds"]["held_out"]
    steps = [s for s in runlog.events(env.ws, out["run_id"], "step") if s["type"] == "choose"]
    assert all(isinstance(s.get("options_cut"), dict) for s in steps if s["outcome"] != "aborted")


def test_child_sentence_label_keeps_internal_entity_out_of_external(tmp_path):
    """하위 마디의 통과한 문장은 {E}로 채운 개체와 걸음 묶음의 표시를 물려받는다. internal 개체 이름이 위 마디의
    종합으로 외부 별칭에 나가지 않는다."""
    import re

    from tests.fakes import FakeLLM
    from tests.t06env import add_fact, node

    class Syn(FakeLLM):
        def _next(self):
            user = self.received[-1][-1]["content"]
            cs, es = re.findall(r"\[(C\d+)\]", user), re.findall(r"\[(E\d+)\]", user)
            if cs and es:
                return {"sentences": [{"text": "{%s} {%s.value}" % (es[0], cs[0]), "claims": [cs[0]], "tag": "fact"}]}
            return {"sentences": []}

    env = loop_env(tmp_path)
    root = node(env, "A사 질문")
    child = node(env, "A사의 매출은 얼마인가", parent=root.node_id)
    add_fact(env, child.node_id, f"{env.pub_doc}#s0002.u002", subject=env.ent_x)
    ext, loc = Syn([], alias="api-a", external=True), Syn([], alias="local-a", external=False)
    io = io_for(env, {"api-a": ext, "local-a": loc})
    run = machine.open_run(env.ws, io, root.node_id)
    m = machine.Machine(env.ws, io, run, root=root.node_id)
    for st in ("intake", "recall", "agenda", "review", "investigate"):
        m.stage(st, "test")
    rep = m.synthesize("all_closed")
    sent = "\n".join(mm["content"] for call in ext.received for mm in call)
    assert [c for c in CANARIES if c in sent] == []
    assert rep["contains_internal"]
    assert all(s.get("label") in ("public", "internal") for s in rep["sentences"])


def test_key_idle_only_run_is_frontier(tmp_path):
    """열쇠 기준 idle로만 멈춘 실행의 stop_kind는 frontier다(01의 stop_kind 표 6)."""
    env = loop_env(tmp_path)
    _, _, llms = brains(pick_word="없는낱말", synth=False)
    out, _ = _ask(env, llms)
    assert out["stop_reason"] in ("all_closed", "no_new_claims")
    assert out["report"]["bounds"]["stop_kind"] == "frontier"
    assert runlog.events(env.ws, out["run_id"], "run_end")[-1]["stop_kind"] == "frontier"


def test_plan_new_name_resolves_existing_entity_of_any_type(tmp_path):
    """`plan`이 낸 새 이름이 종류가 다른(`company`) 기존 개체와 같으면 그 개체로 푼다. 같은 이름의 `other` 개체를
    새로 만들지 않는다(03의 T04 기록: 종류를 주지 않은 이름은 종류와 관계없이 푼다)."""
    from telescope_cli.notes import store as notes_store
    env = loop_env(tmp_path)
    before = len(notes_store.current_entities(env.ws))
    ext, loc, llms = brains(children=[{"kind": "locate", "question": "A사의 매출 위치는 어디인가", "target": "A사"}])
    out, _ = _ask(env, llms)
    tree = agenda_store.load(env.ws)
    kids = tree.children(out["report"]["root"])
    assert kids and kids[0].target.entity == env.ent_a
    assert len(notes_store.current_entities(env.ws)) == before
