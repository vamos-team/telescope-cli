"""T10: 대응(기준별 재계산, 코드 판정, 모델 판정의 받기), 불일치·변화 연결, 독립 확인."""

from __future__ import annotations

import json

from telescope_cli import jsonl
from telescope_cli.actions import registry
from telescope_cli.ingest import shape
from telescope_cli.ledger import match, store
from telescope_cli.ledger.schema import Ctx
from telescope_cli.notes import resolve


def _cell(ws, doc, row):
    sec = next(s["section_id"] for s in shape.list_sections(ws, doc) if s["kind"] == "table")
    return f"{doc}#{sec}.r{row:03d}.c02"


def _setup(ws, ingest_fixture, *, b_attrs=None):
    ent = resolve.ensure(ws, "가상회사", "company", None, "public")
    a = ingest_fixture("match/source_a.xml", date="2026-03-01", entity="가상회사", attrs={"primary": True}).doc_id
    b = ingest_fixture("match/source_b.xml", date="2026-03-10", entity="가상회사",
                       attrs=b_attrs or {"primary": True}).doc_id

    def fact(doc, row, node_id=None):
        r = store.append(ws, {"kind": "fact", "loc": _cell(ws, doc, row), "speaker": "party", "nature": "actual",
                              "subject": ent}, Ctx(node_id=node_id))
        assert r.ok, r
        return r
    return ent, a, b, fact


def test_code_match_confirmed_and_recompute(ws, ingest_fixture) -> None:
    _, a, b, fact = _setup(ws, ingest_fixture)
    left = fact(a, 1).claim_id
    right = fact(b, 1).claim_id
    view = store.view(ws)
    ev = match.evaluate(ws, view, left, [right])
    assert not ev.needs_model
    out = match.decide(view, ev, None, model=False)
    r = store.append(ws, out.claim)
    assert r.ok and r.claim["decision"] == "confirmed"
    names = {c["name"]: c["result"] for c in r.claim["criteria"]}
    assert names["amount"] == "match" and names["period"] == "match" and names["name"] == "match"
    # 코드 기준을 고친 요청은 다시 계산과 어긋나 탈락한다
    bad = json.loads(json.dumps(out.claim))
    bad["criteria"][0]["detail"] = "차이 999"
    bad["criteria"][0]["result"] = "mismatch"
    assert store.append(ws, bad).reason in ("recompute_mismatch", "ambiguous_match")


def test_failing_candidate_rejected(ws, ingest_fixture) -> None:
    _, a, b, fact = _setup(ws, ingest_fixture)
    left = fact(a, 1).claim_id
    cost = fact(b, 3).claim_id            # 매출원가 810: 금액이 다르다
    view = store.view(ws)
    ev = match.evaluate(ws, view, left, [cost])
    out = match.decide(view, ev, cost, model=True)
    assert out.claim is None and out.reject[0] == "ambiguous_match"


def test_model_name_needed(ws, ingest_fixture) -> None:
    _, a, b, fact = _setup(ws, ingest_fixture)
    left = fact(a, 1).claim_id
    other = fact(b, 2).claim_id           # 영업수익: 이름을 코드가 가르지 못한다
    view = store.view(ws)
    ev = match.evaluate(ws, view, left, [other])
    assert ev.needs_model and ev.undecided == [other]
    assert match.decide(view, ev, None, model=True).claim is None     # none이면 주장 없음
    out = match.decide(view, ev, other, model=True)
    r = store.append(ws, out.claim)
    assert r.ok and any(c["detail"] == match.MODEL_NAME for c in r.claim["criteria"])


def test_conflict_link_and_sufficiency(ws, ingest_fixture) -> None:
    from telescope_cli.agenda import store as agenda_store
    from telescope_cli.loop import bounds
    ent, a, b, fact = _setup(ws, ingest_fixture, b_attrs={"primary": True, "assurance": "reviewed"})
    n = agenda_store.add_node(ws, parent=None, kind="value", question="가상회사의 매출원가", origin="user",
                              label="public", approved=True, target={"entities": [ent]})
    fact(a, 2, n.node_id)
    r = fact(b, 3, n.node_id)             # 800 대 810: 같은 대상·항목·기간·기준
    assert any(rel == "conflicts" for rel, _ in r.links)
    marks = [m for m in jsonl.read(ws.marks_file) if m.get("relation") == "conflicts"]
    assert len(marks) == 1
    assert bounds.discrepancy(ws, n) and not bounds.sufficient(ws, n)
    assert "discrepancy" in bounds.signals(ws, n)


