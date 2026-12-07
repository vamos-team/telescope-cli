"""탐색 기록에서 읽음 여부, 범위 문장, 최소 탐색 조건(02의 "도구 호출 기록")을 만든다.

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


def empty_corpus(rev: Any) -> bool:
    """문서 0건인 묶음의 `corpus_rev`인가(`0-…`)."""
    return isinstance(rev, str) and rev.startswith("0-")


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
    text = (f"문서 {docs}건에서 {q_text}로 찾았다. 결과 {hits}건의 구역 {len(results)}개 가운데 {len(read)}개를 읽었고 "
            f"{len(results) - len(read)}개는 읽지 않았다. 출처 {', '.join(sources) or '전체'}. 기간 {period}.")
    if any(c.get("purpose") == "counter" for c in records):
        conns = counter_connectors(records)
        if len(conns) < 2:
            text += f" 반증 탐색에 쓴 연결 장치는 {len(conns)}개다."
    return text


def counter_connectors(records: Iterable[dict[str, Any]]) -> set[str]:
    """반증 탐색이 닿은 연결 장치: 결과 문서 식별자의 앞머리(02의 문서 식별자)와 `find_source`의 연결 장치."""
    out: set[str] = set()
    for c in records:
        if c.get("purpose") != "counter":
            continue
        if c.get("action") == "find_source" and (c.get("args") or {}).get("connector"):
            out.add(c["args"]["connector"])
        for r in c.get("results") or []:
            if isinstance(r, str) and "-" in r:
                out.add(r.split("-", 1)[0])
    return out


def scope_text(ws: Workspace, calls: Iterable[str | dict[str, Any]], *,
               all_calls: list[dict[str, Any]] | None = None, min_read_hits: int | None = None) -> str:
    """호출 기록(번호 또는 줄)에서 범위 문장을 만든다. 추정과 제안의 `counter.scope_text`도 이 함수로 만든다."""
    all_calls = all_calls if all_calls is not None else load_calls(ws)
    by_id = {c["call_id"]: c for c in all_calls if isinstance(c.get("call_id"), str)}
    records = [by_id.get(c) if isinstance(c, str) else c for c in calls]
    records = [r for r in records if r]
    n = min_read_hits if min_read_hits is not None else ws.settings.absence.min_read_hits
    return scope_text_from(records, all_calls, n)


# ---------------------------------------------------------------- 최소 탐색 조건(T10)


def node_info(ws: Workspace, node: Any, at: str | None = None) -> dict[str, Any]:
    """마디(아젠다의 Node 또는 번호)에서 조건에 쓰는 것만 꺼낸다. `ledger`는 `agenda`를 불러오지 않으므로 번호면
    `agenda.jsonl`에서 그 시각까지의 마지막 줄을 읽는다."""
    if isinstance(node, str):
        rec: dict[str, Any] = {}
        for r in jsonl.read(ws.agenda_file):
            if r.get("node_id") == node and (at is None or (r.get("at") or "") <= at):
                rec = r
        tgt = rec.get("target") or {}
        return {"node_id": node, "question": rec.get("question") or "", "label": rec.get("label") or "internal",
                "entities": list(tgt.get("entities") or []), "sources": list((rec.get("scope") or {}).get("sources") or []),
                "kind": rec.get("kind"), "scope": rec.get("scope") or {}}
    return {"node_id": node.node_id, "question": node.question, "label": node.label,
            "entities": list(node.target.entities), "sources": list(node.scope.sources or []),
            "kind": getattr(node.kind, "value", node.kind), "scope": node.scope.model_dump(mode="json")}


def baseline_queries(ws: Workspace, node: Any, hints: Iterable[str] = (), hints_label: str = "public",
                     limit: int = 5) -> list[tuple[str, str]]:
    """코드가 만든 기준 검색어와 그 표시: 마디 질문의 명사(마디의 `label`), 대상 개체의 이름(개체의 `label`)과
    별칭(별칭의 `label`), 지식 묶음의 `section_hints`(넘겨받은 표시)."""
    from ..notes import store as notes_store
    from ..search.tokenize import nouns
    info = node_info(ws, node)
    out: list[tuple[str, str]] = [(q, info["label"]) for q in nouns(info["question"])[:3]]
    aliases = sorted(notes_store.load_aliases(ws).items())
    for eid in info["entities"]:
        e = notes_store.get_entity(ws, eid)
        if e is None:
            continue
        out.append((e["name"], e["label"]))
        out.extend((a, v["label"]) for a, v in aliases if v.get("entity_id") == eid)
    hints = list(hints)
    if not hints:
        hints, hints_label = _pack_hints(ws, info["question"])
    out.extend((h, hints_label) for h in hints)
    seen: dict[str, str] = {}
    for q, lab in out:
        q = q.strip()
        if q and q not in seen:
            seen[q] = lab
    return list(seen.items())[:limit]


def _pack_hints(ws: Workspace, question: str | None) -> tuple[list[str], str]:
    """지식 묶음 자리의 `section_hints`(마디 질문이 자리의 질문과 같을 때, T12). 묶음이 없으면 빈 목록."""
    from .. import packs
    pk = packs.try_load(ws)
    if not pk:
        return [], "public"
    return packs.hints_for(pk, type("N", (), {"question": question})())


def _pack_absence(ws: Workspace) -> tuple[int, int]:
    """`[absence]`와 지식 묶음 값 가운데 큰 쪽(묶음은 조건을 엄격하게만 바꾼다, T12)."""
    import warnings
    from .. import packs
    pk = packs.try_load(ws)
    if not pk:
        return ws.settings.absence.min_queries, ws.settings.absence.min_read_hits
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        a, _ = packs.absence_conditions(ws, pk)
    return a.min_queries, a.min_read_hits


def _queries(call: dict[str, Any]) -> list[str]:
    qs = (call.get("args") or {}).get("queries") or [h.get("query") for h in call.get("hits") or []]
    return [q for q in qs if isinstance(q, str) and q.strip()]


def query_key(q: str) -> frozenset[str]:
    """서로 다른 검색어로 세는 열쇠: 명사 집합. 명사가 없으면 공백을 뺀 글."""
    from ..search.tokenize import nouns
    ns = frozenset(nouns(q))
    return ns or frozenset({"".join(q.split())})


def find_calls(calls: Iterable[dict[str, Any]], node_id: str) -> list[dict[str, Any]]:
    return [c for c in calls if c.get("node_id") == node_id and c.get("action") == "search"
            and c.get("purpose", "find") in ("find", None) and c.get("ok")]


def check(ws: Workspace, node: Any, calls: list[dict[str, Any]], *, min_queries: int | None = None,
          min_read_hits: int | None = None, hints: Iterable[str] = ()) -> list[str]:
    """02의 최소 탐색 조건 넷을 `purpose: find`인 탐색으로만 본다. 모자란 것의 목록(비면 통과)."""
    info = node_info(ws, node)
    pmq, pmr = _pack_absence(ws)
    mq = min_queries if min_queries is not None else pmq
    mr = min_read_hits if min_read_hits is not None else pmr
    finds = find_calls(calls, info["node_id"])
    missing: list[str] = []
    keys = {query_key(q) for c in finds for q in _queries(c)}
    if len(keys) < mq:
        missing.append(f"검색어: 서로 다른 검색어 {len(keys)}개, {mq}개가 필요하다")
    sources = info["sources"]
    if sources:
        unrestricted = any(not ((c.get("args") or {}).get("scope") or {}).get("sources") for c in finds)
        covered = {s for c in finds for s in (((c.get("args") or {}).get("scope") or {}).get("sources") or [])}
        lack = [s for s in sources if not unrestricted and s not in covered]
        if lack:
            missing.append(f"출처: {', '.join(lack)}에서 찾지 않았다")
    elif not finds:
        missing.append("출처: 탐색이 한 번도 없다")
    done = read_targets(calls, info["node_id"])
    unread = []
    for c in finds:
        for t in _top(c, mr):
            if t not in done and t not in unread:
                unread.append(t)
    if unread:
        missing.append(f"읽기: 상위 구역 {len(unread)}개를 읽지 않았다({', '.join(unread)})")
    base = {query_key(q) for q, _ in baseline_queries(ws, node, hints)}
    if base and not (base & keys):
        missing.append("기준 검색어: 마디 질문의 명사나 대상 이름이 든 탐색이 없다")
    return missing


def unread_sections(ws: Workspace, node: Any, calls: list[dict[str, Any]], min_read_hits: int | None = None) -> list[str]:
    info = node_info(ws, node)
    mr = min_read_hits if min_read_hits is not None else ws.settings.absence.min_read_hits
    done = read_targets(calls, info["node_id"])
    return list(dict.fromkeys(t for c in find_calls(calls, info["node_id"]) for t in _top(c, mr) if t not in done))


__all__ = ["baseline_queries", "check", "counter_connectors", "empty_corpus", "find_calls", "load_calls", "node_info", "query_key", "read_ok",
           "read_targets", "reads_done", "scope_text", "scope_text_from", "unread_sections"]
