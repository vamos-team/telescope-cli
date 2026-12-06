"""충돌, 변화, 기준 다름, 대체의 구분(02의 "표시의 전파", marks의 `link`).

T08은 자리만 만든다. 새 문서가 적재될 때 `compare_new_doc`을 부르는 길을 먼저 깔고, 내용은 T10에서 채운다.
"""

from __future__ import annotations

from typing import Any

from ..workspace import Workspace


def compare_new_doc(ws: Workspace, doc_id: str) -> list[dict[str, Any]]:
    """새로 적재한 문서와 기존 장부를 견준 알림 목록. T10 전에는 빈 목록이다."""
    del ws, doc_id
    return []


__all__ = ["compare_new_doc"]
