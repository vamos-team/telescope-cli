"""`resolve` 걸음: 규칙으로 풀리지 않은 이름이 기존 개체인지 고른다(01의 "걸음 종류", T12).

규칙(`notes.resolve`)이 None을 내고 후보(`notes.resolve.candidates`)가 1개 이상일 때만 돈다. 후보가 없으면 걸음 없이
새 개체 요청을 만든다. 개체 요청의 이름은 모델이 쓴 글이 아니라 코드가 인용에서 뽑은 이름이고 `label`은 묶음의
표시다. 가림 카드를 넘기지 않는다. 이 모듈은 파일을 쓰지 않는다(호출자가 `notes.resolve.ensure`로 적는다).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from .. import labels
from ..notes import store as notes_store
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, add_entity

TYPES = tuple(t.value for t in notes_store.EntityType)
WORDS = ("new", "unsure")


class ResolveOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pick: str
    type: str | None = None


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    pick = (item.get("pick") or "").strip()
    cands = set(ctx.extra.get("cand_handles") or ())
    if pick in WORDS:
        return None
    if pick not in cands:
        return "bad_handle" if handles.resolve(pick) is None else "out_of_list"
    return None


SPEC = StepSpec(type="resolve", role="extract", schema=ResolveOut, check=_check, choices={"type": TYPES})


def build(ws: Workspace, name: str, name_label: str, context: str, context_label: str,
          cands: list[str]) -> Bundle:
    """이름(표시는 이름이 나온 글의 표시), 주변 문장, 후보 개체의 번호표. 별칭은 별칭마다 자기 표시로 들어간다."""
    b = Bundle(focus_label=name_label)
    b.add(f"풀 이름: {name}", name_label)
    if context:
        b.add(f"주변 문장: {context}", context_label)
    aliases = notes_store.load_aliases(ws)
    hs = []
    for eid in cands:
        e = notes_store.get_entity(ws, eid)
        if e is not None:
            hs.append(add_entity(b, e, aliases=aliases, with_cards=False))
    b.add("pick: 같은 대상인 후보 번호, 없으면 new, 모르면 unsure", labels.PUBLIC)
    b.meta.update(cand_handles=hs, name=name, name_label=name_label)
    return b


def new_request(name: str, type_: str | None, label: str) -> dict[str, Any]:
    return {"status": "new", "name": name, "type": type_ if type_ in TYPES else "other", "label": label}


def to_request(result: StepResult, bundle: Bundle) -> dict[str, Any]:
    """`{"status": "entity", "entity_id"}`, `{"status": "new", "name", "type", "label"}`, `{"status": "unsure"}`,
    걸음이 실패했으면 `{"status": "failed"}`."""
    if result.outcome == "failed" or not result.items:
        return {"status": "failed", "reason": result.fail_reason}
    item = result.items[0]
    pick = (item.get("pick") or "").strip()
    if pick == "unsure":
        return {"status": "unsure"}
    if pick == "new":
        lab = labels.merge([result.record.get("label") or labels.INTERNAL, bundle.meta.get("name_label") or labels.INTERNAL])
        return new_request(bundle.meta["name"], item.get("type"), lab)
    return {"status": "entity", "entity_id": bundle.handles.resolve(pick)}


__all__ = ["ResolveOut", "SPEC", "TYPES", "build", "new_request", "to_request"]
