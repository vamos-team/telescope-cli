"""T09: 산식(허용 목록), 정렬, 기준 적용, 가정 포함, 재현과 다시 계산."""

from __future__ import annotations

import json

import pytest

from telescope_cli import jsonl
from telescope_cli.ingest import shape
from telescope_cli.ledger import calc, store
from telescope_cli.ledger.schema import Ctx
from telescope_cli.ops import claims as ops_claims


def fact(loc: str, **kw):
    return {"kind": "fact", "loc": loc, "speaker": "party", "nature": "actual", **kw}


def prem(ws, value, **attrs):
    return store.append(ws, {"kind": "premise", "text": "전제", "num": {"value": value, **attrs}}, Ctx(mode="external"))


MONEY = {"unit": "원", "scale": "1000000", "currency": "KRW", "basis": "consolidated", "period": "2025"}


@pytest.mark.parametrize("expr", ["a.real", "pow(a, b)", "a ** b", "a + 2", "a + zz", "-a + b", "a < b",
                                  "'x' + a", "min(*a)", "abs(a, b)", "lambda: a"])
def test_bad_expr(expr) -> None:
    with pytest.raises(calc.CalcError) as e:
        calc.parse(expr, ["a", "b"] if "b" in expr else ["a"])
    assert e.value.reason == "bad_expr"


def test_division_by_zero(ws) -> None:
    a = prem(ws, "10", **MONEY).claim_id
    z = prem(ws, "0", **MONEY).claim_id
    r = store.append(ws, {"kind": "calc", "expr": "a / b", "inputs": {"a": a, "b": z}})
    assert r.reason == "bad_expr"


def test_scales_aligned_and_mismatch(ws) -> None:
    a = prem(ws, "1", **MONEY).claim_id
    b = prem(ws, "500", **{**MONEY, "scale": "1000"}).claim_id
    r = store.append(ws, {"kind": "calc", "expr": "a + b", "inputs": {"a": a, "b": b}})
    assert r.ok and r.claim["result"]["value"] == "1500" and r.claim["result"]["scale"] == "1000"
    assert r.claim["assumed"] is True
    for k, v in (("currency", "USD"), ("basis", "separate"), ("unit", "주"), ("period", "2024")):
        c = prem(ws, "2", **{**MONEY, k: v}).claim_id
        assert store.append(ws, {"kind": "calc", "expr": "a + b", "inputs": {"a": a, "b": c}}).reason == "not_aligned"
    c = prem(ws, "2", **{**MONEY, "period": "2024"}).claim_id
    sub = store.append(ws, {"kind": "calc", "expr": "a - b", "inputs": {"a": a, "b": c}})
    assert sub.ok and sub.claim["result"]["period"] is None


def test_ratio_units_and_test_both_ways(ws) -> None:
    a = prem(ws, "120", **MONEY).claim_id
    b = prem(ws, "100", **MONEY).claim_id
    pct = store.append(ws, {"kind": "calc", "expr": "(a - b) / b * 100", "inputs": {"a": a, "b": b}}).claim
    assert pct["result"]["unit"] == "%" and pct["result"]["value"] == "20"
    lim = prem(ws, "25", unit="%", scale="1", currency=None, basis=None, period="2025").claim_id
    le = store.append(ws, {"kind": "calc", "expr": "(a - b) / b * 100", "inputs": {"a": a, "b": b},
                           "test": {"op": "<=", "threshold": lim}}).claim
    assert le["test"]["satisfied"] is True and le["test"]["headroom"] == "0.2"
    ge = store.append(ws, {"kind": "calc", "expr": "(a - b) / b * 100", "inputs": {"a": a, "b": b},
                           "test": {"op": ">=", "threshold": lim}}).claim
    assert ge["test"]["satisfied"] is False and ge["test"]["headroom"] == "-0.2"
    assert lim in ge["deps"]
    assert store.append(ws, {"kind": "calc", "expr": "a * b", "inputs": {"a": a, "b": b}}).reason == "not_aligned"


def test_unknown_premise_cannot_be_input(ws) -> None:
    a = prem(ws, "1", **MONEY).claim_id
    u = prem(ws, "1").claim_id
    assert store.append(ws, {"kind": "calc", "expr": "a + b", "inputs": {"a": a, "b": u}}).reason == "attr_unknown"


