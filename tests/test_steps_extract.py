from __future__ import annotations

import pytest

from telescope_cli.actions.registry import execute
from telescope_cli.ledger import store as ledger_store
from telescope_cli.ledger.schema import Ctx
from telescope_cli.steps import extract
from telescope_cli.steps.base import run_step
from tests.fakes import FakeLLM, Repeater, SchemaBreaker, Silent
from tests.t06env import adapters, make_env, node, snapshot, step_ctx


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def _bundles(env, n, doc, body_chars=40):
    r = execute(env.ws, n, "read", {"target": f"{doc}#s0002"}, "ask")
    return extract.build(env.ws, n, r.follow.inputs, body_chars=body_chars)


def _handle(b, real):
    return next(h for h, v in b.handles.as_dict().items() if v == real)


def test_chunks_merge_item_and_no_quote(env) -> None:
    n = node(env, "A사의 매출은 얼마인가", target={"entities": [env.ent_a]})
    bs = _bundles(env, n, env.pub_doc)
    u3 = f"{env.pub_doc}#s0002.u003"
    with_u3 = [b for b in bs if u3 in b.handles.as_dict().values()]
    assert len(bs) >= 3 and len(with_u3) == 2              # 겹친 조각
    before = snapshot(env.ws)
    results = []
    for b in bs:
        if b in with_u3:
            h = _handle(b, u3)
            reply = {"picks": [{"units": [h], "number": f"{h}.n1", "speaker": "party", "nature": "actual",
                                "subject": "E1", "item": f"{h}.t2"}]}
        else:
            reply = {"picks": [], "none": True}
        llm = FakeLLM([reply], alias="api-a", external=True)
        res = run_step(extract.SPEC, b, step_ctx(env, {"api-a": llm, "local-a": FakeLLM([])}))
        assert res.record["model"] == "api-a" and res.record["label"] == "public"   # internal 별칭이 실리지 않는다
        results.append((res, b))
    out = extract.to_requests(results, n)
    assert snapshot(env.ws) == before
    assert len(out.claims) == 1
    req = out.claims[0]
    assert "quote" not in req and req["item"] == "매출" and req["loc"] == u3 + ".n1"
    assert out.none_chunks and not out.failed_chunks
    ok = ledger_store.append(env.ws, req, Ctx(node_id=n.node_id, run_id="r-0001", step_id="r-0001:0001", bundle_label="public"))
    assert getattr(ok, "claim_id", None)


def test_failed_vs_none_and_broken(env) -> None:
    n = node(env, "A사의 매출은 얼마인가")
    b = _bundles(env, n, env.pub_doc, body_chars=None)[0]
    h = _handle(b, f"{env.pub_doc}#s0002.u003")
    cases = [
        (SchemaBreaker(alias="api-a", external=True), "failed", "schema"),
        (Silent(alias="api-a", external=True), "failed", "empty"),
        (Repeater({"picks": [{"units": ["L99"], "speaker": "party", "nature": "actual"},
                             {"units": [h], "speaker": "party", "nature": "actual"}]}, alias="api-a",
                  external=True), "partial", None),
        (Repeater({"picks": [{"units": [h], "speaker": "boss", "nature": "actual"}]}, alias="api-a",
                  external=True), "failed", "out_of_list"),
    ]
    for llm, outcome, reason in cases:
        res = run_step(extract.SPEC, b, step_ctx(env, {"api-a": llm}))
        assert (res.outcome, res.fail_reason) == (outcome, reason)
        out = extract.to_requests([(res, b)], n)
        if outcome == "failed":
            assert out.failed_chunks and not out.claims and not out.none_chunks
        else:
            assert len(out.claims) == 1 and [r for _, r in res.dropped] == ["bad_handle"]


def test_internal_doc_goes_local_or_blocked(env, tmp_path) -> None:
    n = node(env, "매출은 얼마인가")
    b = _bundles(env, n, env.int_doc, body_chars=None)[0]
    ext, loc, llms = adapters({"picks": [], "none": True})
    res = run_step(extract.SPEC, b, step_ctx(env, llms))
    assert ext.calls == 0 and loc.calls == 1
    env2 = make_env(tmp_path, internal_model=None, name="w2")
    n2 = node(env2, "매출은 얼마인가")
    b2 = _bundles(env2, n2, env2.int_doc, body_chars=None)[0]
    ext2, loc2, llms2 = adapters({"picks": [], "none": True})
    res2 = run_step(extract.SPEC, b2, step_ctx(env2, llms2))
    assert res2.outcome == "failed" and res2.fail_reason == "blocked_label" and ext2.calls == loc2.calls == 0


def test_dropped_pick_not_revived(env) -> None:
    """run_step이 schema로 탈락시킨 pick은 사실 요청으로 되살아나지 않는다."""
    n = node(env, "A사의 매출은 얼마인가")
    b = _bundles(env, n, env.pub_doc, body_chars=None)[0]
    h3 = _handle(b, f"{env.pub_doc}#s0002.u003")
    h4 = _handle(b, f"{env.pub_doc}#s0002.u004")
    llm = Repeater({"picks": [{"units": [h3], "speaker": "party", "nature": "actual"},
                              {"units": [h4], "speaker": "party", "nature": "actual", "quote": "x"}]},
                   alias="api-a", external=True)
    res = run_step(extract.SPEC, b, step_ctx(env, {"api-a": llm}))
    assert res.outcome == "partial" and [r for _, r in res.dropped] == ["schema"]
    out = extract.to_requests([(res, b)], n)
    assert [c["loc"] for c in out.claims] == [f"{env.pub_doc}#s0002.u003"]
