from __future__ import annotations

import pytest

from telescope_cli import jsonl
from telescope_cli.agenda import store
from telescope_cli.agenda.schema import Node, check_status


def _limits(ws, **kw):
    s = ws.settings
    s.limits = s.limits.model_copy(update=kw)
    ws.save_settings(s)


def root(ws, q="뿌리 질문", **kw):
    return store.add_node(ws, parent=None, kind="locate", question=q, origin="user", label="public",
                          trigger={"type": "question", "text": q}, **kw)


def child(ws, parent, q="하위 질문", **kw):
    kw.setdefault("kind", "value")
    return store.add_node(ws, parent=parent, question=q, origin="user", label="public", **kw)


def test_add_assigns_ids_depth_order_root(ws) -> None:
    r = root(ws)
    a = child(ws, r.node_id)
    b = child(ws, r.node_id)
    c = child(ws, a.node_id)
    assert (r.node_id, a.node_id, b.node_id, c.node_id) == ("a0001", "a0002", "a0003", "a0004")
    assert (r.depth, a.depth, c.depth) == (0, 1, 2)
    assert (a.order, b.order) == (1, 2) and r.order == 1
    assert c.root == "a0001" and r.root == "a0001"
    assert r.trigger.type == "question" and a.trigger is None
    assert a.status == "open" and a.status_reason is None and a.counters.steps == 0
    rec = jsonl.read(ws.agenda_file)[0]
    for k in ("node_id", "parent", "root", "kind", "question", "target", "status", "status_reason", "closed_by",
              "stamped_from", "stamp_slot", "templates", "origin", "basis_claims", "approved", "scope", "size",
              "order", "depth", "label", "counters", "trigger", "run_id", "at"):
        assert k in rec, k


def test_tree_queries(ws) -> None:
    r = root(ws)
    a, b = child(ws, r.node_id), child(ws, r.node_id)
    c = child(ws, a.node_id)
    r2 = root(ws, "두 번째 뿌리")
    t = store.load(ws)
    assert [n.node_id for n in t.roots()] == [r.node_id, r2.node_id]
    assert [n.node_id for n in t.children(r.node_id)] == [a.node_id, b.node_id]
    assert [n.node_id for n in t.ancestors(c.node_id)] == [a.node_id, r.node_id]
    assert [n.node_id for n in t.descendants(r.node_id)] == [a.node_id, c.node_id, b.node_id]
    assert [n.node_id for n in t.leaves()] == [c.node_id, b.node_id, r2.node_id]


def test_update_appends_and_last_line_wins(ws) -> None:
    r = root(ws)
    store.update(ws, r.node_id, question="고친 질문")
    assert store.get(ws, r.node_id).question == "고친 질문"
    hist = store.history(ws, r.node_id)
    assert [h["question"] for h in hist] == ["뿌리 질문", "고친 질문"]
    with pytest.raises(ValueError):
        store.update(ws, r.node_id, at="2026-01-01T00:00:00Z")
    with pytest.raises(ValueError):
        store.update(ws, "a0099", question="x")


def test_status_pairs() -> None:
    assert check_status("open", None) == ("open", None)
    assert check_status("hold", "user_drop") == ("hold", "user_drop")
    for st, reason in [("open", "claims"), ("answered", "absence"), ("not_found", "claims"), ("hold", None),
                       ("limit", "user_hold"), ("answered", None), ("closed", "claims")]:
        with pytest.raises(ValueError):
            check_status(st, reason)


def test_set_status_checks_pair_and_writes_nothing_on_error(ws) -> None:
    r = root(ws)
    before = ws.agenda_file.read_bytes()
    with pytest.raises(ValueError):
        store.set_status(ws, r.node_id, "answered", "absence")
    assert ws.agenda_file.read_bytes() == before
    n = store.set_status(ws, r.node_id, "answered", "claims", ["c000001"])
    assert n.closed_by == ["c000001"]
    assert store.set_status(ws, r.node_id, "open", None).closed_by == []


