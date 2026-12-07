"""아젠다 조작: show, add, edit, hold, drop, reopen, move, scope, watch. 모델을 부르지 않는다.

사용자가 만든 마디는 `origin: user`, `approved: true`이고, 질문 글의 표시는 만든 때의 전송 모드가 정한다.
사용자가 손으로 정할 수 있는 상태는 `hold`와 `open`뿐이다. 닫기는 `agenda.close`가 장부를 보고 한다.
"""

from __future__ import annotations

from typing import Any

from .. import labels
from ..agenda import close, expand, priority, store
from ..agenda.schema import USER_HOLD_REASONS, Node, NodeKind, Scope, Status, Template
from ..ledger import store as ledger_store
from ..ledger.schema import ENTITY_ID_RE, NODE_ID_RE
from ..notes import resolve
from ..notes import store as notes_store
from ..workspace import Workspace
from .claims import unread_results


def _input_label(ws: Workspace) -> str:
    return labels.for_input(ws.settings.mode)


def _entity_ref(ws: Workspace, ref: str, type_: str | None, *, create: bool = True) -> str:
    """개체 번호 또는 이름. 이름은 규칙으로 풀고, 없으면(`create`) 개체 줄을 만든다.

    종류(`type_`)를 주지 않으면 종류와 관계없이 풀고, 새로 만들 때만 `other`로 둔다.
    """
    ref = (ref or "").strip()
    if not ref:
        raise ValueError("개체가 비었다")
    if ENTITY_ID_RE.fullmatch(ref):
        if notes_store.get_entity(ws, ref) is None:
            raise ValueError(f"없는 개체다: {ref}")
        return notes_store.get_entity(ws, ref)["entity_id"]
    if not create or type_ is None:
        found = resolve.resolve(ws, ref)
        if found is not None:
            return found
        if not create:
            raise ValueError(f"개체를 찾지 못했다: {ref!r}")
    # 사용자가 친 이름이므로 표시는 지금의 전송 모드가 정한다
    return resolve.ensure(ws, ref, type_ or "other", None, _input_label(ws))


def _settle(ws: Workspace, node_id: str | None) -> tuple[list[str], list[str]]:
    """나무가 바뀐 뒤 마디 하나의 닫힘을 다시 맞춘다. (닫힌 마디, 다시 연 마디).

    열린 마디는 읽지 않은 탐색 결과가 없을 때만 닫는다(01의 닫는 시점). 닫힌 마디는 근거를 다시 본다.
    """
    if node_id is None:
        return [], []
    tree = store.load(ws)
    node = tree.need(node_id)
    reopened: list[str] = []
    if close.needs_info(node) and not tree.children(node_id):
        # 자식을 잃어 잎이 된 needs_info 마디는 열고, 아래의 열린 잎 규칙(읽지 않은 결과)으로 다시 본다
        with store.agenda_lock(ws):
            reopened = [store.set_status(ws, node_id, Status.OPEN, None).node_id,
                        *(n.node_id for n in close.reopen_ancestors(ws, node_id))]
        tree = store.load(ws)
        node = tree.need(node_id)
    if node.status == Status.OPEN or close.needs_info(node):
        # 닫는 시점의 규칙은 잎에만 쓴다. 자식이 있는 마디는 자식으로만 닫힌다(close.apply의 위로 오르기와 같다).
        if not tree.children(node_id) and unread_results(ws, node_id):
            return [], reopened
        changed = close.apply(ws, node_id)
        return ([n.node_id for n in changed if n.status in close.CLOSED or close.needs_info(n)],
                list(dict.fromkeys(reopened + [n.node_id for n in changed if n.status == Status.OPEN])))
    if node.status in close.CLOSED:
        return [], [n.node_id for n in close.recheck(ws, node_id)]
    return [], []


