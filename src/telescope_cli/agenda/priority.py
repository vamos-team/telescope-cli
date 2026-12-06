"""다음에 다룰 마디(01의 마디 주기 1, 03의 A26): 지켜보기 → 크기 → 깊이 → `order` → `node_id`."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from ..ledger.schema import read_marks
from ..workspace import Workspace
from . import store
from .schema import Node, Status


def watched_ids(ws: Workspace) -> set[str]:
    """`watch` 표시가 현재인 개체와 마디."""
    state: dict[str, str] = {}
    for m in read_marks(ws.marks_file):
        if m.get("mark") in ("watch", "unwatch"):
            state[m["target"]] = m["mark"]
    return {t for t, mark in state.items() if mark == "watch"}


def is_watched(node: Node, watched: set[str]) -> bool:
    return node.node_id in watched or any(e in watched for e in node.target.entities)


def _key(node: Node, watched: set[str]) -> tuple:
    size = (0, Decimal(0)) if node.size is None else (1, -Decimal(node.size.ratio))
    return (0 if is_watched(node, watched) else 1, size, node.depth, node.order, node.node_id)


def candidates(tree: store.Tree) -> list[Node]:
    """`open`이고 `approved`이며 자식이 없는 마디."""
    return [n for n in tree.nodes.values() if n.status == Status.OPEN and n.approved and not tree.children(n.node_id)]


def ranked(ws: Workspace) -> list[Node]:
    """후보 전체를 순서대로. 크기가 작은 마디도 빠지지 않는다."""
    watched = watched_ids(ws)
    return sorted(candidates(store.load(ws)), key=lambda n: _key(n, watched))


def next_node(ws: Workspace, exclude: Iterable[str] = ()) -> Node | None:
    skip = set(exclude)
    for n in ranked(ws):
        if n.node_id not in skip:
            return n
    return None


__all__ = ["candidates", "is_watched", "next_node", "ranked", "watched_ids"]
