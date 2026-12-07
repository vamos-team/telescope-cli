"""`plan` 걸음: 계기 또는 마디 하나를 하위 질문으로 푼다(01의 "걸음 종류").

결과는 `origin: model`인 마디 요청이다. 요청의 `label`은 실제로 보낸 묶음의 표시(`record.label`)다.
`target`의 새 이름은 계기 글과 묶음에 든 주장의 인용에 글자 그대로 있을 때만 받는다(가림 보기면 가려지지 않은
항목에서만 찾는다). 집합 마디에는 `{대상}` 자리를 둔 질문 틀을 받는다. 이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict

from .. import labels
from ..agenda.schema import SLOT, NodeKind
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, add_claim, add_entity, add_node_full, ws_view

KINDS = tuple(k.value for k in NodeKind)
RECALL_MAX = 10
_HANDLE_RE = re.compile(r"E[1-9]\d*")


class PlanChild(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    question: str
    target: str | None = None


class PlanOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    children: list[PlanChild]


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    q = (item.get("question") or "").strip()
    if not q:
        return "schema"
    if ctx.extra.get("plan_set"):
        if SLOT not in q:
            return "bad_text"
        return None             # 집합 마디의 틀은 target을 받지 않는다(무시)
    if SLOT in q:
        return "bad_text"
    t = item.get("target")
    if isinstance(t, str) and _HANDLE_RE.fullmatch(t.strip()) and handles.resolve(t.strip()) is None:
        return "bad_handle"
    return None


SPEC = StepSpec(type="plan", role="agenda", schema=PlanOut, list_field="children", check=_check,
                choices={"kind": KINDS})


def build(ws: Workspace, node: Any, *, wv: WsView | None = None) -> Bundle:
    wv = wv or ws_view(ws)
    lim = ws.settings.limits
    b = Bundle()
    add_node_full(b, node, wv, focus=True)
    sources: list[tuple[str, str]] = []
    root = wv.tree.get(node.root)
    if root is not None and root.trigger is not None and root.trigger.text:
        b.add(f"계기 글: {root.trigger.text}", root.label)
        sources.append((root.trigger.text, root.label))
    chain = {node.node_id, *(a.node_id for a in wv.tree.ancestors(node.node_id))}
    targets = set(node.target.entities) | set(node.target.set.members if node.target.set else [])
    related = [c for c in wv.claims if c.get("node_id") in chain or c.get("subject") in targets]
    related = sorted(related, key=lambda c: c.get("at") or "", reverse=True)[:RECALL_MAX]
    for c in related:
        add_claim(b, c, state=wv.view.marks_of(c["claim_id"]))
        if c.get("quote"):
            sources.append((c["quote"], c["label"]))
        subj = c.get("subject")
        if subj and subj not in targets and subj in wv.entities:
            add_entity(b, wv.entities[subj], aliases=wv.aliases, claims=wv.claims)
    _pack_slots(ws, b, node, wv)
    room = max(0, lim.max_children - len(wv.tree.children(node.node_id)))
    depth_left = max(0, lim.max_depth - node.depth - 1)
    is_set = node.target.set is not None
    if is_set:
        room = lim.max_children
        b.add(f"집합 마디다. 하위 질문은 대상 자리 {SLOT}를 둔 질문 틀로 쓴다. 틀은 {room}개까지다. target은 쓰지 않는다",
              labels.PUBLIC)
    b.add(f"남은 깊이 {depth_left}, 이 마디에 더할 수 있는 가지 {room}개. 마디 종류: {', '.join(KINDS)}", labels.PUBLIC)
    b.meta.update(plan_set=is_set, room=room, sources=sources, node_id=node.node_id)
    return b


def _pack_slots(ws: Workspace, b: Bundle, node: Any, wv: WsView) -> None:
    """지식 묶음의 자리(T12): 대상 개체의 종류에 맞는 자리의 질문과 볼 속성. 묶음의 표시를 가진 항목이고, 가림 카드가
    없어 가림 보기에서는 빠진다. 자리의 질문을 그대로 쓴 하위 질문은 코드가 `origin: pack`으로 적는다."""
    from .. import packs
    pk = packs.try_load(ws)
    if not pk:
        return
    types = {wv.entities[e]["type"] for e in node.target.entities if e in wv.entities} or {None}
    seen = set()
    for t in types:
        for si in packs.slots_for(pk, t):
            if si.slot.id in seen:
                continue
            seen.add(si.slot.id)
            attrs = f" (볼 속성: {', '.join(si.slot.attrs)})" if si.slot.attrs else ""
            b.add(f"자리: {si.slot.kind.value if hasattr(si.slot.kind, 'value') else si.slot.kind} | "
                  f"{si.slot.question}{attrs}", si.label)


@dataclass
class PlanRequests:
    nodes: list[dict[str, Any]] = field(default_factory=list)
    entities: list[dict[str, Any]] = field(default_factory=list)
    templates: list[dict[str, Any]] = field(default_factory=list)
    template_label: str | None = None
    dropped: list[tuple[dict[str, Any], str]] = field(default_factory=list)
    bundle_label: str | None = None
    failed: bool = False


def to_requests(result: StepResult, bundle: Bundle, node: Any) -> PlanRequests:
    out = PlanRequests(dropped=list(result.dropped), bundle_label=result.record.get("label"))
    if result.outcome == "failed":
        out.failed = True
        return out
    label = result.record["label"]
    masked = bool(result.record.get("masked"))
    room = bundle.meta.get("room", 0)
    items = list(result.items)
    for extra in items[room:]:
        out.dropped.append((extra, "out_of_list"))
    items = items[:room]
    if bundle.meta.get("plan_set"):
        out.templates = [{"kind": i["kind"], "question": i["question"].strip()} for i in items]
        out.template_label = label
        return out
    sources = [(t, lab) for t, lab in bundle.meta.get("sources", []) if not masked or lab == labels.PUBLIC]
    for i in items:
        req: dict[str, Any] = {"op": "add", "parent": node.node_id, "kind": i["kind"], "question": i["question"].strip(),
                               "origin": "model", "approved": True, "label": label, "target": None, "target_name": None}
        t = (i.get("target") or "").strip()
        if t and _HANDLE_RE.fullmatch(t):
            req["target"] = {"entities": [bundle.handles.resolve(t)]}
        elif t:
            hit = [lab for text, lab in sources if t in text]
            if not hit:
                out.dropped.append((i, "bad_text"))
                continue
            req["target_name"] = t
            out.entities.append({"name": t, "type": "other", "label": labels.merge([label, *hit])})
        out.nodes.append(req)
    return out


__all__ = ["KINDS", "PlanChild", "PlanOut", "PlanRequests", "SPEC", "build", "to_requests"]