def _entity_key(ws: Workspace, ref: str, type_: str | None) -> str:
    """`_entity_ref`가 쓸 개체를 파일을 쓰지 않고 미리 정한다. 틀린 참조는 여기서 ValueError다.

    이미 있는 개체면 그 번호, 새로 만들 이름이면 `new:<정규화한 이름>`이다(같은 키는 한 개체로 합쳐진다).
    """
    ref = (ref or "").strip()
    if not ref:
        raise ValueError("개체가 비었다")
    if ENTITY_ID_RE.fullmatch(ref):
        ent = notes_store.get_entity(ws, ref)
        if ent is None:
            raise ValueError(f"없는 개체다: {ref}")
        return ent["entity_id"]
    found = resolve.resolve(ws, ref, type_)
    if found is None and type_ is None:
        found = resolve.resolve(ws, ref)
    if found is not None:
        return found
    resolve.check_name(ref)
    return f"new:{type_ or 'other'}:{resolve.normalize_name(ref)}"


def _node_row(n: Node, tree: store.Tree, claim_counts: dict[str, int], watched: set[str], base: int) -> dict[str, Any]:
    return {
        "node_id": n.node_id, "parent": n.parent, "kind": n.kind, "question": n.question, "status": n.status,
        "status_reason": n.status_reason, "closed_by": list(n.closed_by), "depth": n.depth, "indent": n.depth - base,
        "order": n.order, "label": n.label, "approved": n.approved, "origin": n.origin,
        "size": n.size.ratio if n.size else None, "claims": claim_counts.get(n.node_id, 0),
        "watched": priority.is_watched(n, watched), "target": n.target.model_dump(mode="json"),
        "scope": n.scope.model_dump(mode="json"), "stamped_from": n.stamped_from, "stamp_slot": n.stamp_slot,
        "children": len(tree.children(n.node_id)),
        "round": int(getattr(n, "round", 0) or 0), "exposure": (n.bound or {}).get("exposure"),
        "signals": list((n.bound or {}).get("signals") or []),
    }


def show(ws: Workspace, node_id: str | None = None) -> dict[str, Any]:
    tree = store.load(ws)
    if node_id is not None:
        top = tree.need(node_id)
        nodes, base = [top, *tree.descendants(node_id)], top.depth
    else:
        nodes, base = tree.walk(), 0
    counts: dict[str, int] = {}
    for c in ledger_store.view(ws).current():
        if c.get("node_id"):
            counts[c["node_id"]] = counts.get(c["node_id"], 0) + 1
    watched = priority.watched_ids(ws)
    return {"nodes": [_node_row(n, tree, counts, watched, base) for n in nodes], "total": len(tree),
            "limits": {"max_nodes": ws.settings.limits.max_nodes, "max_depth": ws.settings.limits.max_depth,
                       "max_children": ws.settings.limits.max_children}}


def add(
    ws: Workspace,
    question: str,
    *,
    kind: str,
    parent: str | None = None,
    target: str | None = None,
    target_type: str | None = None,
    set_name: str | None = None,
    members: list[str] | None = None,
    child_kind: str = NodeKind.VALUE.value,
) -> dict[str, Any]:
    """사용자의 마디를 만든다. 대상이 집합이면 질문을 틀 하나로 써서 바로 하위 마디를 찍는다."""
    kind = NodeKind(kind).value
    members = list(members or [])
    if target and (set_name or members):
        raise ValueError("--target과 --set은 함께 쓰지 않는다")
    if bool(set_name) != bool(members):
        raise ValueError("집합은 --set 이름과 --member 하나 이상을 함께 준다")
    if not question or not question.strip():
        raise ValueError("질문이 비었다")
    label = _input_label(ws)
    template = None
    if set_name:
        template = Template(kind=child_kind, question=question)   # {대상} 자리가 없으면 ValueError
    lim = ws.settings.limits
    with store.agenda_lock(ws):
        tree = store.load(ws)
        # 개체 줄을 쓰기 전에 참조와 한도를 모두 본다. 마디가 거부되면 어느 파일도 바뀌지 않는다.
        # 집합이면 찍어 낼 하위 마디(같은 개체로 풀리는 대상은 하나로 센다)의 자리와 깊이도 함께 본다.
        if target_type is not None:
            notes_store.EntityType(target_type)
        keys = [_entity_key(ws, r, target_type) for r in ([target] if target else members)]
        extra = len(dict.fromkeys(keys)) if template is not None else 0
        depth = store.check_add(tree, lim, parent, nodes=1 + extra)
        if template is not None and depth + 1 > lim.max_depth:
            raise store.LimitError("max_depth", f"찍어 낼 마디의 깊이 {depth + 1}가 max_depth={lim.max_depth}를 넘는다")
        tgt: dict[str, Any] = {}
        if target:
            tgt = {"entities": [_entity_ref(ws, target, target_type)]}
        elif set_name:
            ids = list(dict.fromkeys(_entity_ref(ws, m, target_type) for m in members))
            tgt = {"set": {"name": set_name.strip(), "members": ids}}
        trigger = {"type": "question", "text": question.strip(), "doc_id": None} if parent is None else None
        node = store.add_node(ws, parent=parent, kind=kind, question=question, target=tgt, origin="user",
                              label=label, approved=True, trigger=trigger)
        reopened = close.reopen_ancestors(ws, node.node_id)
        out: dict[str, Any] = {"node": node.to_record(), "stamped": [], "trimmed": 0,
                               "reopened": [n.node_id for n in reopened]}
        if template is not None:
            r = expand.stamp(ws, node.node_id, [template], label)
            out.update(node=r.set_node.to_record(), stamped=[n.to_record() for n in r.created], trimmed=r.trimmed)
        return out


