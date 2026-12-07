from __future__ import annotations

import json

import pytest

from telescope_cli import jsonl
from telescope_cli.ledger import store, verify
from telescope_cli.ledger.schema import UNKNOWN, Ctx


def fact(loc: str, **kw):
    return {"kind": "fact", "loc": loc, "speaker": "party", "nature": "actual", **kw}


def _files(ws):
    return (jsonl.read(ws.claims_file), jsonl.read(ws.rejected_file))


# ---------------------------------------------------------------- 사실 통과


def test_fact_unit(ws, basic_doc) -> None:
    r = store.append(ws, fact(f"{basic_doc}#s0002.u004", item="매출"), Ctx(mode="external"))
    assert r.ok
    c = r.claim
    assert c["quote"] == "당기 매출은 1,200억원이다." and c["num"] is None
    assert c["published_date"] == "2026-11-28" and c["label"] == "public" and c["assumed"] is False
    assert c["deps"] == [] and c["model"] is None and c["prompt_hash"] is None


def test_fact_unit_range(ws, basic_doc) -> None:
    r = store.append(ws, fact(f"{basic_doc}#s0002.u004-u005"))
    assert r.ok and r.claim["quote"] == "당기 매출은 1,200억원이다. 전기 대비 3.5% 늘었다!"


def test_fact_number_token_attrs_from_rules(ws, basic_doc) -> None:
    """T09: 수치 토큰 바로 뒤의 낱말에서 단위·배수·통화를 찾고 그 위치를 src에 남긴다. 못 찾은 속성은 unknown."""
    r = store.append(ws, fact(f"{basic_doc}#s0002.u004.n1", num={"value": "1200"}))
    assert r.ok
    n = r.claim["num"]
    assert r.claim["quote"] == "1,200" and n["raw"] == "1,200" and n["value"] == "1200"
    assert (n["unit"], n["scale"], n["currency"]) == ("원", "100000000", "KRW")
    assert n["src"]["unit"] == "#s0002.u004" and n["restated"] == "not_marked"
    assert n["basis"] == UNKNOWN and n["src"]["basis"] is None


def test_fact_cell_item_from_row_label(ws, table_doc) -> None:
    r = store.append(ws, fact(f"{table_doc}#s0003.r001.c02"))
    assert r.ok
    assert r.claim["quote"] == "1,234" and r.claim["num"]["value"] == "1234" and r.claim["item"] == "매출액"
    neg = store.append(ws, fact(f"{table_doc}#s0003.r002.c02", num={"raw": "(45)", "value": "-45"}))
    assert neg.ok and neg.claim["num"]["value"] == "-45"


def test_non_numeric_cell_is_text_fact(ws, table_doc) -> None:
    r = store.append(ws, fact(f"{table_doc}#s0003.r003.c03"))   # "-"
    assert r.ok and r.claim["num"] is None and r.claim["quote"] == "-"


def test_fact_period_defaults_to_doc(ws, ingest_fixture) -> None:
    doc = ingest_fixture("generic_basic.xml", period="2026Q3").doc_id
    assert store.append(ws, fact(f"{doc}#s0002.u004")).claim["period"] == "2026Q3"
    assert store.append(ws, fact(f"{doc}#s0002.u005", period="2026")).claim["period"] == "2026"


# ---------------------------------------------------------------- 사실 탈락


@pytest.mark.parametrize("tail, detail", [
    ("s0099.u001", "s0001~s0005"),
    ("s0002.u999", "u001~u009"),
    ("s0002.u004.n9", "n1~n1"),
    ("s0002.u008-u010", "u001~u009"),
    ("s0002.r001.c01", "글 구역"),
    ("s0002", "문장, 문장 범위"),
])
def test_loc_not_found(ws, basic_doc, tail, detail) -> None:
    before = jsonl.read(ws.claims_file)
    r = store.append(ws, fact(f"{basic_doc}#{tail}"))
    assert not r.ok and r.reason == "loc_not_found" and detail in r.detail, r.detail
    claims, rejected = _files(ws)
    assert claims == before and rejected[-1]["reason"] == "loc_not_found"
    assert rejected[-1]["request"]["loc"] == f"{basic_doc}#{tail}"


