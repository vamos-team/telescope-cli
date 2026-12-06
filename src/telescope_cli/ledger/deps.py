"""의존 사슬, 표시(`label`)와 가정 포함(`assumed`)의 계산, 재검토 표시(02의 "표시의 전파").

`ledger`는 `agenda`를 불러오지 않는다. 마디의 `label`, 호출 기록의 `query_label`, 실행 기록의 `step.label`은
파일에서 바로 읽는다. 계산을 다시 돌리는 처리는 T09에서 더한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .. import jsonl, labels
from ..ingest import shape
from ..ingest.shape import LocError
from ..workspace import Workspace
from .schema import (
    STATED_NATURES,
    ClaimKind,
    Ctx,
    LedgerView,
    MarkBy,
    MarkKind,
    ReviewReason,
    extract_deps,
    read_claims,
    read_marks,
)
from .verify import Passed, load_calls

#: 기댄 주장이 대체되면 재검토 표시를 붙이는 종류. 계산은 T09가 다시 돌린다.
REVIEW_ON_SUPERSEDE = (ClaimKind.MATCH, ClaimKind.ESTIMATE, ClaimKind.PROPOSAL)


@dataclass
class Flags:
    deps: list[str]
    label: str
    assumed: bool
    published_date: str | None


# ---------------------------------------------------------------- 파일에서 읽는 표시


def node_label(ws: Workspace, node_id: str | None, at: str | None = None) -> str | None:
    """마디의 `label`. `at`을 주면 그 시각까지 적힌 마지막 줄의 것이다. 마디가 없으면 None."""
    if node_id is None:
        return None
    found = None
    for rec in jsonl.read(ws.agenda_file):
        if rec.get("node_id") != node_id:
            continue
        if at is not None and (rec.get("at") or "") > at:
            continue
        found = rec
    return found.get("label") if found else None


class StepNotFound(LookupError):
    pass


def step_label(ws: Workspace, run_id: str | None, step_id: str | None) -> str | None:
    """실행 기록의 `step.label`. 걸음이 없으면(손으로 적은 줄) None, 기록에서 찾지 못하면 StepNotFound."""
    if step_id is None:
        return None
    if run_id is None:
        raise StepNotFound(f"{step_id}의 실행 번호가 없다")
    for rec in jsonl.read(ws.run_file(run_id)):
        if rec.get("event") == "step" and rec.get("step_id") == step_id:
            label = rec.get("label")
            if label not in labels.LABELS:
                raise StepNotFound(f"실행 기록 {run_id}의 걸음 {step_id}에 표시가 없다: {label!r}")
            return label
    raise StepNotFound(f"실행 기록 {run_id}에 걸음 {step_id}가 없다")


def _doc_of(loc: str) -> str:
    return loc.split("#", 1)[0]


# ---------------------------------------------------------------- 채우기


def fill(ws: Workspace, passed: Passed, ctx: Ctx, view: LedgerView, calls: dict[str, dict] | None = None) -> Flags:
    """통과한 요청의 `deps`, `label`, `assumed`, `published_date`를 정한다. 근거는 지금의 장부에서 읽는다."""
    kind = ClaimKind(passed.kind)
    f = passed.fields
    deps = extract_deps(kind, f)
    dep_claims = [view.get(d) for d in deps]
    if any(c is None for c in dep_claims):
        raise ValueError("확인을 통과한 요청이 없는 주장에 기댄다")  # verify가 먼저 걸러야 한다

    parts: list[str] = [c["label"] for c in dep_claims]
    dates: list[str] = [c["published_date"] for c in dep_claims if c.get("published_date")]
    if kind == ClaimKind.FACT:
        meta = passed.meta or shape.load_meta(ws, _doc_of(f["loc"]))
        parts.append(meta["label"])
        dates.append(meta["published_date"])
        if passed.user_text:
            # 손으로 적은 사실의 item은 사용자가 입력한 글이다. 입력한 때의 전송 모드가 그 글의 표시를 정한다.
            if ctx.mode is None:
                raise ValueError("사용자가 item을 준 사실은 입력한 때의 전송 모드(ctx.mode)가 있어야 표시를 정한다")
            parts.append(labels.for_input(ctx.mode))
    elif kind == ClaimKind.PREMISE:
        parts.append(labels.for_input(ctx.mode))
        if f.get("about"):
            parts.append(view.get(f["about"])["label"])
        dates = []   # 사용자 전제는 문서에서 나오지 않았다. 발행일은 null이다
    if kind in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL, ClaimKind.CALC) and ctx.bundle_label is not None:
        parts.append(ctx.bundle_label)
    if kind in (ClaimKind.CALC, ClaimKind.ABSENCE):
        nl = node_label(ws, ctx.node_id)
        if nl is not None:
            parts.append(nl)
    if kind in (ClaimKind.CALC, ClaimKind.PREMISE, ClaimKind.ESTIMATE) and f.get("supersedes") \
            and view.get(f["supersedes"]):
        # 다시 돌린 계산은 대체하는 줄의 표시를 잇는다(T09 요구 19). `tele set`으로 고친 전제와 추정도
        # 이전 줄의 글(전제의 글, 추정의 text·falsifier)을 그대로 가지므로 이전 줄의 표시를 잇는다.
        parts.append(view.get(f["supersedes"])["label"])
    if kind == ClaimKind.ESTIMATE and ctx.mode is not None:
        # 사용자가 `tele set --value`로 준 값은 입력한 때의 전송 모드의 표시를 갖는다
        parts.append(labels.for_input(ctx.mode))
    if kind == ClaimKind.ABSENCE:
        calls = calls if calls is not None else load_calls(ws)
        parts.extend(calls[k]["query_label"] for k in f.get("calls") or [] if calls.get(k, {}).get("query_label"))
    if kind in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL):
        # counter.scope_text에 반증 탐색의 검색어 원문이 든다. 묶음을 어떻게 짰든 그 표시를 합친다
        calls = calls if calls is not None else load_calls(ws)
        parts.extend(calls[k]["query_label"] for k in (f.get("counter") or {}).get("calls") or []
                     if calls.get(k, {}).get("query_label"))
    return Flags(deps=deps, label=labels.merge(parts), assumed=_assumed(kind, f, view.get),
                 published_date=max(dates) if dates else None)


def _assumed(kind: ClaimKind, fields: dict[str, Any], get) -> bool:
    if kind in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL, ClaimKind.PREMISE):
        return True
    if kind != ClaimKind.CALC:
        return False
    for cid in extract_deps(kind, fields):
        c = get(cid)
        k = c.get("kind")
        if k in (ClaimKind.ESTIMATE, ClaimKind.PREMISE, ClaimKind.PROPOSAL):
            return True
        if k == ClaimKind.FACT and c.get("nature") in STATED_NATURES:
            return True
        if k == ClaimKind.CALC and c.get("assumed"):
            return True
    return False


# ---------------------------------------------------------------- 다시 계산


class _Recompute:
    """저장된 `label`과 `assumed`를 보지 않고 사슬에서 다시 계산한다."""

    def __init__(self, ws: Workspace, view: LedgerView):
        self.ws = ws
        self.view = view
        self.calls = load_calls(ws)
        self.cache: dict[str, tuple[str, bool]] = {}
        self._metas: dict[str, dict] = {}

    def meta(self, doc_id: str) -> dict:
        if doc_id not in self._metas:
            self._metas[doc_id] = shape.load_meta(self.ws, doc_id)
        return self._metas[doc_id]

    def _refs(self, claim: dict[str, Any]) -> list[str]:
        kind = ClaimKind(claim["kind"])
        refs = extract_deps(kind, claim)
        if kind == ClaimKind.PREMISE and claim.get("about"):
            refs.append(claim["about"])
        if kind in (ClaimKind.CALC, ClaimKind.PREMISE, ClaimKind.ESTIMATE) and claim.get("supersedes"):
            refs.append(claim["supersedes"])
        return refs

    def flags(self, claim: dict[str, Any]) -> tuple[str, bool]:
        """사슬의 아래부터 차례로 계산한다. 재귀하지 않으므로 사슬이 길어도 된다."""
        cid = claim["claim_id"]
        if cid in self.cache:
            return self.cache[cid]
        visiting: set[str] = set()
        stack: list[tuple[dict[str, Any], bool]] = [(claim, False)]
        while stack:
            c, expanded = stack.pop()
            k = c["claim_id"]
            if k in self.cache:
                continue
            if expanded:
                self.cache[k] = self._one(c)
                visiting.discard(k)
                continue
            if k in visiting:
                raise ValueError(f"의존 사슬이 고리를 이룬다: {k}")
            visiting.add(k)
            stack.append((c, True))
            for d in self._refs(c):
                if d in self.cache:
                    continue
                dep = self.view.get(d)
                if dep is None:
                    raise ValueError(f"기댄 주장 {d}가 없다")
                if d in visiting:
                    raise ValueError(f"의존 사슬이 고리를 이룬다: {k} → {d}")
                stack.append((dep, False))
        return self.cache[cid]

    def _one(self, claim: dict[str, Any]) -> tuple[str, bool]:
        """기댄 주장은 모두 계산되어 있다."""
        kind = ClaimKind(claim["kind"])
        parts: list[str] = []
        dep_assumed: dict[str, dict] = {}
        for d in extract_deps(kind, claim):
            label, assumed = self.cache[d]
            parts.append(label)
            dep_assumed[d] = {**self.view.get(d), "assumed": assumed}
        if kind == ClaimKind.FACT:
            parts.append(self.meta(_doc_of(claim["loc"]))["label"])
            if claim.get("step_id") is None and claim.get("item") is not None:
                # 손으로 적은 사실의 item은 사용자가 쓴 글일 수 있다. 입력한 때의 전송 모드는 기록에 남지 않으므로
                # 저장된 표시를 그 글의 표시로 본다(사용자 전제와 같다).
                parts.append(claim["label"])
        elif kind == ClaimKind.PREMISE:
            # 입력한 때의 전송 모드는 기록에 남지 않는다. 저장된 표시를 입력 글의 표시로 보고 about과 like를 다시 합친다.
            parts.append(claim["label"])
            if claim.get("about") and claim["about"] in self.cache:
                parts.append(self.cache[claim["about"]][0])
        if kind in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL, ClaimKind.CALC):
            sl = step_label(self.ws, claim.get("run_id"), claim.get("step_id"))
            if sl is not None:
                parts.append(sl)
        if kind in (ClaimKind.CALC, ClaimKind.ABSENCE):
            nl = node_label(self.ws, claim.get("node_id"), claim.get("at"))
            if nl is not None:
                parts.append(nl)
        if kind in (ClaimKind.CALC, ClaimKind.PREMISE, ClaimKind.ESTIMATE) \
                and claim.get("supersedes") in self.cache:
            parts.append(self.cache[claim["supersedes"]][0])
        if kind == ClaimKind.ESTIMATE and claim.get("supersedes") and claim.get("step_id") is None:
            # 사용자가 고친 추정의 값은 입력한 때의 전송 모드의 표시를 갖는다. 모드는 기록에 남지 않으므로
            # 저장된 표시를 그 값의 표시로 본다(사용자 전제와 같다)
            parts.append(claim["label"])
        if kind == ClaimKind.ABSENCE:
            for k in claim.get("calls") or []:
                ql = self.calls.get(k, {}).get("query_label")
                if ql is None:
                    raise ValueError(f"호출 {k}의 query_label이 없다")
                parts.append(ql)
        if kind in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL):
            for k in (claim.get("counter") or {}).get("calls") or []:
                ql = self.calls.get(k, {}).get("query_label")
                if ql is None:
                    raise ValueError(f"호출 {k}의 query_label이 없다")
                parts.append(ql)
        return labels.merge(parts), _assumed(kind, claim, dep_assumed.get)


#: 여러 줄을 다시 계산할 때 결과를 나눠 쓴다(`tele verify`).
Recomputer = _Recompute


def recompute_flags(ws: Workspace, claim: dict[str, Any], view: LedgerView | None = None,
                    recomputer: "_Recompute | None" = None) -> tuple[str, bool]:
    """사슬에서 다시 계산한 (`label`, `assumed`). 실행 기록에서 걸음을 찾지 못하면 StepNotFound."""
    if recomputer is None:
        recomputer = _Recompute(ws, view or LedgerView(read_claims(ws.claims_file)))
    return recomputer.flags(claim)


def recompute_dates(claim: dict[str, Any], view: LedgerView, meta_of) -> str | None:
    kind = ClaimKind(claim["kind"])
    if kind == ClaimKind.PREMISE:
        return None
    dates = [view.get(d).get("published_date") for d in extract_deps(kind, claim) if view.get(d)]
    if kind == ClaimKind.FACT:
        dates.append(meta_of(_doc_of(claim["loc"])).get("published_date"))
    dates = [d for d in dates if d]
    return max(dates) if dates else None


# ---------------------------------------------------------------- 사슬


def _load_view(ws: Workspace) -> LedgerView:
    return LedgerView(read_claims(ws.claims_file), read_marks(ws.marks_file))


def dependents(ws: Workspace, claim_id: str, view: LedgerView | None = None) -> list[dict[str, Any]]:
    """그 주장에 기댄 현재 판을 사슬 끝까지 따라간다(주장 번호 순)."""
    view = view or _load_view(ws)
    by_dep: dict[str, list[dict[str, Any]]] = {}
    for c in view.current():
        for d in c.get("deps") or []:
            by_dep.setdefault(d, []).append(c)
    seen: dict[str, dict[str, Any]] = {}
    todo = [claim_id]
    while todo:
        cur = todo.pop()
        for c in by_dep.get(cur, []):
            if c["claim_id"] not in seen and c["claim_id"] != claim_id:
                seen[c["claim_id"]] = c
                todo.append(c["claim_id"])
    return [seen[k] for k in sorted(seen)]


def tree(ws: Workspace, claim_id: str, view: LedgerView | None = None) -> list[dict[str, Any]]:
    """기댄 주장을 아래로 펼친 줄의 목록(앞에서부터, 깊이 표시).

    줄: `{"claim": …, "depth": n, "current": …}`. 장부에 없는 주장은 `missing`, 이미 펼친 주장은 `repeat`,
    고리는 `cycle`이 참이다. 재귀하지 않으므로 사슬이 길어도 된다.
    """
    view = view or _load_view(ws)
    claim = view.get(claim_id)
    if claim is None:
        raise ValueError(f"없는 주장이다: {claim_id}")
    rows: list[dict[str, Any]] = []
    shown: set[str] = set()
    stack: list[tuple[str, int, tuple[str, ...]]] = [(claim_id, 0, ())]
    while stack:
        cid, depth, path = stack.pop()
        c = view.get(cid)
        if c is None:
            rows.append({"claim": {"claim_id": cid}, "depth": depth, "current": False, "missing": True})
            continue
        row = {"claim": c, "depth": depth, "current": view.is_current(cid)}
        if cid in path:
            rows.append({**row, "cycle": True})
            continue
        if cid in shown:
            rows.append({**row, "repeat": True})
            continue
        shown.add(cid)
        rows.append(row)
        for d in reversed(c.get("deps") or []):
            stack.append((d, depth + 1, (*path, cid)))
    return rows


def on_supersede(ws: Workspace, old_id: str, new_id: str) -> list[str]:
    """`old_id`에 기댄 현재 판의 대응, 추정, 제안에 재검토 표시를 붙인다. 붙인 주장의 번호를 돌려준다."""
    from . import store  # store가 이 모듈을 불러오므로 함수 안에서 불러온다

    view = _load_view(ws)
    marked = []
    for c in dependents(ws, old_id, view):
        if c.get("kind") not in REVIEW_ON_SUPERSEDE or c["claim_id"] == new_id:
            continue
        state = view.marks_of(c["claim_id"])
        if state.review_needed and state.review.get("cause") == old_id:
            continue
        store.add_mark(ws, c["claim_id"], MarkKind.REVIEW_NEEDED, by=MarkBy.CODE,
                       reason=ReviewReason.SUPERSEDED, cause=old_id)
        marked.append(c["claim_id"])
    return marked


def mark_corpus_changed(ws: Workspace, rev: str) -> list[str]:
    """`corpus_rev`가 `rev`와 다른 현재 판 부재에 `review_needed`(`corpus_changed`)를 붙인다(T10 요구 15).
    이미 같은 사유로 붙어 있으면 다시 붙이지 않는다. 마디는 다시 열지 않는다."""
    from . import store

    view = _load_view(ws)
    out = []
    for c in view.current():
        if c.get("kind") != ClaimKind.ABSENCE or c.get("corpus_rev") == rev:
            continue
        st = view.marks_of(c["claim_id"])
        if st.review_needed and (st.review or {}).get("reason") == ReviewReason.CORPUS_CHANGED:
            continue
        store.add_mark(ws, c["claim_id"], MarkKind.REVIEW_NEEDED, by=MarkBy.CODE, reason=ReviewReason.CORPUS_CHANGED)
        out.append(c["claim_id"])
    return out


# ---------------------------------------------------------------- 계산 다시 돌리기


def latest(view: LedgerView, cid: str) -> str:
    """대체 사슬의 끝(현재 판). 갈래가 여럿이면 번호가 큰 쪽이다."""
    seen = set()
    while cid in view.superseded_by and cid not in seen:
        seen.add(cid)
        cid = max(view.superseded_by[cid])
    return cid


def recompute(ws: Workspace, superseded: str) -> list[tuple[str, str | None]]:
    """`superseded`를 입력으로 쓰던 현재 판 계산을 다시 돌려 새 줄을 쓴다. ((이전, 새 번호 또는 None))의 목록.

    입력은 대체 사슬의 끝으로 바꾼다. 새 줄의 `model`과 `prompt_hash`는 null이다. 통과하지 못하면 `ledger.store`가
    탈락 기록을 남기고, 이전 판에 `review_needed`를 붙인다. 새 줄을 쓰면 그 줄의 `append`가 다음 단계를 다시 돌린다.
    """
    from . import store  # store가 이 모듈을 불러오므로 함수 안에서 불러온다

    out: list[tuple[str, str | None]] = []
    view = _load_view(ws)
    targets = [c for c in view.current() if c.get("kind") == ClaimKind.CALC and superseded in (c.get("deps") or [])]
    for c in sorted(targets, key=lambda x: x["claim_id"]):
        view = _load_view(ws)
        if not view.is_current(c["claim_id"]):
            continue        # 앞선 단계에서 이미 새 판이 되었다
        inputs = {k: latest(view, v) for k, v in (c.get("inputs") or {}).items()}
        test = c.get("test")
        req = {"kind": "calc", "expr": c["expr"], "inputs": inputs, "subject": c.get("subject"), "item": c.get("item"),
               "supersedes": c["claim_id"],
               "test": {"op": test["op"], "threshold": latest(view, test["threshold"])} if test else None}
        r = store.append(ws, req, Ctx(node_id=c.get("node_id")))
        if r.ok:
            out.append((c["claim_id"], r.claim_id))
            out.extend(getattr(r, "recomputed", []) or [])
        else:
            store.add_mark(ws, c["claim_id"], MarkKind.REVIEW_NEEDED, by=MarkBy.CODE,
                           reason=ReviewReason.SUPERSEDED, cause=superseded)
            out.append((c["claim_id"], None))
    return out


__all__ = [
    "Flags", "LocError", "StepNotFound", "dependents", "extract_deps", "fill", "node_label", "on_supersede",
    "latest", "recompute", "recompute_dates", "recompute_flags", "step_label", "tree",
]