def find_cut(ws: Workspace, cut_id: str) -> dict[str, Any]:
    """실행 기록의 `cut` 사건 하나(`<run_id>:cut<4자리>`)."""
    from .. import runlog
    for rid in runlog.run_ids(ws):
        for c in runlog.events(ws, rid, "cut"):
            if c.get("cut_id") == cut_id:
                return c
    raise ValueError(f"없는 cut이다: {cut_id}")


def add_cut(ws: Workspace, cut_id: str) -> dict[str, Any]:
    """보류된 확장 후보(`cut`)를 살린다(`tele agenda add --cut`). 잘렸을 때 만들려던 질문으로 마디를 만들고, 그 마디에는
    크기 규칙과 신호 규칙을 적용하지 않는다(`bound.override`: `user_cut`). 전파 1회와 횟수 상한은 그대로다.
    표시는 잘린 후보의 표시와 지금 모드의 표시를 합친다."""
    from .session import _user_op
    c = find_cut(ws, cut_id)
    prop = c.get("proposed") if isinstance(c.get("proposed"), dict) else {}
    question = (prop.get("question") or "").strip()
    if not question:
        raise ValueError(f"{cut_id}에는 만들려던 질문이 없어 살릴 수 없다")
    kind = NodeKind(prop.get("kind") or NodeKind.LOCATE.value).value
    parent = c.get("node_id")
    tgt = {"entities": [prop["target"]]} if isinstance(prop.get("target"), str) else {}
    label = labels.merge([c.get("label") or labels.INTERNAL, _input_label(ws)])
    with store.agenda_lock(ws):
        tree = store.load(ws)
        if parent is not None and parent not in tree:
            parent = None
        store.check_add(tree, ws.settings.limits, parent, nodes=1)
        trigger = {"type": "question", "text": question, "doc_id": None} if parent is None else None
        node = store.add_node(ws, parent=parent, kind=kind, question=question, target=tgt, origin="user",
                              label=label, approved=True, trigger=trigger)
        node = store.update(ws, node.node_id, bound={**(node.bound or {}), "override": "user_cut", "cut": cut_id})
        reopened = close.reopen_ancestors(ws, node.node_id)
    _user_op(ws, "agenda_add", {"cut": cut_id, "node": node.node_id})
    return {"node": node.to_record(), "stamped": [], "trimmed": 0, "reopened": [n.node_id for n in reopened],
            "cut": cut_id}