def test_loc_not_found_table_parts(ws, table_doc) -> None:
    r = store.append(ws, fact(f"{table_doc}#s0003.r009.c02"))
    assert r.reason == "loc_not_found" and "r001~r003" in r.detail
    r = store.append(ws, fact(f"{table_doc}#s0003.r001.c09"))
    assert r.reason == "loc_not_found" and "c01~c04" in r.detail
    for tail in ("s0003.r001", "s0003.c02", "s0003.h01.c02"):
        assert store.append(ws, fact(f"{table_doc}#{tail}")).reason == "loc_not_found"


def test_loc_not_found_bad_strings(ws, basic_doc) -> None:
    for loc in ("garbage", "local-20261128-ffffffff#s0001.u001", f"{basic_doc}#x"):
        assert store.append(ws, fact(loc)).reason == "loc_not_found"
    assert jsonl.read(ws.claims_file) == []


def test_quote_mismatch(ws, basic_doc) -> None:
    r = store.append(ws, fact(f"{basic_doc}#s0002.u004", quote="당기 매출은 9,999억원이다."))
    assert r.reason == "quote_mismatch"
    assert store.append(ws, fact(f"{basic_doc}#s0002.u004", quote="당기 매출은 1,200억원이다.")).ok


def test_value_mismatch(ws, basic_doc, table_doc) -> None:
    assert store.append(ws, fact(f"{basic_doc}#s0002.u004.n1", num={"value": "1300"})).reason == "value_mismatch"
    assert store.append(ws, fact(f"{basic_doc}#s0002.u004.n1", num={"raw": "1200"})).reason == "value_mismatch"
    assert store.append(ws, fact(f"{table_doc}#s0003.r001.c02", num={"value": "1235"})).reason == "value_mismatch"
    assert store.append(ws, fact(f"{basic_doc}#s0002.u004", num={"value": "1200"})).reason == "value_mismatch"
    assert store.append(ws, fact(f"{table_doc}#s0003.r003.c03", num={"value": "0"})).reason == "value_mismatch"
    # 같은 값의 다른 표기는 통과한다(Decimal 비교)
    assert store.append(ws, fact(f"{table_doc}#s0003.r001.c02", num={"value": "1234.00"})).ok


def test_not_fact_eligible(ws, basic_doc) -> None:
    meta_path = ws.meta_file(basic_doc)
    meta = json.loads(meta_path.read_text())
    meta.update({"fact_eligible": False, "ineligible_reason": "no_text_layer"})
    meta_path.write_text(json.dumps(meta, ensure_ascii=False))
    r = store.append(ws, fact(f"{basic_doc}#s0002.u004"))
    assert r.reason == "not_fact_eligible" and "no_text_layer" in r.detail
    assert jsonl.read(ws.claims_file) == []


def test_after_as_of(ws, ingest_fixture) -> None:
    doc = ingest_fixture("generic_basic.xml", date="2026-12-10").doc_id
    r = store.append(ws, fact(f"{doc}#s0002.u004"))
    assert r.reason == "after_as_of" and jsonl.read(ws.claims_file) == []


def test_after_as_of_uses_current_as_of(ws, ingest_fixture) -> None:
    doc = ingest_fixture("generic_basic.xml", date="2026-12-10").doc_id
    s = ws.settings
    s.as_of = "2026-12-31"
    ws.save_settings(s)
    assert store.append(ws, fact(f"{doc}#s0002.u004")).ok


def test_required_speaker_nature(ws, basic_doc) -> None:
    r = store.append(ws, {"kind": "fact", "loc": f"{basic_doc}#s0002.u004", "nature": "actual"})
    assert r.reason == "required_empty" and "speaker" in r.detail


def test_check_order_loc_before_eligibility(ws, basic_doc) -> None:
    meta_path = ws.meta_file(basic_doc)
    meta = json.loads(meta_path.read_text())
    meta["fact_eligible"] = False
    meta_path.write_text(json.dumps(meta))
    assert store.append(ws, fact(f"{basic_doc}#s0002.u999")).reason == "loc_not_found"