def test_node_shape_rules() -> None:
    base = dict(node_id="a0002", parent="a0001", root="a0001", kind="value", question="q", origin="user",
                approved=True, order=1, depth=1, label="public")
    Node(**base)
    bad = [
        {"target": {"entities": ["e000001"], "set": {"name": "s", "members": ["e000002"]}}},
        {"target": {"entities": ["e000001", "e000002"]}},
        {"trigger": {"type": "question"}},                    # 뿌리가 아닌데 trigger
        {"status": "open", "closed_by": ["c000001"]},
        {"label": "secret"},
        {"stamped_from": "a0001"},                             # stamp_slot 없음
        {"templates": [{"kind": "value", "question": "{대상}의 값"}]},   # 집합 대상이 아님
        {"depth": 0},
        {"question": "  "},
        {"kind": "summary"},
    ]
    for change in bad:
        with pytest.raises(ValueError):
            Node(**{**base, **change})


def _count(ws):
    return len(jsonl.read(ws.agenda_file)) if ws.agenda_file.exists() else 0


def test_limit_depth(ws) -> None:
    _limits(ws, max_depth=1)
    r = root(ws)
    a = child(ws, r.node_id)
    n = _count(ws)
    with pytest.raises(store.LimitError) as e:
        child(ws, a.node_id)
    assert e.value.limit == "max_depth" and _count(ws) == n


def test_limit_children(ws) -> None:
    _limits(ws, max_children=2)
    r = root(ws)
    child(ws, r.node_id)
    child(ws, r.node_id)
    n = _count(ws)
    with pytest.raises(store.LimitError) as e:
        child(ws, r.node_id)
    assert e.value.limit == "max_children" and _count(ws) == n


def test_limit_nodes_counts_held(ws) -> None:
    _limits(ws, max_nodes=2)
    r = root(ws)
    a = child(ws, r.node_id)
    store.set_status(ws, a.node_id, "hold", "user_drop")
    n = _count(ws)
    with pytest.raises(store.LimitError) as e:
        child(ws, r.node_id)
    assert e.value.limit == "max_nodes" and _count(ws) == n


def test_scope_inherited_from_parent(ws) -> None:
    r = root(ws, scope={"sources": ["dart"], "period_from": "2025", "period_to": "2026Q3"})
    a = child(ws, r.node_id)
    assert a.scope.period_from == "2025" and a.scope.sources == ["dart"]
    with pytest.raises(ValueError):
        child(ws, r.node_id, scope={"period_from": "2026", "period_to": "2025"})


def test_malformed_line_is_skipped(ws) -> None:
    root(ws)
    jsonl.append(ws.agenda_file, {"node_id": "a0002", "kind": "nonsense"})
    with pytest.warns(UserWarning):
        t = store.load(ws)
    assert list(t.nodes) == ["a0001"]


def test_malformed_last_line_falls_back_to_last_good_line(ws) -> None:
    _limits(ws, max_nodes=3)
    r = root(ws)
    c = child(ws, r.node_id)
    g = child(ws, c.node_id)
    jsonl.append(ws.agenda_file, {**store.get(ws, c.node_id).to_record(), "status": "bogus"})
    with pytest.warns(UserWarning):
        t = store.load(ws)
    assert set(t.nodes) == {r.node_id, c.node_id, g.node_id} and t.need(c.node_id).status == "open"
    with pytest.warns(UserWarning), pytest.raises(store.LimitError):
        child(ws, r.node_id, q="넷째")


def test_unreadable_node_still_counts_for_max_nodes(ws) -> None:
    _limits(ws, max_nodes=2)
    root(ws)
    jsonl.append(ws.agenda_file, {"node_id": "a0002", "kind": "nonsense"})
    with pytest.warns(UserWarning), pytest.raises(store.LimitError):
        root(ws, "셋째")
