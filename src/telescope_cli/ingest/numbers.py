"""수치 토큰 파싱(02의 `units.jsonl`의 `numbers`).

이 판은 토큰만 다룬다. 단위, 통화, 기간, 연결 여부의 어휘는 T09에서 더한다.
뜻은 가르지 않는다. 연도와 날짜의 숫자도 토큰이다. 단위 낱말(억, 백만 등)은 `value`에 곱하지 않는다.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from ..jsonl import num_str
from ..ids import next_id

# 수의 몸통: 천 단위 쉼표가 바른 수, 또는 쉼표 없는 수. 소수부는 선택.
_BODY = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
# 글 안의 토큰.
# - 괄호 음수는 안에 천 단위 쉼표가 있을 때만 읽는다. `(1)`, `(주3)` 같은 번호를 음수로 읽지 않기 위해서다.
# - `-`, `−`, `+`는 앞에 글자나 숫자가 없을 때만 부호다(`2026-11-14`의 `-`는 부호가 아니다). `+`는 양수다.
_TEXT_RE = re.compile(
    r"(?<![+\-−△▲])\((?P<paren>\d{1,3}(?:,\d{3})+(?:\.\d+)?)\)"
    r"|(?P<sign>[△▲]\s?|(?<![\w.])[-−+])?(?<![\d,])(?P<body>" + _BODY + r")(?!\d)(?!,\d)"
)
# 칸 하나(또는 토큰 원문 하나) 전체. 뒤의 `%`와 짧은 단위 낱말은 허용하되 곱하지 않는다.
_CELL_RE = re.compile(
    r"(?:(?P<neg>[△▲\-−]\s?)|\+\s?)?(?P<open>\()?\s*(?P<body>" + _BODY + r")\s*(?P<close>\))?"
    r"\s*(?:%|[가-힣A-Za-z]{1,4})?"
)


def _value(body: str, negative: bool) -> str:
    try:
        d = Decimal(body.replace(",", ""))
    except InvalidOperation:  # pragma: no cover - 정규식이 막는다
        raise ValueError(body) from None
    return num_str(-d if negative else d)


def parse_number(raw: str | None) -> str | None:
    """칸이나 토큰의 원문 하나를 십진수 문자열로. 수로 읽히지 않으면 None이다(0으로 채우지 않는다)."""
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    m = _CELL_RE.fullmatch(s)
    if not m:
        return None
    if bool(m.group("open")) != bool(m.group("close")):
        return None
    negative = bool(m.group("neg")) or bool(m.group("open"))
    if m.group("open") and s[0] in "+△▲-−":
        return None  # `-(1,234)`, `+(1,234)`처럼 부호와 괄호가 겹치면 읽지 않는다
    return _value(m.group("body"), negative)


def find_numbers(text: str, offset: int = 0) -> list[dict]:
    """`text`(문장 하나) 안의 수치 토큰. `start`, `end`는 `text[0]`이 `offset`인 좌표(구역 텍스트 기준)다."""
    out: list[dict] = []
    last = None
    for m in _TEXT_RE.finditer(text):
        if m.group("paren"):
            raw = m.group(0)
            value = _value(m.group("paren"), True)
        else:
            raw = m.group(0)
            sign = (m.group("sign") or "").strip()
            value = _value(m.group("body"), sign not in ("", "+"))
        last = next_id("number", last)
        out.append({
            "n": last,
            "raw": raw,
            "value": value,
            "start": offset + m.start(),
            "end": offset + m.end(),
        })
    return out
