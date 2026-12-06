from __future__ import annotations

import pytest

from telescope_cli import jsonl
from telescope_cli.agenda import close, store
from telescope_cli.ledger import store as ledger
from telescope_cli.ledger.schema import Ctx


def node(ws, kind, *, parent=None, target=None, scope=None, approved=True, q="질문"):
    return store.add_node(ws, parent=parent, kind=kind, question=q, origin="user", label="public",
                          target=target, scope=scope, approved=approved,
                          trigger={"type": "question"} if parent is None else None)


def fact(ws, doc, u, node_id, **kw):
    req = {"kind": "fact", "loc": f"{doc}#s0002.{u}", "speaker": "party", "nature": kw.pop("nature", "actual"), **kw}
    r = ledger.append(ws, req, Ctx(node_id=node_id, mode="external"))
    assert r.ok, r
    return r.claim_id


def cell(ws, doc, node_id, **kw):
    r = ledger.append(ws, {"kind": "fact", "loc": f"{doc}#s0003.r001.c02", "speaker": "party", "nature": "actual",
                           **kw}, Ctx(node_id=node_id))
    assert r.ok, r
    return r.claim_id


def estimate(ws, based_on, call, node_id, **kw):
    req = {"kind": "estimate", "text": "t", "based_on": based_on, "premises": ["p"], "value": {"label": "증가"},
           "target_time": "2026", "falsifier": "f", "counter": {"calls": [call]}, **kw}
    r = ledger.append(ws, req, Ctx(node_id=node_id))
    assert r.ok, r
    return r.claim_id


def proposal(ws, based_on, call, node_id):
    r = ledger.append(ws, {"kind": "proposal", "text": "t", "based_on": based_on, "counter": {"calls": [call]},
                           "unverified": []}, Ctx(node_id=node_id))
    assert r.ok, r
    return r.claim_id


def check(ws, n):
    return close.check(ws, store.get(ws, n.node_id))


# ---------------------------------------------------------------- 종류별


def test_locate(ws, basic_doc) -> None:
    n = node(ws, "locate")
    d, missing = check(ws, n)
    assert d is None and missing
    f = fact(ws, basic_doc, "u004", n.node_id)
    d, _ = check(ws, n)
    assert d.status == "answered" and d.status_reason == "claims" and d.closed_by == (f,)


def test_locate_by_confirmed_match(ws, basic_doc, raw_claim) -> None:
    n = node(ws, "locate")
    other = node(ws, "locate")
    a = fact(ws, basic_doc, "u004", other.node_id)
    b = fact(ws, basic_doc, "u005", other.node_id)
    m = raw_claim("match", node_id=n.node_id, deps=[a, b])
    assert check(ws, n)[0].closed_by == (m,)


def test_value(ws, table_doc, basic_doc, raw_claim) -> None:
    n = node(ws, "value")
    cell(ws, table_doc, n.node_id)                    # 속성이 unknown인 수치 사실
    fact(ws, basic_doc, "u004", n.node_id)            # 수가 아닌 사실
    d, missing = check(ws, n)
    assert d is None and any("unknown" in m for m in missing)
    known = {"unit": "원", "scale": "100000000", "currency": "KRW", "basis": "consolidated", "period": "2026Q3"}
    c = raw_claim("fact", node_id=n.node_id, loc=f"{table_doc}#s0003.r001.c02", quote="1,234", speaker="party",
                  nature="actual", num={"raw": "1,234", "value": "1234", "restated": "not_marked",
                                         "src": {}, **known})
    assert check(ws, n)[0].closed_by == (c,)
    n2 = node(ws, "value")
    raw_claim("calc", node_id=n2.node_id, aligned=False)
    assert check(ws, n2)[0] is None
    k = raw_claim("calc", node_id=n2.node_id)
    assert check(ws, n2)[0].closed_by == (k,)


