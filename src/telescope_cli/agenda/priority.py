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


def _key(node: Node, watched: set[str], common: set[str] = frozenset()) -> tuple:
    size = (0, Decimal(0)) if node.size is None else (1, -Decimal(node.size.ratio))
    # 지켜보기 → 공통 노출(T12) → 기준치 마디(`origin: code`) → 크기 → 깊이 → order
    code = 0 if getattr(node, "origin", None) == "code" else 1
    shared = 0 if (node.target.entity or "") in common else 1
    return (0 if is_watched(node, watched) else 1, shared, code, size, node.depth, node.order, node.node_id)


def common_exposure(ws: Workspace, tree: store.Tree) -> set[str]:
    """이미 다룬 개체(열림이 아니거나 하위 질문으로 풀린 마디의 대상) 2개 이상과 관계 노트로 이어진 개체(01의 "공통 노출 우선")."""
    if not ws.relations_file.exists():
        return set()
    from ..notes import query
    handled = {e for n in tree.nodes.values() if n.status != Status.OPEN or tree.children(n.node_id)
               for e in n.target.entities}
    if len(handled) < 2:
        return set()
    return set(query.common_neighbors(query.load(ws), handled))


def candidates(tree: store.Tree) -> list[Node]:
    """`open`이고 `approved`이며 자식이 없는 마디."""
    return [n for n in tree.nodes.values() if n.status == Status.OPEN and n.approved
            and not [k for k in tree.children(n.node_id) if getattr(k, "origin", None) != "code"]]


def ranked(ws: Workspace) -> list[Node]:
    """후보 전체를 순서대로. 크기가 작은 마디도 빠지지 않는다."""
    watched = watched_ids(ws)
    tree = store.load(ws)
    common = common_exposure(ws, tree)
    return sorted(candidates(tree), key=lambda n: _key(n, watched, common))


def next_node(ws: Workspace, exclude: Iterable[str] = (), *, back: Iterable[str] = (),
              root: str | None = None, within: str | None = None) -> Node | None:
    """다음 마디. `back`(이번 실행에서 다시 연 마디)은 지켜보기 표시와 관계없이 맨 뒤로 보낸다(뺀 것이 아니다).

    `root`를 주면 그 뿌리의 나무에서만, `within`을 주면 그 마디와 그 밑에서만 고른다.
    """
    skip = set(exclude)
    later = set(back)
    tree = store.load(ws) if within is not None else None
    allowed = None
    if tree is not None and within in tree:
        allowed = {within, *(d.node_id for d in tree.descendants(within))}
    pool = [n for n in ranked(ws) if n.node_id not in skip and (root is None or n.root == root)
            and (allowed is None or n.node_id in allowed)]
    pool.sort(key=lambda n: n.node_id in later)      # 안정 정렬: 순서를 지킨 채 다시 연 마디만 뒤로
    return pool[0] if pool else None


__all__ = ["common_exposure", "candidates", "is_watched", "next_node", "ranked", "watched_ids"]
