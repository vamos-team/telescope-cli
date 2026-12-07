"""T07 멈춤 기준(drafts/stop-criteria-proposal의 T07 단계): 정보 열쇠, 전파 1회, 시계, 멈춤 종류."""

from __future__ import annotations

from dataclasses import dataclass, field

from telescope_cli.loop import bounds


def test_info_key_same_value_other_doc_is_not_new():
    a = {"kind": "fact", "subject": "e1", "item": "매출", "period": "2026Q3", "num": {"value": "1200", "basis": None},
         "loc": "d1#s1.u1"}
    b = dict(a, loc="d2#s4.u2", claim_id="c2")
    assert bounds.new_keys([a], [b]) == set()
    c = dict(a, num={"value": "1300", "basis": None})
    assert bounds.new_keys([a], [c])


def test_horizon():
    assert bounds.horizon_end("2026-12-05") == "2028-12-05"
    assert bounds.beyond_horizon("2029", "2026-12-05")
    assert not bounds.beyond_horizon("2027Q2", "2026-12-05")
    assert not bounds.beyond_horizon("2020", "2026-12-05")
    assert not bounds.beyond_horizon(None, "2026-12-05")


@dataclass
class _Opt:
    action: str
    args: dict = field(default_factory=dict)


def test_cut_option_already_propagated():
    assert bounds.cut_option(_Opt("neighbors", {"entity": "e1"}), {"e1"}, set()) == "already_propagated"
    assert bounds.cut_option(_Opt("neighbors", {"entity": "e2"}), {"e1"}, set()) is None
    key = ("e1", "dart", "2026")
    assert bounds.cut_option(_Opt("find_source", {"entity": "e1", "connector": "dart", "period": "2026"}), set(),
                             {key}) == "already_propagated"
    assert bounds.cut_option(_Opt("search", {}), {"e1"}, {key}) is None


def test_stop_kind():
    assert bounds.stop_kind("limit_calls", "open", []) == "budget"
    assert bounds.stop_kind("all_closed", "answered", []) == "answered"
    assert bounds.stop_kind("waiting_user", "hold", []) == "waiting"
    assert bounds.stop_kind("user_stop", "open", []) == "user"


def test_input_hash_changes_with_corpus(tmp_path):
    from pathlib import Path

    from telescope_cli.ops import material
    from tests.t06env import make_env
    env = make_env(tmp_path)
    h1 = bounds.input_hash(env.ws)
    assert h1 == bounds.input_hash(env.ws)
    material.add(env.ws, Path(__file__).parent / "fixtures" / "loop" / "extra.xml", date="2026-11-01", label="public")
    assert bounds.input_hash(env.ws) != h1


def test_stop_kind_frontier_and_user():
    # 01의 표 6: 실행의 no_new_claims와 열쇠 기준 idle로 멈춘 마디는 frontier
    assert bounds.stop_kind("no_new_claims", "open", []) == "frontier"
    assert bounds.stop_kind("no_new_claims", "open", ["no_new_claims"]) == "frontier"
    assert bounds.stop_kind("all_closed", "hold", ["no_new_claims"]) == "frontier"
    # step_failures가 섞이면 budget(표 7), 예산 사유면 budget(표 5)
    assert bounds.stop_kind("all_closed", "hold", ["no_new_claims", "step_failures"]) == "budget"
    assert bounds.stop_kind("no_new_claims", "open", ["node_steps"]) == "budget"
    # 끝난 실행 없이 만든 보고는 user(표 2)
    assert bounds.stop_kind(None, "open", []) == "user"


def test_derived_claims_have_no_key():
    """입력 조합만 바꾼 계산이나 scenario만 바꾼 추정은 새 정보가 아니다."""
    calc1 = {"kind": "calc", "subject": "e1", "inputs": {"a": "c1", "b": "c2"}}
    calc2 = dict(calc1, inputs={"a": "c1", "b": "c3"})
    est1 = {"kind": "estimate", "node_id": "a1", "scenario": {"variable": "v", "branch": "1"}}
    est2 = dict(est1, scenario={"variable": "v", "branch": "2"})
    for c in (calc1, est1, {"kind": "proposal"}, {"kind": "match"}, {"kind": "absence"}):
        assert bounds.info_key(c) is None
    assert bounds.new_keys([est1, calc1], [est2, calc2]) == set()
    # 수치 사실의 열쇠에는 값이 들어가지 않는다
    a = {"kind": "fact", "subject": "e1", "item": "매출", "period": "2026Q3", "num": {"value": "1200", "basis": None}}
    assert bounds.info_key(a) == bounds.info_key(dict(a, num={"value": "1300", "basis": None}))


