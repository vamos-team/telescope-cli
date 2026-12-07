"""집합 마디: 대상 × 질문 틀로 하위 마디를 찍고, 찍은 마디의 상태를 표로 모은다."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .. import labels
from ..notes import store as notes_store
from ..workspace import Workspace
from . import store
from .schema import SLOT, Node, Status, Template


@dataclass
class StampResult:
    set_node: Node
    created: list[Node] = field(default_factory=list)
    skipped: int = 0          # 이미 찍힌 (대상, 틀)
    trimmed: int = 0          # 마디 수 한도 때문에 뒤에서부터 뺀 틀의 수
    templates: list[dict[str, Any]] = field(default_factory=list)


def _templates(raw: list[Any], max_children: int) -> list[Template]:
    out = [t if isinstance(t, Template) else Template.model_validate(t) for t in raw]
    if not out:
        raise ValueError("틀이 하나도 없다")
    if len(out) > max_children:
        raise ValueError(f"틀은 max_children={max_children}개까지다(받은 수 {len(out)})")
    return out


def _entity(ws: Workspace, entity_id: str) -> dict[str, Any]:
    e = notes_store.get_entity(ws, entity_id)
    if e is None:
        raise ValueError(f"집합의 대상 {entity_id}가 개체 목록에 없다")
    return e


def stamp(ws: Workspace, set_node_id: str, templates: list[Any], label: str) -> StampResult:
    """틀을 집합 마디에 새 줄로 적고 `target.set.members` × 틀로 하위 마디를 찍는다. 두 번 불러도 같다.

    찍어 낸 마디의 `label`은 집합 마디, 틀(`label` 인자), 그 대상 개체의 표시를 합친 값이다(질문 글에 이름이 든다).
    `max_children`은 보지 않고 `max_depth`와 `max_nodes`는 본다. 남은 마디 수가 모자라면 틀을 뒤에서부터 줄인다.
    틀 하나도 들어가지 않으면 아무것도 쓰지 않고 `LimitError`다.
    """
    labels.check(label)
    with store.agenda_lock(ws):
        lim = ws.settings.limits
        tree = store.load(ws)
        node = tree.need(set_node_id)
        if node.target.set is None:
            raise ValueError(f"{set_node_id}는 대상이 집합인 마디가 아니다")
        tpls = _templates(templates, lim.max_children)
        old = list(node.templates or [])
        for slot, (a, b) in enumerate(zip(old, tpls), 1):
            if (a.kind, a.question) != (b.kind, b.question):
                # 이미 적힌 틀의 자리는 그 자리로 찍힌 마디의 열이다. 다른 틀로 바꾸면 열과 마디가 어긋난다
                raise ValueError(f"{set_node_id}의 {slot}번 틀은 이미 적혀 있다. 이미 적힌 틀은 바꾸지 않는다")
        if node.depth + 1 > lim.max_depth:
            raise store.LimitError("max_depth", f"찍어 낼 마디의 깊이 {node.depth + 1}가 max_depth={lim.max_depth}를 넘는다")
        members = node.target.set.members
        ents = {m: _entity(ws, m) for m in members}
        done = {(k.target.entity, k.stamp_slot) for k in tree.children(set_node_id) if k.stamped_from == set_node_id}

        def todo(k: int) -> list[tuple[str, int]]:
            return [(m, slot) for slot in range(1, k + 1) for m in members if (m, slot) not in done]

        room = lim.max_nodes - len(tree) - len(tree.unreadable)
        keep = len(tpls)
        while keep > 0 and len(todo(keep)) > room:
            keep -= 1
        if keep == 0:
            # 미정: U29. 틀 하나도 못 넣으면 하나도 찍지 않는다.
            raise store.LimitError("max_nodes", f"남은 마디 수 {room}로는 틀 하나도 찍지 못한다(대상 {len(members)}개)")
        trimmed = len(tpls) - keep
        kept = tpls[:keep]
        # 앞서 적힌 틀은 남긴다(이미 찍힌 마디의 열). 새 틀은 그 뒤로만 늘어난다
        merged = old + list(kept[len(old):]) if len(kept) > len(old) else old
        rec_tpls = [t.model_dump(mode="json") for t in merged]
        set_node = store.update(ws, set_node_id, templates=rec_tpls)
        created = []
        for m, slot in todo(keep):
            t = kept[slot - 1]
            e = ents[m]
            created.append(store.add_node(
                ws, parent=set_node_id, kind=t.kind, question=t.question.replace(SLOT, e["name"]),
                target={"entities": [m]}, origin=node.origin, approved=node.approved,
                label=labels.merge([node.label, label, e["label"]]),
                stamped_from=set_node_id, stamp_slot=slot, scope=node.scope.model_dump(mode="json"),
                run_id=node.run_id,
            ))
        skipped = sum(1 for slot in range(1, keep + 1) for m in members if (m, slot) in done)
        return StampResult(set_node=set_node, created=created, skipped=skipped, trimmed=trimmed, templates=rec_tpls)


@dataclass
class Table:
    set_node_id: str
    columns: list[dict[str, Any]]          # 틀: slot, kind, question
    rows: list[dict[str, Any]]             # 대상: entity_id, name, cells


def collect(ws: Workspace, set_node_id: str) -> Table:
    """행은 대상, 열은 틀(`stamp_slot`). 칸은 하위 마디의 번호, 상태, 사유, `closed_by`와 그 값.

    닫히지 않았거나 `not_found`인 칸은 값 없이 상태와 이유만 가진다. 찍지 않은 칸은 None이다.
    한 열의 수치가 `quantity.align`으로 정렬되지 않으면 그 열에 `basis_differs`를 표시하고 환산하지 않는다.
    표는 저장하지 않고 매번 접어 만든다.
    """
    from ..ledger import quantity
    from ..ledger import store as ledger_store
    tree = store.load(ws)
    node = tree.need(set_node_id)
    if node.target.set is None:
        raise ValueError(f"{set_node_id}는 대상이 집합인 마디가 아니다")
    view = ledger_store.view(ws)
    tpls = node.templates or []
    columns = [{"slot": i, "kind": t.kind, "question": t.question, "basis_differs": False}
               for i, t in enumerate(tpls, 1)]
    stamped = {(k.target.entity, k.stamp_slot): k for k in tree.children(set_node_id) if k.stamped_from == set_node_id}
    rows = []
    col_nums: dict[int, list[dict[str, Any]]] = {}
    for m in node.target.set.members:
        e = notes_store.get_entity(ws, m)
        cells = []
        for col in columns:
            k = stamped.get((m, col["slot"]))
            if k is None:
                cells.append(None)
                continue
            cell = {"node_id": k.node_id, "status": k.status, "status_reason": k.status_reason,
                    "claim_id": None, "value": None}
            if k.status in (Status.ANSWERED, Status.NOT_FOUND):
                cell["closed_by"] = list(k.closed_by)
            if k.status == Status.ANSWERED:
                for cid in k.closed_by:
                    c = view.get(cid)
                    if c is None:
                        continue
                    v = quantity.value_of(c)
                    cell["claim_id"] = cid
                    cell["value"] = v if v is not None else (c.get("quote") or c.get("text"))
                    if v is not None:
                        cell["unit"] = (c.get("num") or c.get("result") or {}).get("unit")
                        col_nums.setdefault(col["slot"], []).append(c)
                    break
            cells.append(cell)
        rows.append({"entity_id": m, "name": e["name"] if e else None, "cells": cells})
    for col in columns:
        nums = col_nums.get(col["slot"]) or []
        if len(nums) >= 2 and isinstance(quantity.align(nums, "sub"), str):
            col["basis_differs"] = True     # 기준 다름: 환산하지 않는다
    return Table(set_node_id=set_node_id, columns=columns, rows=rows)


def table_sentences(table: Table) -> list[str]:
    """보고에 넣을 칸마다의 틀 문장(`by: code`). 빈 칸은 하위 마디의 상태와 이유를 적는다."""
    out = []
    for r in table.rows:
        for col, cell in zip(table.columns, r["cells"]):
            q = col["question"].replace(SLOT, r["name"] or r["entity_id"])
            if cell is None:
                out.append(f"{q}: 찍지 않음")
            elif cell.get("claim_id"):
                tag = " (기준 다름)" if col.get("basis_differs") else ""
                out.append(f"{q}: {cell['value']}{tag} [{cell['claim_id']}]")
            else:
                out.append(f"{q}: {cell['status']}({cell.get('status_reason') or '-'})")
    return out


__all__ = ["StampResult", "Table", "collect", "stamp", "table_sentences"]