def edit(ws: Workspace, node_id: str, *, question: str | None = None, kind: str | None = None,
         target: str | None = None, target_type: str | None = None) -> dict[str, Any]:
    """질문, 종류, 대상을 고친다. 질문을 고치면 표시는 이전 표시와 새 글의 표시를 합친다.

    닫힌 마디를 고치면 `open`으로 돌리고 닫는 조건을 다시 본다.
    """
    if question is None and kind is None and target is None:
        raise ValueError("고칠 것이 없다(--question, --kind, --target)")
    with store.agenda_lock(ws):
        node = store.load(ws).need(node_id)
        changes: dict[str, Any] = {}
        if question is not None:
            if not question.strip():
                raise ValueError("질문이 비었다")
            changes["question"] = question.strip()
            changes["label"] = labels.merge([node.label, _input_label(ws)])
            if node.trigger is not None and node.trigger.type == "question":
                changes["trigger"] = {**node.trigger.model_dump(mode="json"), "text": question.strip()}
        if kind is not None:
            changes["kind"] = NodeKind(kind).value
        if target is not None:
            if node.target.set is not None:
                raise ValueError("대상이 집합인 마디의 대상은 바꾸지 않는다")
            if node.stamped_from is not None:
                raise ValueError("집합 마디가 찍어 낸 마디의 대상은 바꾸지 않는다")
            changes["target"] = {"entities": [_entity_ref(ws, target, target_type)]}
        was_closed = node.status in close.CLOSED
        if was_closed:
            changes.update(status=Status.OPEN.value, status_reason=None, closed_by=[])
        updated = store.update(ws, node_id, **changes)
        reopened = [n.node_id for n in close.reopen_ancestors(ws, node_id)] if was_closed else []
        closed, _ = _settle(ws, node_id)
        return {"node": (store.get(ws, node_id) or updated).to_record(), "reopened": reopened, "closed": closed}


def _hold(ws: Workspace, node_id: str, reason: str) -> dict[str, Any]:
    with store.agenda_lock(ws):
        tree = store.load(ws)
        node = tree.need(node_id)
        changed = [store.set_status(ws, node_id, Status.HOLD, reason)]
        for d in tree.descendants(node_id):
            if d.status == Status.OPEN:
                changed.append(store.set_status(ws, d.node_id, Status.HOLD, reason))
        # 마지막으로 열려 있던 가지를 보류하면 부모가 닫힐 수 있다
        closed, _ = _settle(ws, node.parent)
        return {"node": changed[0].to_record(), "changed": [n.node_id for n in changed], "was": node.status,
                "closed": closed}


def hold(ws: Workspace, node_id: str) -> dict[str, Any]:
    return _hold(ws, node_id, "user_hold")


def drop(ws: Workspace, node_id: str) -> dict[str, Any]:
    """지우지 않는다. `hold`(`user_drop`)로 둔다. 마디 수에는 계속 든다."""
    return _hold(ws, node_id, "user_drop")


def _open(ws: Workspace, node_id: str) -> Node:
    return store.update(ws, node_id, status=Status.OPEN.value, status_reason=None, closed_by=[],
                        counters={"steps": 0, "idle": 0, "failures": 0})


def reopen(ws: Workspace, node_id: str) -> dict[str, Any]:
    """`open`으로 돌리고 계수기를 0으로 한다. 사용자가 보류한 후손도 연다. 닫혀 있던 조상도 연다.

    그 마디나 후손이 `needs_info`이면 그 밑의 `limit` 잎도 열어 다시 찾게 한다(01의 "다시 찾기"의 사용자 요청).
    승인이나 사용자 답을 기다리는 마디(`pending`, `ask_user`)는 열지 않는다.
    """
    with store.agenda_lock(ws):
        tree = store.load(ws)
        tree.need(node_id)
        changed = [_open(ws, node_id)]
        ancestors = close.reopen_ancestors(ws, node_id)
        for d in tree.descendants(node_id):
            if d.status == Status.HOLD and d.status_reason in USER_HOLD_REASONS and not _waiting_between(tree, node_id, d):
                changed.append(_open(ws, d.node_id))
                # 사이에 닫혀 있던 마디도 연다(열린 자식을 둔 닫힌 마디가 남지 않게)
                ancestors += close.reopen_ancestors(ws, d.node_id)
        for leaf in revisit_targets(tree, node_id, through_user_hold=True):
            if leaf != node_id:
                changed.append(_open(ws, leaf))
            ancestors += close.reopen_ancestors(ws, leaf)
        _settle_nonleaves(ws, [n.node_id for n in [*changed, *ancestors]])
        return {"node": changed[0].to_record(), "changed": [n.node_id for n in changed],
                "reopened_ancestors": list(dict.fromkeys(n.node_id for n in ancestors))}