def test_branch_cut_horizon_and_rounds():
    assert bounds.question_periods("2035년 3분기 매출은 얼마인가") == ["2035Q3"]
    kw = dict(as_of="2026-12-05", quarters=8, max_rounds=2)
    assert bounds.branch_cut(question="2035년 매출은 어떤가", round_=0, **kw) == "out_of_horizon"
    assert bounds.branch_cut(question="2027년 매출은 어떤가", round_=0, **kw) is None
    assert bounds.branch_cut(question="매출은 어떤가", round_=3, **kw) == "max_rounds"
    assert bounds.branch_cut(question="매출은 어떤가", round_=1, target="e1", done_entities={"e1"},
                             **kw) == "already_propagated"


# ---------------------------------------------------------------- T08: 증거 충분성(강한 단독), no_material, may_collect


from tests.dartfake import dart  # noqa: E402,F401 - 고정 장치


def _fin(env, ref, period):
    from telescope_cli.actions import source
    from telescope_cli.connectors import Candidate
    from telescope_cli.notes import resolve
    from telescope_cli.notes import store as notes_store
    eid = resolve.ensure(env.ws, "가나전자", "company", None, "public")
    if not notes_store.get_entity(env.ws, eid)["codes"]:
        notes_store.add_code(env.ws, eid, "corp_code", "00000101", "public")
    out = source.load(env.ws, Candidate("dart", "financials", ref, None, None,
                                        {"entity": "가나전자", "entity_code": "00000101", "period": period}))
    return eid, out["created"][0]


def _caption_fact(env, node_id, doc, eid):
    from telescope_cli.ingest import shape
    from tests.t06env import add_fact
    sec = next(s for s in shape.list_sections(env.ws, doc) if s["kind"] == "table")
    return add_fact(env, node_id, f"{doc}#{sec['section_id']}.u001", subject=eid)


def test_strong_single_sufficient_and_reviewed_not(tmp_path, dart):
    from tests.loopenv import loop_env
    from tests.t06env import node
    env = loop_env(tmp_path)
    eid, audited = _fin(env, "20260315000456", "2025")          # 사업보고서: audited
    _, reviewed = _fin(env, "20261114000123", "2026Q3")         # 분기보고서: reviewed
    a = node(env, "가나전자의 재무제표 위치", target={"entities": [eid]})
    b = node(env, "가나전자의 분기 재무제표 위치", target={"entities": [eid]})
    _caption_fact(env, a.node_id, audited, eid)
    _caption_fact(env, b.node_id, reviewed, eid)
    assert bounds.sufficient(env.ws, a) and not bounds.sufficient(env.ws, b)
    # 수치 사실은 unknown 속성이 있으면 강한 단독이 아니다
    meta = {"attrs": {"assurance": "audited", "primary": True}, "fact_eligible": True}
    full = {"kind": "fact", "nature": "actual", "num": {"value": "1", "unit": "원", "scale": "1", "currency": "KRW",
                                                       "basis": "consolidated", "period": "2025"}}
    assert bounds.strong_single(full, meta)
    assert not bounds.strong_single({**full, "num": {**full["num"], "unit": "unknown"}}, meta)
    assert not bounds.strong_single({**full, "nature": "plan"}, meta)


def test_unknown_assurance_docs_off_and_no_material(tmp_path, dart):
    from telescope_cli.notes import resolve
    from tests.loopenv import loop_env
    from tests.t06env import node
    env = loop_env(tmp_path)
    off = bounds.sufficiency_off_docs(env.ws)
    assert off == len(env.ws.doc_ids())                         # tele add 자료는 출처 속성이 unknown
    other = resolve.ensure(env.ws, "다라화학", "company", None, "public")
    n = node(env, "다라화학의 매출", target={"entities": [other]})
    assert bounds.signals(env.ws, n) == ["no_material"]
    eid, _ = _fin(env, "20260315000456", "2025")
    m = node(env, "가나전자 매출", target={"entities": [eid]})
    assert bounds.signals(env.ws, m) == []
    assert bounds.sufficiency_off_docs(env.ws) == off            # 연결 장치가 채운 문서는 세지 않는다


