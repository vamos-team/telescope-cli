"""`extract` 걸음: 번호 매긴 문장에서 근거 위치를 고른다(01의 "걸음 종류").

모델은 글자를 내지 않는다. `units`(같은 구역의 연속 3문장까지), `number`(고른 문장 안의 수치 토큰),
`item`(고른 문장의 명사 토큰 번호 또는 연속 범위)만 번호로 고른다. 코드가 `loc`과 `item` 글자를 원문에서 잘라
사실 요청을 만든다. `quote`와 수치는 요청에 넣지 않는다(장부가 자른다). 수치 속성은 T09다.
`none`은 실패가 아니라 "관련 없음"이다. 이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import ids, labels
from ..ingest import shape
from ..ledger.schema import ITEM_MAX, Nature, Speaker
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, add_doc, add_entity, merge_by_loc, number_units_tokens, split_units, ws_view, public_aliases

PICKS_MAX = 10
RANGE_MAX = 3
SPEAKERS = tuple(s.value for s in Speaker)
NATURES = tuple(n.value for n in Nature)
_BARE_T = re.compile(r"t(?P<a>[1-9]\d*)(?:-t(?P<b>[1-9]\d*))?")


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid")
    units: list[str] = Field(min_length=1)
    number: str | None = None
    speaker: str
    nature: str
    subject: str | None = None
    item: str | None = None


class ExtractOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    picks: list[Pick] = Field(default_factory=list)
    none: bool = False


def _units(item: dict[str, Any], handles: Handles) -> list[ids.Loc] | None:
    locs = []
    for h in item.get("units") or []:
        real = handles.resolve(h) if isinstance(h, str) else None
        if real is None:
            return None
        loc = ids.parse_loc(real)
        if loc.kind != "unit":
            return None
        locs.append(loc)
    return locs


def _range_ok(locs: list[ids.Loc]) -> bool:
    if not locs or len(locs) > RANGE_MAX:
        return False
    if len({(x.doc_id, x.section) for x in locs}) != 1:
        return False
    nums = [ids.id_number("unit", x.unit) for x in locs]
    return nums == list(range(nums[0], nums[0] + len(nums)))


def item_text(item: dict[str, Any], handles: Handles) -> tuple[bool, str | None]:
    """(유효한가, 원문에서 자른 글자). `none`이나 비면 (True, None). 40자를 넘으면 None."""
    ref = (item.get("item") or "").strip()
    if not ref or ref == "none":
        return True, None
    units = [u.strip() for u in item.get("units") or []]
    m = _BARE_T.fullmatch(ref)
    if m and units:
        ref = f"{units[0]}.{ref}"
    got = handles.token_text(ref)
    if got is None or got[0] not in units:
        return False, None
    text = got[1].strip()
    return True, (text if text and len(text) <= ITEM_MAX else None)


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    locs = _units(item, handles)
    if locs is None:
        return "bad_handle"
    if not _range_ok(locs):
        return "bad_handle"
    num = item.get("number")
    if num:
        real = handles.resolve(num)
        if real is None or num.split(".")[0] not in item["units"]:
            return "bad_handle"
    subj = item.get("subject")
    if subj and subj != "none" and (handles.resolve(subj) is None or not subj.startswith("E")):
        return "bad_handle"
    ok, _ = item_text(item, handles)
    if not ok:
        return "bad_handle"
    return None


SPEC = StepSpec(type="extract", role="extract", schema=ExtractOut, list_field="picks", check=_check,
                choices={"speaker": SPEAKERS, "nature": NATURES}, list_max=PICKS_MAX)


def build(ws: Workspace, node: Any, follow: dict[str, Any], *, body_chars: int | None = None,
          wv: WsView | None = None) -> list[Bundle]:
    """`read`가 준 조각마다 묶음 하나. 조각이 `body_chars`를 넘으면 T05의 나누기로 더 나눈다(2문장 겹침)."""
    wv = wv or ws_view(ws)
    section = follow["section"]
    loc = ids.parse_loc(section)
    meta = shape.load_meta(ws, loc.doc_id)
    sec = next(s for s in shape.list_sections(ws, loc.doc_id) if s["section_id"] == loc.section)
    text = shape.load_text(ws, loc.doc_id, loc.section)
    by_id = {u["unit_id"]: u for u in shape.load_units(ws, loc.doc_id, loc.section)}
    chunks: list[tuple[int, list[str]]] = []
    for ch in follow.get("chunks") or []:
        units = [u for u in ch["units"] if u in by_id]
        if body_chars:
            pieces = split_units([(u, text[by_id[u]["start"]:by_id[u]["end"]]) for u in units], body_chars)
            chunks.extend((ch["index"], [u for u, _ in p]) for p in pieces)
        else:
            chunks.append((ch["index"], units))
    out = []
    for index, units in chunks:
        b = Bundle(focus_label=meta["label"])
        b.add(f"질문: {node.question}", node.label)
        add_doc(b, ws, meta, with_cards=False)
        b.add(f"구역 제목: {sec.get('title') or '(제목 없음)'}", meta["label"])
        for eid in node.target.entities:
            if eid in wv.entities:
                add_entity(b, wv.entities[eid], aliases=public_aliases(wv.aliases), with_cards=False)
        for _, line in number_units_tokens(ws, section, b.handles, units):
            b.add(line, meta["label"])
        b.add(f"말한 주체: {', '.join(SPEAKERS)}. 성격: {', '.join(NATURES)}", labels.PUBLIC)
        b.meta.update(chunk=index, section=section)
        out.append(b)
    return out


@dataclass
class ExtractRequests:
    claims: list[dict[str, Any]] = field(default_factory=list)
    dropped: list[tuple[dict[str, Any], str]] = field(default_factory=list)
    failed_chunks: list[int] = field(default_factory=list)
    none_chunks: list[int] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)


def _loc_of(item: dict[str, Any], handles: Handles) -> str:
    locs = _units(item, handles) or []
    if item.get("number"):
        return handles.resolve(item["number"])
    if len(locs) == 1:
        return ids.format_loc(locs[0])
    first, last = locs[0], locs[-1]
    return ids.format_loc(ids.Loc(first.doc_id, first.section, unit=first.unit, unit_end=last.unit))


def to_requests(results: list[tuple[StepResult, Bundle]], node: Any) -> ExtractRequests:
    """조각마다의 결과를 사실 요청으로 바꾸고 겹친 조각의 결과를 위치로 합친다."""
    out = ExtractRequests()
    reqs: list[dict[str, Any]] = []
    for result, bundle in results:
        out.dropped.extend(result.dropped)
        if result.outcome == "failed":
            out.failed_chunks.append(bundle.meta.get("chunk"))
            continue
        out.labels.append(result.record["label"])
        raw = (result.output or {}).get("picks") or []
        if not result.items and (result.output or {}).get("none") and not raw:
            out.none_chunks.append(bundle.meta.get("chunk"))
        # items는 번호를 실제 식별자로 바꾼 사본이다. 위치와 토큰은 run_step이 통과시킨 항목의
        # 번호를 풀기 전 모양(raw_items)으로 다시 푼다. 탈락한 항목은 여기서 되살리지 않는다
        for r in result.raw_items:
            _, item = item_text(r, bundle.handles)
            subj = r.get("subject")
            subject = bundle.handles.resolve(subj) if subj and subj != "none" else None
            reqs.append({"kind": "fact", "loc": _loc_of(r, bundle.handles), "speaker": r["speaker"],
                         "nature": r["nature"], "subject": subject, "item": item})
    out.claims = merge_by_loc(reqs)
    out.failed_chunks = sorted({c for c in out.failed_chunks if c is not None})
    return out


__all__ = ["ExtractOut", "ExtractRequests", "NATURES", "Pick", "SPEAKERS", "SPEC", "build", "item_text", "to_requests"]