def test_check_writes_nothing(ws, basic_doc) -> None:
    assert verify.check(ws, fact(f"{basic_doc}#s0002.u004")).ok
    assert not verify.check(ws, fact(f"{basic_doc}#s0002.u999")).ok
    assert not ws.claims_file.exists() and not ws.rejected_file.exists()


@pytest.mark.parametrize("req", [
    {"kind": "match", "left": "c000001", "right": "c000002"},
    {"kind": "absence", "type": "not_found", "calls": ["k000001"]},
])
def test_match_absence_missing_refs_rejected(ws, req) -> None:
    """T10부터 대응과 부재도 확인한다. 없는 주장과 호출을 가리키면 탈락이다."""
    r = verify.check(ws, req)
    assert not r.ok and r.reason == "ref_missing"
    assert not store.append(ws, req).ok
    assert not ws.claims_file.exists() and ws.rejected_file.exists()


# ---------------------------------------------------------------- 추정과 제안


@pytest.fixture
def base(ws, basic_doc, table_doc, counter_call):
    """사실 셋(문장 하나, 칸 둘)과 반증 탐색 기록 하나."""
    a = store.append(ws, fact(f"{basic_doc}#s0002.u004")).claim_id
    b = store.append(ws, fact(f"{table_doc}#s0003.r001.c02")).claim_id
    c = store.append(ws, fact(f"{table_doc}#s0003.r001.c03")).claim_id
    return {"a": a, "b": b, "c": c, "call": counter_call()}


def est(base, **kw):
    req = {"kind": "estimate", "text": "연간 매출은 늘 것으로 본다", "based_on": [base["a"]],
           "premises": ["4분기 계절성이 전년과 같다"], "value": {"label": "증가"}, "target_time": "2026",
           "falsifier": "4분기 매출이 줄면 틀렸다고 본다", "counter": {"calls": [base["call"]]}}
    req.update(kw)
    return req


def prop(est_id, call, **kw):
    req = {"kind": "proposal", "text": "설비 투자를 늦춘다", "based_on": [est_id], "counter": {"calls": [call]},
           "unverified": []}
    req.update(kw)
    return req


def test_estimate_passes(ws, base) -> None:
    r = store.append(ws, est(base, premises=[base["b"], "계절성 동일"]))
    assert r.ok
    c = r.claim
    assert c["assumed"] is True and c["period"] == "2026" and c["deps"] == [base["a"], base["b"]]
    assert c["unit"] == c["scale"] == c["currency"] == c["basis"] == UNKNOWN
    assert c["counter"]["calls"] == [base["call"]] and c["counter"]["claims"] == []
    assert c["counter"]["scope_text"].startswith("문서 ")


def test_estimate_like_copies_attrs(ws, base) -> None:
    r = store.append(ws, est(base, value={"num": "1500"}, like=base["b"]))
    assert r.ok and r.claim["like"] == base["b"] and base["b"] in r.claim["deps"]
    b = store.get(ws, base["b"])
    assert r.claim["unit"] == b["num"]["unit"]   # 사실의 속성이 그대로 복사된다
    # 수치가 아닌 주장은 like가 될 수 없다
    assert store.append(ws, est(base, value={"num": "1"}, like=base["a"])).reason == "ref_missing"


def test_estimate_like_copies_premise_attrs(ws, base) -> None:
    p = store.append(ws, {"kind": "premise", "text": "내부 계획 매출", "num": {
        "value": "10", "unit": "원", "scale": "1000000", "currency": "KRW", "basis": "consolidated", "period": "2026"}},
        Ctx(mode="external")).claim_id
    r = store.append(ws, est(base, value={"num": "12"}, like=p))
    assert r.ok
    assert (r.claim["unit"], r.claim["scale"], r.claim["currency"], r.claim["basis"]) == \
        ("원", "1000000", "KRW", "consolidated")


