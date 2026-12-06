from __future__ import annotations

import pytest

from telescope_cli.ledger import schema as S


def _fact(**kw):
    return {"kind": "fact", "loc": "local-20261128-0000aaaa#s0001.u001", "speaker": "party", "nature": "actual", **kw}


def test_fact_request_parses() -> None:
    req = S.parse_request(_fact(item="매출액"))
    assert isinstance(req, S.FactRequest)
    assert req.speaker == "party" and req.item == "매출액"


@pytest.mark.parametrize("field", ["claim_id", "label", "assumed", "deps", "published_date", "at"])
def test_request_refuses_code_filled_fields(field: str) -> None:
    with pytest.raises(ValueError):
        S.parse_request(_fact(**{field: "x"}))


@pytest.mark.parametrize("bad", [
    {"item": "가" * 41},
    {"item": "  "},
    {"speaker": "ceo"},
    {"nature": "rumor"},
    {"subject": "A사"},
    {"period": "2026Q5"},
    {"supersedes": "c1"},
    {"num": {"value": "1,234"}},
    {"num": {"value": "12", "unit": "원"}},   # 속성은 받지 않는다(T09)
    {"unknown_field": 1},
])
def test_bad_request_is_value_error(bad) -> None:
    with pytest.raises(ValueError):
        S.parse_request(_fact(**bad))


def test_item_40_chars_ok() -> None:
    assert S.parse_request(_fact(item="가" * 40)).item == "가" * 40


def test_unknown_kind_is_value_error() -> None:
    with pytest.raises(ValueError):
        S.parse_request({"kind": "opinion", "text": "x"})


def test_estimate_value_range_and_premise_num() -> None:
    with pytest.raises(ValueError):
        S.parse_request({"kind": "estimate", "value": {"low": "5", "high": "1"}})
    with pytest.raises(ValueError):
        S.parse_request({"kind": "estimate", "value": {"num": "1.2.3"}})
    with pytest.raises(ValueError):
        S.parse_request({"kind": "premise", "text": "x", "num": {"value": "1", "currency": "won"}})
    req = S.parse_request({"kind": "premise", "text": "x", "num": {"value": "1", "currency": None}})
    assert req.num.currency is None and req.num.unit == S.UNKNOWN
    with pytest.raises(ValueError):
        S.parse_request({"kind": "proposal", "text": "x"})   # unverified 필드는 있어야 한다


def test_enums_match_spec_lists() -> None:
    assert [k.value for k in S.ClaimKind] == ["fact", "match", "absence", "calc", "estimate", "proposal", "premise"]
    assert {s.value for s in S.Speaker} == {"party", "auditor", "regulator", "third_party"}
    assert {n.value for n in S.Nature} == {"actual", "term", "plan", "outlook", "report"}
    assert {m.value for m in S.MarkKind} == {"review_needed", "reviewed", "accepted", "rejected", "watch",
                                              "unwatch", "link"}
    assert {r.value for r in S.Relation} == {"supports", "contradicts", "conflicts", "changes", "basis_differs",
                                              "amends"}
    assert {r.value for r in S.RejectReason} == {
        "bad_handle", "loc_not_found", "quote_mismatch", "value_mismatch", "not_fact_eligible", "after_as_of",
        "attr_unknown", "not_aligned", "recompute_mismatch", "ref_missing", "ref_not_current", "required_empty",
        "min_search_unmet", "ambiguous_match", "bad_expr", "out_of_horizon",
        # 걸음 검사가 항목 단위로 뺀 것(T07, 03의 변경 기록)
        "schema", "out_of_list", "bad_text", "repeat"}
    assert {d.value for d in S.Decision} == {"confirmed", "ambiguous"}
    assert {t.value for t in S.AbsenceType} == {"not_found", "not_separable"}
    assert {c.value for c in S.CriterionName} == {"amount", "period", "counterparty", "name"}


