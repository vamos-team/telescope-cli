from __future__ import annotations

import pytest

from telescope_cli.actions.registry import execute, log_call
from telescope_cli.loop import policy
from telescope_cli.steps import choose
from telescope_cli.steps.base import run_step
from tests.fakes import OutOfList, Repeater, SchemaBreaker, Silent, UnknownHandle
from tests.t06env import CANARIES, adapters, internal_tree, log_search, make_env, node, snapshot, step_ctx


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def _setup(env):
    _, child = internal_tree(env)
    log_search(env, child.node_id, [f"{env.pub_doc}#s0002"], query="ZQXLOCALQ", query_label="internal")
    log_search(env, child.node_id, [f"{env.int_doc}#s0002"], query="매출")
    from telescope_cli.actions import registry
    registry.log_call(env.ws, {"action": "outline", "purpose": None, "signature": "11111111",
                               "args": {"doc": env.int_doc}, "hits": [], "results": [], "read": None, "follow": None,
                               "external": False, "query_label": "public", "approved": "n/a", "corpus_rev": None,
                               "ok": False, "error": "ZQXERRORTEXT zqxcanaryfile_internal.xml 열기 실패",
                               "seconds": 0.0, "node_id": child.node_id, "run_id": "r-0001", "step_id": None})
    opts = policy.options(env.ws, child, "ask", masked=True, mode="external", settings=env.ws.settings,
                          config=env.config)
    return child, opts


def _handle_of(b, pred):
    return next(h for h, o in b.meta["options"].items() if pred(o))


def test_masked_choose_picks_internal_read(env) -> None:
    child, opts = _setup(env)
    b = choose.build(env.ws, child, opts)
    h = _handle_of(b, lambda o: o.action == "read" and o.args["target"].startswith(env.int_doc))
    ext, loc, llms = adapters({"option": h, "reason": "읽는다"})
    before = snapshot(env.ws)
    res = run_step(choose.SPEC, b, step_ctx(env, llms))
    assert ext.calls == 1 and loc.calls == 0 and res.record["masked"]
    ext.assert_absent([*CANARIES, "ZQXLOCALQ", "ZQXERRORTEXT", "검색어별"])
    picked = choose.to_requests(res, b)
    assert picked is not None and picked.action == "read"
    assert snapshot(env.ws) == before
    r = execute(env.ws, child, picked.action, picked.args, "ask")
    assert r.skipped is None and r.follow.step == "extract"


def test_internal_entity_target_and_alias_hidden(env) -> None:
    n = node(env, "거래처 매출은 얼마인가", target={"entities": [env.ent_x]})
    n2 = node(env, "A사의 매출은 얼마인가", target={"entities": [env.ent_a]})
    for nd in (n, n2):
        opts = policy.options(env.ws, nd, "ask", masked=True, mode="external", settings=env.ws.settings,
                              config=env.config)
        b = choose.build(env.ws, nd, opts)
        ext, loc, llms = adapters({"option": "O1"})
        run_step(choose.SPEC, b, step_ctx(env, llms))
        ext.assert_absent(CANARIES)


def test_internal_focus_without_internal_model(tmp_path) -> None:
    env = make_env(tmp_path, internal_model=None)
    n = node(env, "내부 질문 ZQXROOTQ", label="internal")
    opts = policy.options(env.ws, n, "ask", mode="external", settings=env.ws.settings, config=env.config)
    b = choose.build(env.ws, n, opts)
    ext, loc, llms = adapters({"option": "O1"})
    res = run_step(choose.SPEC, b, step_ctx(env, llms))
    assert ext.calls == 0 and loc.calls == 0 and res.outcome == "failed"
    assert choose.to_requests(res, b) is None and policy.default_choice(opts, n) is not None


@pytest.mark.parametrize("llm,reason", [
    (SchemaBreaker(alias="api-a", external=True), "schema"),
    (Silent(alias="api-a", external=True), "empty"),
    (UnknownHandle("option", "O99", alias="api-a", external=True), "out_of_list"),
    (OutOfList("option", "X1", alias="api-a", external=True), "out_of_list"),
])
def test_broken_models(env, llm, reason) -> None:
    n = node(env, "A사의 매출은 얼마인가")
    opts = policy.options(env.ws, n, "ask", mode="external", settings=env.ws.settings, config=env.config)
    b = choose.build(env.ws, n, opts)
    res = run_step(choose.SPEC, b, step_ctx(env, {"api-a": llm}))
    assert res.outcome == "failed" and res.fail_reason == reason
    assert choose.to_requests(res, b) is None
    assert policy.default_choice(opts, n) == policy.default_choice(opts, n) is not None


def test_repeat_of_executed_choice(env) -> None:
    n = node(env, "A사의 매출은 얼마인가")
    opts = policy.options(env.ws, n, "ask", mode="external", settings=env.ws.settings, config=env.config)
    blank = next(i for i, o in enumerate(opts, 1) if o.action == "search" and o.blanks)
    log_call(env.ws, execute(env.ws, n, "search", {"queries": ["매출"]}, "ask").call)
    opts = policy.options(env.ws, n, "ask", mode="external", settings=env.ws.settings, config=env.config)
    b = choose.build(env.ws, n, opts)
    h = _handle_of(b, lambda o: o.action == "search" and o.blanks)
    res = run_step(choose.SPEC, b, step_ctx(env, {"api-a": Repeater({"option": h, "queries": ["매출"]},
                                                                     alias="api-a", external=True)}))
    assert res.outcome == "failed" and res.fail_reason == "repeat"
    assert blank


def test_success_note_is_not_shown_as_rejection(env) -> None:
    """사유 없는 행동 요약은 `직전 행동`으로, 사유가 있는 거부만 `직전 거부`로 넣는다."""
    from telescope_cli.actions.registry import Note
    n = node(env, "A사의 매출은 얼마인가", target={"entities": [env.ent_a]})
    opts = policy.options(env.ws, n, "ask")
    ok = choose.build(env.ws, n, opts, last_note=Note("구역 읽기: 조각 1개, 남은 조각 0개", "public"))
    text = "\n".join(i.text for i in ok.items)
    assert "직전 행동: 구역 읽기" in text and "직전 거부" not in text
    bad = choose.build(env.ws, n, opts, last_note=Note("read: 이미 실행한 선택이다", "public", "repeat"))
    assert "직전 거부: read" in "\n".join(i.text for i in bad.items)