def test_plan_fact_assumed_chain(ws, ingest_fixture) -> None:
    d = ingest_fixture("numbers/statement_a.xml", date="2026-03-01", period="2025").doc_id
    sec = next(s["section_id"] for s in shape.list_sections(ws, d) if s["kind"] == "table")
    plan = store.append(ws, fact(f"{d}#{sec}.r001.c02", nature="plan")).claim_id
    act = store.append(ws, fact(f"{d}#{sec}.r003.c02")).claim_id
    c1 = store.append(ws, {"kind": "calc", "expr": "a / b", "inputs": {"a": plan, "b": act}}).claim
    assert c1["assumed"] is True and c1["result"]["unit"] == "배"
    c2 = store.append(ws, {"kind": "calc", "expr": "a * 100", "inputs": {"a": c1["claim_id"]}}).claim
    assert c2["assumed"] is True and c2["result"]["unit"] == "%"


def test_internal_node_label_and_verify_recompute_mismatch(ws, ingest_fixture) -> None:
    from telescope_cli.agenda import store as agenda_store
    d = ingest_fixture("numbers/statement_a.xml", date="2026-03-01", period="2025").doc_id
    sec = next(s["section_id"] for s in shape.list_sections(ws, d) if s["kind"] == "table")
    a = store.append(ws, fact(f"{d}#{sec}.r001.c02")).claim_id
    b = store.append(ws, fact(f"{d}#{sec}.r003.c02")).claim_id
    node = agenda_store.add_node(ws, parent=None, kind="value", question="내부 질문", origin="user", label="internal",
                                 approved=True)
    c = store.append(ws, {"kind": "calc", "expr": "a / b", "inputs": {"a": a, "b": b}},
                     Ctx(node_id=node.node_id)).claim
    assert c["label"] == "internal"
    assert ops_claims.verify_all(ws)["ok"]
    rows = jsonl.read(ws.claims_file)
    rows[-1]["result"]["value"] = "9.99"
    ws.claims_file.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    out = ops_claims.verify_all(ws)
    assert any(p.startswith("recompute_mismatch") for line in out["lines"] for p in line["problems"])


def test_recompute_two_levels_and_failure_marks(ws) -> None:
    a = prem(ws, "100", **MONEY).claim_id
    b = prem(ws, "50", **MONEY).claim_id
    c1 = store.append(ws, {"kind": "calc", "expr": "a + b", "inputs": {"a": a, "b": b}}).claim_id
    c2 = store.append(ws, {"kind": "calc", "expr": "a / b", "inputs": {"a": c1, "b": b}}).claim_id
    out = ops_claims.set_value(ws, a, value="200")
    assert out["ok"]
    v = store.view(ws)
    assert not v.is_current(c1) and not v.is_current(c2)
    new_c2 = [c for c in v.current() if c.get("supersedes") == c2][0]
    assert new_c2["result"]["value"] == "5" and new_c2["model"] is None
    # 실패: 단위가 다른 전제로 바꾸면 다시 계산이 탈락하고 이전 판에 재검토 표시가 붙는다
    cur_c1 = [c for c in v.current() if c.get("supersedes") == c1][0]["claim_id"]
    ops_claims.set_value(ws, b, unit="주")
    assert store.marks_of(ws, cur_c1).review_needed


@pytest.mark.parametrize("expr,value,unit", [
    ("(a - b) / b * 100", "20", "%"), ("(a - b) * 100 / b", "20", "%"), ("100 * (a - b) / b", "20", "%"),
    ("a * 100 / b", "120", "%"), ("a / b", "1.2", "배"), ("a * 100 / b / 100", "1.2", "배"),
])
def test_percent_any_order(ws, expr, value, unit) -> None:
    a = prem(ws, "120", **MONEY).claim_id
    b = prem(ws, "100", **MONEY).claim_id
    r = store.append(ws, {"kind": "calc", "expr": expr, "inputs": {"a": a, "b": b}})
    assert r.ok and (r.claim["result"]["value"], r.claim["result"]["unit"]) == (value, unit)
