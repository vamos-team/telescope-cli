"""관계 노트 조작: `tele notes code`(대상의 외부 식별자). 경로와 별칭 조회는 T12에서 더한다.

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


__all__ = ["code"]
