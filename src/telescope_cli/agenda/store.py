"""`agenda.jsonl`의 추가와 접기. 마디는 지우지 않는다. 고칠 때는 같은 `node_id`로 새 줄을 추가한다."""

from __future__ import annotations

import warnings
from collections.abc import Iterable
from contextlib import contextmanager
from typing import Any, Iterator

from .. import ids, jsonl, labels
from ..workspace import Workspace
from .schema import Node, Status, Trigger, check_status, parse_node


class LimitError(ValueError):
    """아젠다 한도(`max_depth`, `max_children`, `max_nodes`)에 걸려 쓰지 않았다."""

    def __init__(self, limit: str, message: str):
        super().__init__(message)
        self.limit = limit


class Tree:
    """접은 아젠다. 마디는 `Node`다. 형제는 `order`, 그다음 `node_id` 순이다."""

    def __init__(self, nodes: Iterable[Node], *, unreadable: Iterable[str] = ()):
        self.nodes: dict[str, Node] = {n.node_id: n for n in nodes}
        # 줄이 모두 모양이 틀려 읽지 못한 마디. 한도를 셀 때는 넣는다(파일에는 있다)
        self.unreadable: frozenset[str] = frozenset(unreadable) - set(self.nodes)
        self._kids: dict[str | None, list[Node]] = {}
        for n in self.nodes.values():
            self._kids.setdefault(n.parent, []).append(n)
        for kids in self._kids.values():
            kids.sort(key=lambda n: (n.order, n.node_id))

    def __len__(self) -> int:
        return len(self.nodes)

    def __contains__(self, node_id: object) -> bool:
        return node_id in self.nodes

    def get(self, node_id: str) -> Node | None:
        return self.nodes.get(node_id)

    def need(self, node_id: str) -> Node:
        n = self.nodes.get(node_id)
        if n is None:
            raise ValueError(f"없는 마디다: {node_id}")
        return n

    def children(self, node_id: str) -> list[Node]:
        return list(self._kids.get(node_id, []))

    def roots(self) -> list[Node]:
        return list(self._kids.get(None, []))

    def ancestors(self, node_id: str) -> list[Node]:
        """부모부터 뿌리까지."""
        out: list[Node] = []
        seen = {node_id}
        cur = self.need(node_id).parent
        while cur is not None and cur not in seen and cur in self.nodes:
            seen.add(cur)
            out.append(self.nodes[cur])
            cur = self.nodes[cur].parent
        return out

    def descendants(self, node_id: str) -> list[Node]:
        """앞에서부터(전위) 자손 전체. 자기는 넣지 않는다."""
        out: list[Node] = []
        seen = {node_id}
        stack = list(reversed(self.children(node_id)))
        while stack:
            n = stack.pop()
            if n.node_id in seen:
                continue
            seen.add(n.node_id)
            out.append(n)
            stack.extend(reversed(self.children(n.node_id)))
        return out

    def leaves(self) -> list[Node]:
        return [n for n in self.walk() if not self._kids.get(n.node_id)]

    def walk(self) -> list[Node]:
        """뿌리마다 전위 순서로 모든 마디."""
        out: list[Node] = []
        for r in self.roots():
            out.append(r)
            out.extend(self.descendants(r.node_id))
        return out


@contextmanager
def agenda_lock(ws: Workspace) -> Iterator[None]:
    """번호 발급, 한도 검사, 여러 줄의 고침을 하나씩 한다."""
    with jsonl.dir_lock(ws.root / ".agenda.lock"):
        yield


def _records(ws: Workspace) -> list[dict[str, Any]]:
    return jsonl.read(ws.agenda_file)


def load(ws: Workspace) -> Tree:
    """`agenda.jsonl`을 같은 `node_id`의 마지막 줄로 접는다.

    모양이 틀린 줄은 경고하고 건너뛴다. 그 마디는 모양이 맞는 앞 줄 가운데 마지막 줄로 읽는다(마디와 하위 가지가
    사라지지 않게). 맞는 줄이 하나도 없는 마디는 `Tree.unreadable`에 남아 마디 수 한도에 센다.
    """
    by_id: dict[str, list[dict[str, Any]]] = {}
    for r in _records(ws):
        key = r.get("node_id")
        if isinstance(key, str):
            by_id.setdefault(key, []).append(r)
    nodes = []
    unreadable = []
    for node_id, recs in by_id.items():
        for i, rec in enumerate(reversed(recs)):
            try:
                nodes.append(parse_node(rec))
            except ValueError as e:
                first = (str(e).strip().splitlines() or [""])[0]
                warnings.warn(f"{ws.agenda_file}: 모양이 틀린 마디 줄을 건너뛰었다({node_id}: {first})", stacklevel=2)
                continue
            break
        else:
            unreadable.append(node_id)
    return Tree(nodes, unreadable=unreadable)


def get(ws: Workspace, node_id: str) -> Node | None:
    return load(ws).get(node_id)


def history(ws: Workspace, node_id: str) -> list[dict[str, Any]]:
    """그 마디의 모든 줄(앞에서부터)."""
    return [r for r in _records(ws) if r.get("node_id") == node_id]


def _next_id(ws: Workspace) -> str:
    best = 0
    last = None
    for r in _records(ws):
        v = r.get("node_id")
        if isinstance(v, str):
            try:
                n = ids.id_number("node", v)
            except ValueError:
                continue
            if n > best:
                best, last = n, v
    return ids.next_id("node", last)


def _write(ws: Workspace, node: Node) -> Node:
    rec = node.to_record()
    rec.pop("at", None)   # 쓰는 시각은 jsonl이 찍는다
    written = jsonl.append(ws.agenda_file, rec)
    return parse_node(written)


