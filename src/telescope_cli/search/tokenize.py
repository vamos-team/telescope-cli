"""kiwipiepy 명사 추출(03의 A4). 대체 검색어, 문장의 명사 토큰 번호, 보고 문장의 이름 검사에만 쓴다.

문장 나누기에는 쓰지 않는다. 분석기는 처음 쓸 때 한 번만 올린다. 붙어 있는 명사 조각(`A`+`사`, `매출`+`처`)은
하나의 토큰으로 잇는다. 한 글자 낱말은 뺀다. 나온 순서를 지킨다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: 토큰을 이루는 품사. NNB(의존 명사)와 XSN(명사 파생 접미사)은 앞 조각에 붙을 때만 쓴다.
_HEAD = frozenset({"NNG", "NNP", "NR", "SL", "SN", "SH"})
_TAIL = _HEAD | {"NNB", "XSN"}
#: 고유명사로 볼 조각(보고 문장 규칙 3). 순수한 숫자는 고유명사가 아니다.
_PROPER = frozenset({"NNP", "SL", "SH"})

_KIWI: Any = None


def _kiwi() -> Any:
    global _KIWI
    if _KIWI is None:
        from kiwipiepy import Kiwi
        _KIWI = Kiwi()
    return _KIWI


@dataclass(frozen=True)
class Token:
    form: str
    start: int          # 원문의 글자 위치
    end: int
    proper: bool


def tokens(text: str) -> list[Token]:
    """명사 토큰(이은 것)과 원문의 글자 위치. 한 글자 토큰은 뺀다. 글자는 원문에서 자른다."""
    if not text or not text.strip():
        return []
    out: list[Token] = []
    cur: list[Any] = []

    def flush() -> None:
        if not cur:
            return
        start = cur[0].start
        end = cur[-1].start + cur[-1].len
        form = text[start:end]
        if len(form.strip()) >= 2:
            out.append(Token(form, start, end, any(t.tag in _PROPER for t in cur)))
        cur.clear()

    for t in _kiwi().tokenize(text):
        tag = str(t.tag).split("-")[0]
        if cur and tag in _TAIL and t.start == cur[-1].start + cur[-1].len:
            cur.append(t)
            continue
        flush()
        if tag in _HEAD:
            cur.append(t)
    flush()
    return out


def nouns(text: str) -> list[str]:
    """명사와 영문·숫자 토큰. 같은 글자는 한 번만, 나온 순서대로."""
    return list(dict.fromkeys(t.form for t in tokens(text)))


def proper_nouns(text: str) -> list[str]:
    """고유명사로 볼 토큰(고유명사, 영문, 한자 조각이 든 것). 숫자만인 토큰은 뺀다."""
    return list(dict.fromkeys(t.form for t in tokens(text) if t.proper and not t.form.replace(",", "").isdigit()))


__all__ = ["Token", "nouns", "proper_nouns", "tokens"]