def test_ctx_pairs() -> None:
    S.Ctx(node_id="a0001")
    with pytest.raises(ValueError):
        S.Ctx(run_id="r-0001", step_id="r-0001:0001", model="m", prompt_hash="abcdef")   # bundle_label 없음
    with pytest.raises(ValueError):
        S.Ctx(run_id="r-0002", step_id="r-0001:0001", bundle_label="public")
    with pytest.raises(ValueError):
        S.Ctx(model="m")
    with pytest.raises(ValueError):
        S.Ctx(node_id="a0000")
    with pytest.raises(ValueError):
        S.Ctx(bundle_label="secret")


def test_numeric_attrs() -> None:
    num = S.Num(raw="1,234", value="1234").model_dump(mode="json")
    assert num["unit"] == num["scale"] == num["currency"] == num["basis"] == num["period"] == S.UNKNOWN
    assert num["restated"] == "unknown" and num["src"] == {k: None for k in ("unit", "currency", "basis", "period",
                                                                            "restated")}
    assert S.numeric_attrs({"kind": "fact", "num": num})["unit"] == S.UNKNOWN
    assert S.numeric_attrs({"kind": "fact", "num": None}) is None
    est = {"kind": "estimate", "value": {"num": "5"}, "like": "c000001", "unit": "원", "scale": "1",
           "currency": "KRW", "basis": "consolidated", "target_time": "2026"}
    assert S.numeric_attrs(est) == {"unit": "원", "scale": "1", "currency": "KRW", "basis": "consolidated",
                                    "period": "2026"}
    assert S.numeric_attrs({**est, "like": None}) is None
    assert S.numeric_attrs({**est, "value": {"low": "1", "high": "2"}}) is None


def test_fold_marks_last_per_group_and_links_accumulate() -> None:
    marks = [
        {"target": "c000001", "mark": "accepted"},
        {"target": "c000001", "mark": "rejected", "reason": "근거 약함"},
        {"target": "c000001", "mark": "review_needed", "reason": "superseded"},
        {"target": "c000001", "mark": "link", "link_to": "c000002", "relation": "supports"},
        {"target": "c000003", "mark": "link", "link_to": "c000001", "relation": "contradicts"},
        {"target": "c000002", "mark": "rejected", "reason": "다른 대상"},
    ]
    st = S.fold_marks(marks, "c000001")
    assert st.rejected and not st.accepted and st.review_needed
    assert len(st.links) == 2


def test_ledger_view_current_and_prefix() -> None:
    claims = [
        {"claim_id": "c000001", "kind": "fact", "at": "2026-01-01T00:00:00Z"},
        {"claim_id": "c000002", "kind": "fact", "supersedes": "c000001", "at": "2026-01-01T00:00:01Z"},
    ]
    marks = [{"target": "c000001", "mark": "review_needed", "at": "2026-01-01T00:00:02Z"}]
    v = S.LedgerView(claims, marks)
    assert not v.is_current("c000001") and v.is_current("c000002")
    assert v.superseded_by == {"c000001": ["c000002"]}
    p = v.prefix(1)
    assert p.is_current("c000001") and not p.exists("c000002") and p.marks == []


@pytest.mark.parametrize("bad", [" 12 ", "1_000", "1E3", "+5", "1.", ".5", "NaN", "Infinity", "", "1,000"])
def test_decimal_str_is_strict(bad) -> None:
    from telescope_cli.ledger.schema import decimal_str
    with pytest.raises(ValueError):
        decimal_str(bad)


def test_decimal_str_canonical() -> None:
    from telescope_cli.ledger.schema import decimal_str
    assert decimal_str("1.50") == "1.5" and decimal_str("-0012") == "-12" and decimal_str("100") == "100"


def test_decimal_str_ascii_only() -> None:
    from telescope_cli.ledger.schema import decimal_str
    for v in ("١٢", "１２"):
        with pytest.raises(ValueError):
            decimal_str(v)
