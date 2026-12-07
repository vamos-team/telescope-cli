"""관계 노트 조회(02의 "관계 노트", A7). 현재 판의 관계를 networkx로 올려 이웃과 경로를 찾는다.

모델과 네트워크를 쓰지 않는다. 관계는 인용을 따로 갖지 않으므로 근거는 `evidence`로 장부에서 내려간다.
"""

from __future__ import annotations

from typing import Any, Iterable

import networkx as nx

from ..workspace import Workspace
from . import store


def load(ws: Workspace, relations: list[dict[str, Any]] | None = None) -> nx.MultiDiGraph:
    """현재 판의 관계를 그래프로. 간선 속성: `rel_id`, `type`, `claims`, `label`, `stale`, `period`."""
    g = nx.MultiDiGraph()
    for e in store.current_entities(ws):
        g.add_node(e["entity_id"], name=e["name"], type=e["type"], label=e["label"])
    for r in relations if relations is not None else store.current_relations(ws):
        for x in (r["src"], r["dst"]):
            if x not in g:
                g.add_node(x)
        g.add_edge(r["src"], r["dst"], key=r["rel_id"], rel_id=r["rel_id"], type=r["type"],
                   type_label=r.get("type_label"), claims=list(r.get("claims") or []), label=r.get("label"),
                   stale=bool(r.get("stale")), period=r.get("period"))
    return g


def _edge(src: str, dst: str, data: dict[str, Any], *, reverse: bool = False) -> dict[str, Any]:
    return {"rel_id": data["rel_id"], "type": data["type"], "type_label": data.get("type_label"),
            "src": src, "dst": dst, "claims": list(data.get("claims") or []), "label": data.get("label"),
            "stale": bool(data.get("stale")), "reverse": reverse}


def neighbors(g: nx.MultiDiGraph, entity_id: str, types: Iterable[str] | None = None,
              direction: str = "both") -> list[dict[str, Any]]:
    """이웃 개체와 관계. `direction`: `out`(entity가 src), `in`(dst), `both`. 원래 방향을 그대로 남긴다."""
    if entity_id not in g:
        return []
    want = set(types) if types else None
    out: list[dict[str, Any]] = []
    if direction in ("out", "both"):
        for _, v, data in g.out_edges(entity_id, data=True):
            if want is None or data["type"] in want:
                out.append({"entity": v, **_edge(entity_id, v, data)})
    if direction in ("in", "both"):
        for u, _, data in g.in_edges(entity_id, data=True):
            if want is None or data["type"] in want:
                out.append({"entity": u, **_edge(u, entity_id, data, reverse=True)})
    return sorted(out, key=lambda x: (x["entity"], x["rel_id"]))


def paths(g: nx.MultiDiGraph, src: str, dst: str, max_hops: int = 3) -> list[list[dict[str, Any]]]:
    """방향을 무시하고 찾은 경로. 경로마다 홉의 목록이고, 홉에는 관계의 원래 방향(`src`, `dst`)과 `rel_id`가 남는다.
    같은 두 개체 사이의 관계가 여럿이면 홉마다 번호가 가장 앞선 관계를 쓴다."""
    if src not in g or dst not in g or src == dst:
        return []
    ug = nx.Graph()
    for u, v, data in g.edges(data=True):
        a, b = sorted((u, v))
        cur = ug.get_edge_data(a, b)
        if cur is None or data["rel_id"] < cur["rel_id"]:
            ug.add_edge(a, b, rel_id=data["rel_id"], data=data, u=u, v=v)
    if src not in ug or dst not in ug:
        return []
    out = []
    for p in nx.all_simple_paths(ug, src, dst, cutoff=max_hops):
        hops = []
        for a, b in zip(p, p[1:]):
            d = ug.get_edge_data(a, b)
            hops.append(_edge(d["u"], d["v"], d["data"], reverse=d["u"] != a))
        out.append(hops)
    return sorted(out, key=lambda h: (len(h), [x["rel_id"] for x in h]))


def evidence(ws: Workspace, rel_id: str) -> list[dict[str, Any]]:
    """관계에서 근거 주장으로 내려간다(현재 판이 아니어도 장부의 줄을 그대로 돌려준다)."""
    from ..ledger import store as ledger_store
    view = ledger_store.view(ws)
    for r in store.current_relations(ws):
        if r["rel_id"] == rel_id:
            ids_ = [*(r.get("claims") or []), *(a["claim_id"] for a in (r.get("attrs") or {}).values())]
            return [view.get(c) for c in dict.fromkeys(ids_) if view.get(c) is not None]
    return []


def common_neighbors(g: nx.MultiDiGraph, handled: Iterable[str]) -> dict[str, int]:
    """이미 다룬 개체 2개 이상과 관계가 있는 개체와 그 수(공통 노출)."""
    handled = set(handled)
    out: dict[str, int] = {}
    for n in g.nodes:
        if n in handled:
            continue
        adj = set(g.successors(n)) | set(g.predecessors(n))
        k = len(adj & handled)
        if k >= 2:
            out[n] = k
    return out


def entities_in_text(ws: Workspace, text: str) -> list[str]:
    """정규화한 글에 정규화한 이름이나 별칭이 글자 그대로 든 개체(요구 9의 `recall` 단계).  # 미정: 글에서 개체 찾기 규칙"""
    from .resolve import normalize_name
    hay = normalize_name(text or "")
    out: list[str] = []
    for e in store.current_entities(ws):
        names = [e["name"], *(a for a, _ in store.aliases_of(ws, e["entity_id"]))]
        if any(n and normalize_name(n) and normalize_name(n) in hay for n in names):
            out.append(e["entity_id"])
    return out


def recall_neighbors(ws: Workspace, entity_ids: Iterable[str], g: nx.MultiDiGraph | None = None) -> list[dict[str, Any]]:
    """`recall`이 장부 주장과 함께 보이는 관계 노트의 이웃: 개체마다 관계 번호, 상대 개체, 종류, 근거 주장, `stale`, 표시."""
    g = g if g is not None else load(ws)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for eid in dict.fromkeys(entity_ids):
        for nb in neighbors(g, eid):
            if (eid, nb["rel_id"]) in seen:
                continue
            seen.add((eid, nb["rel_id"]))
            out.append({"entity": eid, "rel_id": nb["rel_id"], "other": nb["entity"], "type": nb["type"],
                        "src": nb["src"], "dst": nb["dst"], "claims": nb["claims"], "stale": nb["stale"],
                        "label": nb.get("label") or "internal"})
    return out


__all__ = ["common_neighbors", "entities_in_text", "evidence", "load", "neighbors", "paths", "recall_neighbors"]
