"""표 → 행과 열(02의 `tables/<section_id>.jsonl`, A16).

병합 칸을 풀어 같은 값을 채운다. 풀어도 직사각형이 되지 않는 표는 None이고, 그 표는 글 구역으로 저장한다.
단위, 통화, 기간, 연결 여부는 여기서 읽지 않는다(T09).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import ids
from .normalize import normalize_inline
from .numbers import parse_number

MAX_COLS = 99      # 02의 열 번호(c01~c99)
MAX_ROWS = 999     # 02의 행 번호(r001~r999). 머리행은 h01~h99
MAX_SPAN = MAX_ROWS


@dataclass
class CellIn:
    text: str
    rowspan: int = 1
    colspan: int = 1
    th: bool = False


@dataclass
class RowIn:
    cells: list[CellIn]
    in_thead: bool = False


@dataclass
class Table:
    n_cols: int
    header: list[list[str]]                        # 머리행마다 칸의 글자
    rows: list[list[str]]                          # 머리행을 뺀 행마다 칸의 글자
    spans: list[list[dict]] = field(default_factory=list)  # 행마다 세로 병합의 원래 칸

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    def row_ids(self) -> list[str]:
        return [_id("row", i) for i in range(len(self.rows))]

    def col_ids(self) -> list[str]:
        return [_id("col", i) for i in range(self.n_cols)]

    def row_lines(self) -> list[str]:
        """검색용 텍스트 파일의 행 줄. 칸은 탭으로 구분한다."""
        return ["\t".join(r) for r in self.rows]

    def records(self, section_id: str, caption_units: list[str]) -> list[dict]:
        cols = self.col_ids()
        out: list[dict] = [{
            "rec": "table",
            "section_id": section_id,
            "n_rows": self.n_rows,
            "n_cols": self.n_cols,
            "header_rows": len(self.header),
            "caption_units": list(caption_units),
        }]
        for i, h in enumerate(self.header):
            out.append({
                "rec": "header",
                "h": _id("header", i),
                "cells": [{"c": c, "raw": raw} for c, raw in zip(cols, h)],
            })
        for i, (r, sp) in enumerate(zip(self.rows, self.spans)):
            out.append({
                "rec": "row",
                "r": _id("row", i),
                "label": r[0] if r else "",
                "cells": [{"c": c, "raw": raw, "value": parse_number(raw)} for c, raw in zip(cols, r)],
                "spans": sp,
            })
        return out


def _id(kind: str, index: int) -> str:
    """0부터 센 순번 → 02의 식별자."""
    return ids.nth_id(kind, index + 1)


def _span(value: int) -> int | None:
    """병합 수. 1보다 작으면 1로 본다. 02의 번호 자릿수를 넘을 만큼 크면 None(표로 만들지 않는다)."""
    if value < 1:
        return 1
    return value if value <= MAX_SPAN else None


def build_table(rows: list[RowIn]) -> Table | None:
    """병합 칸을 풀어 직사각형 표를 만든다. 되지 않으면 None."""
    if not rows or len(rows) > MAX_ROWS + 99:
        return None
    # grid[r][c] = (글자, 원래 행 번호, 원래 열 번호)
    grid: list[dict[int, tuple[str, int, int]]] = [dict() for _ in rows]
    for r, row in enumerate(rows):
        c = 0
        for cell in row.cells:
            while c in grid[r]:
                c += 1
            text = normalize_inline(cell.text)
            rs, cs = _span(cell.rowspan), _span(cell.colspan)
            if rs is None or cs is None:
                return None  # 병합 수가 표의 번호 자릿수를 넘는다
            if r + rs > len(rows):
                return None  # 세로 병합이 표 밖으로 나간다
            if c + cs > MAX_COLS:
                return None  # 02의 열 번호 자릿수를 넘는다. 칸을 채우기 전에 멈춘다
            for dr in range(rs):
                for dc in range(cs):
                    if (c + dc) in grid[r + dr]:
                        return None  # 병합 칸이 서로 겹친다
                    grid[r + dr][c + dc] = (text, r, c)
            c += cs
    widths = set()
    for g in grid:
        if not g:
            return None
        if sorted(g) != list(range(len(g))):
            return None  # 중간에 빈 칸
        widths.add(len(g))
    if len(widths) != 1:
        return None
    n_cols = widths.pop()
    if n_cols == 0:
        return None

    # 머리행: thead 안의 행(자리와 관계없이)과, 표 맨 위에서 이어지는 th만 가진 행
    head_rows: list[int] = []
    top = True
    for r, row in enumerate(rows):
        th_only = bool(row.cells) and all(cell.th for cell in row.cells)
        if row.in_thead or (top and th_only):
            head_rows.append(r)
        else:
            top = False
    body_rows = [r for r in range(len(rows)) if r not in set(head_rows)]
    try:
        _id("header", max(len(head_rows) - 1, 0))
        _id("row", max(len(body_rows) - 1, 0))
        _id("col", n_cols - 1)
    except ValueError:
        return None  # 02의 번호 자릿수를 넘는 표

    labels = {r: _id("header", i) for i, r in enumerate(head_rows)}
    labels.update({r: _id("row", i) for i, r in enumerate(body_rows)})

    header = [[grid[r][c][0] for c in range(n_cols)] for r in head_rows]
    body: list[list[str]] = []
    spans: list[list[dict]] = []
    for r in body_rows:
        body.append([grid[r][c][0] for c in range(n_cols)])
        sp = []
        for c in range(n_cols):
            _, r0, _c0 = grid[r][c]
            if r0 != r:
                sp.append({"c": _id("col", c), "from": labels[r0]})
            # 미정: U27 — 가로 병합의 원래 칸은 02에 모양이 없어 적지 않는다.
        spans.append(sp)
    return Table(n_cols=n_cols, header=header, rows=body, spans=spans)
