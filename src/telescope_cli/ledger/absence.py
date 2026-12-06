"""탐색 기록에서 읽음 여부와 범위 문장을 만든다(02의 "도구 호출 기록"). 최소 탐색 조건의 검사는 T10이다.

모델과 네트워크를 쓰지 않는다. 범위 문장은 고정된 틀로 쓰고 "없다"는 말을 쓰지 않는다. 같은 호출 목록에서는
항상 같은 글이 나온다. 읽은 구역은 결과가 있던 탐색마다 상위 `min_read_hits`개 가운데 성공한 읽기만 센다
(뒤에 다른 구역을 더 읽어도 글이 바뀌지 않게).
"""

from __future__ import annotations

from typing import Any, Iterable

from .. import jsonl
from ..workspace import Workspace


def load_calls(ws: Workspace) -> list[dict[str, Any]]:
    return [c for c in jsonl.read(ws.calls_file) if isinstance(c.get("call_id"), str)]


def read_ok(call: dict[str, Any]) -> bool:
    """읽은 것으로 세는 읽기: 성공했고 뒤따른 걸음이 실패하지 않았고 `redo`가 비었다."""
    if call.get("action") != "read" or not call.get("ok"):
        return False
    if call.get("follow") == "failed":
        return False
    return not ((call.get("read") or {}).get("redo"))


def read_targets(calls: Iterable[dict[str, Any]], node_id: str | None = None) -> set[str]:
    return {(c.get("args") or {}).get("target") for c in calls
            if read_ok(c) and (node_id is None or c.get("node_id") == node_id)}


def _top(call: dict[str, Any], min_read_hits: int) -> list[str]:
    return [r for r in (call.get("results") or []) if isinstance(r, str)][:min_read_hits]


def reads_done(ws: Workspace, call: dict[str, Any] | str, min_read_hits: int,
               calls: list[dict[str, Any]] | None = None) -> bool:
    """탐색 하나의 상위 `min_read_hits`개 구역을 같은 마디에서 읽었는가. 결과가 없던 탐색은 참이다."""
    calls = calls if calls is not None else load_calls(ws)
    if isinstance(call, str):
        call = next((c for c in calls if c.get("call_id") == call), None) or {}
    top = _top(call, min_read_hits)
    if not top:
        return True
    done = read_targets(calls, call.get("node_id"))
    return all(t in done for t in top)


def _doc_count(rev: Any) -> int:
    try:
        return int(str(rev).split("-", 1)[0])
    except ValueError:
        return 0


def scope_text_from(records: list[dict[str, Any]], all_calls: list[dict[str, Any]], min_read_hits: int) -> str:
    queries: list[str] = []
    results: list[str] = []
    sources: list[str] = []
    periods: list[tuple[str | None, str | None]] = []
    docs = 0
    hits = 0
    read = set()
    for c in records:
        for h in c.get("hits") or []:
            q = h.get("query")
            if isinstance(q, str) and q not in queries:
                queries.append(q)
            hits += int(h.get("count") or 0)
        for r in c.get("results") or []:
            if isinstance(r, str) and r not in results:
                results.append(r)
        sc = (c.get("args") or {}).get("scope") or {}
        for s in sc.get("sources") or []:
            if s not in sources:
                sources.append(s)
        periods.append((sc.get("period_from"), sc.get("period_to")))
        docs = max(docs, _doc_count(c.get("corpus_rev")))
        done = read_targets(all_calls, c.get("node_id"))
        read.update(t for t in _top(c, min_read_hits) if t in done)
    p_from = min((p for p, _ in periods if p), default=None)
    p_to = max((p for _, p in periods if p), default=None)
    period = f"{p_from or '처음'}~{p_to or '기준 시점'}" if (p_from or p_to) else "전체 기간"
    q_text = f"검색어 {len(queries)}개({', '.join(queries)})" if queries else "검색어 0개"
    return (f"문서 {docs}건에서 {q_text}로 찾았다. 결과 {hits}건의 구역 {len(results)}개 가운데 {len(read)}개를 읽었고 "
            f"{len(results) - len(read)}개는 읽지 않았다. 출처 {', '.join(sources) or '전체'}. 기간 {period}.")


def scope_text(ws: Workspace, calls: Iterable[str | dict[str, Any]], *,
               all_calls: list[dict[str, Any]] | None = None, min_read_hits: int | None = None) -> str:
    """호출 기록(번호 또는 줄)에서 범위 문장을 만든다. 추정과 제안의 `counter.scope_text`도 이 함수로 만든다."""
    all_calls = all_calls if all_calls is not None else load_calls(ws)
    by_id = {c["call_id"]: c for c in all_calls if isinstance(c.get("call_id"), str)}
    records = [by_id.get(c) if isinstance(c, str) else c for c in calls]
    records = [r for r in records if r]
    n = min_read_hits if min_read_hits is not None else ws.settings.absence.min_read_hits
    return scope_text_from(records, all_calls, n)


__all__ = ["load_calls", "read_ok", "read_targets", "reads_done", "scope_text", "scope_text_from"]
