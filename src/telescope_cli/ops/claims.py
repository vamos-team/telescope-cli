"""주장 조작: claim add, claim 보기, premise, accept, reject, verify, claim link.

함수는 출력하지 않고 결과를 dict로 돌려준다. 장부에 쓰는 것은 모두 `ledger.store`를 거친다.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .. import jsonl
from ..ingest import shape
from ..ingest.normalize import NORM_VERSION
from ..ingest.shape import LocError
from ..agenda import close
from ..agenda import store as agenda_store
from ..ledger import deps, store, verify
from ..notes import store as notes_store
from ..ledger.schema import (
    ClaimKind,
    Ctx,
    LedgerView,
    MarkBy,
    MarkKind,
    Relation,
    UNVERIFIED_KINDS,
    Mark,
    is_claim_id,
    parse_claim,
    split_valid,
)
from ..workspace import Workspace


def _outcome(result: store.Appended | store.Rejected) -> dict[str, Any]:
    if isinstance(result, store.Appended):
        return {"ok": True, "claim": result.claim, "review_marked": result.review_marked}
    return {"ok": False, "reason": result.reason, "detail": result.detail}


def claim_add(
    ws: Workspace,
    *,
    loc: str,
    speaker: str | None,
    nature: str | None,
    node: str | None = None,
    item: str | None = None,
    subject: str | None = None,
    period: str | None = None,
    supersedes: str | None = None,
) -> dict[str, Any]:
    """손으로 위치를 주어 사실을 적는다. 인용은 코드가 원문에서 자른다.

    주장이 들어가면 그 마디의 닫는 조건을 다시 보고(01의 닫는 시점: 읽지 않은 탐색 결과가 없을 때),
    대체한 주장이 있으면 그 주장으로 닫혀 있던 마디를 다시 본다.
    """
    if node is not None and agenda_store.get(ws, node) is None:
        raise ValueError(f"없는 마디다: {node}")
    if subject is not None and notes_store.get_entity(ws, subject) is None:
        # 다른 조작(`watch`, `bound entity`, `agenda edit --target`)처럼 이름도 받는다. 새 개체는 만들지 않는다
        from ..notes import resolve as notes_resolve
        found = notes_resolve.resolve(ws, subject)
        if found is None:
            raise ValueError(f"없는 개체다: {subject}")
        subject = found
    request = {"kind": ClaimKind.FACT.value, "loc": loc, "speaker": speaker, "nature": nature, "item": item,
               "subject": subject, "period": period, "supersedes": supersedes}
    # item은 사용자가 쓴 글일 수 있다. 표시는 지금의 전송 모드가 정한다.
    out = _outcome(store.append(ws, request, Ctx(node_id=node, mode=ws.settings.mode)))
    out["closed"], out["reopened"] = [], []
    if not out["ok"]:
        return out
    if supersedes is not None:
        out["reopened"] = [n.node_id for n in close.reopen_affected(ws, [supersedes])]
    out["premise_links"] = link_premise_facts(ws, node, [out["claim"]["claim_id"]])
    if node is not None and not unread_results(ws, node):
        out["closed"] = [n.node_id for n in close.apply(ws, node)]
    return out


def unread_results(ws: Workspace, node_id: str) -> list[str]:
    """그 마디의 탐색 결과 가운데 아직 읽지 않은 구역. 남아 있으면 마디를 닫지 않는다(01의 닫는 시점).

    탐색(`search`)의 `results`에서 성공한 읽기(`read`, `redo`가 빈 것)의 대상을 뺀다.
    """
    calls = [c for c in jsonl.read(ws.calls_file) if c.get("node_id") == node_id and c.get("ok")]
    found = [r for c in calls if c.get("action") == "search" for r in (c.get("results") or [])
             if isinstance(r, str)]
    read = {(c.get("args") or {}).get("target") for c in calls
            if c.get("action") == "read" and not ((c.get("read") or {}).get("redo"))}
    return [r for r in dict.fromkeys(found) if r not in read]


def _summary(c: dict[str, Any] | None) -> dict[str, Any] | None:
    if c is None:
        return None
    out = {k: c.get(k) for k in ("claim_id", "kind", "item", "label", "assumed", "published_date")}
    if c.get("kind") == ClaimKind.FACT:
        out.update({"quote": c.get("quote"), "loc": c.get("loc")})
    elif c.get("kind") in (ClaimKind.PREMISE, ClaimKind.ESTIMATE, ClaimKind.PROPOSAL):
        out["text"] = c.get("text")
    return out


def node_claims(ws: Workspace, node_id: str) -> dict[str, Any]:
    """마디에 붙은 현재 판 주장의 요약과 표시(재검토, 기각). 화면의 주장 칸이 쓴다."""
    view = store.view(ws)
    out = []
    for c in view.current():
        if c.get("node_id") != node_id:
            continue
        row = _summary(c) or {}
        st = view.marks_of(c["claim_id"])
        row.update(review_needed=bool(st.review_needed), rejected=bool(st.rejected))
        out.append(row)
    return {"node_id": node_id, "claims": out}


def claim_show(ws: Workspace, claim_id: str, *, tree: bool = False) -> dict[str, Any]:
    view = store.view(ws)
    claim = view.get(claim_id)
    if claim is None:
        raise ValueError(f"없는 주장이다: {claim_id}")
    out: dict[str, Any] = {
        "claim": claim,
        "current": view.is_current(claim_id),
        "superseded_by": view.superseded_by.get(claim_id, []),
        "supersedes": claim.get("supersedes"),
        "marks": view.marks_of(claim_id).as_dict(),
    }
    if claim.get("about"):
        out["about"] = _summary(view.get(claim["about"]))
    if claim.get("kind") == ClaimKind.PREMISE:
        out["candidates"] = premise_candidates(ws, claim_id)
    if claim.get("kind") == ClaimKind.ABSENCE and claim.get("structural_basis"):
        out["structural_basis"] = [_summary(view.get(c)) for c in claim["structural_basis"]]
    if tree:
        out["tree"] = deps.tree(ws, claim_id, view)
    return out


def _canonical(value: str, what: str) -> str:
    """사용자가 친 수에서 쉼표와 앞뒤 공백을 뺀다. 나머지 표기는 schema가 확인한다."""
    v = value.strip().replace(",", "")
    if not v:
        raise ValueError(f"{what}이 비었다")
    return v


def _none_or(value: str | None) -> str | None:
    return None if value is not None and value.lower() == "none" else value


def premise(
    ws: Workspace,
    text: str,
    *,
    about: str | None = None,
    value: str | None = None,
    like: str | None = None,
    unit: str | None = None,
    scale: str | None = None,
    currency: str | None = None,
    basis: str | None = None,
    period: str | None = None,
) -> dict[str, Any]:
    """사용자 전제를 적는다. 표시는 지금의 전송 모드가 정한다."""
    attrs = {"unit": unit, "scale": scale, "currency": currency, "basis": basis, "period": period}
    given = {k: v for k, v in attrs.items() if v is not None}
    if value is None and (like is not None or given):
        raise ValueError("--like와 속성 인자는 --value와 함께만 준다")
    if like is not None and given:
        raise ValueError("--like와 속성 인자(--unit --scale --currency --basis --period)는 함께 주지 않는다")
    num = None
    if value is not None:
        # 속성은 --like가 가리킨 주장에서 ledger가 복사한다(그 주장의 표시도 물려받는다). 미정: U28.
        num = {"value": _canonical(value, "--value")}
        num.update({k: (_none_or(v) if k in ("currency", "basis") else v) for k, v in given.items()})
        if "scale" in num:
            num["scale"] = _canonical(num["scale"], "--scale")
    request = {"kind": ClaimKind.PREMISE.value, "text": text, "num": num, "about": about, "like": like}
    out = _outcome(store.append(ws, request, Ctx(mode=ws.settings.mode)))
    if about is not None:
        out["about"] = _summary(store.get(ws, about))
    if out["ok"]:
        pid = out["claim"]["claim_id"]
        out["node"], out["node_note"] = premise_node(ws, pid, about)
        if about is not None and store.get(ws, about) is not None:
            from ..ledger import conflict
            out["difference"] = conflict.difference(ws, store.get(ws, about), out["claim"])
    return out


def premise_node(ws: Workspace, premise_id: str, about: str | None) -> tuple[str | None, str | None]:
    """전제의 근거를 찾는 `locate` 마디(T10 요구 23). 부모는 `--about` 주장의 마디, 없으면 가장 최근 뿌리 마디다.
    사용자가 직접 시킨 것이므로 승인 없이 연다. 만들지 못하면 (None, 이유)."""
    tree = agenda_store.load(ws)
    parent = None
    if about is not None:
        parent = (store.get(ws, about) or {}).get("node_id")
    if parent is None or parent not in tree:
        roots = tree.roots()
        parent = roots[-1].node_id if roots else None
    if parent is None:
        return None, "뿌리 마디가 없어 근거 찾기 마디를 만들지 않았다"
    p = store.get(ws, premise_id)
    try:
        n = agenda_store.add_node(ws, parent=parent, kind="locate", question=f"전제의 근거: {p['text'][:80]}",
                                  target={}, origin="user", label=p["label"], basis_claims=[premise_id],
                                  approved=True)
    except (agenda_store.LimitError, ValueError) as e:
        return None, f"근거 찾기 마디를 만들지 않았다: {e}"
    return n.node_id, None


def premise_candidates(ws: Workspace, premise_id: str) -> list[dict[str, Any]]:
    """전제의 근거 찾기 마디에 붙은 사실(사용자가 `tele claim link`로 확정할 후보, # 미정: U35)."""
    nodes = [n.node_id for n in agenda_store.load(ws).nodes.values() if premise_id in (n.basis_claims or [])]
    return [_summary(c) for c in store.current(ws) if c.get("kind") == ClaimKind.FACT and c.get("node_id") in nodes]


def link_premise_facts(ws: Workspace, node_id: str | None, fact_ids: list[str]) -> list[tuple[str, str, str]]:
    """사실이 붙은 마디가 전제의 근거 찾기 마디면 값으로 견줘 잇는다. ((전제, 사실, relation))."""
    if node_id is None:
        return []
    from ..ledger import conflict
    n = agenda_store.get(ws, node_id)
    if n is None:
        return []
    out = []
    for pid in n.basis_claims or []:
        if (store.get(ws, pid) or {}).get("kind") != ClaimKind.PREMISE:
            continue
        for f in fact_ids:
            rel = conflict.link_premise(ws, pid, f)
            if rel:
                out.append((pid, f, rel))
    return out


def _judgeable(ws: Workspace, claim_id: str) -> dict[str, Any]:
    v = LedgerView(store.load(ws))
    claim = v.get(claim_id)
    if claim is None:
        raise ValueError(f"없는 주장이다: {claim_id}")
    if not store.judgeable(claim):
        raise ValueError(f"받아들이기와 기각은 추정, 제안, not_separable인 부재에만 쓴다. {claim_id}는 {claim.get('kind')}다")
    if not v.is_current(claim_id):
        raise ValueError(f"{claim_id}는 현재 판이 아니다. {', '.join(v.superseded_by.get(claim_id, []))}를 판단한다")
    return claim


def accept(ws: Workspace, claim_id: str, reason: str | None = None) -> dict[str, Any]:
    claim = _judgeable(ws, claim_id)
    mark = store.add_mark(ws, claim_id, MarkKind.ACCEPTED, by=MarkBy.USER, reason=reason or None)
    closed: list[str] = []
    node_id = claim.get("node_id")
    if claim.get("kind") == ClaimKind.ABSENCE and node_id:
        # 미정: U36. 사용자가 받아들인 not_separable 부재만 마디를 닫는다. 확인 질문으로 보류했던 마디를 열고 다시 본다
        n = agenda_store.get(ws, node_id)
        if n is not None and n.status == "hold" and n.status_reason == "ask_user":
            agenda_store.set_status(ws, node_id, "open", None)
        closed = [x.node_id for x in close.apply(ws, node_id)]
    return {"claim_id": claim_id, "mark": mark, "closed": closed}


def reject(ws: Workspace, claim_id: str, reason: str) -> dict[str, Any]:
    """기각한다. 그 추정에 기대 보고에서 빠질 제안의 목록을 함께 낸다."""
    claim = _judgeable(ws, claim_id)
    mark = store.add_mark(ws, claim_id, MarkKind.REJECTED, by=MarkBy.USER, reason=reason)
    dropped = []
    if claim.get("kind") == ClaimKind.ESTIMATE:
        dropped = [_summary(c) for c in store.current(ws)
                   if c.get("kind") == ClaimKind.PROPOSAL and claim_id in (c.get("based_on") or [])]
    reopened = [n.node_id for n in close.reopen_affected(ws, [claim_id])]
    return {"claim_id": claim_id, "mark": mark, "dropped_proposals": dropped, "reopened": reopened}


def link(ws: Workspace, a: str, b: str, relation: str) -> dict[str, Any]:
    """전제와 같은 내용의 사실을 잇는다. 전제 줄은 고치지 않는다."""
    rel = Relation(relation)
    if rel not in (Relation.SUPPORTS, Relation.CONTRADICTS):
        raise ValueError("전제와 사실은 supports 또는 contradicts로 잇는다")
    v = LedgerView(store.load(ws))
    pa, fb = v.get(a), v.get(b)
    if pa is None or pa.get("kind") != ClaimKind.PREMISE:
        raise ValueError(f"첫 번째는 사용자 전제의 번호다: {a}")
    if fb is None or fb.get("kind") != ClaimKind.FACT:
        raise ValueError(f"두 번째는 사실의 번호다: {b}")
    mark = store.add_mark(ws, a, MarkKind.LINK, by=MarkBy.USER, link_to=b, relation=rel)
    return {"mark": mark, "premise": _summary(pa), "fact": _summary(fb)}


# ---------------------------------------------------------------- 다시 확인


def _text_sha(ws: Workspace, doc_id: str) -> str:
    texts = [shape.load_text(ws, doc_id, s["section_id"]) for s in shape.list_sections(ws, doc_id)]
    return hashlib.sha256("\n".join(texts).encode("utf-8")).hexdigest()


def _doc_warnings(ws: Workspace) -> list[str]:
    out = []
    for doc_id in ws.doc_ids():
        try:
            meta = shape.load_meta(ws, doc_id)
        except Exception as e:  # noqa: BLE001 - 문서 하나가 망가져도 점검은 이어 간다
            out.append(f"{doc_id}: 문서 정보를 읽지 못했다: {type(e).__name__}: {_first_line(e)}")
            continue
        if not isinstance(meta, dict):
            out.append(f"{doc_id}: 문서 정보가 객체가 아니다")
            continue
        if meta.get("norm_version") != NORM_VERSION:
            out.append(f"{doc_id}: norm_version {meta.get('norm_version')}이 코드의 {NORM_VERSION}과 다르다. "
                       "첫 버전은 다시 적재하지 않는다")
        try:
            if meta.get("text_sha256") and _text_sha(ws, doc_id) != meta["text_sha256"]:
                out.append(f"{doc_id}: 정규화 텍스트가 적재 때와 다르다(text_sha256)")
        except Exception as e:  # noqa: BLE001
            out.append(f"{doc_id}: 정규화 텍스트를 읽지 못했다: {type(e).__name__}: {_first_line(e)}")
    return out


def _structure(claims: list[dict[str, Any]]) -> dict[str, list[str]]:
    """식별자 중복, 없는 대체 대상, 뒤에 적힌 주장을 가리키는 deps."""
    problems: dict[str, list[str]] = {}
    seen: dict[str, dict[str, Any]] = {}
    replaced: dict[str, str] = {}
    for c in claims:
        cid = c.get("claim_id")
        p = problems.setdefault(cid, [])
        if cid in seen:
            p.append("structure: 같은 주장 번호가 두 줄에 있다")
        old = c.get("supersedes")
        if old:
            if old not in seen:
                p.append(f"structure: 대체 대상 {old}가 이 줄보다 앞에 없다")
            elif seen[old].get("kind") != c.get("kind"):
                p.append(f"structure: 대체 대상 {old}의 종류가 다르다")
            if old in replaced:
                p.append(f"structure: {old}를 {replaced[old]}도 대체했다")
            replaced[old] = cid
        for d in c.get("deps") or []:
            if d not in seen:
                p.append(f"structure: deps의 {d}가 이 줄보다 앞에 없다")
        if old and old in (c.get("deps") or []):
            p.append(f"structure: 대체하는 {old}에 기대기도 한다")
        seen.setdefault(cid, c)
    return problems


def verify_all(ws: Workspace) -> dict[str, Any]:
    """장부의 모든 줄을 다시 확인한다. 파일을 고치지 않는다.

    읽지 못한 줄, 모양이 틀린 줄, 확인 중의 예상 밖 오류도 그 줄의 실패로 적고 다음 줄로 간다.
    """
    raw_claims, skipped_claims = jsonl.read_checked(ws.claims_file)
    raw_marks, skipped_marks = jsonl.read_checked(ws.marks_file)
    lines: list[dict[str, Any]] = []
    for name, skipped in (("claims.jsonl", skipped_claims), ("marks.jsonl", skipped_marks)):
        for line_no, why in skipped:
            where = f"{line_no}번째 줄" if line_no else "파일"
            lines.append({"claim_id": None, "ok": False, "problems": [f"unreadable: {name}의 {where}을 읽지 못했다({why})"]})
    # 모양이 틀린 줄은 짚고, 사슬과 구조의 확인에서는 뺀다(한 줄 때문에 전체 확인이 멈추지 않게)
    claims, bad_claims = split_valid(raw_claims, parse_claim)
    for _, r, why in bad_claims:
        cid = r.get("claim_id") if isinstance(r, dict) and isinstance(r.get("claim_id"), str) else None
        lines.append({"claim_id": cid, "ok": False, "problems": [f"schema: {why}"]})
    marks, bad_marks = split_valid(raw_marks, Mark)
    for _, r, why in bad_marks:
        mid = r.get("mark_id") if isinstance(r, dict) else None
        lines.append({"claim_id": None, "ok": False, "problems": [f"mark: {mid or '번호 없는 줄'}의 모양이 틀렸다: {why}"]})
    known = {c["claim_id"]: c for c in claims}
    seen_marks: set[str] = set()
    for m in marks:
        if m["mark_id"] in seen_marks:
            lines.append({"claim_id": None, "ok": False, "problems": [f"mark: {m['mark_id']}가 두 줄에 있다"]})
        seen_marks.add(m["mark_id"])
        for ref in (m["target"], m.get("link_to"), m.get("cause")):
            if ref and is_claim_id(ref) and ref not in known:
                lines.append({"claim_id": None, "ok": False,
                              "problems": [f"mark: {m['mark_id']}가 가리키는 {ref}가 장부에 없다"]})
        target = known.get(m["target"])
        if m["mark"] in (MarkKind.ACCEPTED, MarkKind.REJECTED) and target and not store.judgeable(target):
            lines.append({"claim_id": None, "ok": False,
                          "problems": [f"mark: {m['mark_id']}가 판단을 붙인 {m['target']}는 {target.get('kind')}다"]})
    full = LedgerView(claims, marks)
    calls = verify.load_calls(ws)
    structure = _structure(claims)
    recomputer = deps.Recomputer(ws, full)
    metas: dict[str, dict] = {}

    def meta_of(doc_id: str) -> dict:
        if doc_id not in metas:
            metas[doc_id] = shape.load_meta(ws, doc_id)
        return metas[doc_id]

    for i, c in enumerate(claims):
        cid = c.get("claim_id")
        problems = list(structure.get(cid, []))
        try:
            _check_line(ws, c, i, full, calls, recomputer, meta_of, problems)
        except Exception as e:  # noqa: BLE001 - 점검은 한 줄의 오류로 멈추지 않는다
            problems.append(f"crash: {type(e).__name__}: {_first_line(e)}")
        lines.append({"claim_id": cid, "ok": not problems, "problems": problems})
    return {
        "ok": all(x["ok"] for x in lines),
        "lines": lines,
        "warnings": _doc_warnings(ws),
        "claims": len(claims),
    }


def _first_line(e: BaseException) -> str:
    return (str(e).strip().splitlines() or [""])[0]


def _check_line(ws: Workspace, c: dict[str, Any], i: int, full: LedgerView, calls: dict, recomputer: Any,
                meta_of: Any, problems: list[str]) -> None:
    kind = ClaimKind(c["kind"])
    if kind in UNVERIFIED_KINDS:
        problems.append(f"unchecked: {kind} 주장의 확인은 아직 없다")
    else:
        try:
            req = verify.request_from_claim(c)
            # 그 줄을 쓰기 직전의 장부와 호출 기록으로 본다. 뒤에 쓴 읽기가 범위 문장을 바꾸지 않게 한다
            at = c.get("at") or ""
            before = {k: v for k, v in calls.items() if not at or (v.get("at") or "") <= at}
            refs = verify.Refs(full.prefix(i), before)
            result = verify.check(ws, req, Ctx(mode="external"), refs, recheck=True)
            if isinstance(result, verify.Failed):
                problems.append(f"{result.reason}: {result.detail}")
            else:
                for k, v in result.fields.items():
                    if c.get(k) != v:
                        problems.append(f"stored_mismatch: {k}는 {c.get(k)!r}로 적혔지만 다시 확인하면 {v!r}다")
        except (ValueError, LocError) as e:
            problems.append(f"schema: {_first_line(e)}")
    try:
        want_deps = deps.extract_deps(kind, c)
        if c.get("deps") != want_deps:
            problems.append(f"deps: {c.get('deps')}로 적혔지만 다시 뽑으면 {want_deps}다")
        label, assumed = deps.recompute_flags(ws, c, full, recomputer)
        if c.get("label") != label:
            problems.append(f"label: {c.get('label')}로 적혔지만 다시 계산하면 {label}다")
        if c.get("assumed") != assumed:
            problems.append(f"assumed: {c.get('assumed')}로 적혔지만 다시 계산하면 {assumed}다")
        date = deps.recompute_dates(c, full, meta_of)
        if c.get("published_date") != date:
            problems.append(f"published_date: {c.get('published_date')}로 적혔지만 다시 계산하면 {date}다")
    except deps.StepNotFound as e:
        problems.append(f"label: {e}")
    except (ValueError, LocError, KeyError) as e:
        problems.append(f"chain: {_first_line(e)}")


# ---------------------------------------------------------------- 값 바꾸기(T09)


def follow_sizes(ws: Workspace, pairs: list[tuple[str, str | None]]) -> list[str]:
    """`size`를 준 계산이 새 판이 되면 마디의 `size`도 새 줄로 고친다. 고친 마디의 번호."""
    moved = {old: new for old, new in pairs if new}
    if not moved:
        return []
    out = []
    for n in agenda_store.load(ws).nodes.values():
        if n.size is not None and n.size.claim_id in moved:
            new = store.get(ws, moved[n.size.claim_id])
            agenda_store.update(ws, n.node_id, size={"claim_id": new["claim_id"], "ratio": new["result"]["value"]})
            out.append(n.node_id)
    return out


def set_value(ws: Workspace, claim_id: str, *, value: str | None = None, like: str | None = None,
              unit: str | None = None, scale: str | None = None, currency: str | None = None,
              basis: str | None = None, period: str | None = None) -> dict[str, Any]:
    """사용자 전제와 추정의 값과 속성을 바꾼다. 바뀐 것만 다른 새 줄이 이전 줄을 대체하고, 계산이 다시 돌며,
    기댄 추정과 제안에 `review_needed`(`premise_changed`)가 붙고, 영향받는 마디가 다시 열린다. 사실에는 쓰지 못한다."""
    v = LedgerView(store.load(ws), store.view(ws).marks)
    old = v.get(claim_id)
    if old is None:
        raise ValueError(f"없는 주장이다: {claim_id}")
    kind = old.get("kind")
    if kind == ClaimKind.FACT:
        raise ValueError("사실은 고치지 않는다. 다른 값을 주려면 `tele premise --about "
                         f"{claim_id} --value …`로 사용자 전제를 적는다")
    if kind not in (ClaimKind.PREMISE, ClaimKind.ESTIMATE):
        raise ValueError(f"tele set은 사용자 전제와 추정에만 쓴다. {claim_id}는 {kind}다")
    if not v.is_current(claim_id):
        raise ValueError(f"{claim_id}는 현재 판이 아니다. {', '.join(v.superseded_by.get(claim_id, []))}를 고친다")
    attrs = {"unit": unit, "scale": scale, "currency": currency, "basis": basis, "period": period}
    given = {k: (_none_or(x) if k in ("currency", "basis") else x) for k, x in attrs.items() if x is not None}
    if like is not None and given:
        raise ValueError("--like와 속성 인자는 함께 주지 않는다")
    if value is None and like is None and not given:
        raise ValueError("바꿀 값(--value, --like, 속성 인자)이 없다")
    req = verify.request_from_claim(old)
    req["supersedes"] = claim_id
    if kind == ClaimKind.PREMISE:
        num = dict(req.get("num") or {})
        if not num and value is None:
            raise ValueError("수치가 아닌 전제에는 --value를 함께 준다")
        if value is not None:
            num["value"] = _canonical(value, "--value")
        if like is not None:
            num = {"value": num["value"]}
            req["like"] = like
        elif given:
            if req.get("like"):
                n = old.get("num") or {}
                num.update({k: n.get(k) for k in ("unit", "scale", "currency", "basis", "period")})
                req["like"] = None
            num.update(given)
            if "scale" in num and num["scale"] not in (None, "unknown"):
                num["scale"] = _canonical(num["scale"], "--scale")
        req["num"] = num
        ctx = Ctx(node_id=old.get("node_id"), mode=ws.settings.mode)
    else:
        if given:
            raise ValueError("추정의 속성은 --like로만 바꾼다(코드가 그 주장에서 복사한다)")
        val = dict(req.get("value") or {})
        if value is not None:
            val = {"num": _canonical(value, "--value"), "low": None, "high": None, "label": None}
        req["value"] = val
        if like is not None:
            req["like"] = like
        # 붙은 마디를 잇는다. 사용자가 친 값은 지금 모드의 표시를 갖는다(이전 줄의 표시는 deps.fill이 잇는다)
        ctx = Ctx(node_id=old.get("node_id"), mode=ws.settings.mode if value is not None else None)
    r = store.append(ws, req, ctx)
    out = _outcome(r)
    if not r.ok:
        return out
    new_id = r.claim_id
    redone = r.recomputed or []
    view = store.view(ws)
    marked = []
    for c in deps.dependents(ws, new_id, view) + deps.dependents(ws, claim_id, view):
        if c.get("kind") in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL) and c["claim_id"] not in marked:
            store.add_mark(ws, c["claim_id"], MarkKind.REVIEW_NEEDED, by=MarkBy.CODE, reason="premise_changed",
                           cause=claim_id)
            marked.append(c["claim_id"])
    sizes = follow_sizes(ws, redone)
    reopened = [n.node_id for n in close.reopen_affected(ws, [claim_id, *[o for o, _ in redone]])]
    out.update({"recomputed": [{"old": o, "new": n} for o, n in redone], "review_marked": marked,
                "sizes": sizes, "reopened": reopened})
    return out


