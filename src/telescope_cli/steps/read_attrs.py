"""`read_attrs` 걸음: 규칙이 찾지 못한 수치 속성이 적힌 위치를 고른다(01의 "걸음 종류", T09).

같은 표의 같은 열, 또는 같은 문장의 수치들에 한 번 부르고 결과를 그 수치들에 나눠 쓴다. 묶음에는 남은 속성과
속성별 값 목록, 번호 매긴 주변 위치만 넣는다. 답은 값이 목록 안이고 가리킨 위치에 그 값의 표기가 있을 때만 받는다.
아니면 그 속성은 `unknown`이다. 가림 카드를 넘기지 않는다. 이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from .. import ids, labels
from ..ingest import shape
from ..ingest.numbers import MONEY_WORDS, PLAIN_UNITS, find_marks
from ..ledger import quantity
from ..ledger.schema import UNKNOWN
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles

ASKABLE = ("unit", "basis", "period")
UNITS = tuple(dict.fromkeys([*(u for u, _ in MONEY_WORDS.values()), *PLAIN_UNITS.values()]))
BASES = ("consolidated", "separate")


class AttrAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str
    at: str = "none"


class ReadAttrsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: AttrAnswer | None = None
    basis: AttrAnswer | None = None
    period: AttrAnswer | None = None


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    lists = (ctx.extra or {}).get("attr_values") or {}
    for name in ASKABLE:
        a = item.get(name)
        if not a:
            continue
        if a["value"] != UNKNOWN and a["value"] not in lists.get(name, ()):
            return "out_of_list"
        if a.get("at") not in (None, "none") and handles.resolve(a["at"]) is None:
            return "bad_handle"
    return None


SPEC = StepSpec(type="read_attrs", role="extract", schema=ReadAttrsOut, check=_check)


def group_key(loc: str) -> tuple:
    """한 번만 부를 범위: 같은 표의 같은 열, 또는 같은 문장."""
    x = ids.parse_loc(loc)
    if x.kind == "cell":
        return (x.doc_id, x.section, "col", x.col)
    return (x.doc_id, x.section, "unit", x.unit)


def _positions(ws: Workspace, loc: ids.Loc) -> list[tuple[str, str, str]]:
    """(번호 머리글자, 실제 위치, 글). 머리 칸, 표 설명·주석·문장, 구역 제목."""
    out: list[tuple[str, str, str]] = []
    base = f"{loc.doc_id}#{loc.section}"
    if loc.kind == "cell":
        tbl = shape.load_table(ws, loc.doc_id, loc.section) or {"header": []}
        for h in tbl["header"]:
            c = next((c for c in h.get("cells", []) if c["c"] == loc.col), None)
            if c is not None:
                out.append(("H", f"{base}.{h['h']}", str(c.get("raw") or "")))
    text = shape.load_text(ws, loc.doc_id, loc.section)
    units = shape.load_units(ws, loc.doc_id, loc.section)
    if loc.kind == "number":
        i = next(k for k, u in enumerate(units) if u["unit_id"] == loc.unit)
        units = units[max(0, i - 2):i + 3]      # 같은 문장과 앞뒤 2문장
    for u in units:
        out.append(("L", f"{base}.{u['unit_id']}", text[u["start"]:u["end"]]))
    sec = next((s for s in shape.list_sections(ws, loc.doc_id) if s["section_id"] == loc.section), {})
    out.append(("S", base, sec.get("title") or ""))
    return out


def build(ws: Workspace, locs: list[str], missing: list[str]) -> Bundle:
    """수치 무리 하나(같은 열 또는 같은 문장)의 묶음. `missing`은 규칙이 찾지 못한 속성이다."""
    first = ids.parse_loc(locs[0])
    meta = shape.load_meta(ws, first.doc_id)
    b = Bundle(focus_label=meta["label"])
    asked = [m for m in ASKABLE if m in missing]
    b.add("찾을 속성: " + ", ".join(asked), labels.PUBLIC)
    values: dict[str, tuple[str, ...]] = {}
    pos_marks: list[str] = []
    for prefix, real, text in _positions(ws, first):
        if prefix == "H":
            hl = ids.parse_loc(real.split(".")[0])     # 머리행 번호는 H, 열은 K로 겹쳐 쓴다
            h = b.handles.issue("H", real)
            k = b.handles.issue("K", ids.format_loc(ids.Loc(first.doc_id, first.section, col=first.col)))
            handle = f"{h}.{k}"
            del hl
        else:
            handle = b.handles.issue(prefix, real)
        b.add(f"[{handle}] {text}", meta["label"])
        pos_marks.extend(v for a, v, _, _ in find_marks(text) if a == "period")
    if "unit" in asked:
        values["unit"] = UNITS
    if "basis" in asked:
        values["basis"] = BASES
    if "period" in asked:
        doc_period = meta.get("period")
        periods = [quantity._resolve_period(p, doc_period) for p in pos_marks]
        values["period"] = tuple(dict.fromkeys(p for p in periods if p))
    for name, vals in values.items():
        b.add(f"{name}의 값 목록: {', '.join(vals) or '(없음)'} (모르면 unknown)", labels.PUBLIC)
    b.meta.update(locs=list(locs), attr_values={k: list(v) for k, v in values.items()}, doc_id=first.doc_id)
    return b


def _header_cell(real: str, handle: str, handles: Handles) -> str | None:
    return real


def accept(ws: Workspace, result: StepResult, bundle: Bundle) -> dict[str, tuple[Any, str]]:
    """받은 답(속성 → (값, 짧은 위치)). 단위는 (단위, 배수, 통화)를 함께 낸다. 위치에 표기가 없으면 받지 않는다."""
    if result.outcome == "failed":
        return {}
    out: dict[str, tuple[Any, str]] = {}
    doc_id = bundle.meta["doc_id"]
    raw = result.output or {}
    for name in ASKABLE:
        a = raw.get(name)
        if not a or a.get("value") in (None, UNKNOWN) or a.get("at") in (None, "none"):
            continue
        if a["value"] not in (bundle.meta.get("attr_values") or {}).get(name, ()):
            continue
        real = bundle.handles.resolve(a["at"])
        if real is None:
            continue
        short = ids.format_loc(ids.parse_loc(real), short=True)
        if name == "unit":
            text = quantity._text_of(ws, doc_id, short)
            marks = find_marks(text)
            combos = set()
            for at, v, s, e in marks:
                if at == "unit" and v == a["value"]:
                    sc = next((v2 for a2, v2, s2, e2 in marks if a2 == "scale" and (s2, e2) == (s, e)), "1")
                    cur = next((v2 for a2, v2, s2, e2 in marks if a2 == "currency" and (s2, e2) == (s, e)), None)
                    combos.add((v, sc, cur))
            if len(combos) == 1:
                out["unit"] = (combos.pop(), short)
        elif quantity.mark_at(ws, doc_id, short, name, a["value"]):
            out[name] = (a["value"], short)
    return out


__all__ = ["ASKABLE", "ReadAttrsOut", "SPEC", "accept", "build", "group_key"]
