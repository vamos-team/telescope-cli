"""보고 경로의 누락과 표기 결함: 붙은 주장의 종합, 섞인 마디의 internal 주장, 수치 사실의 단위 표기, 기준치 항목,
크기 재기의 분모, 보고 머리의 internal_model."""

from __future__ import annotations

from telescope_cli import labels, runlog
from telescope_cli.agenda import store as agenda_store
from telescope_cli.config import Config
from telescope_cli.ingest import shape
from telescope_cli.ledger import store
from telescope_cli.ledger.schema import Ctx
from telescope_cli.loop import baseline as baseline_mod
from telescope_cli.loop.machine import LoopIO, Machine
from telescope_cli.notes import resolve
from telescope_cli.report import build as report_build
from telescope_cli.report import check
from telescope_cli.steps import synthesize


def _cell(ws, doc, row):
    sec = next(s["section_id"] for s in shape.list_sections(ws, doc) if s["kind"] == "table")
    return f"{doc}#{sec}.r{row:03d}.c02"


def _fact(ws, ent, loc, node_id=None):
    r = store.append(ws, {"kind": "fact", "loc": loc, "speaker": "party", "nature": "actual", "subject": ent},
                     Ctx(node_id=node_id))
    assert r.ok, r
    return r.claim_id


def _setup(ws, ingest_fixture):
    ent = resolve.ensure(ws, "가상회사", "company", None, "public")
    a = ingest_fixture("match/source_a.xml", date="2026-03-01", entity="가상회사").doc_id
    b = ingest_fixture("match/source_b.xml", date="2026-03-10", entity="가상회사", label="internal").doc_id
    return ent, a, b


def test_synthesize_includes_attached_claims(ws, ingest_fixture) -> None:
    ent, a, _ = _setup(ws, ingest_fixture)
    root = agenda_store.add_node(ws, parent=None, kind="locate", question="가상회사의 매출", origin="user",
                                 label="public", approved=True, target={"entities": [ent]})
    kid = agenda_store.add_node(ws, parent=root.node_id, kind="value", question="가상회사의 매출액",
                                origin="user", label="public", approved=True, target={"entities": [ent]})
    cid = _fact(ws, ent, _cell(ws, a, 1), root.node_id)
    agenda_store.update(ws, kid.node_id, attached=[cid])
    kid = agenda_store.get(ws, kid.node_id)
    assert [c["claim_id"] for c in synthesize.own_claims(store.current(ws), kid)] == [cid]
    b = synthesize.build(ws, kid)
    assert list(b.meta["claims"].values())[0]["claim_id"] == cid
    # 모델 문장이 없어도 붙은 주장은 그 마디의 틀 문장으로 보고에 나온다
    rep = report_build.build(ws, None, root.node_id, kid.node_id, write=False)
    assert any(cid in s["claims"] and s["node_id"] == kid.node_id for s in rep["sentences"])


def test_mixed_node_second_call_gets_internal_only_and_uncited_get_templates(ws, ingest_fixture) -> None:
    ent, a, b = _setup(ws, ingest_fixture)
    n = agenda_store.add_node(ws, parent=None, kind="locate", question="가상회사의 매출", origin="user",
                              label="public", approved=True, target={"entities": [ent]})
    pub = store.get(ws, _fact(ws, ent, _cell(ws, a, 1), n.node_id))
    internal = store.get(ws, _fact(ws, ent, _cell(ws, b, 2), n.node_id))
    parts = synthesize.split(n, [pub, internal], [])
    assert [c["claim_id"] for c in parts[1][0]] == [internal["claim_id"]]
    # 모델이 public 주장만 문장으로 썼다: internal 주장은 코드의 틀 문장으로 나오고, 미리 버린 문장도 센다
    draft = {"text": "{C1.item}: {C1.value}", "claims": [pub["claim_id"]], "handles": {"C1": pub["claim_id"]},
             "by": "model", "label": labels.PUBLIC}
    rep = report_build.build(ws, None, n.node_id, drafts={n.node_id: [draft]}, write=False,
                             pre_dropped={"public_in_internal_call": 2})
    cited = {c for s in rep["sentences"] for c in s["claims"]}
    assert {pub["claim_id"], internal["claim_id"]} <= cited
    tmpl = next(s for s in rep["sentences"] if internal["claim_id"] in s["claims"])
    assert tmpl["by"] == "code" and tmpl["label"] == labels.INTERNAL
    assert rep["counts"]["sentences_dropped"] == 2 and rep["counts"]["uncited_claims"] == 0


