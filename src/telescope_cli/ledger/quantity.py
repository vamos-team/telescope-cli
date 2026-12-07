"""수치 속성의 확인과 정렬(T09). 모델과 네트워크를 쓰지 않는다.

- `find_attrs(ws, loc)`: 수치 위치 하나의 속성을 규칙으로 찾는다. 가까운 위치가 이기고, 같은 거리에서 값이 둘 이상이면
  `unknown`이다. 문서 정보만으로 속성을 채우지 않는다(당기·전기 표기만 문서의 기간으로 푼다).
- `check_num(ws, loc, num)`: 요청이나 저장된 `num`의 값과 속성마다의 `src`를 원문과 견준다.
- `usable(claim)`: 계산의 입력이 될 수 있는가. `align(claims, op)`: 배수를 맞춘 값.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterable

from .. import ids
from ..ingest import shape
from ..ingest.numbers import CURRENT, PRIOR, find_marks, time_word_after
from ..ingest.shape import LocError
from ..workspace import Workspace
from .schema import UNKNOWN, ClaimKind, RejectReason, numeric_attrs

#: 속성 이름. `scale`의 위치는 `unit`의 위치와 같다(단위 표기 하나가 둘을 함께 낸다).
ATTRS = ("unit", "scale", "currency", "basis", "period", "restated")
SRC_ATTRS = ("unit", "currency", "basis", "period", "restated")
MONEY_CURRENCIES = frozenset({"KRW", "USD", "JPY", "CNY", "EUR"})


@dataclass
class Found:
    values: dict[str, Any]
    src: dict[str, str | None]

    def unknown(self) -> list[str]:
        return [k for k in ("unit", "scale", "currency", "basis", "period")
                if self.values.get(k) == UNKNOWN] + (["restated"] if self.values.get("restated") == UNKNOWN else [])


def _short(loc: ids.Loc) -> str:
    return ids.format_loc(loc, short=True)


def _resolve_period(value: str, doc_period: str | None) -> str | None:
    if value == CURRENT:
        return doc_period or None
    if value == PRIOR:
        if doc_period and doc_period.isdigit() and len(doc_period) == 4:
            return str(int(doc_period) - 1)
        return None
    return value


def tiers(ws: Workspace, loc: ids.Loc) -> list[list[tuple[str, str]]]:
    """가까운 것부터 (짧은 위치, 글)의 무리. 칸: 칸 → 머리 칸 → 표 설명·주석 → 구역 제목.
    수치 토큰: 토큰 바로 뒤의 낱말 → 같은 문장 → 구역 제목."""
    sec = next((s for s in shape.list_sections(ws, loc.doc_id) if s["section_id"] == loc.section), None)
    title = (sec or {}).get("title") or ""
    sec_loc = _short(ids.Loc(loc.doc_id, loc.section))
    out: list[list[tuple[str, str]]] = []
    if loc.kind == "cell":
        tbl = shape.load_table(ws, loc.doc_id, loc.section) or {"header": [], "rows": []}
        row = next((r for r in tbl["rows"] if r["r"] == loc.row), None)
        cell = next((c for c in (row or {}).get("cells", []) if c["c"] == loc.col), None)
        out.append([(_short(loc), str((cell or {}).get("raw") or ""))])
        heads = []
        for h in tbl["header"]:
            hc = next((c for c in h.get("cells", []) if c["c"] == loc.col), None)
            if hc is not None:
                heads.append((_short(ids.Loc(loc.doc_id, loc.section, header=h["h"], col=loc.col)), str(hc.get("raw") or "")))
        out.append(heads)
        text = shape.load_text(ws, loc.doc_id, loc.section)
        out.append([(_short(ids.Loc(loc.doc_id, loc.section, unit=u["unit_id"])), text[u["start"]:u["end"]])
                    for u in shape.load_units(ws, loc.doc_id, loc.section)])
    elif loc.kind == "number":
        text = shape.load_text(ws, loc.doc_id, loc.section)
        unit = next(u for u in shape.load_units(ws, loc.doc_id, loc.section) if u["unit_id"] == loc.unit)
        tok = next(n for n in unit.get("numbers", []) if n["n"] == loc.number)
        sentence = text[unit["start"]:unit["end"]]
        after = text[tok["end"]:unit["end"]]
        word = ""
        for ch in after:
            if ch.isspace() and word.strip():
                break
            word += ch
            if len(word) > 8:
                break
        uloc = _short(ids.Loc(loc.doc_id, loc.section, unit=loc.unit))
        out.append([(uloc, LEAD_DIGIT + word)])
        out.append([(uloc, _without_other_units(sentence, unit, tok))])
    else:
        return []
    out.append([(sec_loc, title)])
    return out


#: 토큰 바로 뒤의 낱말 무리의 글 앞에 붙는 표시. 글 맨 앞의 단위 낱말을 수 바로 뒤로 읽게 한다.
LEAD_DIGIT = "\x00"


def _marks(text: str) -> list[tuple[str, str, int, int]]:
    if text.startswith(LEAD_DIGIT):
        return find_marks(text[len(LEAD_DIGIT):], lead_digit=True)
    return find_marks(text)


def _without_other_units(sentence: str, unit: dict, tok: dict) -> str:
    """같은 문장에서 다른 수 토큰 바로 뒤에 붙은 단위 표기를 공백으로 지운다. 그 단위는 그 수의 것이다."""
    base = unit["start"]
    ends = set()
    for n in unit.get("numbers", []):
        if n["n"] == tok["n"]:
            continue
        e = n["end"] - base
        ends.add(e)
        if e < len(sentence) and sentence[e] == " ":
            ends.add(e + 1)
    chars = list(sentence)
    for attr, _, s, e in find_marks(sentence):
        if attr in ("unit", "scale", "currency") and s in ends:
            for i in range(s, e):
                chars[i] = " "
    return "".join(chars)


def _marks_in(text: str, doc_period: str | None) -> list[tuple[str, str]]:
    got = []
    for attr, value, _, _ in _marks(text):
        if attr == "period":
            # 풀 수 없는 당기·전기 표기도 그 거리의 표기다. 먼 곳의 값으로 넘어가지 않게 unknown으로 남긴다
            value = _resolve_period(value, doc_period) or UNKNOWN
        got.append((attr, value))
    return got


def find_attrs(ws: Workspace, loc: ids.Loc | str) -> Found:
    """수치 위치 하나의 속성. 찾지 못했거나 같은 거리에서 값이 갈리면 `unknown`이고 `src`는 null이다."""
    if isinstance(loc, str):
        loc = ids.parse_loc(loc)
    meta = shape.load_meta(ws, loc.doc_id)
    doc_period = meta.get("period")
    values: dict[str, Any] = {k: UNKNOWN for k in ATTRS}
    src: dict[str, str | None] = {k: None for k in SRC_ATTRS}
    settled: set[str] = set()
    if time_token(ws, loc):
        # 연도·기간·차례의 수(`2027년`, `3분기`)에는 단위를 붙이지 않는다. 문장의 다른 수의 단위를 가져오지 않는다
        settled.add("unit")
    restated_src = None
    for tier in tiers(ws, loc):
        per: dict[str, dict[Any, str]] = {}
        for where, text in tier:
            for attr, value in _marks_in(text, doc_period):
                key = attr
                if attr in ("unit", "scale", "currency"):
                    continue
                per.setdefault(key, {}).setdefault(value, where)
            # 단위 표기는 (단위, 배수, 통화)를 한 묶음으로 센다
            marks = _marks(text)
            units: dict[tuple, str] = {}
            for i, (attr, value, s, e) in enumerate(marks):
                if attr != "unit":
                    continue
                scale = next((v for a, v, s2, e2 in marks if a == "scale" and (s2, e2) == (s, e)), "1")
                cur = next((v for a, v, s2, e2 in marks if a == "currency" and (s2, e2) == (s, e)), None)
                units.setdefault((value, scale, cur), where)
            for k, w in units.items():
                per.setdefault("unit", {}).setdefault(k, w)
        for attr, vals in per.items():
            if attr == "restated":
                if restated_src is None:
                    restated_src = next(iter(vals.values()))
                continue
            if attr in settled:
                continue
            settled.add(attr)
            if len(vals) != 1 or UNKNOWN in vals:
                continue     # 같은 거리에서 갈렸거나 풀 수 없는 표기다: unknown
            value, where = next(iter(vals.items()))
            if attr == "unit":
                u, sc, cur = value
                values["unit"], values["scale"] = u, sc
                src["unit"] = where
                if cur is not None:
                    values["currency"], src["currency"] = cur, where
                else:
                    values["currency"], values["basis"] = None, None
                    settled.add("basis")
                    src["basis"] = None
            else:
                values[attr], src[attr] = value, where
    if values["unit"] != UNKNOWN and values["currency"] is None:
        values["basis"], src["basis"] = None, None
    if restated_src is not None:
        values["restated"], src["restated"] = "yes", restated_src
    else:
        values["restated"], src["restated"] = "not_marked", None   # 미정: U26. `no`는 쓰지 않는다
    return Found(values, src)


def _number_token(ws: Workspace, loc: ids.Loc) -> tuple[str, dict, dict] | None:
    """수치 토큰 위치의 (구역 텍스트, 문장 단위, 토큰). 수치 토큰이 아니거나 없으면 None."""
    if loc.kind != "number":
        return None
    try:
        text = shape.load_text(ws, loc.doc_id, loc.section)
        unit = next(u for u in shape.load_units(ws, loc.doc_id, loc.section) if u["unit_id"] == loc.unit)
        tok = next(n for n in unit.get("numbers", []) if n["n"] == loc.number)
    except (LocError, StopIteration, KeyError, OSError):
        return None
    return text, unit, tok


def time_token(ws: Workspace, loc: ids.Loc | str) -> bool:
    """수치 토큰 바로 뒤가 연도·기간·차례 낱말(`년`, `월`, `분기`, `일` 등)인가. 그런 수에는 단위를 붙이지 않는다."""
    if isinstance(loc, str):
        loc = ids.parse_loc(loc)
    got = _number_token(ws, loc)
    if got is None:
        return False
    text, unit, tok = got
    return time_word_after(text[tok["end"]:unit["end"]]) is not None


def unit_allowed(ws: Workspace, loc: ids.Loc | str, where: str | None, value: tuple) -> str | None:
    """수치 토큰에 단위 (단위, 배수)를 `where` 위치의 표기로 붙여도 되는가. 안 되면 사유 글.

    - 토큰 바로 뒤가 연도·기간·차례 낱말이면 단위를 붙이지 않는다(`2027년`의 2027은 금액이 아니다).
    - 그 단위 표기가 토큰과 같은 문장에 있으면, 같은 문장의 다른 수 바로 뒤에 붙은 표기(그 수의 단위)는 세지 않는다
      (`3분기 매출은 850억원`의 `억원`은 850의 것이다).
    칸이나 다른 위치는 `mark_at`이 표기의 있음만 본다."""
    if isinstance(loc, str):
        loc = ids.parse_loc(loc)
    got = _number_token(ws, loc)
    if got is None:
        return None
    text, unit, tok = got
    if time_word_after(text[tok["end"]:unit["end"]]) is not None:
        return f"수 바로 뒤가 기간·차례 낱말이다: {time_word_after(text[tok['end']:unit['end']])}"
    if where is None:
        return None
    try:
        wl = ids.parse_loc(where, doc_id=loc.doc_id)
    except ValueError:
        return None
    if wl.kind == "unit" and wl.section == loc.section and wl.unit == loc.unit:
        sentence = _without_other_units(text[unit["start"]:unit["end"]], unit, tok)
        u, sc = value
        marks = find_marks(sentence)
        for a, v, s0, e0 in marks:
            if a == "unit" and v == u:
                got_sc = next((v2 for a2, v2, s2, e2 in marks if a2 == "scale" and (s2, e2) == (s0, e0)), "1")
                if Decimal(got_sc) == Decimal(sc):
                    return None
        return f"같은 문장의 {u} 표기는 다른 수의 것이다"
    return None


def _text_of(ws: Workspace, doc_id: str, short: str) -> str:
    loc = ids.parse_loc(short, doc_id=doc_id)
    if loc.kind == "section":
        sec = next((s for s in shape.list_sections(ws, doc_id) if s["section_id"] == loc.section), None)
        if sec is None:
            raise LocError(f"없는 구역이다: {short}")
        return sec.get("title") or ""
    if not shape.exists(ws, loc):
        raise LocError(f"없는 위치다: {short}")
    if loc.kind == "header_cell":
        return str(shape.context(ws, loc).get("text") or "")
    return shape.text_at(ws, loc)


def mark_at(ws: Workspace, doc_id: str, short: str, attr: str, value: Any) -> bool:
    """`short` 위치의 글에 그 속성값의 표기가 있는가."""
    meta = shape.load_meta(ws, doc_id)
    text = _text_of(ws, doc_id, short)
    if attr == "unit":
        u, sc = value
        marks = find_marks(text)
        for a, v, s, e in marks:
            if a == "unit" and v == u:
                got_sc = next((v2 for a2, v2, s2, e2 in marks if a2 == "scale" and (s2, e2) == (s, e)), "1")
                if Decimal(got_sc) == Decimal(sc):
                    return True
        return False
    return any(a == attr and v == value for a, v in _marks_in(text, meta.get("period")))


def check_num(ws: Workspace, loc: ids.Loc | str, num: dict[str, Any]) -> tuple[str, str] | None:
    """`num`(값과 속성, `src`)을 원문과 견준다. 틀리면 (사유, 설명)."""
    if isinstance(loc, str):
        loc = ids.parse_loc(loc)
    value = shape.value_at(ws, loc)
    if value is None or Decimal(str(num.get("value"))) != Decimal(value):
        return RejectReason.VALUE_MISMATCH.value, f"원문의 값은 {value}다. 요청은 {num.get('value')}다"
    src = num.get("src") or {}
    for attr in SRC_ATTRS:
        v = num.get(attr, UNKNOWN)
        where = src.get(attr)
        if attr == "restated":
            if v == "yes" and not where:
                return RejectReason.LOC_NOT_FOUND.value, "restated가 yes인데 표기 위치가 없다"
        if v in (UNKNOWN, None, "not_marked"):
            if where:
                return RejectReason.LOC_NOT_FOUND.value, f"{attr}가 {v}인데 위치 {where}가 있다"
            continue
        if not where:
            return RejectReason.LOC_NOT_FOUND.value, f"{attr}={v}의 표기 위치(src)가 없다"
        want = (v, num.get("scale", "1")) if attr == "unit" else v
        try:
            ok = mark_at(ws, loc.doc_id, where, attr, want)
        except (LocError, ValueError) as e:
            return RejectReason.LOC_NOT_FOUND.value, f"{attr}의 위치 {where}가 없다: {e}"
        if not ok:
            return RejectReason.VALUE_MISMATCH.value, f"{where}에 {attr}={v}의 표기가 없다"
        if attr in ("unit", "currency"):
            why = unit_allowed(ws, loc, where, (num.get("unit"), num.get("scale", "1")))
            if why is not None:
                return RejectReason.VALUE_MISMATCH.value, f"{attr}={v}: {why}"
    return None


# ---------------------------------------------------------------- 쓸 수 있는가, 정렬


def usable(claim: dict[str, Any] | None) -> bool:
    """속성에 `unknown`이 없는 수치 주장인가. `not_marked`는 `unknown`이 아니다."""
    if not claim:
        return False
    attrs = numeric_attrs(claim)
    if attrs is None:
        return False
    if any(v == UNKNOWN for v in attrs.values()):
        return False
    if claim.get("kind") == ClaimKind.FACT and (claim.get("num") or {}).get("restated") == UNKNOWN:
        return False
    return value_of(claim) is not None


def value_of(claim: dict[str, Any]) -> str | None:
    kind = claim.get("kind")
    if kind in (ClaimKind.FACT, ClaimKind.PREMISE):
        return (claim.get("num") or {}).get("value")
    if kind == ClaimKind.ESTIMATE:
        return (claim.get("value") or {}).get("num")
    if kind == ClaimKind.CALC:
        return (claim.get("result") or {}).get("value")
    return None


def base_value(claim: dict[str, Any]) -> Decimal:
    """배수를 곱한 값."""
    attrs = numeric_attrs(claim) or {}
    return Decimal(value_of(claim)) * Decimal(attrs.get("scale") or "1")


def same_period(a: str | None, b: str | None, op: str) -> bool:
    """기간 판정 하나. 더하기, `sum`, `min`, `max`는 같아야 하고 빼기는 달라도 받는다.

    # 미정: U30. 기간 환산(분기 → 연간)은 하지 않는다.
    """
    if op == "sub":
        return True
    return a == b


@dataclass
class Aligned:
    values: list[Decimal]
    scale: Decimal
    unit: str
    currency: str | None
    basis: str | None
    period: str | None


def align(claims: Iterable[dict[str, Any]], op: str = "add") -> Aligned | str:
    """배수를 맞춘 값. 단위, 통화, 연결 여부가 같아야 하고 기간은 `same_period`로 본다. 맞지 않으면 사유 글."""
    cs = list(claims)
    if not cs:
        return "입력이 없다"
    attrs = []
    for c in cs:
        if not usable(c):
            return f"{c.get('claim_id')}의 속성에 unknown이 있다"
        attrs.append(numeric_attrs(c))
    first = attrs[0]
    for a in attrs[1:]:
        for k in ("unit", "currency", "basis"):
            if a[k] != first[k]:
                return f"{k}가 다르다: {first[k]} / {a[k]}"
        if not same_period(first["period"], a["period"], op):
            return f"기간이 다르다: {first['period']} / {a['period']}"
    scale = min(Decimal(a["scale"]) for a in attrs)
    vals = [Decimal(value_of(c)) * Decimal(a["scale"]) / scale for c, a in zip(cs, attrs)]
    periods = {a["period"] for a in attrs}
    return Aligned(vals, scale, first["unit"], first["currency"], first["basis"],
                   first["period"] if len(periods) == 1 else None)


__all__ = ["ATTRS", "Aligned", "Found", "align", "base_value", "check_num", "find_attrs", "mark_at", "same_period",
           "time_token", "unit_allowed", "usable", "value_of"]
