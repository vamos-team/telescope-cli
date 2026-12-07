"""관계 노트 조작: `tele notes [개체]`, `notes path`, `notes alias`, `notes code`(대상의 외부 식별자).

함수는 출력하지 않고 결과를 dict로 돌려준다. 연결 장치의 이름과 식별자 형식으로 가르지 않는다.
"""

from __future__ import annotations

from typing import Any

from .. import labels
from ..actions import source
from ..loop import permissions
from ..notes import store as notes_store
from ..workspace import Workspace


def code(ws: Workspace, entity_id: str, *, lookup: bool = False, pick: int | None = None, set_: str | None = None,
         config: Any = None) -> dict[str, Any]:
    """식별자와 후보를 보인다. `lookup`은 바로 찾고(권한 규칙 같음), `pick`은 후보 순번(1부터)을 확정하고,
    `set_`(`키=값`)은 사용자가 준 값을 확정한다(이전 값은 후보에 `rejected`로 남는다)."""
    if sum(bool(x) for x in (lookup, pick is not None, set_)) > 1:
        raise ValueError("--lookup, --pick, --set 가운데 하나만 준다")
    ent = notes_store.get_entity(ws, entity_id)
    if ent is None:
        raise ValueError(f"없는 개체다: {entity_id}")
    s = ws.settings
    out: dict[str, Any] = {"entity": entity_id}
    if lookup:
        if config is None:
            from ..config import load_config
            config = load_config()
        r = source.lookup_entity(ws, entity_id, level=s.permission, mode=s.mode, config=config)
        if r["status"] == "need_list":
            r["req_id"] = permissions.enqueue(ws, {"kind": "code", "label": labels.PUBLIC, "node_id": None,
                                                   "detail": {"need": "list", "entities": [entity_id],
                                                              "candidates": []}})
        out["lookup"] = r
    elif pick is not None:
        cands = ent.get("code_candidates") or []
        if not 1 <= pick <= len(cands):
            raise ValueError(f"후보 순번은 1~{len(cands)}다: {pick}")
        c = cands[pick - 1]
        old = ent["codes"].get(c["key"])
        if old is not None and old != c["value"]:
            raise ValueError(f"{c['key']}는 이미 {old}로 확정되었다. 바꾸려면 --set {c['key']}=<값>을 쓴다")
        lab = labels.merge([labels.PUBLIC, ent["label"], labels.for_input(s.mode)])
        source.confirm(ws, entity_id, c["key"], c["value"], lab)
        out["confirmed"] = {c["key"]: c["value"]}
    elif set_:
        key, sep, value = set_.partition("=")
        if not sep or not key.strip() or not value.strip():
            raise ValueError("--set은 <키>=<값>이다")
        source.set_code(ws, entity_id, key.strip(), value.strip(), labels.for_input(s.mode))
        out["confirmed"] = {key.strip(): value.strip()}
    ent = notes_store.get_entity(ws, entity_id)
    out.update(name=ent["name"], codes=ent["codes"], code_labels=ent.get("code_labels") or {},
               candidates=ent.get("code_candidates") or [])
    return out


def _find(ws: Workspace, ref: str) -> str:
    """개체 번호 또는 이름(규칙으로 푼다)."""
    from ..notes import resolve
    if notes_store.get_entity(ws, ref) is not None:
        return ref
    eid = resolve.resolve(ws, ref)
    if eid is None:
        raise ValueError(f"개체를 찾지 못했다: {ref}")
    return eid


def _name(ws: Workspace, eid: str) -> str:
    e = notes_store.get_entity(ws, eid)
    return e["name"] if e else eid


def listing(ws: Workspace, entity: str | None = None) -> dict[str, Any]:
    """개체 목록, 또는 개체 하나의 이웃(관계, 방향, 근거 주장, `stale`)."""
    from ..notes import query
    if entity is None:
        rels = notes_store.current_relations(ws)
        return {"entities": [{"entity_id": e["entity_id"], "name": e["name"], "type": e["type"], "label": e["label"],
                              "relations": sum(e["entity_id"] in (r["src"], r["dst"]) for r in rels)}
                             for e in notes_store.current_entities(ws)]}
    eid = _find(ws, entity)
    g = query.load(ws)
    nb = query.neighbors(g, eid)
    for n in nb:
        n["name"] = _name(ws, n["entity"])
    return {"entity": eid, "name": _name(ws, eid), "neighbors": nb}


def path(ws: Workspace, a: str, b: str, max_hops: int = 3) -> dict[str, Any]:
    """두 개체 사이의 경로. 홉마다 관계의 원래 방향과 근거 주장(인용)을 함께 보인다."""
    from ..notes import query
    ea, eb = _find(ws, a), _find(ws, b)
    g = query.load(ws)
    out = []
    for p in query.paths(g, ea, eb, max_hops=max_hops):
        hops = []
        for h in p:
            hops.append({**h, "src_name": _name(ws, h["src"]), "dst_name": _name(ws, h["dst"]),
                         "evidence": query.evidence(ws, h["rel_id"])})
        out.append(hops)
    return {"from": ea, "to": eb, "paths": out}


def alias(ws: Workspace, name: str | None = None, entity: str | None = None) -> dict[str, Any]:
    """별칭을 보이거나(인자 없음) 사용자가 확정한다. 표시는 확정한 때의 전송 모드가 정한다."""
    if name is not None and entity is not None:
        eid = _find(ws, entity)
        notes_store.set_alias(ws, name, eid, labels.for_input(ws.settings.mode))
    return {"aliases": notes_store.load_aliases(ws)}


__all__ = ["alias", "code", "listing", "path"]
