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


# ---------------------------------------------------------------- 어휘(T09)
#
# 표기 → 값의 상수 표. 산업이나 계정 이름에 묶인 낱말은 넣지 않는다.
# `find_marks(text)`는 글에서 표기를 찾아 (속성, 값, start, end)의 목록을 낸다. 속성은 `unit`, `scale`,
# `currency`, `basis`, `restated`, `period`다. 단위 표기 하나는 `unit`과 `scale`(배수 낱말이 없으면 1)을 함께 내고,
# 금액이면 `currency`도 낸다. 당기·전기 표기는 `period`의 값으로 `CURRENT`, `PRIOR`를 낸다(문서의 기간으로 푸는 것은
# `ledger.quantity`다).

CURRENT = "@current"
PRIOR = "@prior"

#: 배수 낱말 → 배수.
SCALE_WORDS: dict[str, str] = {
    "천": "1000", "만": "10000", "십만": "100000", "백만": "1000000", "천만": "10000000",
    "억": "100000000", "십억": "1000000000", "백억": "10000000000", "천억": "100000000000", "조": "1000000000000",
    "thousand": "1000", "thousands": "1000", "million": "1000000", "millions": "1000000",
    "billion": "1000000000", "billions": "1000000000", "trillion": "1000000000000",
}
#: 금액 단위 낱말 → (표기 단위, 통화 코드).
MONEY_WORDS: dict[str, tuple[str, str]] = {
    "원": ("원", "KRW"), "달러": ("달러", "USD"), "엔": ("엔", "JPY"), "위안": ("위안", "CNY"), "유로": ("유로", "EUR"),
    "KRW": ("원", "KRW"), "USD": ("달러", "USD"), "JPY": ("엔", "JPY"), "CNY": ("위안", "CNY"), "EUR": ("유로", "EUR"),
    "won": ("원", "KRW"),
}
#: 금액이 아닌 단위 낱말 → 표기 단위.
PLAIN_UNITS: dict[str, str] = {"%": "%", "퍼센트": "%", "주": "주", "명": "명", "배": "배", "건": "건", "개": "개"}
#: 연결·별도 표기.
BASIS_WORDS: dict[str, str] = {"연결": "consolidated", "별도": "separate", "consolidated": "consolidated",
                               "separate": "separate"}
#: 재작성 표기.
RESTATED_WORDS = ("수정 재작성", "재작성", "restated")

_KO_SCALES = "|".join(sorted((k for k in SCALE_WORDS if not k.isascii()), key=len, reverse=True))
_KO_UNITS = "|".join(sorted([*(k for k in MONEY_WORDS if not k.isascii()), "퍼센트", "주", "명", "배", "건", "개"],
                            key=len, reverse=True))
_UNIT_KO_RE = re.compile(rf"(?P<scale>{_KO_SCALES})?\s?(?P<unit>{_KO_UNITS})|(?P<pct>%)")
#: 수 바로 뒤가 아닌 단위 낱말은 조사 하나, `이다`, `으로` 뒤에 한글이 없을 때만 단위로 읽는다.
_UNIT_TAIL_RE = re.compile(r"(?:[은는이가의에도로과와을를]|이다|으로)?(?![가-힣])")
#: 수 바로 뒤의 단위 낱말이라도 이 글자가 이어지면 다른 낱말이다(`3개월`, `5주년`). 미정: 어휘 목록
_UNIT_NOT_BEFORE: dict[str, str] = {"주": "년간차일말", "개": "월국사소년"}
_EN_SCALES = "|".join(sorted((k for k in SCALE_WORDS if k.isascii()), key=len, reverse=True))
_UNIT_EN_RE = re.compile(rf"(?<![A-Za-z])(?P<unit2>KRW|USD|JPY|CNY|EUR)\s+(?P<scale2>{_EN_SCALES})(?![A-Za-z])"
                         rf"|(?<![A-Za-z])(?:(?P<scale>{_EN_SCALES})\s+(?:of\s+)?)?(?P<unit>KRW|USD|JPY|CNY|EUR|won)(?![A-Za-z])", re.I)
