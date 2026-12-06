"""T09: pick_cells, read_attrs, calc 걸음과 compute 행동, 전송 관문, 고장 모델."""

from __future__ import annotations

import json

import pytest

from telescope_cli.actions import record, registry
from telescope_cli.ingest import shape
from telescope_cli.ledger import store
from telescope_cli.ledger.schema import Ctx
from telescope_cli.ops import material
from telescope_cli.steps import calc as calc_step
from telescope_cli.steps import pick_cells, read_attrs
from telescope_cli.steps.base import run_step
from tests.fakes import FakeLLM
from tests.t06env import CANARIES, FIX, adapters, make_env, node, snapshot, step_ctx

NUM = FIX.parent / "numbers"


def _table(ws, doc):
    return f"{doc}#" + next(s["section_id"] for s in shape.list_sections(ws, doc) if s["kind"] == "table")


@pytest.fixture
def env(tmp_path):
    e = make_env(tmp_path)
    e.a = material.add(e.ws, NUM / "statement_a.xml", date="2026-03-01", label="public", period="2025")["docs"][0]["doc_id"]
    e.n = material.add(e.ws, NUM / "no_unit.xml", date="2026-03-02", label="public")["docs"][0]["doc_id"]
    e.i = material.add(e.ws, NUM / "statement_b.xml", date="2026-03-03", label="internal")["docs"][0]["doc_id"]
    return e


def _rows(ws, sec):
    loc = sec.split("#")[1]
    doc = sec.split("#")[0]
    return [r["r"] for r in shape.load_table(ws, doc, loc)["rows"]]


def test_pick_cells_item_is_row_label_and_no_model_numbers(env) -> None:
    sec = _table(env.ws, env.a)
    n = node(env, "매출액은 얼마인가", kind="value")
    b = pick_cells.build(env.ws, n, {"section": sec, "chunks": [{"index": 1, "rows": _rows(env.ws, sec)}]})[0]
    out = {"cells": [{"row": "R1", "col": "K2", "speaker": "party", "nature": "actual"},
                     {"row": "R9", "col": "K2", "speaker": "party", "nature": "actual"},
                     {"row": "R1", "col": "K3", "speaker": "party", "nature": "actual", "value": "999"}]}
    ext, loc, llms = adapters(out)
    r = run_step(pick_cells.SPEC, b, step_ctx(env, llms))
    assert r.outcome == "partial" and {why for _, why in r.dropped} >= {"bad_handle"}
    reqs = pick_cells.to_requests(r, b)
    assert len(reqs) == 1 and "num" not in reqs[0] and "item" not in reqs[0]
    c = store.append(env.ws, reqs[0], Ctx(node_id=n.node_id)).claim
    assert c["item"] == "매출액" and c["num"]["value"] == "1234" and "999" not in json.dumps(c)


def test_read_attrs_once_per_column_and_accept_only_marked(env) -> None:
    sec = _table(env.ws, env.n)
    locs = [f"{sec}.{r}.c02" for r in _rows(env.ws, sec)]
    assert len({read_attrs.group_key(x) for x in locs}) == 1
    b = read_attrs.build(env.ws, locs, ["unit", "period"])
    assert "원" in b.meta["attr_values"]["unit"]
    # 목록 밖의 값은 탈락하고, 표기가 없는 위치를 가리키면 받지 않는다
    _, _, llms = adapters({"unit": {"value": "원", "at": "S1"}})
    r = run_step(read_attrs.SPEC, b, step_ctx(env, llms))
    assert r.outcome == "ok" and read_attrs.accept(env.ws, r, b) == {}
    _, _, llms2 = adapters({"unit": {"value": "파운드", "at": "S1"}})
    r2 = run_step(read_attrs.SPEC, read_attrs.build(env.ws, locs, ["unit"]), step_ctx(env, llms2))
    assert r2.outcome == "failed" and r2.fail_reason == "out_of_list"


def test_compute_lists_only_usable_and_calc_step(env) -> None:
    sec = _table(env.ws, env.a)
    nsec = _table(env.ws, env.n)
    n = node(env, "매출 대비 자산 배수는", kind="value")
    a = store.append(env.ws, {"kind": "fact", "loc": f"{sec}.r001.c02", "speaker": "party", "nature": "actual"},
                     Ctx(node_id=n.node_id)).claim_id
    b_ = store.append(env.ws, {"kind": "fact", "loc": f"{sec}.r003.c02", "speaker": "party", "nature": "actual"},
                      Ctx(node_id=n.node_id)).claim_id
    store.append(env.ws, {"kind": "fact", "loc": f"{nsec}.r001.c02", "speaker": "party", "nature": "actual"},
                 Ctx(node_id=n.node_id))
    store.append(env.ws, {"kind": "premise", "text": "속성 없는 전제", "num": {"value": "3"}}, Ctx(node_id=n.node_id, mode="external"))
    ok, bad = record.compute_inputs(env.ws, n)
    assert ok == sorted([a, b_]) and bad == 2
    actx = registry.ActionCtx(level="ask")
    ar = registry.execute(env.ws, n, "compute", {"as_size": False}, "ask", actx)
    b = calc_step.build(env.ws, n, ar.follow.inputs)
    ext, loc, llms = adapters({"expr": "a / b", "inputs": {"a": "C2", "b": "C1"}, "test": None, "result": "42"})
    r = run_step(calc_step.SPEC, b, step_ctx(env, llms))
    req = calc_step.to_requests(r, b, n)
    c = store.append(env.ws, req, Ctx(node_id=n.node_id)).claim
    assert c["result"]["unit"] == "배" and "42" not in json.dumps(c["result"])
    assert c["item"] and len(c["item"]) <= 40


