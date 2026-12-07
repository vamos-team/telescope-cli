"""워크스페이스 안의 행동: search, outline, read, recall, neighbors. 모델과 네트워크를 쓰지 않는다."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from .. import ids, labels
from ..ingest import shape
from ..ledger import store as ledger_store
from ..search import rg
from ..steps.bundle import split_units
from ..workspace import Workspace
from .registry import ActionCtx, ActionResult, ActionSpec, Follow, Note, register

RESULTS_MAX = 50


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _queries(v: list[str] | None) -> list[str] | None:
    if v is None:
        return None
    out = list(dict.fromkeys(q.strip() for q in v if isinstance(q, str) and q.strip()))
    if not out:
        raise ValueError("검색어가 비었다")
    if len(out) > rg.MAX_QUERIES:
        raise ValueError(f"검색어는 {rg.MAX_QUERIES}개까지다")
    for q in out:
        if "\n" in q or "\r" in q:
            raise ValueError("검색어에 줄바꿈을 넣을 수 없다")
    return out


class SearchArgs(_Args):
    queries: list[str]
    purpose: Literal["find", "counter"] = "find"

    _v = field_validator("queries")(lambda cls, v: _queries(v))


class OutlineArgs(_Args):
    doc: str


class ReadArgs(_Args):
    target: str

    @field_validator("target")
    @classmethod
    def _sec(cls, v: str) -> str:
        if ids.parse_loc(v).kind != "section":
            raise ValueError(f"구역의 위치가 아니다: {v!r}")
        return v


class RecallArgs(_Args):
    entity: str | None = None
    queries: list[str] | None = None

    _v = field_validator("queries")(lambda cls, v: _queries(v))

    @model_validator(mode="after")
    def _one(self) -> "RecallArgs":
        if not self.entity and not self.queries:
            raise ValueError("개체나 검색어 가운데 하나는 준다")
        return self


def query_label(node: Any, ctx: ActionCtx) -> str:
    """검색어의 표시: 코드가 채운 검색어면 재료의 표시, 모델이 쓴 검색어면 그 `choose` 걸음의 표시."""
    return ctx.query_label or ctx.step_label or node.label


def _doc_label(ws: Workspace, doc_id: str) -> str:
    try:
        return shape.load_meta(ws, doc_id)["label"]
    except (shape.LocError, KeyError):
        return labels.INTERNAL


# ---------------------------------------------------------------- search


def _scope(node: Any) -> dict[str, Any]:
    sc = node.scope
    # 미정: T06 — 마디 범위의 기간은 대상 기간이라 발행일 구간으로 바꾸지 않고 기록에만 남긴다. 출처만 거른다
    return {"sources": list(sc.sources), "doc_ids": None, "entity": node.target.entity,
            "period_from": sc.period_from, "period_to": sc.period_to}


def run_search(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    scope = _scope(node)
    rs = rg.Scope(connectors=tuple(scope["sources"]) if scope["sources"] else None)
    found = rg.search(ws, args["queries"], rs, include_after_as_of=False)
    sections: list[str] = []
    for h in found.hits:
        loc = f"{h.doc_id}#{h.section_id}"
        if loc not in sections:
            sections.append(loc)
    sections = sections[:RESULTS_MAX]
    ql = query_label(node, ctx)
    lab = labels.merge([ql, *(_doc_label(ws, s.split("#")[0]) for s in sections)])
    call = {"purpose": args["purpose"], "args": {**args, "scope": scope},
            "hits": [{"query": q, "count": found.counts[q]} for q in found.queries],
            "results": sections, "query_label": ql}
    note = Note(f"{args['purpose']} 탐색: 검색어 {len(found.queries)}개, 결과 구역 {len(sections)}개", lab)
    return ActionResult(call=call, note=note, data={"results": sections})


# ---------------------------------------------------------------- outline


def _pre_outline(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    if args is None:
        return None
    try:
        meta = shape.load_meta(ws, args["doc"])
    except shape.LocError:
        return "없는 문서다"
    if (meta.get("published_date") or "") > ws.settings.as_of:
        return "기준 시점 이후의 문서다"
    return None


def run_outline(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    doc = args["doc"]
    secs = shape.list_sections(ws, doc)
    locs = [f"{doc}#{s['section_id']}" for s in secs][:RESULTS_MAX]
    note = Note(f"문서 목차: 구역 {len(secs)}개", _doc_label(ws, doc))
    return ActionResult(call={"results": locs}, note=note, data={"sections": secs})


# ---------------------------------------------------------------- read


def chunk_plan(ws: Workspace, target: str, chunk_chars: int) -> list[list[str]]:
    """구역의 문장 단위(표 구역이면 표 설명과 주석)를 조각으로 나눈다. 조각은 문장 단위 번호의 목록이다."""
    loc = ids.parse_loc(target)
    text = shape.load_text(ws, loc.doc_id, loc.section)
    units = [(u["unit_id"], text[u["start"]:u["end"]]) for u in shape.load_units(ws, loc.doc_id, loc.section)]
    if not units:
        return []
    return [[uid for uid, _ in chunk] for chunk in split_units(units, max(chunk_chars, 1))]


def _last_read(ws: Workspace, node_id: str, target: str) -> dict[str, Any] | None:
    from .. import jsonl
    last = None
    for c in jsonl.read(ws.calls_file):
        if c.get("node_id") == node_id and c.get("action") == "read" and (c.get("args") or {}).get("target") == target:
            last = c
    return last


def _pre_read(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    if args is None:
        return None
    loc = ids.parse_loc(args["target"])
    try:
        meta = shape.load_meta(ws, loc.doc_id)
        shape.load_text(ws, loc.doc_id, loc.section)
    except shape.LocError:
        return "없는 구역이다"
    if (meta.get("published_date") or "") > ws.settings.as_of:
        return "기준 시점 이후의 문서다"
    return None


def is_table(ws: Workspace, target: str) -> bool:
    loc = ids.parse_loc(target)
    sec = next((s for s in shape.list_sections(ws, loc.doc_id) if s["section_id"] == loc.section), None)
    return bool(sec and sec.get("kind") == "table" and shape.load_table(ws, loc.doc_id, loc.section))


def row_plan(ws: Workspace, target: str, chunk_chars: int) -> list[list[str]]:
    """표 구역의 행을 조각으로 나눈다(01의 표 나누기). 조각은 행 번호의 목록이다. 표 설명과 머리행은 조각마다 다시 든다."""
    loc = ids.parse_loc(target)
    tbl = shape.load_table(ws, loc.doc_id, loc.section) or {"rows": []}
    out: list[list[str]] = []
    cur: list[str] = []
    used = 0
    cap = max(chunk_chars, 1)
    for r in tbl["rows"]:
        size = sum(len(str(c.get("raw") or "")) + 6 for c in r.get("cells") or []) + 8
        if cur and used + size > cap:
            out.append(cur)
            cur, used = [], 0
        cur.append(r["r"])
        used += size
    if cur:
        out.append(cur)
    return out


def run_read(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    target = args["target"]
    table = is_table(ws, target)
    plan = row_plan(ws, target, ctx.chunk_chars) if table else chunk_plan(ws, target, ctx.chunk_chars)
    todo = list(range(1, len(plan) + 1))
    last = _last_read(ws, node.node_id, target)
    if last is not None and (last.get("read") or {}).get("redo"):
        # 같은 구역의 다음 read는 남은 조각만 돌린다
        todo = [i for i in last["read"]["redo"] if 1 <= i <= len(plan)]
    cap = ws.settings.limits.max_chunks_per_read
    give, rest = todo[:cap], todo[cap:]
    read = {"chunks": len(give), "chunks_failed": 0, "chunks_skipped": len(rest), "redo": rest}
    lab = _doc_label(ws, ids.parse_loc(target).doc_id)
    call = {"read": read, "results": [target]}
    if not give:
        return ActionResult(call=call, note=Note("읽을 문장 0개", lab))
    if table:
        follow = Follow("pick_cells", {"section": target, "chunks": [{"index": i, "rows": plan[i - 1]} for i in give]})
    else:
        follow = Follow("extract", {"section": target, "chunks": [{"index": i, "units": plan[i - 1]} for i in give]})
    note = Note(f"구역 읽기: 조각 {len(give)}개, 남은 조각 {len(rest)}개", lab)
    return ActionResult(call=call, follow=follow, note=note)


# ---------------------------------------------------------------- recall


def run_recall(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    view = ledger_store.view(ws)
    qs = args.get("queries") or []
    found = []
    for c in view.current():
        hay = " ".join(str(c.get(k) or "") for k in ("item", "quote", "text"))
        if (args.get("entity") and c.get("subject") == args["entity"]) or any(q in hay for q in qs):
            st = view.marks_of(c["claim_id"])
            found.append({"claim_id": c["claim_id"], "published_date": c.get("published_date"),
                          "review_needed": st.review_needed, "rejected": st.rejected, "label": c["label"]})
    found = found[:RESULTS_MAX]
    # 요구 9(T12): 개체를 주면(또는 마디의 대상이 있으면) 관계 노트의 이웃도 함께 낸다
    from ..notes import query
    ent = args.get("entity") or getattr(getattr(node, "target", None), "entity", None)
    nbs = query.recall_neighbors(ws, [ent])[:RESULTS_MAX] if ent else []
    parts = [f["label"] for f in found] + [n["label"] for n in nbs]
    ql = query_label(node, ctx) if qs else labels.PUBLIC
    call = {"results": [f["claim_id"] for f in found] + [n["rel_id"] for n in nbs], "query_label": ql,
            "hits": [{"query": q, "count": sum(1 for f in found)} for q in qs]}
    note = Note(f"장부 찾기: 주장 {len(found)}개, 관계 {len(nbs)}개", labels.merge([ql, *parts]))
    return ActionResult(call=call, note=note, data={"claims": found, "neighbors": nbs})


# ---------------------------------------------------------------- neighbors


class NeighborsArgs(_Args):
    entity: str

    @field_validator("entity")
    @classmethod
    def _ent(cls, v: str) -> str:
        if not v.startswith("e"):
            raise ValueError("개체 번호가 아니다")
        return v


def _pre_neighbors(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    from ..notes import store as notes_store
    ent = (args or {}).get("entity") if args else node.target.entity
    if not ent:
        return "no_entity"
    if not any(ent in (r["src"], r["dst"]) for r in notes_store.current_relations(ws)):
        return "no_relations"
    return None


def run_neighbors(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    """관계 노트의 이웃. 결과는 관계 번호이고, 한 줄에는 이웃 개체의 이름 대신 수만 적는다(이름은 개체 카드로 따로 간다)."""
    from ..notes import query
    g = query.load(ws)
    nb = query.neighbors(g, args["entity"])
    rels = [n["rel_id"] for n in nb][:RESULTS_MAX]
    lab = labels.merge([n.get("label") or labels.INTERNAL for n in nb] or [labels.PUBLIC])
    call = {"results": rels, "query_label": labels.PUBLIC}
    note = Note(f"관계 노트: 이웃 {len({n['entity'] for n in nb})}개, 관계 {len(rels)}개", lab)
    return ActionResult(call=call, note=note, data={"neighbors": nb})


register(ActionSpec(name="search", args=SearchArgs, run=run_search, blanks=("queries",)))
register(ActionSpec(name="outline", args=OutlineArgs, run=run_outline, precondition=_pre_outline))
register(ActionSpec(name="read", args=ReadArgs, run=run_read, precondition=_pre_read, follows="extract"))
register(ActionSpec(name="recall", args=RecallArgs, run=run_recall, blanks=("queries",)))
register(ActionSpec(name="neighbors", args=NeighborsArgs, run=run_neighbors, precondition=_pre_neighbors))

__all__ = ["NeighborsArgs", "OutlineArgs", "ReadArgs", "RecallArgs", "SearchArgs", "chunk_plan", "query_label"]