_UNIT_CLAUSE_RE = re.compile(r"단위\s*[:：]?\s*$")
_PARTICLE = r"(?=[은는이가의에도]?(?![가-힣]))"
_BASIS_RE = re.compile(r"(?P<w>연결|별도)(?=재무|기준|[은는이가의에도]?(?![가-힣]))|(?<![A-Za-z])(?P<e>[Cc]onsolidated|[Ss]eparate)(?![A-Za-z])")
_RESTATED_RE = re.compile(r"수정\s?재작성|재작성|(?i:restated)")
_D = r"(?P<{n}y>\d{{4}})\s*[.\-/년]\s*(?P<{n}m>\d{{1,2}})\s*[.\-/월]\s*(?P<{n}d>\d{{1,2}})\s*일?"
_PERIOD_RE = re.compile(
    "|".join([
        r"(?P<range>" + _D.format(n="a") + r"\s*[~∼–\-]\s*" + _D.format(n="b") + ")",
        r"(?P<date>" + _D.format(n="c") + ")",
        r"(?P<q1>(?P<q1y>\d{4})\s*년?\s*(?P<q1n>[1-4])\s*분기)",
        r"(?P<q2>(?P<q2y>\d{4})\s*[Qq](?P<q2n>[1-4]))",
        r"(?P<q3>(?<![\d])(?P<q3n>[1-4])\s*[Qq]\s*(?P<q3y>\d{4}))",
        r"(?P<h1>(?P<h1y>\d{4})\s*년?\s*(?P<h1n>상|하)반기)",
        r"(?P<h2>(?P<h2y>\d{4})\s*[Hh](?P<h2n>[12]))",
        r"(?P<fy>(?:FY|fy)\s*(?P<fyy>\d{4}))",
        r"(?P<yr>(?P<yry>\d{4})\s*년(?:도)?(?!\s*\d))",
        r"(?P<cur>당(?:기|분기|반기)(?:말)?)" + _PARTICLE,
        r"(?P<pri>전(?:기|분기|반기)(?:말)?)" + _PARTICLE,
    ])
)
_BARE_YEAR = re.compile(r"\s*(?P<y>(?:19|20)\d{2})\s*")
_HANGUL = re.compile(r"[가-힣]")


def _after_digit(text: str, start: int, lead_digit: bool) -> bool:
    """`start` 바로 앞(공백 하나는 건너뛴다)이 수인가. `lead_digit`이면 글의 맨 앞을 수 바로 뒤로 본다."""
    i = start - 1
    if i >= 0 and text[i] == " ":
        i -= 1
    if i < 0:
        return lead_digit
    return text[i].isdigit()


def _unit_allowed(text: str, start: int, unit: str, has_scale: bool, lead_digit: bool = False) -> bool:
    """단위 낱말이 낱말의 일부가 아닌가. `임원`, `원가`, `주1)` 같은 글을 단위로 읽지 않는다."""
    prev = text[start - 1] if start > 0 else ""
    if not prev and lead_digit:
        return True
    if _UNIT_CLAUSE_RE.search(text[:start]):
        return True
    if prev and (prev.isdigit() or prev in "(:：/,"):
        return True
    if has_scale:
        return not prev or not _HANGUL.match(prev)
    return False


def _period_of(m: re.Match) -> str | None:
    g = m.groupdict()
    try:
        if g.get("range"):
            a = f"{int(g['ay']):04d}-{int(g['am']):02d}-{int(g['ad']):02d}"
            b = f"{int(g['by']):04d}-{int(g['bm']):02d}-{int(g['bd']):02d}"
            out = f"{a}/{b}"
        elif g.get("date"):
            out = f"{int(g['cy']):04d}-{int(g['cm']):02d}-{int(g['cd']):02d}"
        elif g.get("q1"):
            out = f"{g['q1y']}Q{g['q1n']}"
        elif g.get("q2"):
            out = f"{g['q2y']}Q{g['q2n']}"
        elif g.get("q3"):
            out = f"{g['q3y']}Q{g['q3n']}"
        elif g.get("h1"):
            out = f"{g['h1y']}H{1 if g['h1n'] == '상' else 2}"
        elif g.get("h2"):
            out = f"{g['h2y']}H{g['h2n']}"
        elif g.get("fy"):
            out = g["fyy"]
        elif g.get("yr"):
            out = g["yry"]
        elif g.get("cur"):
            return CURRENT
        elif g.get("pri"):
            return PRIOR
        else:
            return None
        from .store import check_period
        check_period(out)
        return out
    except Exception:  # noqa: BLE001 - 없는 날짜(2월 30일 등)는 표기로 보지 않는다
        return None


