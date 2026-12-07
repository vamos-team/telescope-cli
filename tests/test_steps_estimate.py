from __future__ import annotations

import pytest

from telescope_cli.actions.registry import execute, finish_read, log_call
from telescope_cli.ledger import store as ledger_store
from telescope_cli.ledger.schema import Ctx
from telescope_cli.steps import estimate, synthesize
from telescope_cli.steps.base import run_step
from tests.fakes import Repeater
from tests.t06env import add_fact, adapters, log_search, make_env, node, snapshot, step_ctx


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def _ready(env):
    n = node(env, "A사의 매출은 어떻게 될까", kind="estimate", target={"entities": [env.ent_a]})
    cid = add_fact(env, n.node_id, f"{env.pub_doc}#s0002.u003.n1", subject=env.ent_a)
    k = log_search(env, n.node_id, [f"{env.pub_doc}#s0003"], purpose="counter", query="매출 감소")
    r = execute(env.ws, n, "read", {"target": f"{env.pub_doc}#s0003"}, "ask")
    log_call(env.ws, finish_read(r.call, follow="ok"))
    d = execute(env.ws, n, "draft_estimate", {}, "ask")
    assert d.follow.step == "estimate"
    return n, cid, k, d.follow.inputs


GOOD = {"based_on": ["C1"], "premises": ["C1", "다음 분기도 같은 흐름이다"], "value": "1300", "like": "C1",
        "unit": "원", "currency": "KRW", "target_time": "2027", "falsifier": "다음 분기 매출이 줄면 틀렸다",
        "counter": [], "text": "{E1}의 매출은 {C1.value}보다 늘 것으로 본다"}


def test_estimate_request_and_ledger(env) -> None:
    n, cid, k, follow = _ready(env)
    b = estimate.build(env.ws, n, follow)
    before = snapshot(env.ws)
    res = run_step(estimate.SPEC, b, step_ctx(env, {"api-a": Repeater(GOOD, alias="api-a", external=True)}))
    assert res.outcome == "ok", res.fail_reason
    req = estimate.to_requests(res, b, n)
    assert snapshot(env.ws) == before
    assert req["counter"]["calls"] == [k] and "unit" not in req and "currency" not in req
    assert "{" + cid + ".value}" in req["text"] and "{" + env.ent_a + "}" in req["text"]
    assert req["premises"][0] == cid
    ok = ledger_store.append(env.ws, req, Ctx(node_id=n.node_id, run_id="r-0001", step_id="r-0001:0002",
                                             bundle_label=res.record["label"]))
    assert getattr(ok, "claim_id", None), ok
    est = ledger_store.view(env.ws).get(ok.claim_id)
    assert est["unit"] == ledger_store.view(env.ws).get(cid)["num"]["unit"]


def test_digits_outside_placeholder_bad_text(env) -> None:
    n, _, _, follow = _ready(env)
    b = estimate.build(env.ws, n, follow)
    bad = {**GOOD, "text": "{E1}의 매출은 1,300억원으로 본다"}
    res = run_step(estimate.SPEC, b, step_ctx(env, {"api-a": Repeater(bad, alias="api-a", external=True)}))
    assert res.outcome == "failed" and res.fail_reason == "bad_text"
    assert estimate.to_requests(res, b, n) is None


def test_internal_estimate_goes_local_or_blocked(env, tmp_path) -> None:
    n = node(env, "매출은 어떻게 될까", kind="estimate")
    cid = add_fact(env, n.node_id, f"{env.int_doc}#s0002.u001")
    b = estimate.build(env.ws, n, {"basis": [cid], "counter_calls": []})
    ext, loc, llms = adapters({"based_on": ["C1"]})
    run_step(estimate.SPEC, b, step_ctx(env, llms))
    assert ext.calls == 0 and loc.calls >= 1
    env2 = make_env(tmp_path, internal_model=None, name="w2")
    n2 = node(env2, "매출은 어떻게 될까", kind="estimate")
    c2 = add_fact(env2, n2.node_id, f"{env2.int_doc}#s0002.u001")
    for mod, b2 in ((estimate, estimate.build(env2.ws, n2, {"basis": [c2], "counter_calls": []})),
                    (synthesize, synthesize.build(env2.ws, n2))):
        ext2, loc2, llms2 = adapters({})
        res = run_step(mod.SPEC, b2, step_ctx(env2, llms2))
        assert res.fail_reason == "blocked_label" and ext2.calls == loc2.calls == 0