def test_changes_link_across_periods(ws, ingest_fixture) -> None:
    ent, a, b, fact = _setup(ws, ingest_fixture)
    p = ingest_fixture("match/source_b_prev.xml", date="2025-03-10", entity="가상회사").doc_id
    fact(p, 1)
    r = fact(b, 3)
    assert any(rel == "changes" for rel, _ in r.links)


def test_try_match_action(ws, ingest_fixture) -> None:
    from telescope_cli.agenda import store as agenda_store
    _, a, b, fact = _setup(ws, ingest_fixture)
    n = agenda_store.add_node(ws, parent=None, kind="match", question="두 출처의 매출액이 같은 것인가",
                              origin="user", label="public", approved=True)
    left = fact(a, 1, n.node_id).claim_id
    right = fact(b, 1, n.node_id).claim_id
    ar = registry.execute(ws, n, "try_match", {"refs": [left, right]}, "ask")
    assert ar.skipped is None and ar.follow is None
    assert ar.claim_requests and ar.claim_requests[0]["right"] == right


def test_independent_confirmation_is_sufficient(ws, ingest_fixture) -> None:
    from telescope_cli.agenda import store as agenda_store
    from telescope_cli.loop import bounds
    ent = resolve.ensure(ws, "가상회사", "company", None, "public")
    attrs = {"primary": True, "assurance": "reviewed"}
    a = ingest_fixture("match/source_a.xml", date="2026-03-01", entity="가상회사", attrs=attrs).doc_id
    n = agenda_store.add_node(ws, parent=None, kind="value", question="가상회사의 매출액", origin="user",
                              label="public", approved=True, target={"entities": [ent]})

    def fact(doc):
        assert store.append(ws, {"kind": "fact", "loc": _cell(ws, doc, 1), "speaker": "party", "nature": "actual",
                                 "subject": ent}, Ctx(node_id=n.node_id)).ok
    fact(a)
    assert not bounds.sufficient(ws, n)           # 검토받은 1차 자료 하나는 강한 단독이 아니다
    b = ingest_fixture("match/source_b.xml", date="2026-03-10", entity="가상회사", attrs=attrs).doc_id
    fact(b)
    assert bounds.sufficient(ws, n)               # 서로 다른 1차 문서 둘이 같은 값


def test_loop_makes_discrepancy_node(ws, ingest_fixture) -> None:
    """루프가 불일치 연결을 받으면 두 사실을 근거로 한 `match` 마디를 코드가 만든다(같은 쌍은 한 번)."""
    from telescope_cli import runlog
    from telescope_cli.agenda import store as agenda_store
    from telescope_cli.config import Config
    from telescope_cli.loop.machine import LoopIO, Machine, _Pending

    ent, a, b, fact = _setup(ws, ingest_fixture)
    root = agenda_store.add_node(ws, parent=None, kind="value", question="가상회사의 매출원가", origin="user",
                                 label="public", approved=True, target={"entities": [ent]})
    fact(a, 2, root.node_id)
    run = runlog.start_run(ws, root=root.node_id, roles={}, prompt_hashes={}, config=Config())
    m = Machine(ws, LoopIO(config=Config(), make_llm=lambda a: None), run, root.node_id)
    out = _Pending()
    out.claims.append(({"kind": "fact", "loc": _cell(ws, b, 3), "speaker": "party", "nature": "actual",
                        "subject": ent}, Ctx(node_id=root.node_id)))
    m.finish(root, out, m.snapshot(), added=None, new_keys=None, failed=False, picked=None, ar=None)
    kids = [n for n in agenda_store.load(ws).nodes.values() if n.origin == "code" and n.kind == "match"]
    assert len(kids) == 1 and len(kids[0].basis_claims) == 2 and kids[0].approved
    m.discrepancy_node(root, *kids[0].basis_claims)
    assert len([n for n in agenda_store.load(ws).nodes.values() if n.kind == "match"]) == 1