def _waiting_between(tree: store.Tree, top: str, node: Node) -> bool:
    """`top`과 `node` 사이(둘은 빼고)에 승인이나 답을 기다리는 마디가 있는가."""
    for a in tree.ancestors(node.node_id):
        if a.node_id == top:
            return False
        if a.status == Status.HOLD and a.status_reason in close.WAITING_REASONS:
            return True
    return False


def _settle_nonleaves(ws: Workspace, node_ids: list[str]) -> None:
    """연 마디 가운데 자식이 있는 것을 아래에서 위로 다시 판정한다(03의 U51).

    자식이 모두 멈췄으면 `needs_info`, 답한 자식이 있고 열린 자식이 없으면 `answered`로 돌아간다.
    열어도 조사할 것이 없는 열린 마디를 남기지 않기 위해서다.
    """
    tree = store.load(ws)
    ids = [i for i in dict.fromkeys(node_ids) if i in tree.nodes]
    for nid in sorted(ids, key=lambda i: (-tree.nodes[i].depth, i)):
        now = store.load(ws)
        if now.need(nid).status == Status.OPEN and now.children(nid):
            close.apply(ws, nid)


def revisit_targets(tree: store.Tree, node_id: str | None = None, *, through_user_hold: bool = False) -> list[str]:
    """다시 찾기의 대상(01): `needs_info` 마디(`node_id`를 주면 그 마디와 그 밑만)의 후손 가운데 `limit`인 잎.

    나무를 고치지 않는다. 사이에 사용자 보류나 사용자를 기다리는 마디가 있으면 그 밑은 대상이 아니다.
    `through_user_hold`는 사용자 보류도 함께 여는 `reopen`이 쓴다.
    """
    roots = [tree.need(node_id)] if node_id is not None else [n for n in tree.nodes.values() if n.parent is None]
    out: list[str] = []

    def stops(n) -> bool:
        return n.status == Status.HOLD and not close.needs_info(n) and not (
            through_user_hold and n.status_reason in USER_HOLD_REASONS)

    # 주어진 마디 위에 needs_info 조상이 있으면(사이에 멈추는 보류가 없을 때) 처음부터 그 밑이다
    start = False
    if node_id is not None:
        for a in tree.ancestors(node_id):
            if close.needs_info(a):
                start = True
                break
            if stops(a):
                break
        # 사용자가 다시 여는 보류 마디는 그 밑의 멈춘 잎도 함께 다시 본다
        top = roots[0]
        if through_user_hold and top.status == Status.HOLD and top.status_reason in USER_HOLD_REASONS:
            start = True

    def walk(n, under: bool) -> None:
        # 사용자가 다시 여는 보류 마디는 needs_info가 가려진 것으로 보고 그 밑의 멈춘 잎도 다시 본다
        under = under or close.needs_info(n) or (
            through_user_hold and n.status == Status.HOLD and n.status_reason in USER_HOLD_REASONS)
        kids = tree.children(n.node_id)
        if not kids:
            if under and n.status == Status.LIMIT:
                out.append(n.node_id)
            return
        if stops(n):
            return
        for k in kids:
            walk(k, under)

    for r in roots:
        walk(r, start)
    return sorted(dict.fromkeys(out))


