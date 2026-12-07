"""DART 공시 XML.

실제 태그 구조를 표본으로 확인하기 전에는 자체 형식 XML과 같은 방식으로 처리한다(01의 기본값).
"""

from __future__ import annotations

from . import xml_generic
from .shape import ParsedDoc


def parse(data: bytes) -> ParsedDoc:
    # 미정: U4 — 표본으로 태그 구조를 확인하면 여기 규칙을 채운다.
    return xml_generic.parse(data)
