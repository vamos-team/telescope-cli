"""식별자 발급과 위치 문자열(02의 "식별자", "위치 문자열")."""

from __future__ import annotations

import re
from dataclasses import dataclass

# kind → (접두어, 자릿수). 자릿수는 최소이자 최대다(02의 형식 고정).
_FORMATS: dict[str, tuple[str, int]] = {
    "node": ("a", 4),
    "claim": ("c", 6),
    "mark": ("m", 6),
    "call": ("k", 6),
    "entity": ("e", 6),
    "relation": ("x", 6),
    "pending": ("p", 6),
    "run": ("r-", 4),
    "report": ("rp", 4),
    "section": ("s", 4),
    "unit": ("u", 3),
    "row": ("r", 3),
    "col": ("c", 2),
    "header": ("h", 2),
}
KINDS = tuple(sorted([*_FORMATS, "number"]))


def _format(kind: str, n: int) -> str:
    if kind == "number":
        return f"n{n}"
    prefix, width = _FORMATS[kind]
    if n >= 10**width:
        raise ValueError(f"{kind} 식별자가 자릿수({width})를 넘는다: {n}")
    return f"{prefix}{n:0{width}d}"


def _parse_num(kind: str, value: str) -> int:
    if kind == "number":
        m = re.fullmatch(r"n([1-9]\d*)", value)
    else:
        prefix, width = _FORMATS[kind]
        m = re.fullmatch(re.escape(prefix) + rf"(\d{{{width}}})", value)
    if not m:
        raise ValueError(f"{kind} 식별자 형식이 아니다: {value!r}")
    return int(m.group(1))


def next_id(kind: str, last: str | None) -> str:
    """`last` 다음 번호. `last`가 없으면 첫 번호다."""
    if kind not in KINDS:
        raise ValueError(f"모르는 식별자 종류다: {kind!r}")
    n = 0 if last is None else _parse_num(kind, last)
    return _format(kind, n + 1)


def nth_id(kind: str, n: int) -> str:
    """`n`번째(1부터) 식별자. 자릿수를 넘으면 ValueError."""
    if kind not in KINDS:
        raise ValueError(f"모르는 식별자 종류다: {kind!r}")
    if n < 1:
        raise ValueError(f"번호는 1부터다: {n}")
    return _format(kind, n)


def id_number(kind: str, value: str) -> int:
    return _parse_num(kind, value)


def step_id(run_id: str, n: int) -> str:
    id_number("run", run_id)
    if not 1 <= n <= 9999:
        raise ValueError(f"걸음 번호는 1~9999다: {n}")
    return f"{run_id}:{n:04d}"


_CONNECTOR_RE = re.compile(r"[a-z][a-z0-9_]*")
_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_SHA_RE = re.compile(r"[0-9a-f]{8,}")


def doc_id(connector: str, published_date: str, sha256: str) -> str:
    if not _CONNECTOR_RE.fullmatch(connector):
        raise ValueError(f"연결 장치 이름이 틀렸다: {connector!r}")
    m = _DATE_RE.fullmatch(published_date)
    if not m:
        raise ValueError(f"발행일은 YYYY-MM-DD다: {published_date!r}")
    sha = sha256.lower()
    if not _SHA_RE.fullmatch(sha):
        raise ValueError("sha256은 16진수 8자 이상이어야 한다")
    return f"{connector}-{''.join(m.groups())}-{sha[:8]}"


# ---- 위치 문자열 ----

DOC_RE = r"[a-z][a-z0-9_]*-\d{8}-[0-9a-f]{8}"
_TAIL_RE = re.compile(
    r"(?P<section>s\d{4})"
    r"(?:"
    r"\.(?P<unit>u\d{3})(?:-(?P<unit_end>u\d{3})|\.(?P<number>n[1-9]\d*))?"
    r"|\.(?P<row>r\d{3})(?:\.(?P<cell_col>c\d{2}))?"
    r"|\.(?P<col>c\d{2})"
    r"|\.(?P<header>h\d{2})\.(?P<header_col>c\d{2})"
    r")?"
)
_FULL_RE = re.compile(rf"(?P<doc>{DOC_RE})(?:#(?P<tail>.+))?")
MAX_RANGE = 3


