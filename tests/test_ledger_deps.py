from __future__ import annotations

import pytest

from telescope_cli import jsonl
from telescope_cli.ledger import deps, store
from telescope_cli.ledger.schema import Ctx, LedgerView


def fact(loc: str, **kw):
    return {"kind": "fact", "loc": loc, "speaker": "party", "nature": "actual", **kw}


def est(based_on, call, **kw):
    req = {"kind": "estimate", "text": "t", "based_on": based_on, "premises": ["p"], "value": {"label": "증가"},
           "target_time": "2026", "falsifier": "f", "counter": {"calls": [call]}}
    req.update(kw)
    return req


def prop(based_on, call):
    return {"kind": "proposal", "text": "t", "based_on": based_on, "counter": {"calls": [call]}, "unverified": []}


@pytest.fixture
def docs(ingest_fixture):
    pub = ingest_fixture("generic_basic.xml", date="2026-11-01").doc_id
    internal = ingest_fixture("generic_table.xml", date="2026-11-20", label="internal").doc_id
    return {"pub": pub, "int": internal}


# ---------------------------------------------------------------- 표시와 가정 포함


def test_labels(ws, docs, counter_call, step_ctx) -> None:
    call = counter_call()
    pub = store.append(ws, fact(f"{docs['pub']}#s0002.u004")).claim
    internal = store.append(ws, fact(f"{docs['int']}#s0003.r001.c02")).claim
    assert pub["label"] == "public" and internal["label"] == "internal"
    assert pub["assumed"] is False and internal["assumed"] is False
    # 내부 문서의 사실에 기댄 추정은 internal
    e1 = store.append(ws, est([pub["claim_id"], internal["claim_id"]], call)).claim
    assert e1["label"] == "internal" and e1["assumed"] is True
    assert e1["published_date"] == "2026-11-20"   # 근거 가운데 가장 늦은 발행일
    # 공개 주장만 가리켜도 묶음이 internal이면 internal
    e2 = store.append(ws, est([pub["claim_id"]], call), step_ctx("internal", 1)).claim
    assert e2["label"] == "internal"
    e3 = store.append(ws, est([pub["claim_id"]], call), step_ctx("public", 2)).claim
    assert e3["label"] == "public"
    # 같은 조건의 사실은 public(사실은 묶음의 표시를 합치지 않는다)
    f2 = store.append(ws, fact(f"{docs['pub']}#s0002.u005"), step_ctx("internal", 3)).claim
    assert f2["label"] == "public"
    # 제안은 기댄 추정의 표시를 물려받는다
    p = store.append(ws, prop([e1["claim_id"]], call)).claim
    assert p["label"] == "internal" and p["assumed"] is True and p["published_date"] == "2026-11-20"


def test_premise_about_internal_is_internal(ws, docs) -> None:
    internal = store.append(ws, fact(f"{docs['int']}#s0003.r001.c02")).claim_id
    p = store.append(ws, {"kind": "premise", "text": "다르게 들었다", "about": internal}, Ctx(mode="external")).claim
    assert p["label"] == "internal" and p["deps"] == []


def test_assumed_for_calc_inputs() -> None:
    claims = {
        "c1": {"kind": "fact", "nature": "actual", "assumed": False},
        "c2": {"kind": "fact", "nature": "outlook", "assumed": False},
        "c3": {"kind": "premise", "assumed": True},
        "c4": {"kind": "calc", "assumed": True},
        "c5": {"kind": "calc", "assumed": False},
    }
    calc = lambda *ins: {"inputs": {f"x{i}": c for i, c in enumerate(ins)}}  # noqa: E731
    assert deps._assumed("calc", calc("c1", "c5"), claims.get) is False
    for other in ("c2", "c3", "c4"):
        assert deps._assumed("calc", calc("c1", other), claims.get) is True
    assert deps._assumed("calc", {"inputs": {"a": "c1"}, "test": {"threshold": "c3"}}, claims.get) is True
    assert deps._assumed("fact", {}, claims.get) is False
    assert deps._assumed("estimate", {}, claims.get) is True


def test_extract_deps_by_kind() -> None:
    assert deps.extract_deps("fact", {}) == [] and deps.extract_deps("premise", {"about": "c000001"}) == []
    assert deps.extract_deps("premise", {"about": "c000001", "like": "c000002"}) == ["c000002"]
    assert deps.extract_deps("match", {"left": "c000001", "right": "c000002"}) == ["c000001", "c000002"]
    assert deps.extract_deps("absence", {"structural_basis": ["c000003"], "calls": ["k000001"]}) == ["c000003"]
    assert deps.extract_deps("calc", {"inputs": {"a": "c000001", "b": "c000002", "c": "c000001"},
                                      "test": {"op": "<=", "threshold": "c000004"}}) == ["c000001", "c000002",
                                                                                         "c000004"]
    assert deps.extract_deps("estimate", {"based_on": ["c000001"], "premises": ["c000002", "글"],
                                          "counter": {"claims": ["c000003"]}, "like": "c000004"}) \
        == ["c000001", "c000002", "c000003", "c000004"]
    assert deps.extract_deps("proposal", {"based_on": ["c000005"], "counter": {"claims": ["c000006"]}}) \
        == ["c000005", "c000006"]