@pytest.mark.parametrize("reply", [{"bad": 1}, "", {"expr": "a + 2", "inputs": {"a": "C1"}},
                                   {"expr": "a", "inputs": {"a": "C9"}}, {"expr": "a", "inputs": {"a": "C1"},
                                                                          "test": {"op": "==", "threshold": "C1"}}])
def test_broken_calc_writes_nothing(env, reply) -> None:
    sec = _table(env.ws, env.a)
    n = node(env, "매출은", kind="value")
    store.append(env.ws, {"kind": "fact", "loc": f"{sec}.r001.c02", "speaker": "party", "nature": "actual"},
                 Ctx(node_id=n.node_id))
    b = calc_step.build(env.ws, n, {"claims": record.compute_inputs(env.ws, n)[0]})
    ext, loc, llms = adapters(reply)
    before = snapshot(env.ws)
    r = run_step(calc_step.SPEC, b, step_ctx(env, llms))
    assert r.outcome == "failed" and calc_step.to_requests(r, b, n) is None
    assert snapshot(env.ws) == before


def test_internal_table_goes_to_internal_model_or_blocks(env, tmp_path) -> None:
    sec = _table(env.ws, env.i)
    n = node(env, "매출액은", kind="value")
    b = pick_cells.build(env.ws, n, {"section": sec, "chunks": [{"index": 1, "rows": _rows(env.ws, sec)}]})[0]
    ext, loc, llms = adapters({"cells": []})
    r = run_step(pick_cells.SPEC, b, step_ctx(env, llms))
    assert ext.calls == 0 and loc.calls == 1 and r.model == "local-a"
    # local 모드: 외부 어댑터가 불리지 않는다
    ext2, loc2, llms2 = adapters({"cells": []})
    pub = _table(env.ws, env.a)
    b2 = pick_cells.build(env.ws, n, {"section": pub, "chunks": [{"index": 1, "rows": _rows(env.ws, pub)}]})[0]
    run_step(pick_cells.SPEC, b2, step_ctx(env, llms2, mode="local"))
    assert ext2.calls == 0
    # internal_model이 없으면 blocked_label
    e2 = make_env(tmp_path, internal_model=None, name="w2")
    d = material.add(e2.ws, NUM / "statement_b.xml", date="2026-03-03", label="internal")["docs"][0]["doc_id"]
    sec2 = _table(e2.ws, d)
    n2 = node(e2, "매출액은", kind="value")
    b3 = pick_cells.build(e2.ws, n2, {"section": sec2, "chunks": [{"index": 1, "rows": _rows(e2.ws, sec2)}]})[0]
    ext3, loc3, llms3 = adapters({"cells": []})
    r3 = run_step(pick_cells.SPEC, b3, step_ctx(e2, llms3))
    assert r3.fail_reason == "blocked_label" and ext3.calls == 0
    for c in CANARIES:
        assert c not in ext.text


def test_machine_attrs_one_call_per_group_and_neighbor_unit(env) -> None:
    from telescope_cli import runlog
    from telescope_cli.ingest import store as ingest_store
    from telescope_cli.loop.machine import LoopIO, Machine, _Pending
    xml = ("<report><section><title>메모</title><p>가상 자료다. 단위는 백만원이다. 매출은 1,234이고 비용은 1,000이다.</p>"
           "</section></report>").encode()
    d = ingest_store.ingest(env.ws, xml, connector="local", fmt="xml_generic", ext="xml", title="m", label="public",
                            published_date="2026-02-01", ref="m").doc_id
    sec, u = next((s["section_id"], x) for s in shape.list_sections(env.ws, d)
                  for x in shape.load_units(env.ws, d, s["section_id"]) if len(x.get("numbers") or []) == 2)
    nsec = _table(env.ws, env.n)
    n = node(env, "매출은", kind="value")
    answers = [{"unit": {"value": "원", "at": "L2"}}, {"unit": {"value": "unknown", "at": "none"}}]
    calls = []

    class Fake(FakeLLM):
        def _next(self):
            calls.append(1)
            return answers[len(calls) - 1]

    llms = {"api-a": Fake(alias="api-a", external=True), "local-a": Fake(alias="local-a")}
    run = runlog.start_run(env.ws, root=n.node_id, roles={}, prompt_hashes={}, config=env.config)
    m = Machine(env.ws, LoopIO(config=env.config, make_llm=lambda a: llms[a]), run, n.node_id)
    out = _Pending()
    ctx = Ctx(node_id=n.node_id)
    for x in u["numbers"]:
        out.claims.append(({"kind": "fact", "loc": f"{d}#{sec}.{u['unit_id']}.{x['n']}", "speaker": "party",
                            "nature": "actual"}, ctx))
    for r in _rows(env.ws, nsec):
        out.claims.append(({"kind": "fact", "loc": f"{nsec}.{r}.c02", "speaker": "party", "nature": "actual"}, ctx))
    m._attrs(n, out)
    assert len(calls) == 2           # 같은 문장 하나, 같은 열 하나
    got = [store.append(env.ws, req, c).claim for req, c in out.claims]
    assert got[0]["num"]["unit"] == "원" and got[0]["num"]["scale"] == "1000000"
    assert got[1]["num"]["src"]["unit"] == got[0]["num"]["src"]["unit"]
    assert all(c["num"]["unit"] == "unknown" for c in got[2:])