#: 수 바로 뒤에 붙으면 그 수가 연도, 날짜, 기간, 시각, 차례의 수임을 뜻하는 낱말. 이런 수에는 금액이나 다른 단위를
#: 붙이지 않는다(`2027년`, `3분기`, `3년`, `1월`). 긴 것부터 본다. 미정: 어휘 목록
TIME_WORDS = ("개월", "분기", "반기", "주년", "주차", "년도", "회계연도", "년", "월", "일", "시", "분", "초", "차", "회",
              "번째", "위")
_TIME_AFTER_RE = re.compile(r"\s?(?:" + "|".join(sorted(TIME_WORDS, key=len, reverse=True)) + ")")


def time_word_after(after: str) -> str | None:
    """수 토큰 바로 뒤의 글(`after`)이 시간·차례 낱말로 시작하면 그 낱말. 아니면 None.
    `원`, `억원` 같은 단위 낱말로 시작하는 글은 시간 낱말이 아니다(`1일`의 `일`과 `억`을 가르지 않게 단위를 먼저 본다)."""
    m = _TIME_AFTER_RE.match(after or "")
    if not m:
        return None
    return m.group(0).strip()


def find_marks(text: str, lead_digit: bool = False) -> list[tuple[str, str, int, int]]:
    """글 안의 속성 표기. (속성, 값, start, end)의 목록이고 글 안의 위치 순이다.

    수 바로 뒤의 단위 낱말은 뒤에 어떤 한글이 와도 단위다(`억원이고`, `명이며`). `lead_digit`은 글이 수 토큰
    바로 뒤에서 시작할 때 쓴다(글 맨 앞의 단위 낱말을 수 바로 뒤로 본다)."""
    out: list[tuple[str, str, int, int]] = []
    if not text:
        return out
    for m in _UNIT_KO_RE.finditer(text):
        if m.group("pct"):
            out += [("unit", "%", m.start(), m.end()), ("scale", "1", m.start(), m.end())]
            continue
        word, sc = m.group("unit"), m.group("scale")
        start = m.start()
        if not _unit_allowed(text, start, word, sc is not None, lead_digit):
            continue
        nxt = text[m.end():m.end() + 1]
        if _after_digit(text, start, lead_digit):
            if nxt and nxt in _UNIT_NOT_BEFORE.get(word, ""):
                continue
        elif not _UNIT_TAIL_RE.match(text, m.end()):
            continue
        scale = SCALE_WORDS[sc] if sc else "1"
        if word in MONEY_WORDS:
            unit, cur = MONEY_WORDS[word]
            out += [("unit", unit, start, m.end()), ("scale", scale, start, m.end()), ("currency", cur, start, m.end())]
        else:
            out += [("unit", PLAIN_UNITS[word], start, m.end()), ("scale", scale, start, m.end())]
    for m in _UNIT_EN_RE.finditer(text):
        word = m.group("unit") or m.group("unit2")
        sc = (m.group("scale") or m.group("scale2") or "").lower()
        key = word if word in MONEY_WORDS else word.upper()
        unit, cur = MONEY_WORDS.get(key, MONEY_WORDS.get(word.lower(), ("원", "KRW")))
        scale = SCALE_WORDS.get(sc, "1")
        out += [("unit", unit, m.start(), m.end()), ("scale", scale, m.start(), m.end()),
                ("currency", cur, m.start(), m.end())]
    for m in _BASIS_RE.finditer(text):
        w = m.group("w") or m.group("e").lower()
        out.append(("basis", BASIS_WORDS[w], m.start(), m.end()))
    for m in _RESTATED_RE.finditer(text):
        out.append(("restated", "yes", m.start(), m.end()))
    for m in _PERIOD_RE.finditer(text):
        p = _period_of(m)
        if p is not None:
            out.append(("period", p, m.start(), m.end()))
    bare = _BARE_YEAR.fullmatch(text)
    if bare:
        out.append(("period", bare.group("y"), bare.start("y"), bare.end("y")))
    out.sort(key=lambda x: (x[2], x[0]))
    return out
