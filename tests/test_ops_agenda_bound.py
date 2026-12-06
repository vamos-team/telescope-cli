"""T09: 중요성 기준선(판단 주체, 기준치, M·PM·CT), 기준치 마디, 크기 규칙, `tele bound`."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from telescope_cli.agenda import store as agenda_store
from telescope_cli.ingest import shape
from telescope_cli.ledger import store
from telescope_cli.loop import baseline
from telescope_cli.notes import store as notes_store
from telescope_cli.ops import agenda as agenda_ops


def _setup(ws, ingest_fixture, name="numbers/statement_a.xml", *, label="public", etype="company"):
    eid = notes_store.add_entity(ws, type=etype, name="가상회사", label=label)
    root = agenda_store.add_node(ws, parent=None, kind="value", question="가상회사의 규모는 어떤가",
                                 target={"entities": [eid]}, origin="user", label="public",
                                 trigger={"type": "question", "text": "가상회사의 규모"})
    d = ingest_fixture(name, date="2026-03-01", period="2025", label=label).doc_id
    sec = next(s["section_id"] for s in shape.list_sections(ws, d) if s["kind"] == "table")
    return eid, root, d, sec


def _fact(ws, d, sec, cell, eid):
    r = store.append(ws, {"kind": "fact", "loc": f"{d}#{sec}.{cell}", "speaker": "party", "nature": "actual",
                          "subject": eid})
    assert r.ok, (r.reason, r.detail)
    return r.claim


def test_baseline_pretax_set_and_thresholds(ws, ingest_fixture) -> None:
    eid, root, d, sec = _setup(ws, ingest_fixture)
    pre = _fact(ws, d, sec, "r002.c02", eid)
    bl = baseline.baseline(ws, root)
    assert bl.status == "set" and bl.base == pre["claim_id"] and bl.account == "pretax_income"
    assert bl.M == Decimal("0.05") * Decimal("200") * Decimal("1000000")
    assert bl.PM == bl.M * Decimal("0.75") and bl.CT == bl.M * Decimal("0.05")
    assert bl.fallback is False and bl.label == "public"
    assert set(bl.sources.values()) == {"default"}


def test_not_applicable_and_off(ws, ingest_fixture) -> None:
    eid, root, d, sec = _setup(ws, ingest_fixture, etype="market")
    assert baseline.baseline(ws, root).status == "not_applicable"
    s = ws.settings
    ws.save_settings(s.model_copy(update={"bounds": s.bounds.model_copy(update={"enabled": False})}))
    assert baseline.baseline(ws, root).status == "off"


def test_unresolved_and_exact_vocab_only(ws, ingest_fixture) -> None:
    eid, root, d, sec = _setup(ws, ingest_fixture, "numbers/statement_c.xml")
    _fact(ws, d, sec, "r003.c02", eid)            # 동의어와 정확히 일치하지 않는 행 이름
    assert baseline.baseline(ws, root).status == "unresolved"
    assert baseline.account_of("영업 관련 기타 항목") is None
    assert baseline.account_of("매출액(주석 3)") == "revenue"


def test_pretax_sign_change_falls_to_revenue(ws, ingest_fixture) -> None:
    eid, root, d, sec = _setup(ws, ingest_fixture, "numbers/statement_c.xml")
    _fact(ws, d, sec, "r001.c02", eid)
    _fact(ws, d, sec, "r001.c03", eid)
    rev = _fact(ws, d, sec, "r002.c02", eid)
    bl = baseline.baseline(ws, root)
    assert bl.account == "revenue" and bl.base == rev["claim_id"] and any("부호" in x for x in bl.skipped)


def test_assets_fallback_and_internal_label(ws, ingest_fixture) -> None:
    eid, root, d, sec = _setup(ws, ingest_fixture, label="internal")
    _fact(ws, d, sec, "r003.c02", eid)
    bl = baseline.baseline(ws, root)
    assert bl.account == "assets" and bl.fallback is True and bl.label == "internal"


def test_size_rule_and_basis_cut(ws, ingest_fixture) -> None:
    eid, root, d, sec = _setup(ws, ingest_fixture, "numbers/statement_c.xml")
    rev = _fact(ws, d, sec, "r002.c02", eid)          # 3,000 → M = 30, PM = 22.5, CT = 1.5 (백만원)
    small = _fact(ws, d, sec, "r004.c02", eid)        # 1 < CT
    mid = _fact(ws, d, sec, "r003.c02", eid)          # 40 ≥ PM
    bl = baseline.baseline(ws, root)
    assert bl.base == rev["claim_id"]
    assert baseline.basis_cut(ws, bl, [small["claim_id"]])[0] == "below_trivial"
    assert baseline.basis_cut(ws, bl, [mid["claim_id"]])[0] is None
    ex = baseline.exposure(ws, root, bl)
    assert ex.value == Decimal("40000000") and ex.claim == mid["claim_id"]
    # criterion 마디는 잘리지 않는다
    n = agenda_store.add_node(ws, parent=root.node_id, kind="criterion", question="조건을 지키는가",
                              target={"entities": [eid]}, origin="user", label="public")
    assert baseline.size_rule(ws, n, bl)[0] is None


def test_flags_disable_cut(ws, ingest_fixture) -> None:
    eid, root, d, sec = _setup(ws, ingest_fixture, "numbers/statement_c.xml")
    _fact(ws, d, sec, "r002.c02", eid)
    _fact(ws, d, sec, "r001.c02", eid)
    _fact(ws, d, sec, "r001.c03", eid)                # f5: 부호가 바뀜
    bl = baseline.baseline(ws, root)
    fl = baseline.flags(ws, root, bl, store.view(ws), watched={eid})
    assert set(fl) == {"f1", "f5"}
    assert baseline.thresholds(bl, fl, "0.5")[2] is False
    pm, ct, on = baseline.thresholds(bl, ["f5"], "0.5")
    assert on and ct == bl.CT * Decimal("0.5")


def test_bound_set_show_off_whatif(ws, ingest_fixture) -> None:
    eid, root, d, sec = _setup(ws, ingest_fixture)
    _fact(ws, d, sec, "r002.c02", eid)
    before = agenda_ops.bound_show(ws)
    toml = Path(ws.toml_path)
    snap = {p: p.read_bytes() for p in Path(ws.root).rglob("*") if p.is_file()}
    w = agenda_ops.bound_whatif(ws, {"ct_ratio": "0.02"})
    assert w["after"]["CT"] != w["before"]["CT"]
    assert {p: p.read_bytes() for p in Path(ws.root).rglob("*") if p.is_file()} == snap
    out = agenda_ops.bound_set(ws, {"pct.pretax_income": "0.1"})
    assert Decimal(out["M"]) == 2 * Decimal(before["M"]) and out["sources"]["pct"] == "user"
    assert "pretax_income" in toml.read_text()
    off = agenda_ops.bound_off(ws)
    assert off["status"] == "off"
    agenda_ops.bound_off(ws, root.node_id)
    assert agenda_store.get(ws, root.node_id).bound["override"] == "user_off"
    ent = agenda_ops.bound_entity(ws, "가상회사")
    assert ws.settings.bounds.decision_entity == eid and ent["status"] == "off"