def move(ws: Workspace, node_id: str, *, parent: str, order: int | None = None) -> dict[str, Any]:
    """가지를 다른 부모 밑으로 옮긴다. 자기 후손 밑, 한도 밖으로는 옮기지 못한다."""
    lim = ws.settings.limits
    with store.agenda_lock(ws):
        tree = store.load(ws)
        node = tree.need(node_id)
        new_parent = tree.need(parent)
        if node.parent is None:
            raise ValueError("뿌리 마디는 옮기지 않는다")
        if node.stamped_from is not None:
            raise ValueError("집합 마디가 찍어 낸 마디는 옮기지 않는다")
        subtree = [node, *tree.descendants(node_id)]
        if parent == node_id or parent in {d.node_id for d in subtree}:
            raise ValueError("자기 자신이나 자기 후손 밑으로는 옮기지 못한다")
        if order is not None and order < 1:
            raise ValueError("--order는 1부터다")
        shift = new_parent.depth + 1 - node.depth
        deepest = max(d.depth for d in subtree) + shift
        if deepest > lim.max_depth:
            raise store.LimitError("max_depth", f"옮기면 깊이가 {deepest}가 되어 max_depth={lim.max_depth}를 넘는다")
        siblings = [k for k in tree.children(parent) if k.node_id != node_id]
        if node.parent != parent and len(siblings) >= lim.max_children:
            raise store.LimitError("max_children", f"{parent}의 가지가 이미 max_children={lim.max_children}개다")
        old_parent = node.parent
        pos = len(siblings) if order is None else min(order - 1, len(siblings))
        line = [*siblings[:pos], node, *siblings[pos:]]
        changed: list[str] = []
        for i, k in enumerate(line, 1):
            if k.node_id == node_id:
                continue
            if k.order != i:
                store.update(ws, k.node_id, order=i)
                changed.append(k.node_id)
        new_order = line.index(node) + 1
        store.update(ws, node_id, parent=parent, order=new_order, depth=node.depth + shift, root=new_parent.root)
        changed.append(node_id)
        for d in subtree[1:]:
            if shift or d.root != new_parent.root:
                store.update(ws, d.node_id, depth=d.depth + shift, root=new_parent.root)
                changed.append(d.node_id)
        # 이전 형제들의 순서를 1부터 다시 매긴다
        if old_parent != parent:
            for i, k in enumerate(store.load(ws).children(old_parent), 1):
                if k.order != i:
                    store.update(ws, k.node_id, order=i)
                    changed.append(k.node_id)
        reopened: list[str] = []
        if any(d.status == Status.OPEN for d in store.load(ws).descendants(node_id)) or \
                store.load(ws).need(node_id).status == Status.OPEN:
            reopened = [n.node_id for n in close.reopen_ancestors(ws, node_id)]
        # 이전 부모는 가지를 잃었고 새 부모는 가지를 얻었다. 둘 다 닫힘을 다시 맞춘다.
        closed: list[str] = []
        for nid in ([old_parent] if old_parent != parent else []) + [parent]:
            c, r = _settle(ws, nid)
            closed += c
            reopened += r
        return {"node": store.load(ws).need(node_id).to_record(), "changed": list(dict.fromkeys(changed)),
                "reopened": list(dict.fromkeys(reopened)), "closed": list(dict.fromkeys(closed))}


