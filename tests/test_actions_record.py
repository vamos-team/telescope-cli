from __future__ import annotations

import pytest

from telescope_cli.actions.registry import execute, log_call
from telescope_cli.ledger import store as ledger_store
from tests.t06env import log_search, make_env, node, set_limit


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def _fact(env, n):
    from telescope_cli.ledger.schema import Ctx
    res = ledger_store.append(env.ws, {"kind": "fact", "subject": env.ent_a,
                                       "loc": f"{env.pub_doc}#s0002.u002", "speaker": "party", "nature": "actual"},
                              Ctx(node_id=n.node_id))
    assert res.ok, res
    return res.claim_id


def test_draft_estimate_needs_read_counter_search(env) -> None:
    n = node(env, "매출은 어떻게 될까", kind="estimate")
    _fact(env, n)
    assert execute(env.ws, n, "draft_estimate", {}, "ask").skipped == "precondition"
    log_search(env, n.node_id, [f"{env.pub_doc}#s0003"], purpose="counter")
    assert execute(env.ws, n, "draft_estimate", {}, "ask").skipped == "precondition"   # 결과를 읽지 않았다
    r = execute(env.ws, n, "read", {"target": f"{env.pub_doc}#s0003"}, "ask")
    from telescope_cli.actions.registry import finish_read
    log_call(env.ws, finish_read(r.call, follow="ok"))
    ok = execute(env.ws, n, "draft_estimate", {}, "ask")
    assert ok.skipped is None and ok.follow.step == "estimate"


def test_ask_user_rejected_when_pending(env) -> None:
    n = node(env, "매출은 얼마인가")
    r = execute(env.ws, n, "ask_user", {"text": "기간은?"}, "ask")
    assert r.pending and r.node_requests
    from telescope_cli import jsonl
    jsonl.append_new(env.ws.pending_file, "req_id", "pending", dict(r.pending))
    other = node(env, "다른 질문 마디")
    assert execute(env.ws, n, "ask_user", {"text": "다른 질문"}, "ask").skipped == "precondition"
    assert execute(env.ws, other, "ask_user", {"text": "다른 질문"}, "ask").skipped is None


def test_propose_branch_rules(env) -> None:
    root = node(env, "매출 구조는 어떠한가")
    n = node(env, "매출은 얼마인가", parent=root.node_id)
    assert execute(env.ws, n, "propose_branch", {"text": "하위", "kind": "value", "refs": []}, "auto").skipped \
        == "precondition"
    cid = _fact(env, n)
    r = execute(env.ws, n, "propose_branch", {"text": "하위", "kind": "value", "refs": [cid]}, "ask")
    assert r.skipped is None and r.pending and r.pending["kind"] == "branch"
    assert r.node_requests[0]["approved"] is False
    set_limit(env.ws, max_depth=1)
    assert execute(env.ws, n, "propose_branch", {"text": "다른 하위", "kind": "value", "refs": [cid]},
                   "auto").skipped == "precondition"


def test_propose_close_unmet_gives_reason(env) -> None:
    n = node(env, "매출은 얼마인가", kind="value")
    r = execute(env.ws, n, "propose_close", {"kind": "answered"}, "ask")
    assert r.note is not None and r.note.reason == "close_unmet"
