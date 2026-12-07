"""공통 모양: 문서 → 구역 → 문장 단위, 표는 행과 열(02의 "문서").

두 부분이다.
- 파서가 메모리 안에서 만드는 모양(`ParsedDoc`, `ParsedSection`)과 그것을 짓는 함수. 형식별 파서가 함께 쓴다.
- 저장된 문서를 읽는 함수. 읽기만 한다. 장부의 대조(T03)가 이 함수를 쓴다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import ids, jsonl
from ..ids import Loc, parse_loc
from ..workspace import Workspace
from .normalize import join_paragraphs, normalize_inline, split_units
from .numbers import find_numbers
from .tables import Table


class LocError(ValueError):
    """위치가 저장된 문서에 없거나, 그 위치에서 구할 수 없는 것을 물었다."""


# ---------------------------------------------------------------- 파서의 모양


@dataclass
class ParsedSection:
    section_id: str
    path: str
    title: str | None
    level: int
    parent: str | None
    kind: str                                   # text | table
    text: str
    units: list[tuple[int, int]] = field(default_factory=list)
    numbers: list[list[dict]] = field(default_factory=list)
    table: Table | None = None
    table_fallback: bool = False                # 직사각형이 아니어서 글로 저장한 표

    @property
    def unit_ids(self) -> list[str]:
        return [ids.nth_id("unit", i + 1) for i in range(len(self.units))]


@dataclass
class ParsedDoc:
    sections: list[ParsedSection]
    fact_eligible: bool = True                  # 글자 층이 없는 PDF는 False(02의 `fact_eligible`)
    ineligible_reason: str | None = None

    @property
    def text(self) -> str:
        """구역 순서대로 이은 정규화 텍스트(구역 사이는 줄바꿈). `text_sha256`의 대상이다."""
        return "\n".join(s.text for s in self.sections)


class SectionLimitError(ValueError):
    pass


def _units_and_numbers(text: str) -> tuple[list[tuple[int, int]], list[list[dict]]]:
    units = split_units(text)
    if len(units) > 999:
        raise SectionLimitError(f"구역 하나의 문장 단위가 {len(units)}개다. 02의 형식(u001~u999)을 넘는다")
    return units, [find_numbers(text[s:e], s) for s, e in units]


def text_section(*, index: int, path: str, title: str | None, level: int, parent: str | None,
                 paragraphs: list[str]) -> ParsedSection:
    text = join_paragraphs(paragraphs)
    units, numbers = _units_and_numbers(text)
    return ParsedSection(_section_id(index), path, title, level, parent, "text", text, units, numbers)


def table_section(*, index: int, path: str, title: str | None, level: int, parent: str | None,
                  caption: list[str], table: Table | None, fallback_rows: list[list[str]]) -> ParsedSection:
    """표 구역. `table`이 None이면(직사각형이 아님) 설명과 모든 행을 글로 둔 `text` 구역이 된다."""
    cap = join_paragraphs(caption)
    if table is None:
        rows = [" ".join(normalize_inline(c) for c in r) for r in fallback_rows]
        text = join_paragraphs([cap, *rows])
        units, numbers = _units_and_numbers(text)
        return ParsedSection(_section_id(index), path, title, level, parent, "text", text, units, numbers,
                             table_fallback=True)
    units, numbers = _units_and_numbers(cap)
    lines = table.row_lines()
    text = "\n".join([cap, *lines]) if cap else "\n".join(lines)
    return ParsedSection(_section_id(index), path, title, level, parent, "table", text, units, numbers, table=table)


def _section_id(index: int) -> str:
    try:
        return ids.nth_id("section", index + 1)
    except ValueError:
        raise SectionLimitError("구역이 9999개를 넘는다. 02의 형식(s0001~s9999)을 넘는다") from None


# ---------------------------------------------------------------- 저장된 문서 읽기


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise LocError(f"없는 파일이다: {path}") from None


def load_meta(ws: Workspace, doc_id: str) -> dict:
    if not ws.meta_file(doc_id).exists():
        raise LocError(f"없는 문서다: {doc_id}")
    meta = _read_json(ws.meta_file(doc_id))
    if not isinstance(meta, dict):
        raise LocError(f"문서 정보가 객체가 아니다: {doc_id}")
    return meta


def list_sections(ws: Workspace, doc_id: str) -> list[dict]:
    load_meta(ws, doc_id)
    return jsonl.read(ws.sections_file(doc_id))


def _section(ws: Workspace, doc_id: str, section_id: str) -> dict:
    for s in list_sections(ws, doc_id):
        if s.get("section_id") == section_id:
            return s
    raise LocError(f"{doc_id}에 구역 {section_id}이 없다")


def load_units(ws: Workspace, doc_id: str, section_id: str) -> list[dict]:
    return [u for u in jsonl.read(ws.units_file(doc_id)) if u.get("section_id") == section_id]


def load_table(ws: Workspace, doc_id: str, section_id: str) -> dict | None:
    """{"table": 표 정보, "header": [머리행…], "rows": [행…]}. 표 파일이 없으면 None."""
    path = ws.table_file(doc_id, section_id)
    if not path.exists():
        return None
    out: dict[str, Any] = {"table": None, "header": [], "rows": []}
    for rec in jsonl.read(path):
        kind = rec.get("rec")
        if kind == "table":
            out["table"] = rec
        elif kind == "header":
            out["header"].append(rec)
        elif kind == "row":
            out["rows"].append(rec)
    return out


def load_text(ws: Workspace, doc_id: str, section_id: str) -> str:
    path = ws.text_file(doc_id, section_id)
    if not path.exists():
        raise LocError(f"{doc_id}에 구역 {section_id}의 텍스트가 없다")
    return path.read_text(encoding="utf-8")


def _as_loc(loc: Loc | str) -> Loc:
    if isinstance(loc, Loc):
        return loc
    try:
        return parse_loc(loc)
    except ValueError as e:
        raise LocError(str(e)) from None


def _unit(units: list[dict], unit_id: str, where: str) -> dict:
    for u in units:
        if u.get("unit_id") == unit_id:
            return u
    raise LocError(f"{where}에 문장 단위 {unit_id}가 없다")


def _row(tbl: dict, row_id: str, where: str) -> dict:
    for r in tbl["rows"]:
        if r.get("r") == row_id:
            return r
    raise LocError(f"{where}에 행 {row_id}가 없다")


def _cell(cells: list[dict], col: str, where: str) -> dict:
    for c in cells:
        if c.get("c") == col:
            return c
    raise LocError(f"{where}에 열 {col}이 없다")


def _need_table(ws: Workspace, loc: Loc) -> dict:
    sec = _section(ws, loc.doc_id, loc.section)
    tbl = load_table(ws, loc.doc_id, loc.section) if sec.get("kind") == "table" else None
    if tbl is None:
        raise LocError(f"{loc.doc_id}#{loc.section}은 표 구역이 아니다")
    return tbl


def _resolve(ws: Workspace, loc: Loc) -> dict[str, Any]:
    """위치가 가리키는 저장된 것을 찾는다. 없으면 LocError."""
    meta = load_meta(ws, loc.doc_id)
    kind = loc.kind
    if kind == "doc":
        return {"meta": meta}
    where = f"{loc.doc_id}#{loc.section}"
    sec = _section(ws, loc.doc_id, loc.section)
    if kind == "section":
        return {"meta": meta, "section": sec}
    if kind in ("unit", "unit_range", "number"):
        units = load_units(ws, loc.doc_id, loc.section)
        first = _unit(units, loc.unit, where)
        last = _unit(units, loc.unit_end, where) if kind == "unit_range" else first
        out: dict[str, Any] = {"meta": meta, "section": sec, "units": units, "first": first, "last": last}
        if kind == "number":
            for n in first.get("numbers", []):
                if n.get("n") == loc.number:
                    out["number"] = n
                    break
            else:
                raise LocError(f"{where}.{loc.unit}에 수치 토큰 {loc.number}이 없다")
        return out
    tbl = _need_table(ws, loc)
    cols = [f"c{i:02d}" for i in range(1, tbl["table"]["n_cols"] + 1)]
    if kind == "col":
        if loc.col not in cols:
            raise LocError(f"{where}에 열 {loc.col}이 없다")
        return {"meta": meta, "section": sec, "table": tbl}
    if kind == "header_cell":
        for h in tbl["header"]:
            if h.get("h") == loc.header:
                return {"meta": meta, "section": sec, "table": tbl, "header": h,
                        "cell": _cell(h["cells"], loc.col, f"{where}.{loc.header}")}
        raise LocError(f"{where}에 머리행 {loc.header}이 없다")
    row = _row(tbl, loc.row, where)
    if kind == "row":
        return {"meta": meta, "section": sec, "table": tbl, "row": row}
    return {"meta": meta, "section": sec, "table": tbl, "row": row,
            "cell": _cell(row["cells"], loc.col, f"{where}.{loc.row}")}


def exists(ws: Workspace, loc: Loc | str) -> bool:
    try:
        _resolve(ws, _as_loc(loc))
    except LocError:
        return False
    return True


def text_at(ws: Workspace, loc: Loc | str) -> str:
    """위치의 원문 글자. 문장과 문장 범위는 텍스트 파일에서 자르고, 수치 토큰과 칸은 저장된 `raw`다."""
    loc = _as_loc(loc)
    r = _resolve(ws, loc)
    kind = loc.kind
    if kind == "doc":
        raise LocError("문서 자체는 글자를 갖지 않는다. 구역이나 문장을 가리킨다")
    if kind == "section":
        return load_text(ws, loc.doc_id, loc.section)
    if kind in ("unit", "unit_range"):
        text = load_text(ws, loc.doc_id, loc.section)
        return text[r["first"]["start"]:r["last"]["end"]]
    if kind == "number":
        return r["number"]["raw"]
    if kind == "row":
        return "\t".join(c["raw"] for c in r["row"]["cells"])
    if kind == "col":
        raise LocError("열 자체는 글자를 갖지 않는다. 칸이나 머리 칸을 가리킨다")
    return r["cell"]["raw"]


def value_at(ws: Workspace, loc: Loc | str) -> str | None:
    """수치 토큰과 칸의 `value`. 칸이 수로 읽히지 않으면 None이다."""
    loc = _as_loc(loc)
    if loc.kind not in ("number", "cell"):
        raise LocError(f"값은 수치 토큰과 칸에만 있다: {loc.kind}")
    r = _resolve(ws, loc)
    return r["number"]["value"] if loc.kind == "number" else r["cell"].get("value")


def _header_texts(tbl: dict, col: str) -> list[str]:
    out = []
    for h in tbl["header"]:
        for c in h["cells"]:
            if c.get("c") == col:
                out.append(c["raw"])
    return out


def _caption(ws: Workspace, loc: Loc, tbl: dict) -> list[dict]:
    units = load_units(ws, loc.doc_id, loc.section)
    text = load_text(ws, loc.doc_id, loc.section)
    keep = set(tbl["table"].get("caption_units") or [])
    return [{"unit_id": u["unit_id"], "text": text[u["start"]:u["end"]]} for u in units if u["unit_id"] in keep]


def context(ws: Workspace, loc: Loc | str, around: int = 2) -> dict[str, Any]:
    """위치 주변. 문장이면 앞뒤 문장, 칸이면 그 행의 `label`과 머리 칸, 표 설명을 함께 준다."""
    loc = _as_loc(loc)
    r = _resolve(ws, loc)
    meta = r["meta"]
    out: dict[str, Any] = {
        "loc": ids.format_loc(loc),
        "kind": loc.kind,
        "doc": {"doc_id": meta["doc_id"], "title": meta.get("title"), "published_date": meta.get("published_date"),
                "label": meta.get("label")},
    }
    if loc.kind == "doc":
        return out
    sec = r["section"]
    out["section"] = {"section_id": sec["section_id"], "title": sec.get("title"), "path": sec.get("path"),
                      "kind": sec.get("kind")}
    if loc.kind == "section":
        out["text"] = text_at(ws, loc)
        return out
    if loc.kind in ("unit", "unit_range", "number"):
        text = load_text(ws, loc.doc_id, loc.section)
        units = r["units"]
        i = units.index(r["first"])
        j = units.index(r["last"])
        piece = lambda u: {"unit_id": u["unit_id"], "text": text[u["start"]:u["end"]]}  # noqa: E731
        out["before"] = [piece(u) for u in units[max(0, i - around):i]]
        out["after"] = [piece(u) for u in units[j + 1:j + 1 + around]]
        out["text"] = text_at(ws, loc)
        if loc.kind == "number":
            out["unit_text"] = text[r["first"]["start"]:r["first"]["end"]]
            out["value"] = r["number"]["value"]
        return out
    tbl = r["table"]
    out["caption"] = _caption(ws, loc, tbl)
    if loc.kind == "col":
        out["headers"] = _header_texts(tbl, loc.col)
        return out
    if loc.kind == "header_cell":
        out["text"] = r["cell"]["raw"]
        return out
    row = r["row"]
    out["row_label"] = row.get("label")
    if loc.kind == "row":
        out["text"] = text_at(ws, loc)
        out["headers"] = [[c["raw"] for c in h["cells"]] for h in tbl["header"]]
        return out
    out["text"] = r["cell"]["raw"]
    out["value"] = r["cell"].get("value")
    out["headers"] = _header_texts(tbl, loc.col)
    out["spans"] = [s for s in row.get("spans", []) if s.get("c") == loc.col]
    return out
