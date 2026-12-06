"""정규화 텍스트와 문장 나누기(02의 "sections.jsonl", "units.jsonl").

결정적 규칙만 쓴다. 형태소 분석기와 모델을 쓰지 않는다(A17). 아래 규칙을 바꾸면 NORM_VERSION을 올린다.

규칙(NORM_VERSION 1):
- 정규화: 줄바꿈을 포함한 연속 공백을 공백 하나로 줄이고, 앞뒤 공백을 지운다.
  문단(블록 요소) 사이는 줄바꿈 하나다. 빈 문단은 버린다. 그 밖의 글자는 바꾸지 않는다.
  문자 참조(`&amp;`, `&#44032;`)는 파서(lxml)가 읽으면서 한 번 푼다. 여기서 다시 풀지 않는다.
  두 번 풀면 원문의 `&amp;lt;`가 `<`가 되어 저장된 글자가 원문과 달라진다.
- 문장 경계: 줄바꿈, 그리고 마침 부호(`.`, `!`, `?`) 뒤에 닫는 부호(`)`, `]`, 따옴표 등)가 0개 이상 오고 이어서 공백이 올 때.
  - 숫자 사이의 점(`1.5`, `2026.09`)은 뒤에 공백이 없으므로 경계가 아니다.
  - 목록 번호 뒤의 점은 경계로 삼지 않는다. 점 앞의 낱말(직전 공백 뒤부터)이
    - 문장 단위의 맨 앞이면: 한 글자, 두 자리 이하 숫자, 네 글자 이하 로마 숫자(`가.`, `1.`, `12.`, `II.`, `(1.`).
    - 단위 중간이면: 두 자리 이하 숫자, 네 글자 이하 로마 숫자, 영문 한 글자, 한글 목록 글자(가~하)(`1. 개요 2. 범위`).
      `것.`, `등.`처럼 한 글자 낱말로 끝나는 문장은 자른다.
    - 마침 부호가 둘 이상 이어지면(`끝...`) 목록 번호로 보지 않는다.
  - 점 앞이 네 자리 이하 숫자이고 공백 뒤 다음 글자가 숫자면 자르지 않는다(`2026. 12. 31.` 같은 날짜).
- 단위는 앞뒤 공백을 뺀 범위다. 단위끼리 겹치지 않고 공백이 아닌 글자를 모두 덮는다.
"""

from __future__ import annotations

import re

NORM_VERSION = 1

_WS_RE = re.compile(r"\s+")
_TERMINALS = ".!?"
_CLOSERS = ")]}\"'”’」』》〉"
# 목록 번호: 여는 괄호 0~1개 + 번호
_MARKER_START_RE = re.compile(r"[(\[]?(?:\d{1,2}|[IVXivx]{1,4}|[^\s\d])")
_MARKER_MID_RE = re.compile(r"[(\[]?(?:\d{1,2}|[IVXivx]{1,4}|[A-Za-z]|[가나다라마바사아자차카타파하])")


def normalize_inline(text: str) -> str:
    """문단 하나: 줄바꿈을 포함한 연속 공백을 공백 하나로 줄인다. 문자 참조는 풀지 않는다(파서가 푼다)."""
    return _WS_RE.sub(" ", text).strip()


def join_paragraphs(paragraphs: list[str]) -> str:
    """문단마다 정규화하고 빈 문단을 버린 뒤 줄바꿈 하나로 잇는다."""
    return "\n".join(p for p in (normalize_inline(x) for x in paragraphs) if p)


def normalize(text: str) -> str:
    """줄바꿈을 문단 경계로 보고 정규화한다. `join_paragraphs(text.split("\\n"))`와 같다."""
    return join_paragraphs(text.split("\n"))


def _is_marker(text: str, start: int, dot: int) -> bool:
    """점 앞의 낱말이 목록 번호인가. 단위 맨 앞이면 넓게, 중간이면 좁게 본다."""
    b = dot
    while b > start and not text[b - 1].isspace():
        b -= 1
    word = text[b:dot]
    pattern = _MARKER_START_RE if b == start else _MARKER_MID_RE
    return pattern.fullmatch(word) is not None


def _is_spaced_date(text: str, start: int, dot: int) -> bool:
    """`2026. 12. 31.`처럼 숫자 뒤 점 다음에 공백과 숫자가 이어지는가."""
    b = dot
    while b > start and text[b - 1].isdigit():
        b -= 1
    if not (1 <= dot - b <= 4) or (b > start and not text[b - 1].isspace()):
        return False
    k = dot + 1
    while k < len(text) and text[k] == " ":
        k += 1
    return k > dot + 1 and k < len(text) and text[k].isdigit()


def split_units(text: str) -> list[tuple[int, int]]:
    """문장 단위의 (start, end). 위치는 `text` 안의 글자 수다."""
    out: list[tuple[int, int]] = []
    n = len(text)
    i = 0
    while i < n:
        # 단위의 시작: 공백을 건너뛴다
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        start = i
        end = None
        j = i
        while j < n:
            ch = text[j]
            if ch == "\n":
                end = j
                break
            if ch in _TERMINALS:
                k = j + 1
                while k < n and text[k] in _TERMINALS:
                    k += 1
                single_dot = ch == "." and k == j + 1
                while k < n and text[k] in _CLOSERS:
                    k += 1
                if (k >= n or text[k].isspace()) and not (
                    single_dot and (_is_marker(text, start, j) or _is_spaced_date(text, start, j))
                ):
                    end = k
                    break
                j = k
                continue
            j += 1
        if end is None:
            end = n
        # 앞뒤 공백을 뺀다
        e = end
        while e > start and text[e - 1].isspace():
            e -= 1
        if e > start:
            out.append((start, e))
        i = end
    return out
