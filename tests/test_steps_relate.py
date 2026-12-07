"""T12 걸음: relate, resolve. 가짜 모델과 나간 내용을 모으는 가짜 어댑터만 쓴다."""

from __future__ import annotations

from telescope_cli.ledger import store as ledger_store
from telescope_cli.notes import resolve as nres
from telescope_cli.steps import relate, resolve
from telescope_cli.steps.base import run_step
from tests.t06env import add_fact, adapters, step_ctx
from tests.test_actions_notes import _env, _node


def _claim(env, doc):
    n = _node(env, env.ent_a)
    cid = add_fact(env, n.node_id, f"{doc}#s0002.u002", subject=env.ent_a)
    return ledger_store.view(env.ws).get(cid)


def _ents(env, *ids):
    from telescope_cli.notes import store as ns
    return [ns.get_entity(env.ws, i) for i in ids]


def test_relate_ok_none_and_bad_dst(tmp_path):
    env, doc, ent_b = _env(tmp_path)
    ent_z = nres.ensure(env.ws, "Z사", "company", None, "public")      # 인용에 없는 이름
    c = _claim(env, doc)
    b = relate.build(env.ws, c, _ents(env, env.ent_a, ent_b, ent_z))
    _, _, llms = adapters({"type": "supplies", "src": "E1", "dst": "E2", "attrs": []})
    r = run_step(relate.SPEC, b, step_ctx(env, llms))
    req = relate.to_request(r, b)
    assert (req["src"], req["dst"], req["claims"]) == (env.ent_a, ent_b, [c["claim_id"]])
    _, _, llms = adapters({"type": "none"})
    r = run_step(relate.SPEC, b, step_ctx(env, llms))
    assert r.outcome != "failed" and relate.to_request(r, b) is None
    _, _, llms = adapters({"type": "supplies", "src": "E1", "dst": "E3", "attrs": []})
    r = run_step(relate.SPEC, b, step_ctx(env, llms))
    assert relate.to_request(r, b) is None and r.outcome == "failed"


def test_relate_other_type_label_from_quote(tmp_path):
    env, doc, ent_b = _env(tmp_path)
    c = _claim(env, doc)
    b = relate.build(env.ws, c, _ents(env, env.ent_a, ent_b))
    _, _, llms = adapters({"type": "other", "type_label": "t4", "src": "E1", "dst": "E2", "attrs": []})
    req = relate.to_request(run_step(relate.SPEC, b, step_ctx(env, llms)), b)
    assert req["type"] == "other" and req["type_label"] in c["quote"]


def test_relate_attr_value_is_not_quote(tmp_path):
    env, doc, ent_b = _env(tmp_path)
    c = _claim(env, doc)
    b = relate.build(env.ws, c, _ents(env, env.ent_a, ent_b), attrs=[("거래 비중", "public")])
    _, _, llms = adapters({"type": "supplies", "src": "E1", "dst": "E2", "attrs": [{"name": "1", "claim": "C1"}]})
    req = relate.to_request(run_step(relate.SPEC, b, step_ctx(env, llms)), b)
    got = req["attrs"]["거래 비중"]
    assert got["claim_id"] == c["claim_id"] and got["value"] != c["quote"]
    assert got["value"] == ((c.get("num") or {}).get("raw"))


def test_internal_bundle_never_external(tmp_path):
    env, doc, ent_b = _env(tmp_path)
    c = dict(_claim(env, doc), label="internal")
    b = relate.build(env.ws, c, _ents(env, env.ent_a, ent_b))
    ext, loc, llms = adapters({"type": "none"})
    run_step(relate.SPEC, b, step_ctx(env, llms))
    assert ext.calls == 0 and loc.calls == 1
    s = env.ws.settings
    env.ws.save_settings(s.model_copy(update={"internal_model": None}))
    ext, loc, llms = adapters({"pick": "new", "type": "company"})
    b = resolve.build(env.ws, "B사", "internal", "주변", "internal", [ent_b])
    r = run_step(resolve.SPEC, b, step_ctx(env, llms))
    assert ext.calls == 0 and r.fail_reason == "blocked_label"
