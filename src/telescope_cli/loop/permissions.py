"""권한 수준과 승인 대기열(02의 `pending.jsonl`).

`fetch`와 `external_query`는 승인하면 `approved`로만 적고, 루프가 다음 걸음 경계에서 실행해 같은 `req_id`로
`done`·`failed`와 `call_id`를 더한 뒤 마디를 다시 연다(`loop.machine.Machine.run_approved`). 거절하면 마디를 다시 열고
그 서명은 다시 내지 않는다(`actions.registry.executed`). `code`는 승인할 때 바로 처리한다.

상태가 바뀌면 같은 `req_id`로 새 줄을 추가한다. 마디를 다시 열 때는 부모 사슬을 다시 판정한다.
"""

from __future__ import annotations

from typing import Any

from .. import jsonl, labels
from ..actions import registry
from ..agenda import close
from ..agenda import store as agenda_store
from ..agenda.schema import Status
from ..workspace import Workspace

LEVELS = registry.LEVELS
KINDS = ("code", "fetch", "external_query", "branch", "question")
STATUSES = ("pending", "approved", "denied", "done", "failed")


def allowed(action_needs: str | None, level: str) -> bool:
    """수준은 `ask` < `collect` < `auto`다. `allow_external`은 수준으로 풀리지 않는다(관문이 따로 본다)."""
    return registry.allowed(action_needs, level)


def enqueue(ws: Workspace, request: dict[str, Any]) -> str:
    """승인 요청 한 줄. `kind`, `detail`, `label`, `node_id`를 받는다. 번호를 돌려준다."""
    kind = request.get("kind")
    if kind not in KINDS:
        raise ValueError(f"모르는 승인 대기 종류다: {kind!r}")
    labels.check(request.get("label") or "")
    same = _same_request(ws, request)
    if same is not None:
        # 같은 받기(연결 장치·종류·식별자)나 같은 나갈 검색어가 이미 대기 중이거나 승인되었으면 새로 올리지 않고
        # 그 요청에 이 마디를 더한다. 실행되면 더한 마디도 다시 연다
        nodes = list((same.get("detail") or {}).get("nodes") or [])
        nid = request.get("node_id")
        if nid and nid != same.get("node_id") and nid not in nodes:
            _set(ws, same, same["status"], detail={**(same.get("detail") or {}), "nodes": [*nodes, nid]},
                 label=labels.merge([same.get("label") or labels.INTERNAL, request["label"]]))
        return same["req_id"]
    rec = {"kind": kind, "detail": dict(request.get("detail") or {}), "label": request["label"],
           "node_id": request.get("node_id"), "call_id": request.get("call_id"),
           "status": request.get("status") or "pending", "run_id": request.get("run_id")}
    return jsonl.append_new(ws.pending_file, "req_id", "pending", rec)


def dedupe_key(req: dict[str, Any]) -> tuple[str, ...] | None:
    """같은 요청으로 볼 열쇠. `fetch`는 (연결 장치, 종류, 식별자), `external_query`는 나갈 인자의 원문."""
    d = req.get("detail") or {}
    if req.get("kind") == "fetch":
        a = d.get("args") or {}
        return ("fetch", a.get("connector") or d.get("connector") or "", a.get("kind") or d.get("kind") or "",
                a.get("ref") or d.get("ref") or "")
    if req.get("kind") == "external_query" and isinstance(d.get("query"), str):
        return ("external_query", d.get("action") or "", d["query"])
    return None


def _same_request(ws: Workspace, request: dict[str, Any]) -> dict[str, Any] | None:
    key = dedupe_key(request)
    if key is None:
        return None
    for r in fold(ws).values():
        if r.get("status") in ("pending", "approved") and dedupe_key(r) == key:
            return r
    return None


def queued_fetch_keys(ws: Workspace) -> set[tuple[str, str, str]]:
    """대기 중이거나 승인되었거나 끝난 받기의 (연결 장치, 종류, 식별자)."""
    out = set()
    for r in fold(ws).values():
        k = dedupe_key(r)
        if k and k[0] == "fetch" and r.get("status") in ("pending", "approved", "done"):
            out.add(k[1:])
    return out


def fold(ws: Workspace) -> dict[str, dict[str, Any]]:
    return jsonl.fold_last(jsonl.read(ws.pending_file), "req_id")


def waiting(ws: Workspace) -> list[dict[str, Any]]:
    return [r for r in fold(ws).values() if r.get("status") == "pending"]


def _set(ws: Workspace, req: dict[str, Any], status: str, **extra: Any) -> dict[str, Any]:
    rec = {k: v for k, v in req.items() if k != "at"}
    rec.update(status=status, **extra)
    return jsonl.append(ws.pending_file, rec)


def _settle_parent(ws: Workspace, node_id: str) -> None:
    """마디 하나가 바뀐 뒤 부모 사슬을 다시 판정한다."""
    tree = agenda_store.load(ws)
    n = tree.get(node_id)
    if n is None or n.parent is None:
        return
    parent = tree.need(n.parent)
    if parent.status in close.CLOSED:
        close.recheck(ws, parent.node_id)
    else:
        close.apply(ws, parent.node_id)


def _reopen(ws: Workspace, node_id: str) -> None:
    node = agenda_store.get(ws, node_id)
    if node is None:
        return
    if node.status != Status.OPEN:
        agenda_store.update(ws, node_id, status=Status.OPEN.value, status_reason=None, closed_by=[])
    close.reopen_ancestors(ws, node_id)


