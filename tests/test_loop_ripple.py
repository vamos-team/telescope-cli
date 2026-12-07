"""T12 파급: 전달 비율, 감쇠(faded_out), 미측정 홉(ratio_unknown), 너비(tail_share), 잔여 R, 중요성 경계."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from telescope_cli import runlog
from telescope_cli.agenda import store as agenda_store
from telescope_cli.loop import bounds
from telescope_cli.notes import query
from telescope_cli.notes import resolve
from telescope_cli.notes import store as notes_store
from telescope_cli.report import render
from tests.t06env import add_fact, set_limit
from tests.test_actions_notes import _env


def _setup(tmp_path, *, with_ratio=True):
    env, doc, ent_b = _env(tmp_path)
    n = agenda_store.add_node(env.ws, parent=None, kind="value", question="A사 차질의 영향은 얼마인가",
                              target={"entities": [env.ent_a]}, origin="user", label="public", approved=True,
                              trigger={"type": "question", "text": "q", "doc_id": None})
    c_rel = add_fact(env, n.node_id, f"{doc}#s0002.u002", subject=env.ent_a)
    req = {"type": "supplies", "src": env.ent_a, "dst": ent_b, "claims": [c_rel]}
    if with_ratio:
        c_pct = add_fact(env, n.node_id, f"{doc}#s0002.u003.n2", subject=env.ent_a)
        req["attrs"] = {"거래 비중": {"value": "30%", "claim_id": c_pct}}
    rel_id = notes_store.add_relation(env.ws, req)
    return env, n, ent_b, rel_id


def _bl(ct="100", m="1000"):
    return SimpleNamespace(status="set", CT=Decimal(ct), PM=Decimal(m) / 2, M=Decimal(m), label="public", account=None,
                           base=None)


def test_transfer_ratio_and_ripple(tmp_path):
    env, n, ent_b, rel_id = _setup(tmp_path)
    rel = notes_store.current_relations(env.ws)[0]
    assert bounds.transfer_ratio(env.ws, rel, env.ent_a) == Decimal("0.3")
    assert bounds.transfer_ratio(env.ws, rel, ent_b) is None          # 방향이 있는 관계는 src에서만
    nb = query.neighbors(query.load(env.ws), env.ent_a)
    reqs, cuts = bounds.ripple_plan(env.ws, n, None, nb, room=5)
    assert [r["entity"] for r in reqs] == [ent_b] and reqs[0]["ripple"]["ratio"] == "0.3" and not cuts
    assert bounds.rho(env.ws, env.ent_a) == Decimal("0.3")


def test_fade_and_unknown(tmp_path):
    env, n, ent_b, rel_id = _setup(tmp_path)
    nb = query.neighbors(query.load(env.ws), env.ent_a)
    node = n.model_copy(update={"bound": {"ripple": {"x": "200", "x0": "200", "unknown_hops": 0}}})
    reqs, cuts = bounds.ripple_plan(env.ws, node, _bl(ct="100"), nb, room=5)
    assert not reqs and cuts[0]["rule"] == "faded_out" and cuts[0]["value"] == "60.0"
    env2, n2, _, _ = _setup(tmp_path / "x", with_ratio=False)
    set_limit(env2.ws)  # 한도는 그대로
    s = env2.ws.settings
    env2.ws.save_settings(s.model_copy(update={"bounds": s.bounds.model_copy(update={"max_unknown_hops": 0})}))
    nb2 = query.neighbors(query.load(env2.ws), env2.ent_a)
    reqs, cuts = bounds.ripple_plan(env2.ws, n2, None, nb2, room=5)
    assert not reqs and cuts[0]["rule"] == "ratio_unknown"


def test_width_cut(tmp_path):
    env, n, ent_b, rel_id = _setup(tmp_path)
    ent_c = resolve.ensure(env.ws, "C사", "company", None, "public")
    cid = notes_store.current_relations(env.ws)[0]["claims"][0]
    notes_store.add_relation(env.ws, {"type": "supplies", "src": env.ent_a, "dst": ent_c, "claims": [cid]})
    nb = query.neighbors(query.load(env.ws), env.ent_a)
    reqs, cuts = bounds.ripple_plan(env.ws, n, None, nb, room=1)
    assert len(reqs) == 1 and [c["rule"] for c in cuts] == ["tail_share"]


def test_residual_and_bounded(tmp_path):
    env, n, ent_b, rel_id = _setup(tmp_path)
    tree = agenda_store.load(env.ws)
    child = agenda_store.add_node(env.ws, parent=n.node_id, kind="value", question="B사: 영향", origin="model",
                                  target={"entities": [ent_b]}, label="public", approved=True, round=1)
    agenda_store.update(env.ws, child.node_id, bound={"ripple": {"x": "30", "x0": "100", "unknown_hops": 0}})
    agenda_store.set_status(env.ws, n.node_id, "answered", "claims")
    tree = agenda_store.load(env.ws)
    res = bounds.residual(env.ws, tree, n.node_id, _bl(m="1000"))
    # 경계 마디 B: X=30, 상한 30 × (max_rounds 2 − 1) = 30 → R = 60 / 1000
    assert res["R"] == "0.0600"
    assert bounds.materiality_bounded(env.ws, tree, n.node_id, _bl(m="1000"))
    assert not bounds.materiality_bounded(env.ws, tree, n.node_id, _bl(m="50"))
    assert bounds.residual(env.ws, tree, n.node_id, None)["R"] is None
    out = render.to_terminal({"bounds": {"stop_kind": "bounded", "residual": {"R": "0.06", "may_change": False}},
                              "nodes": []})
    assert render.BOUNDED_HEADER in out and "materiality_bounded" in runlog.STOP_REASONS


def test_loop_neighbors_creates_ripple_node(tmp_path):
    from telescope_cli.loop import machine
    from tests.loopenv import brains, io_for
    env, n, ent_b, rel_id = _setup(tmp_path)
    ext, loc, llms = brains(prefer=("neighbors",))
    io = io_for(env, llms)
    m = machine.Machine(env.ws, io, machine.open_run(env.ws, io, n.node_id), n.node_id)
    m.cycle(agenda_store.get(env.ws, n.node_id))
    kids = agenda_store.load(env.ws).children(n.node_id)
    assert len(kids) == 1
    k = kids[0]
    assert k.target.entities == [ent_b] and k.round == 1 and k.bound["ripple"]["ratio"] == "0.3"
    assert k.basis_claims and k.question.startswith("B사: ")


def test_common_exposure_first(tmp_path):
    from telescope_cli.agenda import priority
    env, n, ent_b, rel_id = _setup(tmp_path)
    ent_c = resolve.ensure(env.ws, "C사", "company", None, "public")
    ent_d = resolve.ensure(env.ws, "D사", "company", None, "public")
    cid = notes_store.current_relations(env.ws)[0]["claims"][0]
    notes_store.add_relation(env.ws, {"type": "competes", "src": ent_c, "dst": env.ent_a, "claims": [cid]})
    notes_store.add_relation(env.ws, {"type": "competes", "src": ent_c, "dst": ent_b, "claims": [cid]})
    b_node = agenda_store.add_node(env.ws, parent=n.node_id, kind="value", question="B사 노출", origin="user",
                                   target={"entities": [ent_b]}, label="public", approved=True)
    d_node = agenda_store.add_node(env.ws, parent=n.node_id, kind="value", question="D사 노출", origin="user",
                                   target={"entities": [ent_d]}, label="public", approved=True)
    c_node = agenda_store.add_node(env.ws, parent=n.node_id, kind="value", question="C사 노출", origin="user",
                                   target={"entities": [ent_c]}, label="public", approved=True)
    agenda_store.set_status(env.ws, b_node.node_id, "answered", "claims")
    assert priority.common_exposure(env.ws, agenda_store.load(env.ws)) == {ent_c}
    assert priority.next_node(env.ws).node_id == c_node.node_id


def _fact(num, subject="e1"):
    return {"claim_id": "c1", "kind": "fact", "subject": subject, "assumed": False, "num": num}


def test_transfer_ratio_rejects_non_ratio():
    pct = {"value": "80", "unit": "%", "scale": "1", "currency": None, "basis": None, "period": "2025"}
    rel = {"type": "supplies", "src": "e1", "dst": "e2", "claims": ["c1"]}

    def ratio(c):
        view = SimpleNamespace(get=lambda _i: c, is_current=lambda _i: True)
        return bounds.transfer_ratio(None, rel, "e1", view=view)

    assert ratio(_fact(pct)) == Decimal("0.8")
    assert ratio(_fact({**pct, "value": "0.5", "unit": "원", "scale": "100000000", "currency": "KRW"})) is None
    assert ratio(_fact({**pct, "value": "0.9", "unit": "unknown"})) is None
    assert ratio(_fact({**pct, "period": "unknown"})) is None
    assert ratio(_fact(pct, subject=None)) is None


def test_residual_undetermined_on_rho_over_1_and_ratio_unknown(tmp_path, monkeypatch):
    env, n, ent_b, rel_id = _setup(tmp_path)
    child = agenda_store.add_node(env.ws, parent=n.node_id, kind="value", question="B사: 영향", origin="model",
                                  target={"entities": [ent_b]}, label="public", approved=True, round=1)
    agenda_store.update(env.ws, child.node_id, bound={"ripple": {"from": n.node_id, "x": "30", "x0": "100",
                                                                 "unknown_hops": 0}})
    agenda_store.set_status(env.ws, n.node_id, "answered", "claims")
    tree = agenda_store.load(env.ws)
    assert bounds.residual(env.ws, tree, n.node_id, _bl(m="1000"))["R"] == "0.0600"
    res = bounds.residual(env.ws, tree, n.node_id, _bl(m="1000"), [{"rule": "ratio_unknown"}])
    assert res["R"] is None and res["undetermined_because"] == "ratio_unknown"
    real = bounds._out_ratios
    monkeypatch.setattr(bounds, "_out_ratios", lambda ws, e: (
        [(Decimal("0.6"), "x1"), (Decimal("0.7"), "x2")] if e == env.ent_a else real(ws, e)))
    res = bounds.residual(env.ws, tree, n.node_id, _bl(m="1000"))
    assert res["R"] is None and res["undetermined_because"] == "rho_over_1"
    assert not bounds.materiality_bounded(env.ws, tree, n.node_id, _bl(m="1000"))


def test_round_opens_on_cumulative_sum(tmp_path):
    env, n, ent_b, rel_id = _setup(tmp_path)
    agenda_store.update(env.ws, n.node_id, bound={"ripple": {"x": "100"}})
    child = agenda_store.add_node(env.ws, parent=n.node_id, kind="value", question="B사: 영향", origin="model",
                                  target={"entities": [ent_b]}, label="public", approved=True, round=1)
    agenda_store.update(env.ws, child.node_id, bound={"ripple": {"from": n.node_id, "x": "6"}})
    tree = agenda_store.load(env.ws)
    assert bounds.round_opens(env.ws, tree, n.node_id, 0, None)[0]
    assert bounds.round_opens(env.ws, tree, n.node_id, 1, None) == (True, "6", "5.30")
    agenda_store.update(env.ws, child.node_id, bound={"ripple": {"from": n.node_id, "x": "5"}})
    ok, s, thr = bounds.round_opens(env.ws, agenda_store.load(env.ws), n.node_id, 1, None)
    assert not ok and (s, thr) == ("5", "5.25")


def test_recall_action_adds_neighbors(tmp_path):
    from telescope_cli.actions import registry
    env, n, ent_b, rel_id = _setup(tmp_path)
    ar = registry.execute(env.ws, n, "recall", {"entity": env.ent_a}, "ask", registry.ActionCtx())
    assert [x["rel_id"] for x in ar.data["neighbors"]] == [rel_id] and ar.data["neighbors"][0]["other"] == ent_b
    assert query.recall_neighbors(env.ws, query.entities_in_text(env.ws, "A사 차질은?"))[0]["rel_id"] == rel_id
