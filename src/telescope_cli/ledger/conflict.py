"""충돌, 변화, 기준 다름, 대체의 구분(02의 "표시의 전파", marks의 `link`). 모델과 네트워크를 쓰지 않는다.

- `normalize_item`: 대응의 `name` 기준과 충돌 판정이 쓰는 정규화 하나.
- `classify`: 현재 판의 수치 사실 둘을 `amends`, `changes`, `basis_differs`, `conflicts` 가운데 하나로 가른다.
- `find_amended`: 정정 자료의 사실이 대체할 이전 사실(`ledger.store.append`가 쓰기 전에 부른다).
- `on_new_fact`, `on_new_absence`: 쓴 뒤에 `link`를 적는다. 같은 쌍의 같은 연결은 두 번 적지 않는다.
- `link_premise`: 수치 전제와 사실을 값으로 견줘 `supports`·`contradicts`로 잇는다(# 미정: U35).
- `compare_new_doc`: 적재 뒤의 비교 알림. `agenda`를 불러오지 않는다(다시 열기는 부른 쪽이 한다).

수치가 아닌 사실의 충돌과 변화는 가르지 않는다(# 미정: U33). 충돌은 어느 쪽도 대체하지 않는다.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from ..ingest import shape
from ..ingest.shape import LocError
from ..workspace import Workspace
from .schema import UNKNOWN, ClaimKind, LedgerView, MarkBy, MarkKind, ReviewReason, period_bounds, read_claims, read_marks

RELATIONS = ("amends", "changes", "basis_differs", "conflicts")


def normalize_item(item: str | None) -> str:
    """공백 제거, 소문자화, 괄호 안 글 제거."""
    t = re.sub(r"\([^)]*\)", "", item or "")
    return re.sub(r"\s+", "", t).lower()


def _doc(c: dict[str, Any]) -> str:
    return str(c.get("loc") or "").split("#", 1)[0]


def _meta(ws: Workspace, doc_id: str, cache: dict[str, dict] | None = None) -> dict[str, Any]:
    if cache is not None and doc_id in cache:
        return cache[doc_id]
    try:
        m = shape.load_meta(ws, doc_id)
    except (LocError, OSError, json.JSONDecodeError):
        m = {}
    if cache is not None:
        cache[doc_id] = m
    return m


def is_numeric_fact(c: dict[str, Any] | None) -> bool:
    return bool(c) and c.get("kind") == ClaimKind.FACT and isinstance(c.get("num"), dict) \
        and c["num"].get("value") is not None


def scaled(c: dict[str, Any]) -> Decimal | None:
    """배수를 곱한 값. 배수를 모르면 None."""
    num = c.get("num") or {}
    try:
        return Decimal(str(num.get("value"))) * Decimal(str(num.get("scale")))
    except (InvalidOperation, TypeError, ValueError):
        return None


def diff(a: dict[str, Any], b: dict[str, Any]) -> Decimal | None:
    """배수를 맞춘 두 값의 |차이|. 단위나 통화가 다르거나 배수를 모르면 None."""
    na, nb = a.get("num") or {}, b.get("num") or {}
    if na.get("unit") != nb.get("unit") or na.get("currency") != nb.get("currency"):
        return None
    va, vb = scaled(a), scaled(b)
    if va is None or vb is None:
        return None
    return abs(va - vb)


def same_item(a: dict[str, Any], b: dict[str, Any]) -> bool:
    ia, ib = normalize_item(a.get("item")), normalize_item(b.get("item"))
    return bool(ia) and ia == ib and a.get("subject") is not None and a.get("subject") == b.get("subject")


def _amends(ws: Workspace, a: dict[str, Any], b: dict[str, Any], cache: dict | None) -> bool:
    da, db = _doc(a), _doc(b)
    am = ((_meta(ws, da, cache).get("attrs") or {}).get("amends"))
    bm = ((_meta(ws, db, cache).get("attrs") or {}).get("amends"))
    return (am is not None and am == db) or (bm is not None and bm == da)


def classify(ws: Workspace, a: dict[str, Any], b: dict[str, Any], *, cache: dict | None = None) -> str | None:
    """두 수치 사실의 관계(01의 순서표). 가르지 않으면 None."""
    if not (is_numeric_fact(a) and is_numeric_fact(b)) or a.get("claim_id") == b.get("claim_id"):
        return None
    if not same_item(a, b):
        return None
    pa, pb = a.get("period"), b.get("period")
    ba, bb = (a.get("num") or {}).get("basis"), (b.get("num") or {}).get("basis")
    if pa in (None, UNKNOWN) or pb in (None, UNKNOWN) or UNKNOWN in (ba, bb):
        return None
    if pa == pb and ba == bb and _amends(ws, a, b, cache):
        return "amends"
    d = diff(a, b)
    if pa != pb:
        return "changes" if d is not None and d != 0 else None
    if ba != bb:
        return "basis_differs"
    if d is not None and d != 0:
        return "conflicts"
    return None


def _linked(view: LedgerView, a: str, b: str, relation: str) -> bool:
    for m in view.marks:
        if m.get("mark") != MarkKind.LINK or m.get("relation") != relation:
            continue
        if {m.get("target"), m.get("link_to")} == {a, b}:
            return True
    return False


def _view(ws: Workspace) -> LedgerView:
    return LedgerView(read_claims(ws.claims_file), read_marks(ws.marks_file))


def _link(ws: Workspace, view: LedgerView, a: str, b: str, relation: str) -> bool:
    from . import store
    if _linked(view, a, b, relation):
        return False
    store.add_mark(ws, a, MarkKind.LINK, by=MarkBy.CODE, link_to=b, relation=relation)
    view.marks.append({"mark": MarkKind.LINK, "target": a, "link_to": b, "relation": relation})
    return True


# ---------------------------------------------------------------- 쓰기 전후


def find_amended(ws: Workspace, fields: dict[str, Any], meta: dict[str, Any] | None,
                 view: LedgerView | None = None) -> str | None:
    """정정 자료의 사실 요청(확인을 통과한 필드)이 대체할 이전 사실. 같은 대상, 항목, 기간, 기준인 현재 판 사실."""
    amends = ((meta or {}).get("attrs") or {}).get("amends")
    if not amends or not fields.get("num"):
        return None
    view = view or _view(ws)
    new = {"kind": "fact", "subject": fields.get("subject"), "item": fields.get("item"),
           "period": fields.get("period"), "num": fields.get("num"), "claim_id": None}
    for c in view.current():
        if not is_numeric_fact(c) or _doc(c) != amends:
            continue
        if same_item(new, c) and c.get("period") == new["period"] \
                and (c.get("num") or {}).get("basis") == (new["num"] or {}).get("basis"):
            return c["claim_id"]
    return None


def on_new_fact(ws: Workspace, claim: dict[str, Any]) -> list[tuple[str, str]]:
    """새 사실과 나머지 현재 판 사실 사이의 연결을 적는다. ((relation, 상대 주장))의 목록(새로 적은 것만)."""
    if not is_numeric_fact(claim):
        return []
    view = _view(ws)
    cache: dict[str, dict] = {}
    out: list[tuple[str, str]] = []
    old = claim.get("supersedes")
    if old and view.get(old) is not None and _amends(ws, claim, view.get(old), cache):
        if _link(ws, view, claim["claim_id"], old, "amends"):
            out.append(("amends", old))
    for c in view.current():
        if c.get("claim_id") == claim["claim_id"]:
            continue
        rel = classify(ws, claim, c, cache=cache)
        if rel is not None and _link(ws, view, claim["claim_id"], c["claim_id"], rel):
            out.append((rel, c["claim_id"]))
    return out


def _before(p: str, q: str) -> bool:
    try:
        return period_bounds(p)[1] < period_bounds(q)[0]
    except ValueError:
        return False


def on_new_absence(ws: Workspace, claim: dict[str, Any]) -> list[tuple[str, str]]:
    """사라진 항목(# 미정: U34): `not_found` 부재와 대상·항목이 같고 기간이 앞선 현재 판 사실을 `changes`로 잇는다."""
    if claim.get("kind") != ClaimKind.ABSENCE or claim.get("type") != "not_found":
        return []
    period = claim.get("period")
    if not period or not normalize_item(claim.get("item")) or claim.get("subject") is None:
        return []
    view = _view(ws)
    out = []
    for c in view.current():
        if c.get("kind") != ClaimKind.FACT or not same_item(claim, c):
            continue
        if c.get("period") and _before(c["period"], period):
            if _link(ws, view, c["claim_id"], claim["claim_id"], "changes"):
                out.append(("changes", c["claim_id"]))
    return out


def link_premise(ws: Workspace, premise_id: str, fact_id: str) -> str | None:
    """수치 전제와 사실이 대상, 항목, 기간, 기준이 같으면 값을 견줘 `supports`·`contradicts`로 잇는다(# 미정: U35)."""
    view = _view(ws)
    p, f = view.get(premise_id), view.get(fact_id)
    if not p or not f or p.get("kind") != ClaimKind.PREMISE or not is_numeric_fact(f):
        return None
    pn = p.get("num") or {}
    if pn.get("value") is None:
        return None
    # 전제에 대상과 항목이 없으면 속성을 복사한 주장(like) 또는 반박하는 주장(about)의 것으로 본다(# 미정: U35)
    ref = view.get(p.get("like") or "") or view.get(p.get("about") or "") or {}
    pv = {"subject": p.get("subject") or ref.get("subject"), "item": p.get("item") or ref.get("item")}
    period = p.get("period") or (pn.get("period") if pn.get("period") != UNKNOWN else None) or ref.get("period")
    if not same_item(pv, f) or period != f.get("period"):
        return None
    if pn.get("basis") != (f.get("num") or {}).get("basis"):
        return None
    d = diff({"num": pn}, f)
    if d is None:
        return None
    rel = "supports" if d == 0 else "contradicts"
    _link(ws, view, premise_id, fact_id, rel)
    return rel


def difference(ws: Workspace, about: dict[str, Any], premise: dict[str, Any]) -> dict[str, Any]:
    """`tele premise --about`의 차이(이전 값 → 전제 값). 수치가 아니면 두 글을 나란히 둔다."""
    pn = premise.get("num") or {}
    if is_numeric_fact(about) and pn.get("value") is not None:
        an = about.get("num") or {}
        d = diff({"num": pn}, about)
        return {"numeric": True, "before": an.get("value"), "after": pn.get("value"),
                "unit": an.get("unit"), "scale": an.get("scale"),
                "diff": None if d is None else format(d.normalize(), "f"),
                "aligned": d is not None}
    return {"numeric": False, "before": about.get("quote") or about.get("text"), "after": premise.get("text")}


# ---------------------------------------------------------------- 자료를 넣을 때의 비교


def _rows(ws: Workspace, doc_id: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for s in shape.list_sections(ws, doc_id):
        if s.get("kind") != "table":
            continue
        t = shape.load_table(ws, doc_id, s["section_id"]) or {}
        for r in t.get("rows") or []:
            out.append((f"{doc_id}#{s['section_id']}.{r['r']}", r))
    return out


def _same_entity(m1: dict[str, Any], m2: dict[str, Any]) -> bool:
    if m1.get("entity_code") and m1.get("entity_code") == m2.get("entity_code"):
        return True
    e1, e2 = normalize_item(m1.get("entity")), normalize_item(m2.get("entity"))
    return bool(e1) and e1 == e2


def compare_new_doc(ws: Workspace, doc_id: str) -> list[dict[str, Any]]:
    """새로 적재한 문서와 기존 장부를 견준 알림. 모델 없이 한다. 알림: `{"kind", "claim_id"|"loc", "text"}`."""
    from . import deps, store
    from ..search import catalog

    notices: list[dict[str, Any]] = []
    rev = catalog.corpus_rev(ws)
    for cid in deps.mark_corpus_changed(ws, rev):
        notices.append({"kind": "corpus_changed", "claim_id": cid,
                        "text": f"부재 {cid}의 탐색 범위 뒤에 자료가 늘었다(재검토)"})
    meta = _meta(ws, doc_id)
    amends = (meta.get("attrs") or {}).get("amends")
    view = _view(ws)
    if amends:
        for c in view.current():
            if c.get("kind") != ClaimKind.FACT or _doc(c) != amends:
                continue
            st = view.marks_of(c["claim_id"])
            if st.review_needed and (st.review or {}).get("reason") == ReviewReason.AMENDED:
                continue
            store.add_mark(ws, c["claim_id"], MarkKind.REVIEW_NEEDED, by=MarkBy.CODE, reason=ReviewReason.AMENDED)
            notices.append({"kind": "amended", "claim_id": c["claim_id"],
                            "text": f"{c['claim_id']}의 문서 {amends}를 {doc_id}가 정정했다(재검토)"})
    cache: dict[str, dict] = {doc_id: meta}
    rows = _rows(ws, doc_id)
    if rows:
        for c in view.current():
            if not is_numeric_fact(c) or _doc(c) == doc_id:
                continue
            if not _same_entity(meta, _meta(ws, _doc(c), cache)):
                continue
            key = normalize_item(c.get("item"))
            for loc, r in rows:
                if key and normalize_item(r.get("label")) == key:
                    notices.append({"kind": "compare", "claim_id": c["claim_id"], "loc": loc,
                                    "text": f"{c['claim_id']}({c.get('item')})와 견줄 행: {loc}"})
    return notices


# ---------------------------------------------------------------- 충돌의 표시 순서(T12)

_RANK = {
    "assurance": {"audited": 0, "reviewed": 1, "none": 2, "unknown": 3},
    "primary": {True: 0, False: 1, "unknown": 2},
    "author_role": {"regulator": 0, "auditor": 1, "party": 2, "third_party": 3, "unknown": 4},
}


def display_order(ws: Workspace, claims: list[dict[str, Any]], order: list[str] | None = None) -> list[dict[str, Any]]:
    """충돌한 주장들을 보일 순서. `order`는 출처 속성의 우선순위(`packs.priority_order`)이고 없으면 발행일 순이다.
    순서만 바꾸고 어느 쪽도 빼지 않는다. 발행일은 늦은 것이 앞이다."""
    order = list(order or ["published_date"])
    cache: dict[str, dict] = {}

    def key(c: dict[str, Any]) -> tuple:
        meta = _meta(ws, _doc(c), cache) if c.get("loc") else {}
        attrs = (meta or {}).get("attrs") or {}
        out: list[Any] = []
        for a in order:
            if a == "published_date":
                d = c.get("published_date") or ""
                out.append(tuple(-ord(ch) for ch in d))
            else:
                out.append(_RANK.get(a, {}).get(attrs.get(a, "unknown"), 9))
        out.append(c.get("claim_id") or "")
        return tuple(out)

    return sorted(claims, key=key)


__all__ = ["display_order", "RELATIONS", "classify", "compare_new_doc", "diff", "difference", "find_amended", "is_numeric_fact",
           "link_premise", "normalize_item", "on_new_absence", "on_new_fact", "same_item", "scaled"]
