from __future__ import annotations

from telescope_cli.agenda import priority, store
from telescope_cli.ledger import store as ledger


def n(ws, parent=None, target=None, kind="locate"):
    return store.add_node(ws, parent=parent, kind=kind, question="q", origin="user", label="public", target=target,
                          trigger={"type": "question"} if parent is None else None).node_id


def size(ws, node_id, ratio):
    store.update(ws, node_id, size={"claim_id": "c000001", "ratio": ratio})


def ids(ws):
    return [x.node_id for x in priority.ranked(ws)]


def test_candidates_are_open_approved_leaves(ws) -> None:
    r = n(ws)
    a, b, c = n(ws, r), n(ws, r), n(ws, r)
    store.set_status(ws, b, "hold", "user_hold")
    store.update(ws, c, approved=False)
    assert ids(ws) == [a]
    assert priority.next_node(ws).node_id == a and priority.next_node(ws, exclude=[a]) is None


def test_order_watch_size_depth_order(ws) -> None:
    r1, r2 = n(ws), n(ws)
    a, b = n(ws, r1), n(ws, r1)          # 깊이 1, order 1, 2
    deep = n(ws, a)                       # 깊이 2
    # 지금 잎: r2(깊이 0), b, deep. 크기를 재지 않은 마디는 잰 마디보다 앞
    assert ids(ws) == [r2, b, deep]
    size(ws, r2, "0.10")
    size(ws, b, "0.50")
    assert ids(ws) == [deep, b, r2]       # 재지 않은 것 → 큰 것 → 작은 것
    size(ws, deep, "0.20")
    assert ids(ws) == [b, deep, r2]       # 크기가 깊이보다 먼저
    ledger.add_mark(ws, r2, "watch", by="user")
    assert ids(ws) == [r2, b, deep]       # 지켜보기가 크기보다 먼저
    ledger.add_mark(ws, r2, "unwatch", by="user")
    assert ids(ws) == [b, deep, r2]       # 작은 마디도 목록에 남는다


def test_watch_entity_and_same_input_same_order(ws) -> None:
    r = n(ws)
    a = n(ws, r)
    b = n(ws, r, target={"entities": ["e000007"]})
    assert ids(ws) == [a, b]
    ledger.add_mark(ws, "e000007", "watch", by="user")
    assert ids(ws) == [b, a]
    assert all(ids(ws) == [b, a] for _ in range(5))


def test_depth_then_order_then_id(ws) -> None:
    r = n(ws)
    kids = [n(ws, r) for _ in range(3)]
    store.update(ws, kids[2], order=1)
    store.update(ws, kids[0], order=3)
    assert ids(ws) == [kids[2], kids[1], kids[0]]           # order 1, 2, 3
    store.update(ws, kids[1], order=1)
    assert ids(ws) == [kids[1], kids[2], kids[0]]           # order가 같으면 node_id 순