@dataclass(frozen=True)
class Loc:
    doc_id: str
    section: str | None = None
    unit: str | None = None
    unit_end: str | None = None
    number: str | None = None
    row: str | None = None
    col: str | None = None
    header: str | None = None

    @property
    def kind(self) -> str:
        if self.section is None:
            return "doc"
        if self.unit is not None:
            if self.unit_end is not None:
                return "unit_range"
            if self.number is not None:
                return "number"
            return "unit"
        if self.header is not None:
            return "header_cell"
        if self.row is not None:
            return "cell" if self.col is not None else "row"
        if self.col is not None:
            return "col"
        return "section"


def _zero_or_bad(value: str | None, kind: str) -> None:
    if value is not None and id_number(kind, value) == 0:
        raise ValueError(f"{value}: 번호는 1부터다")


def parse_loc(text: str, doc_id: str | None = None) -> Loc:
    """위치 문자열을 푼다. `#`로 시작하는 짧은 형식은 `doc_id`를 줄 때만 푼다."""
    if not isinstance(text, str) or not text:
        raise ValueError("위치 문자열이 비었다")
    if text.startswith("#"):
        if doc_id is None:
            raise ValueError(f"짧은 위치 {text!r}는 문서 식별자와 함께 줄 때만 풀 수 있다")
        if not re.fullmatch(DOC_RE, doc_id):
            raise ValueError(f"문서 식별자 형식이 아니다: {doc_id!r}")
        text = doc_id + text
    m = _FULL_RE.fullmatch(text)
    if not m:
        raise ValueError(f"위치 문자열 형식이 아니다: {text!r}")
    doc = m.group("doc")
    tail = m.group("tail")
    if tail is None:
        return Loc(doc)
    t = _TAIL_RE.fullmatch(tail)
    if not t:
        raise ValueError(f"위치 문자열 형식이 아니다: {text!r}")
    g = t.groupdict()
    loc = Loc(
        doc_id=doc,
        section=g["section"],
        unit=g["unit"],
        unit_end=g["unit_end"],
        number=g["number"],
        row=g["row"],
        col=g["cell_col"] or g["col"] or g["header_col"],
        header=g["header"],
    )
    for value, kind in (
        (loc.section, "section"), (loc.unit, "unit"), (loc.unit_end, "unit"),
        (loc.row, "row"), (loc.col, "col"), (loc.header, "header"),
    ):
        _zero_or_bad(value, kind)
    if loc.unit_end is not None:
        start, end = id_number("unit", loc.unit), id_number("unit", loc.unit_end)
        if end <= start:
            raise ValueError(f"문장 범위의 끝이 시작보다 앞이다: {text!r}")
        if end - start + 1 > MAX_RANGE:
            raise ValueError(f"문장 범위는 같은 구역의 연속 {MAX_RANGE}문장까지다: {text!r}")
    return loc


def format_loc(loc: Loc, short: bool = False) -> str:
    kind = loc.kind
    if kind == "doc":
        if short:
            raise ValueError("문서 자체는 짧은 형식이 없다")
        return loc.doc_id
    tail = loc.section
    if kind == "unit":
        tail += f".{loc.unit}"
    elif kind == "unit_range":
        tail += f".{loc.unit}-{loc.unit_end}"
    elif kind == "number":
        tail += f".{loc.unit}.{loc.number}"
    elif kind == "row":
        tail += f".{loc.row}"
    elif kind == "cell":
        tail += f".{loc.row}.{loc.col}"
    elif kind == "col":
        tail += f".{loc.col}"
    elif kind == "header_cell":
        tail += f".{loc.header}.{loc.col}"
    return f"#{tail}" if short else f"{loc.doc_id}#{tail}"
