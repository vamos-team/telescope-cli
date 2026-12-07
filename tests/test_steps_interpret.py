"""T13 `interpret` 걸음: 조작 목록, 번호표, 입력 글 대조, 가림 보기와 local 모드, 고장 모델."""

from __future__ import annotations

import pytest

from telescope_cli.steps import interpret
from telescope_cli.steps.base import run_step
from tests.fakes import FakeLLM, Repeater, SchemaBreaker, Silent
from tests.t06env import CANARIES, adapters, internal_tree, make_env, node, snapshot, step_ctx

TEXT = "두 번째 질문은 보류해 줘"


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def _run(env, reply, *, mode="external", focus=None, text=TEXT, int_reply=None):
    ext, loc, llms = adapters(reply, int_reply)
    b = interpret.build(env.ws, text, mode, focus=focus)
    res = run_step(interpret.SPEC, b, step_ctx(env, llms, mode=mode))
    return ext, loc, b, res


def test_masked_focus_public_with_internal_ancestor(env) -> None:
    root, child = internal_tree(env)
    before = snapshot(env.ws)
    ext, loc, b, res = _run(env, {"op": "agenda_hold", "target": "A1"}, focus=child.node_id)
    assert ext.calls == 1 and loc.calls == 0 and res.record["masked"]
    ext.assert_absent(CANARIES)
    op = interpret.to_op(res)
    assert op["op"] == "agenda_hold" and op["target"] == child.node_id and not op["read"]
    assert snapshot(env.ws) == before


def test_focus_internal_goes_masked(env) -> None:
    root, _ = internal_tree(env)
    ext, loc, b, res = _run(env, {"op": "agenda_reopen", "target": "A1"}, focus=root.node_id)
    assert ext.calls == 1 and res.record["masked"] and res.record["label"] == "public"
    ext.assert_absent(CANARIES)
    assert interpret.to_op(res)["target"] == root.node_id


def test_local_mode_goes_internal_model(env) -> None:
    node(env, "A사의 매출은 어디에 있나")
    ext, loc, b, res = _run(env, {"op": "status"}, mode="local")
    assert ext.calls == 0 and loc.calls == 1
    assert res.record["label"] == "internal" and b.items[0].label == "internal"


def test_text_and_value_must_come_from_input(env) -> None:
    node(env, "질문 하나")
    ext, _, _, res = _run(env, {"op": "premise", "text": "지어낸 전제 글"}, text="이건 사실이 아니라고 들었다")
    assert res.outcome == "failed" and res.fail_reason == "bad_text" and ext.calls == 2
    ext, _, _, res = _run(env, {"op": "premise", "text": "사실이 아니라고 들었다"}, text="이건 사실이 아니라고 들었다")
    assert interpret.to_op(res)["text"] == "사실이 아니라고 들었다"
    ext, _, _, res = _run(env, {"op": "set", "target": "none", "value": "42"}, text="값은 41로 해")
    assert res.outcome == "failed"


@pytest.mark.parametrize("reply,reason", [
    ({"op": "explode"}, "out_of_list"),
    ({"op": "agenda_hold", "target": "A99"}, "bad_handle"),
    ({"op": "agenda_hold", "target": "none"}, "schema"),
])
def test_broken_outputs(env, reply, reason) -> None:
    node(env, "질문 하나")
    before = snapshot(env.ws)
    ext, _, _, res = _run(env, reply)
    assert res.outcome == "failed" and res.fail_reason == reason and ext.calls == 2
    assert interpret.to_op(res) is None and snapshot(env.ws) == before


@pytest.mark.parametrize("model,reason", [(SchemaBreaker, "schema"), (Silent, "empty")])
def test_breaker_models(env, model, reason) -> None:
    node(env, "질문 하나")
    llm = model(alias="api-a", external=True)
    b = interpret.build(env.ws, TEXT, "external")
    res = run_step(interpret.SPEC, b, step_ctx(env, {"api-a": llm, "local-a": FakeLLM([])}))
    assert res.fail_reason == reason and llm.calls == 2


def test_repeater_retries_once(env) -> None:
    node(env, "질문 하나")
    llm = Repeater({"op": "nonsense"}, alias="api-a", external=True)
    b = interpret.build(env.ws, TEXT, "external")
    res = run_step(interpret.SPEC, b, step_ctx(env, {"api-a": llm, "local-a": FakeLLM([])}))
    assert res.outcome == "failed" and llm.calls == 2
