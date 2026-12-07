"""장부에 쓰는 길(01의 "모듈 의존 방향"의 "장부에 쓰는 길").

`claims.jsonl`과 `rejected.jsonl`에 쓰는 코드는 이 파일의 `append`와 `reject_item`뿐이다. `marks.jsonl`에는
`add_mark`가 쓴다. 줄을 고치거나 지우는 함수는 없다.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

from .. import jsonl
from ..workspace import Workspace
from . import conflict, deps, verify
from .schema import (
    read_claims,
    read_marks,
    ENTITY_ID_RE,
    NODE_ID_RE,
    ClaimKind,
    Ctx,
    LedgerView,
    MarkBy,
    MarkKind,
    MarkState,
    RejectReason,
    Rejection,
    Relation,
    ReviewReason,
    Mark,
    UNVERIFIED_KINDS,
    fold_marks,
    is_claim_id,
    parse_claim,
    parse_request,
)


@dataclass
class Appended:
    claim: dict[str, Any]
    review_marked: list[str]
    recomputed: list[tuple[str, str | None]] = None  # type: ignore[assignment]
    links: list[tuple[str, str]] = None  # type: ignore[assignment]   # 코드가 적은 연결((relation, 상대))

    @property
    def ok(self) -> bool:
        return True

    @property
    def claim_id(self) -> str:
        return self.claim["claim_id"]


@dataclass
class Rejected:
    reason: str
    detail: str
    record: dict[str, Any]

    @property
    def ok(self) -> bool:
        return False


@contextmanager
def _ledger_lock(ws: Workspace) -> Iterator[None]:
    """장부의 쓰기(주장, 탈락, 표시)를 하나씩 한다. 확인과 쓰기 사이에 다른 쓰기가 끼지 않는다.

    같은 스레드는 다시 들어가도 된다(`append` 안에서 `on_supersede`가 `add_mark`를 부른다).
    줄의 시각은 잠금 안에서 찍으므로 시각의 앞뒤가 쓴 순서다(`LedgerView.prefix`가 기댄다).
    """
    with jsonl.dir_lock(ws.ledger_dir / ".ledger.lock"):
        yield


def _ctx(ctx: Ctx | dict[str, Any] | None) -> Ctx:
    if ctx is None:
        return Ctx()
    if isinstance(ctx, Ctx):
        return ctx
    return Ctx.model_validate(ctx)


def _rejection(request: dict[str, Any], reason: str, detail: str, ctx: Ctx) -> dict[str, Any]:
    return Rejection(
        request=request, reason=RejectReason(reason), detail=detail, node_id=ctx.node_id, run_id=ctx.run_id,
        step_id=ctx.step_id, model=ctx.model, prompt_hash=ctx.prompt_hash,
    ).model_dump(mode="json", exclude={"at"})


def append(ws: Workspace, request: Any, ctx: Ctx | dict[str, Any] | None = None) -> Appended | Rejected:
    """요청을 확인하고, 통과하면 `claims.jsonl`에, 아니면 `rejected.jsonl`에 한 줄을 쓴다.

    모양이 틀린 요청은 ValueError, 확인이 아직 없는 종류(대응, 부재)는 NotImplementedError이고 어느 파일에도
    쓰지 않는다.
    """
    req = parse_request(request)
    ctx = _ctx(ctx)
    if req.kind in UNVERIFIED_KINDS:
        raise NotImplementedError(f"{req.kind} 주장의 확인은 아직 없다(대응·부재는 T10)")
    req_dict = req.model_dump(mode="json", exclude_none=True, exclude={"expect_value", "as_size"} if req.kind == "calc" else None)
    with _ledger_lock(ws):
        refs = verify.load_refs(ws)
        result = verify.check(ws, req, ctx, refs)
        if isinstance(result, verify.Failed):
            rec = jsonl.append(ws.rejected_file, _rejection(req_dict, result.reason, result.detail, ctx))
            return Rejected(reason=str(result.reason), detail=result.detail, record=rec)

        if result.kind == ClaimKind.FACT and req.supersedes is None:
            # 정정 자료의 같은 항목은 이전 사실을 대체한다(T10 요구 17). 요청이 이미 가진 supersedes는 덮지 않는다
            old = conflict.find_amended(ws, result.fields, result.meta, refs.view)
            if old is not None:
                result.fields["supersedes"] = old
        flags = deps.fill(ws, result, ctx, refs.view, refs.calls)
        f = result.fields
        record: dict[str, Any] = {
            "claim_id": "c000001",   # 자리. append_new가 잠금 안에서 다음 번호로 바꾼다
            "kind": str(result.kind), "node_id": ctx.node_id, "subject": f.get("subject"), "item": f.get("item"),
            "period": f.get("period"), "published_date": flags.published_date, "label": flags.label,
            "assumed": flags.assumed, "deps": flags.deps, "supersedes": f.get("supersedes"),
            "call_id": ctx.call_id, "run_id": ctx.run_id, "step_id": ctx.step_id, "model": ctx.model,
            "prompt_hash": ctx.prompt_hash,
        }
        record.update({k: v for k, v in f.items() if k not in ("subject", "item", "period", "supersedes")})
        record = parse_claim(record).model_dump(mode="json", exclude={"at"})
        record.pop("claim_id")
        new_id = jsonl.append_new(ws.claims_file, "claim_id", "claim", record)
        stored = get(ws, new_id)
        old = f.get("supersedes")
        marked = deps.on_supersede(ws, old, new_id) if old else []
        # 대체된 주장을 입력으로 쓰던 계산을 다시 돌린다(T09 요구 19)
        redone = deps.recompute(ws, old) if old else []
        links: list[tuple[str, str]] = []
        if stored.get("kind") == ClaimKind.FACT:
            links = conflict.on_new_fact(ws, stored)
        elif stored.get("kind") == ClaimKind.ABSENCE:
            links = conflict.on_new_absence(ws, stored)
    return Appended(claim=stored, review_marked=marked, recomputed=redone, links=links)


def reject_item(ws: Workspace, item: Any, reason: str, ctx: Ctx | dict[str, Any] | None = None,
                detail: str = "") -> dict[str, Any]:
    """주장 요청이 되지 못한 걸음의 탈락 항목(T05의 `dropped`)을 `rejected.jsonl`에 쓴다."""
    ctx = _ctx(ctx)
    request = item if isinstance(item, dict) else {"item": item}
    rec = _rejection(request, reason, detail, ctx)
    with _ledger_lock(ws):
        return jsonl.append(ws.rejected_file, rec)


# ---------------------------------------------------------------- 읽기


def load(ws: Workspace) -> list[dict[str, Any]]:
    """모양을 통과한 주장 줄. 모양이 틀린 줄은 건너뛰고 `tele verify`가 짚는다."""
    return read_claims(ws.claims_file)


def view(ws: Workspace) -> LedgerView:
    return LedgerView(load(ws), read_marks(ws.marks_file))


def get(ws: Workspace, claim_id: str) -> dict[str, Any] | None:
    for c in load(ws):
        if c.get("claim_id") == claim_id:
            return c
    return None


def current(ws: Workspace) -> list[dict[str, Any]]:
    return LedgerView(load(ws)).current()


def is_current(ws: Workspace, claim_id: str) -> bool:
    return LedgerView(load(ws)).is_current(claim_id)


def by_node(ws: Workspace, node_id: str, *, current_only: bool = True) -> list[dict[str, Any]]:
    v = LedgerView(load(ws))
    rows = v.current() if current_only else v.claims
    return [c for c in rows if c.get("node_id") == node_id]


def rejected(ws: Workspace) -> list[dict[str, Any]]:
    return jsonl.read(ws.rejected_file)


# ---------------------------------------------------------------- 표시 줄


_REVIEW = (MarkKind.REVIEW_NEEDED, MarkKind.REVIEWED)
_JUDGMENT = (MarkKind.ACCEPTED, MarkKind.REJECTED)
_WATCH = (MarkKind.WATCH, MarkKind.UNWATCH)
#: 사용자 판단을 받는 종류. 부재는 `not_separable`만 받는다(`judgeable`).
JUDGEABLE = (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL, ClaimKind.ABSENCE)


def judgeable(claim: dict[str, Any]) -> bool:
    if claim.get("kind") == ClaimKind.ABSENCE:
        return claim.get("type") == "not_separable"
    return claim.get("kind") in JUDGEABLE


def add_mark(
    ws: Workspace,
    target: str,
    mark: str,
    *,
    by: str,
    reason: str | None = None,
    cause: str | None = None,
    link_to: str | None = None,
    relation: str | None = None,
) -> dict[str, Any]:
    """`marks.jsonl`에 한 줄을 쓴다. 대상과 값이 맞지 않으면 ValueError이고 쓰지 않는다."""
    with _ledger_lock(ws):
        return _add_mark(ws, target, MarkKind(mark), MarkBy(by), reason, cause, link_to, relation)


def _add_mark(ws: Workspace, target: str, mark: MarkKind, by: MarkBy, reason: str | None, cause: str | None,
              link_to: str | None, relation: str | None) -> dict[str, Any]:
    claims = LedgerView(load(ws))

    def need_claim(cid: str | None, what: str) -> dict[str, Any]:
        if not is_claim_id(cid) or claims.get(cid) is None:
            raise ValueError(f"{what}은 장부에 있는 주장이어야 한다: {cid!r}")
        return claims.get(cid)

    if mark in _WATCH:
        if not (isinstance(target, str) and (ENTITY_ID_RE.fullmatch(target) or NODE_ID_RE.fullmatch(target))):
            raise ValueError(f"지켜보기의 대상은 개체나 마디다: {target!r}")
        if reason or cause or link_to or relation:
            raise ValueError("지켜보기에는 이유, 원인, 연결을 적지 않는다")
    else:
        claim = need_claim(target, "표시의 대상")
        if mark in _JUDGMENT:
            if not judgeable(claim):
                raise ValueError(f"받아들이기와 기각은 추정, 제안, not_separable인 부재에만 쓴다. {target}는 {claim.get('kind')}다")
            if mark == MarkKind.REJECTED and not (reason and reason.strip()):
                raise ValueError("기각에는 이유를 적는다")
            if cause or link_to or relation:
                raise ValueError("판단에는 원인과 연결을 적지 않는다")
        elif mark == MarkKind.REVIEW_NEEDED:
            reason = ReviewReason(reason).value if reason is not None else None
            if reason is None:
                raise ValueError("재검토 표시에는 사유를 적는다")
            if cause is not None:
                need_claim(cause, "재검토의 원인")
            if link_to or relation:
                raise ValueError("재검토 표시에는 연결을 적지 않는다")
        elif mark == MarkKind.REVIEWED:
            if cause or link_to or relation:
                raise ValueError("재검토 해제에는 원인과 연결을 적지 않는다")
        elif mark == MarkKind.LINK:
            need_claim(link_to, "연결의 상대")
            if link_to == target:
                raise ValueError("주장을 자기 자신과 잇지 않는다")
            if relation is None:
                raise ValueError("연결에는 relation을 적는다")
            relation = Relation(relation).value
            if cause:
                raise ValueError("연결에는 원인을 적지 않는다")
    rec = Mark(mark_id="m000001", target=target, mark=mark, by=by, reason=reason, cause=cause,
               link_to=link_to, relation=relation).model_dump(mode="json", exclude={"at", "mark_id"})
    mark_id = jsonl.append_new(ws.marks_file, "mark_id", "mark", rec)
    for m in read_marks(ws.marks_file):
        if m.get("mark_id") == mark_id:
            return m
    raise RuntimeError("쓴 표시 줄을 다시 읽지 못했다")  # pragma: no cover


def marks_of(ws: Workspace, target: str) -> MarkState:
    return fold_marks(read_marks(ws.marks_file), target)