def test_match_needs_confirmed(ws, basic_doc, raw_claim) -> None:
    n = node(ws, "match")
    other = node(ws, "locate")
    a = fact(ws, basic_doc, "u004", other.node_id)
    b = fact(ws, basic_doc, "u005", other.node_id)
    raw_claim("match", node_id=n.node_id, deps=[a, b], decision="ambiguous")
    fact(ws, basic_doc, "u006", n.node_id)               # 사실만으로는 match가 닫히지 않는다
    d, missing = check(ws, n)
    assert d is None and any("ambiguous" in m for m in missing)
    m = raw_claim("match", node_id=n.node_id, deps=[a, b])
    assert check(ws, n)[0].closed_by == (m,)


def test_criterion_needs_term_fact_and_calc_with_test(ws, basic_doc, raw_claim) -> None:
    n = node(ws, "criterion")
    t = fact(ws, basic_doc, "u004", n.node_id, nature="term")
    assert check(ws, n)[0] is None
    raw_claim("calc", node_id=n.node_id, deps=[t])                       # test 없음
    assert check(ws, n)[0] is None
    test = {"op": "<=", "threshold": t, "satisfied": True, "headroom": "1"}
    a = fact(ws, basic_doc, "u005", n.node_id)                           # actual 사실에 기댄 계산은 안 된다
    raw_claim("calc", node_id=n.node_id, deps=[a], test=test)
    assert check(ws, n)[0] is None
    k = raw_claim("calc", node_id=n.node_id, deps=[t], test=test)
    assert check(ws, n)[0].closed_by == (t, k)


def test_estimate(ws, basic_doc, counter_call, raw_claim) -> None:
    n = node(ws, "estimate")
    f = fact(ws, basic_doc, "u004", None)
    assert check(ws, n)[0] is None
    raw_claim("estimate", node_id=n.node_id, deps=[f], assumed=True, text="t", based_on=[f], premises=["p"],
              value={"num": None, "low": None, "high": None, "label": "x"}, like=None, unit="unknown",
              scale="unknown", currency="unknown", basis="unknown", target_time="2026", falsifier="f",
              counter={"calls": [], "claims": [], "scope_text": None}, scenario=None)
    assert check(ws, n)[0] is None                    # 반증 탐색 기록이 없다
    e = estimate(ws, [f], counter_call(), n.node_id)
    assert check(ws, n)[0].closed_by == (e,)


def test_options(ws, basic_doc, counter_call) -> None:
    n = node(ws, "options")
    call = counter_call()
    f = fact(ws, basic_doc, "u004", None)
    e = estimate(ws, [f], call, None)
    assert check(ws, n)[0] is None
    p = proposal(ws, [e], call, n.node_id)
    assert check(ws, n)[0].closed_by == (p,)
    ledger.add_mark(ws, e, "rejected", by="user", reason="약함")
    assert check(ws, n)[0] is None


def test_compare_closes_when_children_not_open(ws) -> None:
    n = node(ws, "compare")
    d, missing = check(ws, n)
    assert d is None and missing
    a = node(ws, "value", parent=n.node_id)
    b = node(ws, "value", parent=n.node_id)
    store.set_status(ws, a.node_id, "answered", "claims", ["c000001"])
    assert check(ws, n)[0] is None
    store.set_status(ws, b.node_id, "limit", "node_steps")
    d, _ = check(ws, n)
    assert d.status == "answered" and d.closed_by == ("c000001",)


def test_not_found_and_answered_wins(ws, basic_doc, raw_claim) -> None:
    n = node(ws, "locate")
    ab = raw_claim("absence", node_id=n.node_id)
    d, _ = check(ws, n)
    assert d.status == "not_found" and d.status_reason == "absence" and d.closed_by == (ab,)
    f = fact(ws, basic_doc, "u004", n.node_id)
    d, _ = check(ws, n)
    assert d.status == "answered" and d.closed_by == (f,)
    # estimate와 options는 부재로 닫지 않는다
    e = node(ws, "estimate")
    raw_claim("absence", node_id=e.node_id)
    assert check(ws, e)[0] is None


