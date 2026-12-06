"""공개·내부 표시와 물려받기 규칙. 순수 함수만 둔다."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

Label = Literal["public", "internal"]

PUBLIC: Label = "public"
INTERNAL: Label = "internal"
LABELS: tuple[Label, ...] = (PUBLIC, INTERNAL)

#: NOTES.md는 전송 모드와 관계없이 내부다.
NOTES: Label = INTERNAL


def check(label: str) -> Label:
    if label not in LABELS:
        raise ValueError(f"표시는 public 또는 internal이어야 한다: {label!r}")
    return label  # type: ignore[return-value]


def merge(labels: Iterable[str]) -> Label:
    """하나라도 internal이면 internal. 표시 없는 것을 public으로 보지 않는다."""
    items = [check(x) for x in labels]
    if not items:
        raise ValueError("합칠 표시가 없다. 표시 없는 것은 public으로 보지 않는다")
    return INTERNAL if INTERNAL in items else PUBLIC


def for_input(mode: str) -> Label:
    """사용자가 입력한 글의 표시. 입력한 때의 전송 모드가 정한다."""
    if mode == "external":
        return PUBLIC
    if mode == "local":
        return INTERNAL
    raise ValueError(f"전송 모드는 external 또는 local이어야 한다: {mode!r}")