def _limits(ws: Workspace):
    return ws.settings.limits


def check_add(tree: "Tree", lim: Any, parent: str | None, *, stamped: bool = False, nodes: int = 1) -> int:
    """마디 `nodes`개를 `parent` 밑에 더할 수 있는지 본다. 한도에 걸리면 `LimitError`. 새 마디의 깊이를 돌려준다.

    파일을 쓰지 않는다. 마디를 쓰기 전에 다른 파일(개체 줄)을 먼저 쓰는 조작이 미리 부른다.
    """
    if parent is not None:
        p = tree.need(parent)
        depth = p.depth + 1
        if depth > lim.max_depth:
            raise LimitError("max_depth", f"깊이 {depth}가 한도 max_depth={lim.max_depth}를 넘는다")
        if not stamped and len(tree.children(parent)) >= lim.max_children:
            raise LimitError("max_children", f"{parent}의 가지가 이미 max_children={lim.max_children}개다")
    else:
        depth = 0
    have = len(tree) + len(tree.unreadable)
    if have + nodes > lim.max_nodes:
        raise LimitError("max_nodes", f"마디 {nodes}개를 더할 자리가 없다(max_nodes={lim.max_nodes}, 지금 {have}개)")
    return depth


def add_node(
    ws: Workspace,
    *,
    parent: str | None,
    kind: str,
    question: str,
    target: dict[str, Any] | None = None,
    origin: str,
    label: str,
    basis_claims: Iterable[str] = (),
    approved: bool = True,
    stamped_from: str | None = None,
    stamp_slot: int | None = None,
    trigger: dict[str, Any] | Trigger | None = None,
    scope: dict[str, Any] | None = None,
    run_id: str | None = None,
    round: int | None = None,
) -> Node:
    """새 번호로 한 줄을 추가한다. 한도에 걸리면 `LimitError`이고 아무것도 쓰지 않는다.

    `label`은 부르는 쪽이 02의 아젠다 `label` 규칙으로 구해 넘긴다. 부모, 조상, 대상 개체의 표시는 합치지 않는다.
    `scope`를 주지 않으면 부모의 범위를 물려받는다. 찍어 낸 마디(`stamped_from`)는 `max_children`을 보지 않는다.
    """
    labels.check(label)
    with agenda_lock(ws):
        tree = load(ws)
        check_add(tree, _limits(ws), parent, stamped=stamped_from is not None)
        if parent is not None:
            p = tree.need(parent)
            depth, root = p.depth + 1, p.root
            order = max((k.order for k in tree.children(parent)), default=0) + 1
            inherited = p.scope.model_dump(mode="json")
        else:
            depth, root = 0, None
            order = max((r.order for r in tree.roots()), default=0) + 1
            inherited = None
        node_id = _next_id(ws)
        if round is None:
            round = default_round(ws, tree, parent, target or {}, stamped_from)
        node = Node(
            node_id=node_id, parent=parent, root=root or node_id, kind=kind, question=question.strip(),
            target=target or {}, origin=origin, basis_claims=list(basis_claims), approved=approved,
            stamped_from=stamped_from, stamp_slot=stamp_slot,
            scope=scope if scope is not None else (inherited or {}),
            order=order, depth=depth, label=label, trigger=trigger, run_id=run_id, round=round,
        )
        return _write(ws, node)


def _target_entity(target: Any) -> str | None:
    if isinstance(target, dict):
        ents = target.get("entities") or []
        return ents[0] if len(ents) == 1 and not target.get("set") else None
    return getattr(target, "entity", None)


def default_round(ws: Workspace, tree: Any, parent: str | None, target: Any, stamped_from: str | None) -> int:
    """01의 라운드 표. 뿌리 0, 찍어 낸 마디는 집합 마디와 같고, 대상이 없거나 부모와 같으면 부모와 같다. 대상이
    계기 글에 이름이 그대로 나온 개체면 0, 그 밖에 대상이 바뀌면 부모 + 1. 판단 주체(T09)는 아직 없다."""
    if parent is None:
        return 0
    if stamped_from is not None:
        src = tree.get(stamped_from)
        return int(getattr(src, "round", 0) or 0) if src is not None else 0
    p = tree.need(parent)
    pr = int(getattr(p, "round", 0) or 0)
    ent = _target_entity(target)
    if ent is None or ent == p.target.entity:
        return pr
    root = tree.get(p.root)
    text = (root.trigger.text if root is not None and root.trigger is not None else "") or ""
    if text:
        from ..notes import store as notes_store
        for e in notes_store.current_entities(ws):
            if e.get("entity_id") == ent and e.get("name") and e["name"] in text:
                return 0
    return pr + 1


def update(ws: Workspace, node_id: str, **changes: Any) -> Node:
    """바뀐 값을 넣은 마디 전체를 같은 `node_id`의 새 줄로 추가한다. 이전 줄은 남는다."""
    if "node_id" in changes or "at" in changes:
        raise ValueError("node_id와 at은 고치지 않는다")
    with agenda_lock(ws):
        cur = load(ws).need(node_id)
        data = cur.to_record()
        data.update(changes)
        return _write(ws, parse_node(data))


def set_status(ws: Workspace, node_id: str, status: str, reason: str | None,
               closed_by: Iterable[str] = ()) -> Node:
    """02의 짝 검사를 거쳐 상태를 바꾼다. `open`은 `closed_by`를 비운다."""
    status, reason = check_status(status, reason)
    closed = [] if status == Status.OPEN else list(dict.fromkeys(closed_by))
    return update(ws, node_id, status=status, status_reason=reason, closed_by=closed)


__all__ = ["LimitError", "Tree", "add_node", "check_add", "agenda_lock", "get", "history", "load", "set_status", "update"]