def test_may_collect_root_target(tmp_path):
    from telescope_cli.notes import resolve
    from tests.loopenv import loop_env
    from tests.t06env import node
    env = loop_env(tmp_path)
    e1 = resolve.ensure(env.ws, "가나전자", "company", None, "public")
    e2 = resolve.ensure(env.ws, "다라화학", "company", None, "public")
    root = node(env, "가나전자 검토", target={"entities": [e1]})
    same = node(env, "가나전자 매출", parent=root.node_id, target={"entities": [e1]})
    other = node(env, "다라화학 매출", parent=root.node_id, target={"entities": [e2]})
    assert bounds.may_collect(env.ws, root) and bounds.may_collect(env.ws, same)
    assert not bounds.may_collect(env.ws, other)


def test_loop_closes_by_sufficiency_and_cuts_options(tmp_path, dart):
    from telescope_cli import labels, runlog
    from telescope_cli.agenda import store as agenda_store
    from telescope_cli.loop import machine
    from tests.loopenv import Brain, io_for, loop_env
    env = loop_env(tmp_path)
    env.ws.save_settings(env.ws.settings.model_copy(update={"permission": "collect"}))
    eid, audited = _fin(env, "20260315000456", "2025")
    llms = {a: Brain(alias=a, external=a == "api-a", children=[], prefer=("search", "recall"))
            for a in ("api-a", "local-a")}
    out = machine.start(env.ws, io_for(env, llms), text="가나전자 재무제표 위치", label=labels.PUBLIC, yes=False)
    root = agenda_store.update(env.ws, out["root"], target={"entities": [eid]})
    _caption_fact(env, root.node_id, audited, eid)
    res = machine.resume(env.ws, io_for(env, llms))
    rid = res["run_id"]
    node_ev = [e for e in runlog.events(env.ws, rid, "node") if e["node_id"] == root.node_id and e["to"] == "answered"]
    assert node_ev and node_ev[0]["reason"] == "sufficient"
    cur = agenda_store.get(env.ws, root.node_id)
    assert (cur.status, cur.status_reason) == ("answered", "claims")
    steps = [e for e in runlog.events(env.ws, rid, "step") if e.get("type") == "choose" and e.get("node_id") == root.node_id]
    assert steps and (steps[0].get("options_cut") or {}).get("sufficient", 0) >= 1
    assert res["report"]["bounds"]["sufficiency_off_docs"] == bounds.sufficiency_off_docs(env.ws)


def test_baseline_node_and_bound_event(tmp_path):
    """T09: 판단 주체가 있고 기준치가 없으면 기준치 마디 하나(`origin: code`)가 생기고, `bound` 사건이 `unresolved`다."""
    from telescope_cli import labels, runlog
    from telescope_cli.agenda import store as agenda_store
    from telescope_cli.loop import machine
    from telescope_cli.notes import resolve
    from tests.loopenv import Brain, io_for, loop_env
    env = loop_env(tmp_path)
    eid = resolve.ensure(env.ws, "가상회사", "company", None, "public")
    llms = {a: Brain(alias=a, external=a == "api-a", children=[], prefer=("search", "recall"))
            for a in ("api-a", "local-a")}
    out = machine.start(env.ws, io_for(env, llms), text="가상회사 규모", label=labels.PUBLIC, yes=False)
    agenda_store.update(env.ws, out["root"], target={"entities": [eid]})
    res = machine.resume(env.ws, io_for(env, llms), max_steps=2)
    machine.resume(env.ws, io_for(env, llms), max_steps=1)
    code = [n for n in agenda_store.load(env.ws).nodes.values() if n.origin == "code"]
    assert len(code) == 1 and code[0].target.entity == eid and code[0].parent == out["root"]
    ev = runlog.events(env.ws, res["run_id"], "bound")
    assert ev and ev[0]["status"] == "unresolved" and ev[0]["cause"] == "initial"
    assert res["report"] is None or res["report"]["bounds"]["baseline"]["status"] == "unresolved"