@pytest.mark.parametrize("change, reason", [
    ({"based_on": []}, "required_empty"),
    ({"falsifier": "  "}, "required_empty"),
    ({"premises": []}, "required_empty"),
    ({"target_time": None}, "required_empty"),
    ({"target_time": "내년"}, "required_empty"),
    ({"target_time": "2026Q9"}, "required_empty"),
    ({"counter": {"calls": []}}, "required_empty"),
    ({"value": {}}, "required_empty"),
    ({"value": {"num": "1", "label": "증가"}}, "required_empty"),
    ({"value": {"low": "1"}}, "required_empty"),
    ({"based_on": ["c000099"]}, "ref_missing"),
    ({"premises": ["c000099"]}, "ref_missing"),
    ({"counter": {"calls": ["k000099"]}}, "ref_missing"),
    ({"counter": {"calls": ["k000001"], "claims": ["c000099"]}}, "ref_missing"),
    ({"like": "c000099", "value": {"num": "1"}}, "ref_missing"),
])
def test_estimate_rejections(ws, base, change, reason) -> None:
    r = store.append(ws, est(base, **change))
    assert not r.ok and r.reason == reason, (r.reason, r.detail)


def test_estimate_counter_call_must_be_counter_search(ws, base, counter_call) -> None:
    find = counter_call(purpose="find")
    assert store.append(ws, est(base, counter={"calls": [find]})).reason == "ref_missing"


def test_estimate_on_superseded_ref(ws, base, table_doc) -> None:
    new = store.append(ws, fact(f"{table_doc}#s0003.r001.c02", supersedes=base["b"]))
    assert new.ok
    r = store.append(ws, est(base, based_on=[base["b"]]))
    assert r.reason == "ref_not_current" and new.claim_id in r.detail
    assert store.append(ws, est(base, value={"num": "1"}, like=base["b"])).reason == "ref_not_current"


def test_proposal_passes_and_rejections(ws, base) -> None:
    e = store.append(ws, est(base)).claim_id
    r = store.append(ws, prop(e, base["call"], unverified=["상대방 동의"]))
    assert r.ok and r.claim["assumed"] is True and r.claim["deps"] == [e]
    assert store.append(ws, prop(e, base["call"], counter={"calls": []})).reason == "required_empty"
    assert store.append(ws, prop(e, base["call"], based_on=[])).reason == "required_empty"
    assert store.append(ws, prop("c000099", base["call"])).reason == "ref_missing"
    assert store.append(ws, prop(base["a"], base["call"])).reason == "ref_missing"   # 추정이 아님
    assert store.append(ws, prop(e, "k000099")).reason == "ref_missing"


def test_proposal_on_rejected_estimate(ws, base) -> None:
    e = store.append(ws, est(base)).claim_id
    store.add_mark(ws, e, "rejected", by="user", reason="근거 약함")
    r = store.append(ws, prop(e, base["call"]))
    assert r.reason == "ref_not_current" and "기각" in r.detail
    store.add_mark(ws, e, "accepted", by="user")
    assert store.append(ws, prop(e, base["call"])).ok


def test_proposal_on_superseded_estimate(ws, base) -> None:
    e = store.append(ws, est(base)).claim_id
    store.append(ws, est(base, supersedes=e))
    assert store.append(ws, prop(e, base["call"])).reason == "ref_not_current"


# ---------------------------------------------------------------- 사용자 전제


def test_premise(ws, base) -> None:
    r = store.append(ws, {"kind": "premise", "text": "설비 투자를 줄인다고 들었다", "about": base["a"]},
                     Ctx(mode="external"))
    assert r.ok and r.claim["label"] == "public" and r.claim["deps"] == [] and r.claim["published_date"] is None
    assert r.claim["given_by"] == "user" and r.claim["assumed"] is True
    assert store.append(ws, {"kind": "premise", "text": "  "}, Ctx(mode="external")).reason == "required_empty"
    assert store.append(ws, {"kind": "premise", "text": "x", "about": "c000099"},
                        Ctx(mode="external")).reason == "ref_missing"
    with pytest.raises(ValueError):
        store.append(ws, {"kind": "premise", "text": "모드 없음"})


def test_premise_label_from_mode(ws, base) -> None:
    assert store.append(ws, {"kind": "premise", "text": "x"}, Ctx(mode="local")).claim["label"] == "internal"


# ---------------------------------------------------------------- 다시 확인용 요청


def test_request_from_claim_round_trip(ws, base) -> None:
    for cid in (base["a"], base["b"]):
        c = store.get(ws, cid)
        assert verify.check(ws, verify.request_from_claim(c)).ok