def test_not_separable_counts_only_after_accepted(ws, raw_claim) -> None:
    n = node(ws, "value")
    ab = raw_claim("absence", node_id=n.node_id, type="not_separable", structural_basis=[])
    assert check(ws, n)[0] is None
    # 받아들이는 명령은 T10이 더한다. 여기서는 표시 줄을 직접 쓴다.
    jsonl.append(ws.marks_file, {"mark_id": "m000001", "target": ab, "mark": "accepted", "by": "user",
                                 "reason": None, "cause": None, "link_to": None, "relation": None})
    assert check(ws, n)[0].closed_by == (ab,)


# ---------------------------------------------------------------- 닫는 주장의 조건


def test_subject_must_match_target(ws, basic_doc) -> None:
    n = node(ws, "locate", target={"entities": ["e000001"]})
    fact(ws, basic_doc, "u004", n.node_id, subject="e000002")
    fact(ws, basic_doc, "u005", n.node_id)                  # subject null
    assert check(ws, n)[0] is None
    f = fact(ws, basic_doc, "u006", n.node_id, subject="e000001")
    assert check(ws, n)[0].closed_by == (f,)


def test_period_must_be_inside_scope(ws, basic_doc) -> None:
    n = node(ws, "locate", scope={"period_from": "2026Q1", "period_to": "2026Q2"})
    fact(ws, basic_doc, "u004", n.node_id, period="2026Q3")
    fact(ws, basic_doc, "u005", n.node_id)                  # period null
    fact(ws, basic_doc, "u006", n.node_id, period="2026")   # 범위보다 넓다
    assert check(ws, n)[0] is None
    f = fact(ws, basic_doc, "u007", n.node_id, period="2026Q2")
    assert check(ws, n)[0].closed_by == (f,)


def test_review_needed_and_superseded_not_counted(ws, basic_doc, counter_call) -> None:
    n = node(ws, "estimate")
    f = fact(ws, basic_doc, "u004", None)
    e = estimate(ws, [f], counter_call(), n.node_id)
    ledger.add_mark(ws, e, "review_needed", by="code", reason="corpus_changed")
    assert check(ws, n)[0] is None
    ledger.add_mark(ws, e, "reviewed", by="user")
    assert check(ws, n)[0] is not None
    l2 = node(ws, "locate")
    g = fact(ws, basic_doc, "u005", l2.node_id)
    fact(ws, basic_doc, "u005", None, supersedes=g)     # 대체한 줄은 다른 마디에 붙었다
    assert check(ws, l2)[0] is None


def test_extra_raises_the_bar(ws, basic_doc) -> None:
    n = node(ws, "locate")
    fact(ws, basic_doc, "u004", n.node_id)
    assert close.check(ws, store.get(ws, n.node_id), extra=1)[0] is None
    fact(ws, basic_doc, "u005", n.node_id)
    assert close.check(ws, store.get(ws, n.node_id), extra=1)[0] is not None
    with pytest.raises(ValueError):
        close.check(ws, store.get(ws, n.node_id), extra=-1)


# ---------------------------------------------------------------- apply와 reopen_affected


def test_apply_skips_unapproved_and_non_open(ws, basic_doc) -> None:
    n = node(ws, "locate", approved=False)
    fact(ws, basic_doc, "u004", n.node_id)
    assert close.apply(ws, n.node_id) == [] and store.get(ws, n.node_id).status == "open"
    h = node(ws, "locate")
    fact(ws, basic_doc, "u005", h.node_id)
    store.set_status(ws, h.node_id, "hold", "user_hold")
    assert close.apply(ws, h.node_id) == [] and store.get(ws, h.node_id).status == "hold"


