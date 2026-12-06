"""문서·구역·표 목록 조회와 `corpus_rev`(02의 "absence"). 모델과 네트워크를 쓰지 않는다."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from ..ingest import shape
from ..workspace import Workspace


def _meta(ws: Workspace, doc_id: str) -> dict[str, Any] | None:
    try:
        return json.loads(ws.meta_file(doc_id).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def list_docs(
    ws: Workspace,
    *,
    doc_ids: Iterable[str] | None = None,
    connectors: Iterable[str] | None = None,
    published_from: str | None = None,
    published_to: str | None = None,
    include_after_as_of: bool = True,
) -> list[dict[str, Any]]:
    """문서 정보 목록(문서 식별자 순). 발행일 구간은 양끝을 포함한다.

    기준 시점 이후 여부는 적재 때 적은 `after_as_of`가 아니라 지금의 `tele.toml` `as_of`로 판정한다.
    """
    wanted = set(doc_ids) if doc_ids is not None else None
    conns = set(connectors) if connectors is not None else None
    as_of = ws.settings.as_of
    out = []
    for doc_id in ws.doc_ids():
        if wanted is not None and doc_id not in wanted:
            continue
        meta = _meta(ws, doc_id)
        if meta is None:
            continue
        if conns is not None and meta.get("connector") not in conns:
            continue
        date = meta.get("published_date") or ""
        if published_from and date < published_from:
            continue
        if published_to and date > published_to:
            continue
        if not include_after_as_of and date > as_of:
            continue
        out.append(meta)
    return out


def list_sections(ws: Workspace, doc_id: str) -> list[dict[str, Any]]:
    return shape.list_sections(ws, doc_id)


def list_tables(ws: Workspace, doc_id: str) -> list[dict[str, Any]]:
    """표 구역마다 구역 정보와 표 정보(행 수, 열 수, 머리행 수)."""
    out = []
    for sec in shape.list_sections(ws, doc_id):
        if sec.get("kind") != "table":
            continue
        tbl = shape.load_table(ws, doc_id, sec["section_id"])
        info = tbl["table"] if tbl else {}
        out.append({
            "section_id": sec["section_id"], "title": sec.get("title"), "path": sec.get("path"),
            "n_rows": info.get("n_rows"), "n_cols": info.get("n_cols"), "header_rows": info.get("header_rows"),
        })
    return out


def corpus_rev(ws: Workspace) -> str:
    """`<문서 수>-<정렬한 문서 식별자를 줄바꿈으로 이은 글의 sha256 앞 8자리>`."""
    docs = sorted(ws.doc_ids())
    digest = hashlib.sha256("\n".join(docs).encode("utf-8")).hexdigest()[:8]
    return f"{len(docs)}-{digest}"