def set_status(ws: Workspace, req_id: str, status: str, **extra: Any) -> dict[str, Any]:
    req = fold(ws).get(req_id)
    if req is None:
        raise ValueError(f"없는 승인 요청이다: {req_id}")
    return _set(ws, req, status, **extra)


def reopen(ws: Workspace, node_id: str) -> None:
    """승인 대기로 보류한 마디를 다시 열고 부모 사슬을 다시 판정한다."""
    _reopen(ws, node_id)
    _settle_parent(ws, node_id)


def _decide_code(ws: Workspace, req: dict[str, Any], approved: bool, pick: int | None, config: Any) -> dict[str, Any]:
    from ..actions import source
    detail = req.get("detail") or {}
    if detail.get("need") == "list":
        if not approved:
            return {"request": _set(ws, req, "denied"), "nodes": [], "lookups": []}
        s = ws.settings
        out = [source.lookup_entity(ws, e, level=s.permission, mode=s.mode, config=config, approved=True)
               for e in detail.get("entities") or []]
        failed = any(o["status"] == "failed" for o in out)
        call = next((c for o in out for c in o.get("call_ids") or []), None)
        return {"request": _set(ws, req, "failed" if failed else "done", call_id=call), "nodes": [], "lookups": out}
    eid = detail.get("entity")
    cands = detail.get("candidates") or []
    if not approved:
        source.reject_all(ws, eid, [(c["key"], c["value"]) for c in cands])
        return {"request": _set(ws, req, "denied"), "nodes": []}
    if pick is None:
        raise ValueError(f"{req['req_id']}는 식별자 후보 고르기다. --pick <순번>으로 고른다(1~{len(cands)})")
    if not 1 <= pick <= len(cands):
        raise ValueError(f"후보 순번은 1~{len(cands)}다: {pick}")
    c = cands[pick - 1]
    ent = source.notes_store.get_entity(ws, eid)
    lab = labels.merge([labels.PUBLIC, ent["label"], labels.for_input(ws.settings.mode)])
    source.confirm(ws, eid, c["key"], c["value"], lab, extra=c.get("extra"))
    return {"request": _set(ws, req, "done", call_id=c.get("call_id")), "nodes": []}


def decide(ws: Workspace, req_id: str, approved: bool, *, pick: int | None = None,
           config: Any = None) -> dict[str, Any]:
    """승인하거나 거절한다. 반영한 마디의 번호와 바뀐 대기 줄을 돌려준다."""
    req = fold(ws).get(req_id)
    if req is None:
        raise ValueError(f"없는 승인 요청이다: {req_id}")
    if req.get("status") != "pending":
        raise ValueError(f"{req_id}는 이미 {req.get('status')}다")
    kind = req["kind"]
    if pick is not None and kind != "code":
        raise ValueError("--pick은 식별자 후보 고르기(code)에만 쓴다")
    if kind == "code":
        return _decide_code(ws, req, approved, pick, config)
    touched: list[str] = []
    if kind in ("fetch", "external_query"):
        node_id = req.get("node_id")
        if approved:
            # 실행은 루프가 다음 걸음 경계에서 한다(마디는 그때 다시 연다)
            return {"request": _set(ws, req, "approved"), "nodes": []}
        rec = _set(ws, req, "denied")
        for nid in [node_id, *((req.get("detail") or {}).get("nodes") or [])]:
            if nid and nid not in touched:
                reopen(ws, nid)
                touched.append(nid)
        return {"request": rec, "nodes": touched}
    if kind == "branch":
        child = (req.get("detail") or {}).get("child")
        parent = req.get("node_id")
        if approved:
            if child:
                agenda_store.update(ws, child, approved=True)
                touched.append(child)
            if parent:
                _reopen(ws, parent)
                touched.append(parent)
        else:
            if child:
                agenda_store.update(ws, child, status=Status.HOLD.value, status_reason="user_drop", closed_by=[])
                touched.append(child)
            if parent:
                _reopen(ws, parent)
                close.apply(ws, parent)
                touched.append(parent)
        rec = _set(ws, req, "approved" if approved else "denied")
    else:
        node_id = req.get("node_id")
        if node_id:
            _reopen(ws, node_id)
            touched.append(node_id)
        # 질문의 답은 사용자가 `tele premise`로 적는다. 거절해도 마디는 다시 연다(질문을 거둔다)
        rec = _set(ws, req, "done" if approved else "denied")
    for t in touched:
        _settle_parent(ws, t)
    return {"request": rec, "nodes": touched}


def approved_runs(ws: Workspace) -> list[dict[str, Any]]:
    """승인되어 실행을 기다리는 `fetch`·`external_query`(번호 순)."""
    return sorted((r for r in fold(ws).values() if r.get("status") == "approved"
                   and r.get("kind") in ("fetch", "external_query")), key=lambda r: r["req_id"])


def skip_on_all(ws: Workspace, req: dict[str, Any]) -> bool:
    """`tele approve --all`이 건너뛸 요청: internal 표시의 `external_query`, local 모드의 모든 `external_query`, `code`."""
    if req.get("kind") == "code":
        return True
    if req.get("kind") == "external_query":
        return req.get("label") == labels.INTERNAL or ws.settings.mode == "local"
    return False


__all__ = ["KINDS", "LEVELS", "allowed", "approved_runs", "decide", "dedupe_key", "enqueue", "fold", "queued_fetch_keys",
           "reopen", "set_status", "skip_on_all", "waiting"]