def scope(ws: Workspace, node_id: str, *, sources: list[str] | None = None, period_from: str | None = None,
          period_to: str | None = None) -> dict[str, Any]:
    """그 마디와 후손의 범위를 바꾼다. 찾지 못함과 한도 도달인 마디는 다시 연다.

    닫혀 있던 마디는 새 범위로 닫는 조건을 다시 보고, 깨졌으면 연다.
    """
    if sources is None and period_from is None and period_to is None:
        raise ValueError("바꿀 범위가 없다(--sources, --from, --to)")
    with store.agenda_lock(ws):
        tree = store.load(ws)
        top = tree.need(node_id)
        targets = [top, *tree.descendants(node_id)]
        new_scopes = {}
        for n in targets:
            data = n.scope.model_dump(mode="json")
            if sources is not None:
                data["sources"] = list(sources)
            if period_from is not None:
                data["period_from"] = period_from
            if period_to is not None:
                data["period_to"] = period_to
            new_scopes[n.node_id] = Scope.model_validate(data).model_dump(mode="json")   # 틀리면 아무것도 쓰기 전에 ValueError
        affected, reopened = [], []
        for n in targets:
            changes: dict[str, Any] = {"scope": new_scopes[n.node_id]}
            if n.status in (Status.NOT_FOUND, Status.LIMIT):
                changes.update(status=Status.OPEN.value, status_reason=None, closed_by=[],
                               counters={"steps": 0, "idle": 0, "failures": 0})
                reopened.append(n.node_id)
            store.update(ws, n.node_id, **changes)
            affected.append(n.node_id)
        # 닫혀 있던 마디는 새 범위에서 다시 본다. 아래에서 위로, 조상까지.
        # 깨졌으면 열고, 여전히 닫히면 새 범위에서 세는 주장으로 closed_by를 고친다.
        for n in sorted(targets, key=lambda x: (-x.depth, x.node_id)):
            reopened.extend(x.node_id for x in close.recheck(ws, n.node_id))
        for nid in list(reopened):
            reopened.extend(n.node_id for n in close.reopen_ancestors(ws, nid))
        _settle_nonleaves(ws, [*affected, *reopened])
        return {"affected": affected, "reopened": list(dict.fromkeys(reopened)), "scope": new_scopes[node_id]}


def watch(ws: Workspace, target: str, *, off: bool = False) -> dict[str, Any]:
    """개체나 마디에 지켜보기를 적는다. 바뀐 순서를 낸다. 다시 조사하지는 않는다."""
    target = (target or "").strip()
    if NODE_ID_RE.fullmatch(target):
        store.load(ws).need(target)
        tid = target
    else:
        tid = _entity_ref(ws, target, None, create=False)
    ledger_store.add_mark(ws, tid, "unwatch" if off else "watch", by="user")
    return {"target": tid, "watched": not off, "ranked": [n.node_id for n in priority.ranked(ws)]}


__all__ = ["add", "drop", "edit", "hold", "move", "reopen", "scope", "show", "watch"]


# ---------------------------------------------------------------- T09: tele bound


BOUND_KEYS = ("pm_ratio", "ct_ratio", "flag_factor", "event_ratio")


def _bound_root(ws: Workspace) -> Node | None:
    """가장 최근 실행의 뿌리. 실행이 없으면 맨 앞 뿌리."""
    from .. import runlog
    tree = store.load(ws)
    for rid in reversed(runlog.run_ids(ws)):
        st = runlog.events(ws, rid, "run_start")
        if st and st[0].get("root") in tree:
            return tree.get(st[0]["root"])
    roots = list(tree.roots())
    return roots[0] if roots else None


def _save_bounds(ws: Workspace, op: str, args: dict[str, Any], **changes: Any) -> dict[str, Any]:
    from .session import _user_op
    s = ws.settings
    b = s.bounds.model_copy(update=changes)
    ws.save_settings(s.model_copy(update={"bounds": type(s.bounds)(**b.model_dump())}))
    _user_op(ws, op, args)
    return bound_show(ws)


def bound_show(ws: Workspace) -> dict[str, Any]:
    """기준선(판단 주체, 기준치, M·PM·CT, 상태, 출처 등급)과 건너뛴 계정. 기록하지 않는다."""
    from ..loop import baseline as bl_mod
    bl = bl_mod.baseline(ws, _bound_root(ws))
    out = bl.event()
    out["skipped"] = list(bl.skipped)
    out["settings"] = ws.settings.bounds.model_dump(mode="json")
    return out


def bound_entity(ws: Workspace, ref: str) -> dict[str, Any]:
    """판단 주체를 정한다(`[bounds].decision_entity`). 개체 번호나 이름."""
    ref = (ref or "").strip()
    if not ref:
        raise ValueError("판단 주체가 비었다")
    if not ENTITY_ID_RE.fullmatch(ref):
        eid = resolve.resolve(ws, ref)
        if eid is None:
            raise ValueError(f"그 이름의 개체가 없다: {ref}")
        ref = eid if isinstance(eid, str) else eid["entity_id"]
    elif notes_store.get_entity(ws, ref) is None:
        raise ValueError(f"없는 개체다: {ref}")
    return _save_bounds(ws, "bound_entity", {"entity": ref}, decision_entity=ref)