def test_apply_climbs_to_parent(ws, basic_doc) -> None:
    r = node(ws, "locate")
    a = node(ws, "locate", parent=r.node_id)
    b = node(ws, "locate", parent=r.node_id)
    fa = fact(ws, basic_doc, "u004", a.node_id)
    assert [x.node_id for x in close.apply(ws, a.node_id)] == [a.node_id]
    assert store.get(ws, r.node_id).status == "open"          # b가 열려 있다
    fact(ws, basic_doc, "u005", r.node_id)                    # 자식이 있는 마디에는 종류별 조건을 쓰지 않는다
    assert close.check(ws, store.get(ws, r.node_id))[0] is None
    fb = fact(ws, basic_doc, "u006", b.node_id)
    assert [x.node_id for x in close.apply(ws, b.node_id)] == [b.node_id, r.node_id]
    assert store.get(ws, r.node_id).closed_by == [fa, fb]
    with pytest.raises(ValueError):
        close.apply(ws, "a0099")


def test_held_child_counts_as_not_open(ws, basic_doc) -> None:
    r = node(ws, "locate")
    a = node(ws, "locate", parent=r.node_id)
    b = node(ws, "locate", parent=r.node_id)
    store.set_status(ws, b.node_id, "hold", "user_drop")
    fa = fact(ws, basic_doc, "u004", a.node_id)
    assert [x.node_id for x in close.apply(ws, a.node_id)] == [a.node_id, r.node_id]
    assert store.get(ws, r.node_id).closed_by == [fa]


def test_supersede_reopens_node_and_closed_parent(ws, basic_doc) -> None:
    r = node(ws, "locate")
    a = node(ws, "locate", parent=r.node_id, target={"entities": ["e000001"]})
    f = fact(ws, basic_doc, "u004", a.node_id, subject="e000001")
    close.apply(ws, a.node_id)
    assert store.get(ws, r.node_id).status == "answered"
    # 대체한 사실은 대상이 없어 닫는 주장이 되지 못한다
    fact(ws, basic_doc, "u004", a.node_id, supersedes=f)
    reopened = [n.node_id for n in close.reopen_affected(ws, [f])]
    assert set(reopened) == {a.node_id, r.node_id}
    assert store.get(ws, a.node_id).status == "open" and store.get(ws, a.node_id).closed_by == []
    assert store.get(ws, r.node_id).status == "open"


def test_supersede_with_still_valid_claim_keeps_closed(ws, basic_doc) -> None:
    a = node(ws, "locate")
    f = fact(ws, basic_doc, "u004", a.node_id)
    close.apply(ws, a.node_id)
    g = fact(ws, basic_doc, "u004", a.node_id, supersedes=f)
    assert close.reopen_affected(ws, [f]) == []
    n = store.get(ws, a.node_id)
    assert n.status == "answered" and n.closed_by == [g]


def test_reject_estimate_reopens_options(ws, basic_doc, counter_call) -> None:
    n = node(ws, "options")
    call = counter_call()
    f = fact(ws, basic_doc, "u004", None)
    e = estimate(ws, [f], call, None)
    proposal(ws, [e], call, n.node_id)
    close.apply(ws, n.node_id)
    assert store.get(ws, n.node_id).status == "answered"
    ledger.add_mark(ws, e, "rejected", by="user", reason="약함")
    assert [x.node_id for x in close.reopen_affected(ws, [e])] == [n.node_id]
    assert store.get(ws, n.node_id).status == "open"


def test_nothing_closes_without_claims(ws) -> None:
    """장부의 주장 없이는 어떤 잎 마디도 닫히지 않는다."""
    for kind in ("locate", "value", "match", "criterion", "compare", "estimate", "options"):
        n = node(ws, kind)
        assert close.check(ws, n)[0] is None
        assert close.apply(ws, n.node_id) == []



def test_ambiguous_match_blocks_not_found(ws, basic_doc, raw_claim) -> None:
    n = node(ws, "match")
    other = node(ws, "locate")
    a = fact(ws, basic_doc, "u004", other.node_id)
    b = fact(ws, basic_doc, "u005", other.node_id)
    raw_claim("match", node_id=n.node_id, deps=[a, b], decision="ambiguous")
    raw_claim("absence", node_id=n.node_id)
    d, missing = check(ws, n)
    assert d is None and missing                       # 01: 후보가 여럿 남으면 찾지 못함으로도 닫지 않는다
