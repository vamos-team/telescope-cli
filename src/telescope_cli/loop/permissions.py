"""권한 수준과 승인 대기열(02의 `pending.jsonl`). 이 작업은 `branch`와 `question`을 다룬다(`fetch`, `external_query`는 T08).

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
    rec = {"kind": kind, "detail": dict(request.get("detail") or {}), "label": request["label"],
           "node_id": request.get("node_id"), "call_id": request.get("call_id"),
           "status": request.get("status") or "pending", "run_id": request.get("run_id")}
    return jsonl.append_new(ws.pending_file, "req_id", "pending", rec)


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


def decide(ws: Workspace, req_id: str, approved: bool) -> dict[str, Any]:
    """승인하거나 거절한다. 반영한 마디의 번호와 바뀐 대기 줄을 돌려준다."""
    req = fold(ws).get(req_id)
    if req is None:
        raise ValueError(f"없는 승인 요청이다: {req_id}")
    if req.get("status") != "pending":
        raise ValueError(f"{req_id}는 이미 {req.get('status')}다")
    kind = req["kind"]
    if kind not in ("branch", "question"):
        raise ValueError(f"{kind} 요청의 승인은 아직 없다(T08)")
    touched: list[str] = []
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


__all__ = ["KINDS", "LEVELS", "allowed", "decide", "enqueue", "fold", "waiting"]