def bound_base(ws: Workspace, claim_id: str) -> dict[str, Any]:
    """기준치 주장을 정한다(`[bounds].base_claim`). 현재 판의 수치 주장이어야 한다."""
    from ..ledger import quantity
    view = ledger_store.view(ws)
    c = view.get(claim_id)
    if c is None or not view.is_current(claim_id):
        raise ValueError(f"현재 판의 주장이 아니다: {claim_id}")
    if not quantity.usable(c):
        raise ValueError(f"속성에 unknown이 없는 수치 주장이어야 한다: {claim_id}")
    return _save_bounds(ws, "bound_base", {"claim": claim_id}, base_claim=claim_id)


def _parse_assign(assignments: dict[str, str], cur: Any) -> dict[str, Any]:
    from decimal import Decimal, InvalidOperation
    changes: dict[str, Any] = {}
    for k, v in assignments.items():
        try:
            if Decimal(v) < 0:
                raise ValueError(f"음수는 받지 않는다: {k}={v}")
        except InvalidOperation:
            raise ValueError(f"수가 아니다: {k}={v}") from None
        if k.startswith("pct."):
            changes["pct"] = {**(changes.get("pct") or dict(cur.pct)), k[4:]: v}
        elif k in BOUND_KEYS:
            changes[k] = v
        else:
            raise ValueError(f"바꿀 수 없는 키: {k}(pct.<계정>, {', '.join(BOUND_KEYS)})")
    return changes


def bound_set(ws: Workspace, assignments: dict[str, str]) -> dict[str, Any]:
    """문턱 설정을 고친다. `tele.toml`만 고치고 `user_op`을 남긴다. `bound` 사건은 다음 걸음 경계에서 쓴다."""
    if not assignments:
        raise ValueError("바꿀 값이 없다(키=값)")
    changes = _parse_assign(assignments, ws.settings.bounds)
    return _save_bounds(ws, "bound_set", dict(assignments), **changes)


def bound_off(ws: Workspace, node_id: str | None = None) -> dict[str, Any]:
    """크기 규칙만 끈다. `--node`면 `tele.toml`을 고치지 않고 그 마디에 `bound_override`(`user_off`)를 적는다."""
    if node_id is None:
        return _save_bounds(ws, "bound_off", {}, enabled=False)
    from .session import _user_op
    n = store.get(ws, node_id)
    if n is None:
        raise ValueError(f"없는 마디다: {node_id}")
    store.update(ws, node_id, bound={**(n.bound or {}), "override": "user_off"})
    _user_op(ws, "bound_off", {"node": node_id})
    return {"node_id": node_id, "override": "user_off"}


def bound_whatif(ws: Workspace, assignments: dict[str, str]) -> dict[str, Any]:
    """기록하지 않고 바꾼 문턱과 다시 판정될 마디 수를 보인다. 파일은 바이트 단위로 그대로다."""
    from ..loop import baseline as bl_mod
    root = _bound_root(ws)
    changes = _parse_assign(assignments, ws.settings.bounds)
    flat = {k: v for k, v in changes.items() if k != "pct"}
    for k, v in (changes.get("pct") or {}).items():
        flat[f"pct.{k}"] = v
    before = bl_mod.baseline(ws, root)
    after_ev = bl_mod.whatif(ws, root, flat)
    affected = 0
    if before.status == "set" and after_ev.get("CT") is not None:
        from decimal import Decimal
        new_ct = Decimal(after_ev["CT"])
        for n in store.load(ws).nodes.values():
            e = (n.bound or {}).get("exposure")
            if n.status == Status.LIMIT and n.status_reason == "below_trivial" and e not in (None, "unknown") \
                    and Decimal(e) >= new_ct:
                affected += 1
    return {"before": before.event(), "after": after_ev, "would_reopen": affected}