def test_node_label_and_step_label_from_files(ws) -> None:
    jsonl.append(ws.agenda_file, {"node_id": "a0001", "label": "public", "at": "2026-12-01T00:00:00Z"})
    jsonl.append(ws.agenda_file, {"node_id": "a0001", "label": "internal", "at": "2026-12-02T00:00:00Z"})
    assert deps.node_label(ws, "a0001") == "internal"
    assert deps.node_label(ws, "a0001", at="2026-12-01T12:00:00Z") == "public"
    assert deps.node_label(ws, "a0009") is None
    jsonl.append(ws.run_file("r-0001"), {"event": "step", "step_id": "r-0001:0002", "label": "internal"})
    assert deps.step_label(ws, "r-0001", "r-0001:0002") == "internal"
    assert deps.step_label(ws, None, None) is None
    with pytest.raises(deps.StepNotFound):
        deps.step_label(ws, "r-0001", "r-0001:0009")


# ---------------------------------------------------------------- 사슬과 대체


@pytest.fixture
def chain(ws, docs, counter_call):
    call = counter_call()
    f = store.append(ws, fact(f"{docs['pub']}#s0002.u004")).claim_id
    g = store.append(ws, fact(f"{docs['pub']}#s0002.u005")).claim_id
    e = store.append(ws, est([f], call)).claim_id
    e2 = store.append(ws, est([g], call)).claim_id
    p = store.append(ws, prop([e], call)).claim_id
    return {"f": f, "g": g, "e": e, "e2": e2, "p": p, "call": call}


def test_dependents_and_tree(ws, chain) -> None:
    assert [c["claim_id"] for c in deps.dependents(ws, chain["f"])] == [chain["e"], chain["p"]]
    assert [c["claim_id"] for c in deps.dependents(ws, chain["g"])] == [chain["e2"]]
    rows = deps.tree(ws, chain["p"])
    assert [(r["claim"]["claim_id"], r["depth"]) for r in rows] == [(chain["p"], 0), (chain["e"], 1), (chain["f"], 2)]
    assert all(r["current"] for r in rows)
    with pytest.raises(ValueError):
        deps.tree(ws, "c000099")


def test_supersede_marks_review_down_the_chain(ws, docs, chain) -> None:
    r = store.append(ws, fact(f"{docs['pub']}#s0002.u004", supersedes=chain["f"]))
    assert r.ok and sorted(r.review_marked) == sorted([chain["e"], chain["p"]])
    for cid in (chain["e"], chain["p"]):
        st = store.marks_of(ws, cid)
        assert st.review_needed and st.review["reason"] == "superseded" and st.review["cause"] == chain["f"]
        assert st.review["by"] == "code"
    assert not store.marks_of(ws, chain["e2"]).review_needed
    # 이전 줄은 남고 현재 판이 바뀐다
    assert store.get(ws, chain["f"]) is not None and not store.is_current(ws, chain["f"])
    # 같은 원인으로 두 번 붙이지 않는다
    assert deps.on_supersede(ws, chain["f"], r.claim_id) == []


def test_supersede_estimate_marks_proposal(ws, chain) -> None:
    r = store.append(ws, est([chain["f"]], chain["call"], supersedes=chain["e"]))
    assert r.ok and r.review_marked == [chain["p"]]


def test_recompute_flags_matches_stored(ws, docs, chain, step_ctx) -> None:
    internal = store.append(ws, fact(f"{docs['int']}#s0003.r001.c02")).claim_id
    e = store.append(ws, est([internal], chain["call"]), step_ctx("public", 5)).claim
    view = LedgerView(store.load(ws))
    for c in store.load(ws):
        assert deps.recompute_flags(ws, c, view) == (c["label"], c["assumed"]), c["claim_id"]
    assert deps.recompute_flags(ws, e) == ("internal", True)
    # 실행 기록의 걸음 표시가 internal이면 다시 계산한 표시도 internal이다
    bumped = {**e, "deps": [chain["f"]], "based_on": [chain["f"]], "step_id": "r-0001:0006"}
    jsonl.append(ws.run_file("r-0001"), {"event": "step", "step_id": "r-0001:0006", "label": "internal"})
    assert deps.recompute_flags(ws, bumped, view)[0] == "internal"


# ---------------------------------------------------------------- 긴 사슬


def test_long_chain_does_not_recurse(ws, docs) -> None:
    """사슬이 길어도 다시 계산과 펼치기가 재귀 한도에 걸리지 않는다."""
    f = store.append(ws, fact(f"{docs['pub']}#s0002.u004")).claim
    claims = [f]
    prev = f
    for i in range(1500):
        nxt = {**f, "claim_id": f"c{i + 2:06d}", "kind": "premise", "text": "t", "num": None, "about": None,
               "like": None, "given_by": "user", "deps": [prev["claim_id"]], "loc": None}
        claims.append(nxt)
        prev = nxt
    view = LedgerView(claims)
    rec = deps.Recomputer(ws, view)
    rec.flags(claims[-1])   # RecursionError가 나지 않는다
    rows = deps.tree(ws, claims[-1]["claim_id"], view)
    assert len(rows) == 1501 and rows[-1]["depth"] == 1500
