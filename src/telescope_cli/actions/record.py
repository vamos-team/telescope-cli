"""장부, 아젠다, 승인 대기에 닿는 행동: draft_estimate, draft_proposal, propose_branch, propose_close, ask_user,
try_match, record_absence(T10), note_relation(T12).

행동은 파일에 쓰지 않는다. 마디 요청, 승인 요청, 뒤따를 걸음만 돌려준다. 쓰는 것은 호출자(T07)다.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

from .. import jsonl, labels
from ..agenda import close, store as agenda_store
from ..agenda.schema import NodeKind
from ..ledger import absence
from ..search import catalog
from ..ledger import store as ledger_store
from ..ledger.schema import ClaimKind, claim_id
from ..workspace import Workspace
from .registry import ActionCtx, ActionResult, ActionSpec, Follow, Note, register


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class BranchArgs(_Args):
    text: str
    kind: NodeKind
    refs: list[str] = []

    @field_validator("text")
    @classmethod
    def _text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("질문이 비었다")
        return v.strip()

    @field_validator("refs")
    @classmethod
    def _refs(cls, v: list[str]) -> list[str]:
        return [claim_id(x) for x in v]


class CloseArgs(_Args):
    kind: Literal["answered", "not_found"]


class AskArgs(_Args):
    text: str

    @field_validator("text")
    @classmethod
    def _text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("질문이 비었다")
        return v.strip()


# ---------------------------------------------------------------- 도움


def node_calls(ws: Workspace, node_id: str) -> list[dict[str, Any]]:
    return [c for c in jsonl.read(ws.calls_file) if c.get("node_id") == node_id]


def counter_calls(ws: Workspace, node_id: str) -> list[dict[str, Any]]:
    """이 마디의 반증 탐색(`purpose: counter`) 가운데 성공한 것."""
    return [c for c in node_calls(ws, node_id)
            if c.get("action") == "search" and c.get("purpose") == "counter" and c.get("ok")]


def _subtree(ws: Workspace, node: Any) -> list[str]:
    tree = agenda_store.load(ws)
    if node.node_id not in tree:
        return [node.node_id]
    return [node.node_id, *(n.node_id for n in tree.descendants(node.node_id))]


def basis_claims(ws: Workspace, node: Any) -> list[str]:
    """추정이 기댈 수 있는 주장: 이 마디와 하위 마디의 현재 판 가운데 재검토·기각 표시가 없고 추정·제안이 아닌 것."""
    view = ledger_store.view(ws)
    nodes = set(_subtree(ws, node))
    out = []
    for c in view.current():
        if c.get("node_id") not in nodes or c["kind"] in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL):
            continue
        st = view.marks_of(c["claim_id"])
        if st.review_needed or st.rejected:
            continue
        out.append(c["claim_id"])
    return out


def live_estimates(ws: Workspace, node: Any) -> list[str]:
    """이 마디와 하위 마디의 기각되지 않은 현재 판 추정."""
    view = ledger_store.view(ws)
    nodes = set(_subtree(ws, node))
    return [c["claim_id"] for c in view.current()
            if c["kind"] == ClaimKind.ESTIMATE and c.get("node_id") in nodes and not view.marks_of(c["claim_id"]).rejected]


def _count_kind(ws: Workspace, node_id: str, kind: str) -> int:
    return sum(1 for c in ledger_store.current(ws) if c.get("node_id") == node_id and c["kind"] == kind)


# ---------------------------------------------------------------- draft_estimate


def _pre_estimate(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    counters = counter_calls(ws, node.node_id)
    if not counters:
        return "반증 탐색 기록이 하나도 잡히지 않았다. 먼저 purpose counter인 search를 한다"
    n = ws.settings.absence.min_read_hits
    calls = jsonl.read(ws.calls_file)
    if not all(absence.reads_done(ws, c, n, calls) for c in counters):
        return f"반증 탐색 결과의 상위 구역 {n}개를 아직 읽지 않았다"
    why = counter_unmet(counters, ctx.counter_req)
    if why:
        return why
    if not basis_claims(ws, node):
        return "기댈 주장이 하나도 잡히지 않았다"
    return None


def counter_unmet(counters: list[dict[str, Any]], req: dict[str, Any] | None) -> str | None:
    """반증 탐색의 범위(`loop.bounds.counter_requirement`가 정해 넘긴다). 모자라면 사유 글."""
    if not req:
        return None
    keys = {absence.query_key(q) for c in counters for q in absence._queries(c)}
    if len(keys) < int(req.get("queries") or 0):
        return f"반증 탐색의 서로 다른 검색어가 {len(keys)}개다. {req['queries']}개가 필요하다"
    conns = absence.counter_connectors(counters)
    need = int(req.get("connectors") or 1)
    if len(conns) < need and int(req.get("available") or need) >= need:
        return f"반증 탐색이 닿은 연결 장치가 {len(conns)}개다. {need}개가 필요하다"
    return None


def _sig_estimate(ws: Workspace, node: Any) -> Any:
    return {"basis": sorted(basis_claims(ws, node)), "estimates": _count_kind(ws, node.node_id, ClaimKind.ESTIMATE)}


def run_draft_estimate(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    basis = basis_claims(ws, node)
    counters = [c["call_id"] for c in counter_calls(ws, node.node_id) if c.get("call_id")]
    return ActionResult(follow=Follow("estimate", {"basis": basis, "counter_calls": counters}),
                        note=Note(f"추정 초안: 기댈 주장 {len(basis)}개", node.label))


# ---------------------------------------------------------------- draft_proposal


def _pre_proposal(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    if not live_estimates(ws, node):
        return "기각되지 않은 현재 판 추정이 하나도 잡히지 않았다"
    return None


def _sig_proposal(ws: Workspace, node: Any) -> Any:
    return {"estimates": sorted(live_estimates(ws, node)), "proposals": _count_kind(ws, node.node_id, ClaimKind.PROPOSAL)}


def run_draft_proposal(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    ests = live_estimates(ws, node)
    counters = [c["call_id"] for c in counter_calls(ws, node.node_id) if c.get("call_id")]
    return ActionResult(follow=Follow("propose", {"estimates": ests, "counter_calls": counters}),
                        note=Note(f"제안 초안: 기댈 추정 {len(ests)}개", node.label))


# ---------------------------------------------------------------- propose_branch


def _pre_branch(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    try:
        agenda_store.check_add(agenda_store.load(ws), ws.settings.limits, node.node_id)
    except agenda_store.LimitError as e:
        return f"한도 {e.limit}에 걸린다"
    if args is None:
        return None if ledger_store.current(ws) else "근거로 댈 주장이 하나도 잡히지 않았다"
    if not args["refs"]:
        return "근거 주장(refs)이 비었다"
    view = ledger_store.view(ws)
    for r in args["refs"]:
        if not view.is_current(r):
            return f"근거 주장 {r}가 장부의 현재 판이 아니다"
    return None


def run_propose_branch(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    view = ledger_store.view(ws)
    # 질문 글은 choose 걸음의 모델이 썼다. 그 묶음의 표시와 근거 주장의 표시를 합친다(02의 "표시의 전파")
    lab = labels.merge([ctx.step_label or node.label, *(view.get(r)["label"] for r in args["refs"])])
    auto = ctx.level == "auto"
    req = {"op": "add", "parent": node.node_id, "kind": args["kind"], "question": args["text"], "origin": "model",
           "basis_claims": list(args["refs"]), "approved": auto, "label": lab}
    pending = None if auto else {
        "kind": "branch", "detail": {"parent": node.node_id, "kind": args["kind"], "question": args["text"],
                                     "basis_claims": list(args["refs"])},
        "label": lab, "node_id": node.node_id, "status": "pending"}
    return ActionResult(node_requests=[req], pending=pending,
                        note=Note("가지 추가 " + ("바로 추가" if auto else "승인 대기"), lab))


# ---------------------------------------------------------------- propose_close


def _sig_close(ws: Workspace, node: Any) -> Any:
    return sorted(c["claim_id"] for c in ledger_store.current(ws) if c.get("node_id") == node.node_id)


def run_propose_close(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    decision, missing = close.check(ws, node)
    if decision is not None and decision.status == args["kind"]:
        return ActionResult(note=Note(f"닫는 조건을 채웠다({decision.status})", node.label),
                            data={"decision": decision})
    why = "; ".join(missing) if missing else f"조건은 {decision.status if decision else '미달'}이다"
    return ActionResult(note=Note(f"닫는 조건 미달: {why}", node.label, "close_unmet"), data={"decision": None})


# ---------------------------------------------------------------- ask_user


def _pending(ws: Workspace) -> list[dict[str, Any]]:
    return list(jsonl.fold_last(jsonl.read(ws.pending_file), "req_id").values())


def _pre_ask(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    pend = _pending(ws)
    if any(p.get("kind") == "question" and p.get("node_id") == node.node_id and p.get("status") == "pending"
           for p in pend):
        return "이 마디에 대기 중인 질문이 있다"
    asked = sum(1 for p in pend if p.get("kind") == "question" and ctx.run_id and p.get("run_id") == ctx.run_id)
    if asked >= ws.settings.limits.max_questions:
        return f"실행의 질문 수가 max_questions={ws.settings.limits.max_questions}에 닿았다"
    return None


def run_ask_user(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    lab = labels.merge([ctx.step_label or node.label, node.label])
    pending = {"kind": "question", "detail": {"text": args["text"]}, "label": lab, "node_id": node.node_id,
               "status": "pending"}
    req = {"op": "status", "node_id": node.node_id, "status": "hold", "status_reason": "ask_user"}
    return ActionResult(pending=pending, node_requests=[req], note=Note("사용자에게 질문을 올렸다", lab))


# ---------------------------------------------------------------- compute(T09)


class ComputeArgs(_Args):
    as_size: bool = False


def compute_inputs(ws: Workspace, node: Any) -> tuple[list[str], int]:
    """마디에 붙은 현재 판 수치 주장 가운데 `usable`인 것과, 쓸 수 없어 뺀 수.

    수치 사실, 계산, 수치인 사용자 전제, `value.num`이 찬 추정이 대상이다. 전제의 근거 찾기 마디라면 그 전제도 든다.
    """
    from ..ledger import quantity
    from ..ledger.schema import numeric_attrs

    view = ledger_store.view(ws)
    mine = [c for c in view.current() if c.get("node_id") == node.node_id
            or c["claim_id"] in (getattr(node, "basis_claims", None) or [])
            or c["claim_id"] in (getattr(node, "attached", None) or [])]
    ok, bad = [], 0
    for c in mine:
        if c.get("kind") not in (ClaimKind.FACT, ClaimKind.CALC, ClaimKind.PREMISE, ClaimKind.ESTIMATE):
            continue
        if c.get("kind") == ClaimKind.ESTIMATE and (c.get("value") or {}).get("num") is None:
            bad += 1
            continue
        if numeric_attrs(c) is None:
            if c.get("kind") != ClaimKind.FACT or c.get("num"):
                bad += 1
            continue
        if quantity.usable(c) and not view.is_rejected(c["claim_id"]):
            ok.append(c["claim_id"])
        else:
            bad += 1
    return sorted(ok), bad


def _pre_compute(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    ok, _ = compute_inputs(ws, node)
    if not ok:
        return "계산에 쓸 수 있는 수치 주장(속성에 unknown이 없는 것)이 하나도 없다"
    return None


def _sig_compute(ws: Workspace, node: Any) -> Any:
    """이 마디의 계산이 낸 계산 주장은 서명의 입력에서 뺀다. 계산 하나를 적은 뒤 같은 입력으로 다시 고르면
    반복이다(새 사실이나 전제가 붙으면 입력이 달라져 다시 고를 수 있다)."""
    view = ledger_store.view(ws)
    ok = [c for c in compute_inputs(ws, node)[0]
          if not ((view.get(c) or {}).get("kind") == ClaimKind.CALC and (view.get(c) or {}).get("node_id") == node.node_id)]
    return {"claims": ok}


def run_compute(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    ok, bad = compute_inputs(ws, node)
    return ActionResult(follow=Follow("calc", {"claims": ok, "excluded": bad, "as_size": bool(args.get("as_size"))}),
                        note=Note(f"계산: 수치 주장 {len(ok)}개, 뺀 것 {bad}개", node.label))


# ---------------------------------------------------------------- try_match(T10)


class MatchArgs(_Args):
    refs: list[str]

    @field_validator("refs")
    @classmethod
    def _refs(cls, v: list[str]) -> list[str]:
        v = [claim_id(x) for x in v]
        if len(v) < 2 or len(v) > 7:
            raise ValueError("refs는 왼쪽 사실 1개와 후보 1~6개다")
        if len(set(v)) != len(v):
            raise ValueError("refs가 겹친다")
        return v


def node_facts(ws: Workspace, node: Any) -> list[str]:
    """마디에 붙은 현재 판 사실과, 마디의 근거 주장 가운데 현재 판 사실(불일치 해소 마디)."""
    view = ledger_store.view(ws)
    basis = set(getattr(node, "basis_claims", None) or [])
    return [c["claim_id"] for c in view.current() if c.get("kind") == ClaimKind.FACT
            and (c.get("node_id") == node.node_id or c["claim_id"] in basis)]


def found_facts(ws: Workspace, node: Any) -> list[str]:
    """이 마디의 읽기가 고른 현재 판 사실: 이 마디에 적힌 것과, 같은 위치의 사실이 이미 있어 이 마디에 붙은 것
    (`attached`). 재검토·기각 표시가 붙은 것은 세지 않는다."""
    view = ledger_store.view(ws)
    attached = set(getattr(node, "attached", None) or [])
    out = []
    for c in view.current():
        if c.get("kind") != ClaimKind.FACT or (c.get("node_id") != node.node_id and c["claim_id"] not in attached):
            continue
        st = view.marks_of(c["claim_id"])
        if st.review_needed or st.rejected:
            continue
        out.append(c["claim_id"])
    return out


def _pre_match(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    facts = node_facts(ws, node)
    if len(facts) < 2:
        return "마디에 사실이 2개 미만이다"
    if args is None:
        return None
    view = ledger_store.view(ws)
    for r in args["refs"]:
        c = view.get(r)
        if c is None or c.get("kind") != ClaimKind.FACT:
            return f"{r}는 장부의 사실이 아니다"
        if not view.is_current(r):
            return f"{r}는 현재 판이 아니다"
    return None


def run_try_match(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    from ..ledger import match
    view = ledger_store.view(ws)
    left, cands = args["refs"][0], args["refs"][1:]
    ev = match.evaluate(ws, view, left, cands)
    lab = labels.merge([node.label, *(view.get(c)["label"] for c in args["refs"])])
    if not ev.needs_model:
        out = match.decide(view, ev, None, model=False)
        res = ActionResult(note=Note(f"대응: 후보 {len(cands)}개를 코드가 가렸다", lab), data={"match": out})
        if out.claim is not None:
            res.claim_requests = [out.claim]
        return res
    return ActionResult(follow=Follow("match", {"left": left, "cands": cands, "evaluation": ev}),
                        note=Note(f"대응: 후보 {len(cands)}개 가운데 이름을 모델이 판정한다", lab))


# ---------------------------------------------------------------- record_absence(T10)


class AbsenceArgs(_Args):
    kind: Literal["not_found", "not_separable"]
    refs: list[str] = []

    @field_validator("refs")
    @classmethod
    def _refs(cls, v: list[str]) -> list[str]:
        return [claim_id(x) for x in v]


def absence_calls(ws: Workspace, node: Any) -> list[dict[str, Any]]:
    """부재의 근거가 될 이 마디의 호출: 성공한 `purpose: find` 탐색과 읽기. 탐색은 지금 문서 묶음(`corpus_rev`)에서
    돈 것만 넣는다. 탐색 뒤에 문서가 들어왔으면 다시 찾아야 부재를 적을 수 있다."""
    from ..search import catalog
    rev = catalog.corpus_rev(ws)
    return [c for c in node_calls(ws, node.node_id) if c.get("ok") and (
        (c.get("action") == "search" and c.get("purpose") in ("find", None) and c.get("corpus_rev") == rev)
        or c.get("action") == "read")]


def _pre_absence(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    from ..agenda.close import NOT_FOUND_KINDS
    if NodeKind(node.kind) not in NOT_FOUND_KINDS:
        return f"{node.kind} 마디는 부재로 닫지 않는다"
    if not absence.find_calls(absence_calls(ws, node), node.node_id):
        return "이 마디의 탐색(purpose find)이 하나도 없다"
    if absence.empty_corpus(catalog.corpus_rev(ws)):
        return "문서가 없는 워크스페이스에서는 부재를 적지 않는다"
    if (args is None or args["kind"] == "not_found") and NodeKind(node.kind) != NodeKind.MATCH and found_facts(ws, node):
        # 읽기에서 고른 사실(이 마디에 적혔거나, 다른 마디에 이미 있어 이 마디에 붙은 것)이 있으면 찾은 것이다.
        # 대응 마디는 왼쪽 사실이 있어도 상대를 찾지 못할 수 있어 막지 않는다
        return "이 마디에서 읽어 고른 사실이 있다(찾지 못함이 아니다)"
    if args is not None and args["kind"] == "not_separable" and not args["refs"]:
        return "not_separable에는 구조 근거(refs)가 있어야 한다"
    return None


def _sig_absence(ws: Workspace, node: Any) -> Any:
    return sorted(c["call_id"] for c in absence_calls(ws, node) if c.get("call_id"))


def _item_of(node: Any) -> str | None:
    from ..ledger.schema import ITEM_MAX
    from ..search.tokenize import nouns
    return " ".join(nouns(node.question or ""))[:ITEM_MAX].strip() or None


def run_record_absence(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    calls = absence_calls(ws, node)
    missing = absence.check(ws, node, calls)
    ql = [c.get("query_label") or labels.INTERNAL for c in calls if c.get("action") == "search"]
    if missing:
        from ..ingest import shape
        docs = []
        for loc in absence.unread_sections(ws, node, calls):
            try:
                docs.append(shape.load_meta(ws, loc.split("#")[0])["label"])
            except shape.LocError:
                docs.append(labels.INTERNAL)
        lab = labels.merge([node.label, *ql, *docs])
        why = "; ".join(missing)
        return ActionResult(note=Note(f"부재 조건 미달: {why}", lab, "min_search_unmet"),
                            data={"reject": ("min_search_unmet", why), "missing": missing})
    sc = node.scope
    req = {"kind": "absence", "type": args["kind"], "calls": [c["call_id"] for c in calls],
           "structural_basis": list(args["refs"]) if args["kind"] == "not_separable" else None,
           "subject": node.target.entity, "item": _item_of(node), "period": sc.period_to or sc.period_from}
    return ActionResult(claim_requests=[req], note=Note(f"부재 기록: 호출 {len(calls)}건", labels.merge([node.label, *ql])))


# ---------------------------------------------------------------- note_relation(T12)

#: 마디마다 관계 노트로 올릴 사실 선택지의 상한(선택지 16개를 넘치지 않게).
RELATION_OPTIONS_MAX = 3


class RelationArgs(_Args):
    refs: list[str]

    @field_validator("refs")
    @classmethod
    def _refs(cls, v: list[str]) -> list[str]:
        v = [claim_id(x) for x in v]
        if len(v) != 1:
            raise ValueError("refs는 사실 또는 대응 1개다")
        return v


def related_claims(ws: Workspace) -> set[str]:
    from ..notes import store as notes_store
    return {c for r in notes_store.current_relations(ws) for c in r.get("claims") or []}


def relation_candidates(ws: Workspace, node: Any) -> list[str]:
    """관계 노트에 아직 오르지 않은, 마디의 현재 판 문장 사실(표 칸은 관계를 말하지 않는다)."""
    done = related_claims(ws)
    out = []
    for cid in node_facts(ws, node):
        c = ledger_store.view(ws).get(cid)
        if cid in done or c.get("num") is not None and ".r" in (c.get("loc") or ""):
            continue
        out.append(cid)
    return out[:RELATION_OPTIONS_MAX]


def _fact_of(view: Any, cid: str) -> dict[str, Any] | None:
    c = view.get(cid)
    if c is None or not view.is_current(cid):
        return None
    if c.get("kind") == ClaimKind.MATCH:
        if c.get("decision") != "confirmed":
            return None
        return view.get(c.get("left"))
    return c if c.get("kind") == ClaimKind.FACT else None


def _pre_relation(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    if args is None:
        return None if relation_candidates(ws, node) else "관계 노트로 올릴 사실이 없다"
    if _fact_of(ledger_store.view(ws), args["refs"][0]) is None:
        return f"{args['refs'][0]}는 현재 판의 사실이나 확정된 대응이 아니다"
    return None


def name_plan(ws: Workspace, fact: dict[str, Any]) -> tuple[dict[str, str], dict[str, list[str]], str | None]:
    """인용의 명사와 사실의 대상에서 개체 이름을 푼다. (이름 → 풀린 개체, 이름 → 후보, 문서 주체).

    규칙으로 풀리지 않고 후보가 있는 이름만 `resolve` 걸음에 넘긴다. 후보도 없는 명사는 개체 이름으로 보지 않는다.
    """
    from ..ids import parse_loc
    from ..notes import resolve as nres
    from ..search.tokenize import tokens
    doc_id = parse_loc(fact["loc"]).doc_id if fact.get("loc") else None
    subject = nres.doc_subject(ws, doc_id)
    resolved: dict[str, str] = {}
    ask: dict[str, list[str]] = {}
    for t in tokens(fact.get("quote") or ""):
        name = t.form
        if name in resolved or name in ask:
            continue
        eid = nres.resolve_in_doc(ws, name, doc_id)
        if eid:
            resolved[name] = eid
            continue
        # 미정: T12 — 후보가 없는 명사는 새 개체로 만들지 않는다(명사마다 개체가 생기는 것을 막는다)
        cands = nres.candidates(ws, name)
        if cands:
            ask[name] = cands
    return resolved, ask, subject


def run_note_relation(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    view = ledger_store.view(ws)
    cid = args["refs"][0]
    fact = _fact_of(view, cid)
    resolved, ask, subject = name_plan(ws, fact)
    ents = set(resolved.values())
    if fact.get("subject"):
        ents.add(fact["subject"])
    if subject:
        ents.add(subject)
    lab = labels.merge([view.get(cid)["label"], fact["label"]])
    if len(ents) + len(ask) < 2:
        return ActionResult(note=Note("관계 노트: 인용에서 개체를 둘 이상 풀지 못했다", lab, reason="few_entities"))
    return ActionResult(follow=Follow("relate", {"claim": fact["claim_id"], "evidence": cid, "entities": sorted(ents),
                                                 "ask": ask, "doc_subject": subject}),
                        note=Note(f"관계 노트: 개체 {len(ents)}개, 풀 이름 {len(ask)}개", lab))


register(ActionSpec(name="note_relation", args=RelationArgs, run=run_note_relation, blanks=("refs",),
                    precondition=_pre_relation, follows="relate"))
register(ActionSpec(name="try_match", args=MatchArgs, run=run_try_match, blanks=("refs",), precondition=_pre_match,
                    follows="match"))
register(ActionSpec(name="record_absence", args=AbsenceArgs, run=run_record_absence, blanks=("kind", "refs"),
                    precondition=_pre_absence, signature_inputs=_sig_absence))
register(ActionSpec(name="compute", args=ComputeArgs, run=run_compute, precondition=_pre_compute,
                    signature_inputs=_sig_compute, follows="calc"))
register(ActionSpec(name="draft_estimate", args=NoArgs, run=run_draft_estimate, precondition=_pre_estimate,
                    signature_inputs=_sig_estimate, follows="estimate"))
register(ActionSpec(name="draft_proposal", args=NoArgs, run=run_draft_proposal, precondition=_pre_proposal,
                    signature_inputs=_sig_proposal, follows="propose"))
register(ActionSpec(name="propose_branch", args=BranchArgs, run=run_propose_branch, blanks=("text", "kind", "refs"),
                    needs="auto", precondition=_pre_branch, approvable=True))
register(ActionSpec(name="propose_close", args=CloseArgs, run=run_propose_close, blanks=("kind",),
                    signature_inputs=_sig_close))
register(ActionSpec(name="ask_user", args=AskArgs, run=run_ask_user, blanks=("text",), precondition=_pre_ask,
                    sig_exclude=("text",)))

__all__ = ["RELATION_OPTIONS_MAX", "RelationArgs", "name_plan", "relation_candidates", "related_claims", "AbsenceArgs", "MatchArgs", "absence_calls", "counter_unmet", "node_facts", "AskArgs", "BranchArgs", "CloseArgs", "ComputeArgs", "NoArgs", "compute_inputs", "basis_claims", "counter_calls", "live_estimates"]