def test_fact_value_rendered_with_scale_and_unit() -> None:
    fact = {"kind": "fact", "num": {"raw": "5,000", "value": "5000", "unit": "원", "scale": "1000000"}}
    assert check.claim_field(fact, "value") == "5,000백만원"
    assert check.claim_field({"kind": "fact", "num": {"raw": "40", "unit": "%", "scale": "1"}}, "value") == "40%"
    assert check.claim_field({"kind": "fact", "num": {"raw": "40", "unit": "unknown", "scale": "1"}},
                             "value") == "40"
    assert check.claim_field({"kind": "fact", "num": {"raw": "7", "unit": "원", "scale": "unknown"}}, "value") == "7"


def test_baseline_block_has_base_item(ws, ingest_fixture) -> None:
    ent, a, _ = _setup(ws, ingest_fixture)
    root = agenda_store.add_node(ws, parent=None, kind="value", question="가상회사의 매출", origin="user",
                                 label="public", approved=True, target={"entities": [ent]})
    cid = _fact(ws, ent, _cell(ws, a, 1))
    ws.settings.bounds.base_claim = cid
    blk = baseline_mod.baseline(ws, root).block()
    assert blk["status"] == "set" and blk["base"] == cid
    assert blk["base_item"] == store.get(ws, cid)["item"] and blk["base_item"]
    assert blk["base_published"] == "2026-03-01" and blk["base_quote"] == "1,234"


def test_size_requires_baseline_as_denominator(ws, ingest_fixture, monkeypatch) -> None:
    rel = baseline_mod.relative_to_base
    assert rel("x / b * 100", {"x": "c1", "b": "c2"}, "c2")
    assert rel("100 * x / b", {"x": "c1", "b": "c2"}, "c2")
    assert not rel("b / x * 100", {"x": "c1", "b": "c2"}, "c2")
    assert not rel("(x - b) / b * 100", {"x": "c1", "b": "c2"}, "c2")
    assert not rel("x / b", {"x": "c1", "b": "c2"}, None)
    ent, a, _ = _setup(ws, ingest_fixture)
    n = agenda_store.add_node(ws, parent=None, kind="value", question="가상회사의 원가율", origin="user",
                              label="public", approved=True, target={"entities": [ent]})
    x, base = _fact(ws, ent, _cell(ws, a, 2), n.node_id), _fact(ws, ent, _cell(ws, a, 1), n.node_id)
    monkeypatch.setattr(baseline_mod, "baseline", lambda *_a, **_k: baseline_mod.Baseline(status="set", base=base))
    run = runlog.start_run(ws, root=n.node_id, roles={}, prompt_hashes={}, config=Config())
    m = Machine(ws, LoopIO(config=Config(), make_llm=lambda a: None), run, n.node_id)
    inverted = {"kind": "calc", "expr": "b / a * 100", "inputs": {"a": x, "b": base}, "subject": ent, "item": "비율"}
    assert store.append(ws, inverted, Ctx(node_id=n.node_id)).ok
    assert m._reuse_existing({**inverted, "as_size": True}, Ctx(node_id=n.node_id))
    assert agenda_store.get(ws, n.node_id).size is None
    good = {**inverted, "expr": "a / b * 100"}
    assert store.append(ws, good, Ctx(node_id=n.node_id)).ok
    assert m._reuse_existing({**good, "as_size": True}, Ctx(node_id=n.node_id))
    assert agenda_store.get(ws, n.node_id).size is not None


def test_report_models_list_internal_model_when_used(ws, ingest_fixture) -> None:
    n = agenda_store.add_node(ws, parent=None, kind="locate", question="매출", origin="user",
                              label="public", approved=True)
    run = runlog.start_run(ws, root=n.node_id, roles={"synthesize": "api-a"}, prompt_hashes={}, config=Config())
    rep = report_build.build(ws, run.run_id, n.node_id, write=False)
    assert rep["models"] == {"synthesize": "api-a"}
    run._write({"event": "step", "step_id": f"{run.run_id}:0001", "type": "extract", "model": ws.settings.internal_model,
                "outcome": "ok"})
    rep = report_build.build(ws, run.run_id, n.node_id, write=False)
    assert rep["models"] == {"synthesize": "api-a", "internal_model": ws.settings.internal_model}
