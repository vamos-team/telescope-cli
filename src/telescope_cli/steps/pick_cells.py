"""`pick_cells` 걸음: 표에서 칸을 고른다(01의 "걸음 종류", T09).

모델은 `R4`, `K2` 같은 번호만 낸다. 코드가 번호를 칸의 위치로 바꾸고 사실 요청을 만든다. 칸의 글자와 수는 장부가
표 파일에서 자른다. `item`은 모델이 내지 않고 장부가 그 행의 `label`로 넣는다. 수치 속성은 `ledger.quantity`가
규칙으로 먼저 찾고, 남은 것만 `read_attrs` 걸음에 묻는다(호출자). 가림 카드를 넘기지 않는다. 이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import ids, labels
from ..ingest import shape
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, add_doc, add_entity, number_rows, public_aliases, ws_view
from .extract import NATURES, SPEAKERS

CELLS_MAX = 10


class Cell(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row: str
    col: str
    speaker: str
    nature: str
    subject: str | None = None


class PickCellsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cells: list[Cell] = Field(default_factory=list)
    none: bool = False


def cell_loc(item: dict[str, Any], handles: Handles) -> str | None:
    """`row`(R…)와 `col`(K…)을 칸의 위치로. 번호표에 없거나 모양이 틀리면 None."""
    r, k = str(item.get("row") or "").strip(), str(item.get("col") or "").strip()
    if not (r.startswith("R") and k.startswith("K")):
        return None
    return handles.resolve(f"{r}.{k}")


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    loc = cell_loc(item, handles)
    if loc is None:
        return "bad_handle"
    subj = item.get("subject")
    if subj and subj != "none" and (not str(subj).startswith("E") or handles.resolve(subj) is None):
        return "bad_handle"
    return None


SPEC = StepSpec(type="pick_cells", role="extract", schema=PickCellsOut, list_field="cells", check=_check,
                choices={"speaker": SPEAKERS, "nature": NATURES}, list_max=CELLS_MAX)


def build(ws: Workspace, node: Any, follow: dict[str, Any], *, wv: WsView | None = None) -> list[Bundle]:
    """`read`가 준 행 조각마다 묶음 하나. 조각마다 표 설명, 머리행을 다시 넣는다."""
    wv = wv or ws_view(ws)
    section = follow["section"]
    loc = ids.parse_loc(section)
    meta = shape.load_meta(ws, loc.doc_id)
    sec = next(s for s in shape.list_sections(ws, loc.doc_id) if s["section_id"] == loc.section)
    out = []
    for ch in follow.get("chunks") or []:
        b = Bundle(focus_label=meta["label"])
        b.add(f"질문: {node.question}", node.label)
        add_doc(b, ws, meta, with_cards=False)
        b.add(f"구역 제목: {sec.get('title') or '(제목 없음)'}", meta["label"])
        for eid in node.target.entities:
            if eid in wv.entities:
                add_entity(b, wv.entities[eid], aliases=public_aliases(wv.aliases), with_cards=False)
        table = number_rows(ws, section, b.handles)
        keep = set(ch.get("rows") or [])
        for _, line in table.caption:
            b.add(line, meta["label"])
        for h in table.header:
            b.add(h.line(), meta["label"])
        for row in table.rows:
            real = ids.parse_loc(b.handles.resolve(row.handle))
            if not keep or real.row in keep:
                b.add(row.line(), meta["label"])
        b.add(f"말한 주체: {', '.join(SPEAKERS)}. 성격: {', '.join(NATURES)}", labels.PUBLIC)
        b.meta.update(chunk=ch.get("index"), section=section)
        out.append(b)
    return out


def to_requests(result: StepResult, bundle: Bundle) -> list[dict[str, Any]]:
    """통과한 칸마다 사실 요청 하나(위치가 같으면 하나). 수는 넣지 않는다(장부가 표 파일에서 자른다)."""
    out: dict[str, dict[str, Any]] = {}
    for r in result.raw_items:
        loc = cell_loc(r, bundle.handles)
        if loc is None or loc in out:
            continue
        subj = r.get("subject")
        subject = bundle.handles.resolve(subj) if subj and subj != "none" else None
        out[loc] = {"kind": "fact", "loc": loc, "speaker": r["speaker"], "nature": r["nature"], "subject": subject}
    return list(out.values())


__all__ = ["CELLS_MAX", "PickCellsOut", "SPEC", "build", "cell_loc", "to_requests"]