def _with_value(c: dict[str, Any], value: str) -> dict[str, Any]:
    c = json.loads(json.dumps(c))
    kind = c.get("kind")
    if kind in (ClaimKind.FACT, ClaimKind.PREMISE) and c.get("num"):
        c["num"]["value"] = value
    elif kind == ClaimKind.ESTIMATE:
        c["value"] = {"num": value, "low": None, "high": None, "label": None}
    elif kind == ClaimKind.CALC:
        c["result"]["value"] = value
    else:
        raise ValueError(f"{c.get('claim_id')}는 값을 바꿀 수 있는 수치 주장이 아니다")
    return c


def whatif(ws: Workspace, assignments: dict[str, str]) -> dict[str, Any]:
    """같은 계산을 메모리에서만 돌린다. 어떤 파일에도 쓰지 않는다."""
    from ..ledger import calc as calc_mod

    view = store.view(ws)
    cur = {c["claim_id"]: c for c in view.current()}
    changed: dict[str, dict[str, Any]] = {}
    for cid, val in assignments.items():
        if cid not in cur:
            raise ValueError(f"현재 판의 주장이 아니다: {cid}")
        changed[cid] = _with_value(cur[cid], _canonical(val, cid))
    rows = []
    failed = []
    for cid in sorted(cur):
        c = cur[cid]
        if c.get("kind") != ClaimKind.CALC or not any(d in changed for d in c.get("deps") or []):
            continue
        get = lambda x: changed.get(x) or cur.get(x) or view.get(x)  # noqa: E731
        try:
            tree_ = calc_mod.parse(c["expr"], (c.get("inputs") or {}).keys())
            o = calc_mod.evaluate(tree_, {n: get(x) for n, x in c["inputs"].items()})
            t = c.get("test")
            test = calc_mod.apply_test(o, t["op"], get(t["threshold"])) if t else None
        except calc_mod.CalcError as e:
            failed.append({"claim_id": cid, "reason": e.reason, "detail": e.detail})
            continue
        new = json.loads(json.dumps(c))
        new["result"] = o.result
        new["test"] = test
        changed[cid] = new
        rows.append({"claim_id": cid, "old": c["result"]["value"], "new": o.result["value"],
                     "unit": o.result["unit"], "satisfied": (test or {}).get("satisfied")})
    review = sorted({d["claim_id"] for k in changed for d in deps.dependents(ws, k, view)
                     if d.get("kind") in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL)})
    return {"changed": list(assignments), "calcs": rows, "failed": failed, "review_needed": review}
