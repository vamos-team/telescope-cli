"""모델의 글에서 JSON 객체 하나를 찾아 고친다. 값을 지어내지 않는다.

고치는 것은 셋뿐이다: 코드 울타리와 앞뒤 설명 글 걷어 내기, 닫는 괄호 앞의 쉼표 빼기, 글이 끝날 때까지
닫히지 않은 괄호 닫기. 문자열 안에서 끝났거나 키나 값이 비어 끝나면(`"a":`) 고치지 않고 `None`이다.
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE = re.compile(r"```[A-Za-z0-9_-]*[ \t]*\n?(.*?)```", re.S)
MAX_STARTS = 50


def _scan(text: str, start: int) -> tuple[str | None, bool]:
    """`start`의 `{`부터 균형이 맞는 곳까지 자른다. (잘린 글, 끝까지 닫히지 않았는가).

    닫히지 않았으면 끝의 쉼표를 빼고 남은 괄호를 닫은 글을 준다. 고칠 수 없으면 (None, True).
    """
    stack: list[str] = []
    in_str = False
    esc = False
    i = start
    while i < len(text):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                return None, False
            stack.pop()
            if not stack:
                return text[start:i + 1], False
        i += 1
    if in_str or not stack:
        return None, True
    body = text[start:].rstrip()
    body = _strip_trailing_commas(body).rstrip()
    while body.endswith(","):
        body = body[:-1].rstrip()
    if body.endswith(":"):
        return None, True          # 값이 없다. 지어내지 않는다
    return body + "".join(reversed(stack)), True


def _strip_trailing_commas(text: str) -> str:
    """문자열 밖에서 `}`나 `]` 바로 앞(공백만 사이에 둔)의 쉼표를 뺀다."""
    out: list[str] = []
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "}]":
            j = len(out) - 1
            while j >= 0 and out[j] in " \t\r\n":
                j -= 1
            if j >= 0 and out[j] == ",":
                del out[j]
        out.append(ch)
    return "".join(out)


def _try(candidate: str) -> dict[str, Any] | None:
    for text in (candidate, _strip_trailing_commas(candidate)):
        try:
            value = json.loads(text)
        except (ValueError, RecursionError):
            continue
        return value if isinstance(value, dict) else None
    return None


def _from(text: str) -> dict[str, Any] | None:
    starts = 0
    pos = text.find("{")
    while pos != -1 and starts < MAX_STARTS:
        starts += 1
        candidate, _ = _scan(text, pos)
        if candidate is not None:
            value = _try(candidate)
            if value is not None:
                return value
        pos = text.find("{", pos + 1)
    return None


def extract_json(text: str | None) -> dict[str, Any] | None:
    """글에서 첫 번째로 읽히는 JSON 객체. 코드 울타리 안을 먼저 본다. 없거나 고칠 수 없으면 None."""
    if not text or not isinstance(text, str):
        return None
    for m in _FENCE.finditer(text):
        found = _from(m.group(1))
        if found is not None:
            return found
    found = _from(text)
    if found is not None:
        return found
    # 닫히지 않은 울타리(```json 뒤에 끝난 글)는 줄 머리의 울타리 표시만 걷고 다시 본다(글 값 안의 ```는 건드리지 않는다)
    return _from(re.sub(r"(?m)^[ \t]*```[A-Za-z0-9_-]*[ \t]*$", "", text))


__all__ = ["extract_json"]
