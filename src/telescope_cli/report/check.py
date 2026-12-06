"""보고 문장 규칙 2와 3(01의 "보고 문장 규칙"). 나머지 규칙은 T07이 더한다.

- 규칙 2: 수치와 날짜는 자리표시(`{C3.value}`, `{C3.period}`)로만 쓴다. 자리표시 밖에 숫자가 남으면 버린다.
- 규칙 3: 개체 이름은 `{E2}`로 쓴다. 자리표시 밖의 고유명사는 허용된 글(가리킨 주장의 인용, `item`, 행 이름과
  머리 칸, 개체 이름) 가운데 있어야 한다.

자리표시의 번호는 그 호출의 번호표에서 푼다. 저장할 때는 `to_real`로 실제 식별자(`{c000030.value}`)로 바꾼다.
"""

from __future__ import annotations

import re
from typing import Iterable

from ..search.tokenize import proper_nouns

PLACEHOLDER_RE = re.compile(r"\{(?P<h>[CE][1-9]\d*)(?:\.(?P<f>[a-z_]+))?\}")
REAL_RE = re.compile(r"\{(?P<h>[ce]\d{6})(?:\.(?P<f>[a-z_]+))?\}")
#: 주장 자리표시가 가리킬 수 있는 필드.
FIELDS = frozenset({"value", "period", "low", "high", "unit", "item", "published_date", "target_time"})
_DIGIT_RE = re.compile(r"\d")


def placeholders(text: str) -> list[tuple[str, str | None]]:
    return [(m.group("h"), m.group("f")) for m in PLACEHOLDER_RE.finditer(text or "")]


def _resolve(handles, h: str) -> str | None:
    if handles is None:
        return None
    return handles.resolve(h)


def check_text(text: str, handles, allowed: Iterable[str] = ()) -> str | None:
    """통과하면 None, 아니면 걸음의 `fail_reason` 이름(`bad_handle`, `bad_text`)."""
    if not isinstance(text, str) or not text.strip():
        return "bad_text"
    for h, f in placeholders(text):
        if _resolve(handles, h) is None:
            return "bad_handle"
        if h.startswith("E") and f is not None:
            return "bad_text"
        if h.startswith("C") and f is not None and f not in FIELDS:
            return "bad_text"
    rest = PLACEHOLDER_RE.sub(" ", text)
    if "{" in rest or "}" in rest:
        return "bad_text"          # 모양이 틀린 자리표시
    if _DIGIT_RE.search(rest):
        return "bad_text"          # 규칙 2
    pool = [a for a in allowed if a]
    for name in proper_nouns(rest):
        if not any(name in a for a in pool):
            return "bad_text"      # 규칙 3
    return None


def allowed_from(claims_by_handle: dict, names: Iterable[str], refs: Iterable[str]) -> list[str]:
    """규칙 3의 허용 글: 가리킨 주장(번호)의 인용과 항목, 묶음의 개체 이름과 별칭."""
    pool: list[str] = []
    for h in refs:
        c = claims_by_handle.get(h)
        if c:
            pool += [c.get("quote") or "", c.get("item") or ""]
    pool += list(names)
    return [p for p in pool if p]


def check_step_text(text: str, handles, extra: dict, refs: Iterable[str] = ()) -> str | None:
    """걸음의 뜻 검사에서 쓰는 규칙 2와 3. `extra`는 걸음이 묶음에 남긴 `claims`(번호 → 주장)와 `names`다."""
    used = [h for h, _ in placeholders(text or "") if h.startswith("C")]
    allowed = allowed_from(extra.get("claims") or {}, extra.get("names") or [], [*refs, *used])
    return check_text(text, handles, allowed)


def to_real(text: str, handles) -> str:
    """자리표시의 번호를 실제 식별자로 바꾼다. `check_text`를 통과한 글에만 부른다."""
    def sub(m: re.Match[str]) -> str:
        real = handles.resolve(m.group("h"))
        if real is None:
            raise ValueError(f"번호표에 없는 자리표시다: {m.group(0)}")
        return "{" + real + (f".{m.group('f')}" if m.group("f") else "") + "}"
    return PLACEHOLDER_RE.sub(sub, text)


__all__ = ["allowed_from", "check_step_text", "FIELDS", "PLACEHOLDER_RE", "REAL_RE", "check_text", "placeholders", "to_real"]
