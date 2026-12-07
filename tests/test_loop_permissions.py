"""T07 승인 대기: 가지(branch)와 질문(question)."""

from __future__ import annotations

import pytest

from telescope_cli.agenda import store as agenda_store
from telescope_cli.loop import permissions
from tests.t06env import make_env, node


def _branch(env):
    parent = node(env, "A사의 매출은 어디에 있나")
    child = agenda_store.add_node(env.ws, parent=parent.node_id, kind="locate", question="하위 질문", origin="model",
                                  label="public", approved=False)
    agenda_store.set_status(env.ws, parent.node_id, "hold", "pending")
    rid = permissions.enqueue(env.ws, {"kind": "branch", "detail": {"child": child.node_id}, "label": "public",
                                       "node_id": parent.node_id})
    return parent, child, rid


def test_levels():
    assert permissions.allowed(None, "ask")
    assert not permissions.allowed("auto", "collect")
    assert permissions.allowed("collect", "auto")


def test_branch_approve(tmp_path):
    env = make_env(tmp_path)
    parent, child, rid = _branch(env)
    assert [r["req_id"] for r in permissions.waiting(env.ws)] == [rid]
    permissions.decide(env.ws, rid, True)
    assert agenda_store.get(env.ws, child.node_id).approved
    assert agenda_store.get(env.ws, parent.node_id).status == "open"
    assert permissions.waiting(env.ws) == []
    with pytest.raises(ValueError):
        permissions.decide(env.ws, rid, True)


def test_branch_deny_keeps_child_held(tmp_path):
    env = make_env(tmp_path)
    parent, child, rid = _branch(env)
    permissions.decide(env.ws, rid, False)
    c = agenda_store.get(env.ws, child.node_id)
    assert (c.status, c.status_reason) == ("hold", "user_drop")


def test_question_reopens(tmp_path):
    env = make_env(tmp_path)
    n = node(env, "질문 마디")
    agenda_store.set_status(env.ws, n.node_id, "hold", "ask_user")
    rid = permissions.enqueue(env.ws, {"kind": "question", "detail": {"text": "무엇인가"}, "label": "public",
                                       "node_id": n.node_id})
    permissions.decide(env.ws, rid, True)
    assert agenda_store.get(env.ws, n.node_id).status == "open"
    with pytest.raises(ValueError):
        permissions.enqueue(env.ws, {"kind": "nonsense", "label": "public"})
