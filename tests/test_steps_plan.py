from __future__ import annotations

import pytest

from telescope_cli.agenda import store as agenda_store
from telescope_cli.steps import plan
from telescope_cli.steps.base import run_step
from tests.t06env import CANARIES, adapters, internal_tree, make_env, node, snapshot, step_ctx


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def _run(env, n, reply, mode="external", int_reply=None):
    ext, loc, llms = adapters(reply, int_reply)
    b = plan.build(env.ws, n)
    res = run_step(plan.SPEC, b, step_ctx(env, llms, mode=mode))
    return ext, loc, b, res


def test_masked_external_plan(env) -> None:
    _, child = internal_tree(env)
    before = snapshot(env.ws)
    ext, loc, b, res = _run(env, child, {"children": [{"kind": "value", "question": "A사의 분기 매출은 얼마인가"}]})
    assert ext.calls == 1 and loc.calls == 0
    assert res.record["masked"] and res.record["masked_count"] >= 1
    assert res.record["masked_count"] == b.masked_view().masked_count
    ext.assert_absent(CANARIES)
    reqs = plan.to_requests(res, b, child)
    assert reqs.nodes and reqs.nodes[0]["label"] == "public"
    assert snapshot(env.ws) == before


def test_children_cap_kind_and_new_name(env) -> None:
    n = node(env, "A사의 매출처는 누구인가", target={"entities": [env.ent_a]})
    agenda_store.add_node(env.ws, parent=n.node_id, kind="value", question="기존 가지", target={}, origin="user",
                          label="public", approved=True)
    kids = [{"kind": "value", "question": f"질문 {i}"} for i in range(6)]
    kids[1]["kind"] = "nonsense"
    kids[2]["target"] = "없는회사"
    kids[3]["target"] = "A사"
    ext, _, b, res = _run(env, n, {"children": kids})
    reqs = plan.to_requests(res, b, n)
    reasons = [r for _, r in reqs.dropped]
    assert "out_of_list" in reasons and "bad_text" in reasons
    assert len(reqs.nodes) <= b.meta["room"] == 4
    assert any(r["target_name"] == "A사" for r in reqs.nodes)


def test_set_node_templates(env) -> None:
    n = agenda_store.add_node(env.ws, parent=None, kind="compare", question="여러 회사의 매출 비교",
                              target={"set": {"name": "후보", "members": [env.ent_a]}}, origin="user",
                              label="public", approved=True,
                              trigger={"type": "question", "text": "여러 회사의 매출 비교", "doc_id": None})
    ext, _, b, res = _run(env, n, {"children": [{"kind": "value", "question": "{대상}의 매출은?"},
                                                {"kind": "value", "question": "틀 없는 질문"}]})
    reqs = plan.to_requests(res, b, n)
    assert [t["question"] for t in reqs.templates] == ["{대상}의 매출은?"]


def test_internal_focus_goes_to_internal_model_or_leaf(env, tmp_path) -> None:
    root, _ = internal_tree(env)
    ext, loc, _, res = _run(env, root, {"children": []})
    assert ext.calls == 0 and loc.calls == 1 and not res.record["masked"]
    env2 = make_env(tmp_path, internal_model=None, name="w2")
    root2, _ = internal_tree(env2)
    ext2, loc2, b2, res2 = _run(env2, root2, {"children": []})
    assert ext2.calls == 0 and loc2.calls == 0 and res2.outcome == "failed"
    assert plan.to_requests(res2, b2, root2).failed


def test_local_mode_unmasked(env) -> None:
    _, child = internal_tree(env)
    ext, loc, _, res = _run(env, child, {"children": []}, mode="local")
    assert ext.calls == 0 and loc.calls == 1 and not res.record["masked"]
