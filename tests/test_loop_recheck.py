"""끝까지 도는 흐름의 재확인에서 나온 결함: 불일치의 CT 비교, 같은 계산과 같은 사실의 중복, 종합 묶음의 표시,
이미 쓴 검색어."""

from __future__ import annotations

from decimal import Decimal

from telescope_cli import jsonl, labels, runlog
from telescope_cli.agenda import close
from telescope_cli.agenda import store as agenda_store
from telescope_cli.config import Config
from telescope_cli.ingest import shape
from telescope_cli.ledger import store
from telescope_cli.ledger.schema import Ctx
from telescope_cli.loop import baseline as baseline_mod
from telescope_cli.loop.machine import LoopIO, Machine
from telescope_cli.notes import resolve


def _cell(ws, doc, row):
    sec = next(s["section_id"] for s in shape.list_sections(ws, doc) if s["kind"] == "table")
    return f"{doc}#{sec}.r{row:03d}.c02"


def _machine(ws, root):
    run = runlog.start_run(ws, root=root, roles={}, prompt_hashes={}, config=Config())
    return Machine(ws, LoopIO(config=Config(), make_llm=lambda a: None), run, root)


def _fact(ws, ent, loc, node_id=None):
    r = store.append(ws, {"kind": "fact", "loc": loc, "speaker": "party", "nature": "actual", "subject": ent},
                     Ctx(node_id=node_id))
    assert r.ok, r
    return r.claim_id


def test_discrepancy_ct_only_for_aligned_facts(ws, ingest_fixture, monkeypatch) -> None:
    """CT는 기준치(원)의 단위로 잰 값이다. 비율 두 값의 차이를 CT와 견주어 자르지 않는다."""
    ent = resolve.ensure(ws, "가상회사", "company", None, "public")
    a = ingest_fixture("match/source_a.xml", date="2026-03-01", entity="가상회사").doc_id
    b = ingest_fixture("match/source_b.xml", date="2026-03-10", entity="가상회사").doc_id
    ra = ingest_fixture("match/ratio_a.xml", date="2026-03-01", entity="가상회사").doc_id
    rb = ingest_fixture("match/ratio_b.xml", date="2026-03-10", entity="가상회사").doc_id
    root = agenda_store.add_node(ws, parent=None, kind="value", question="가상회사의 수익성", origin="user",
                                 label="public", approved=True, target={"entities": [ent]})
    base = _fact(ws, ent, _cell(ws, a, 1))
    monkeypatch.setattr(baseline_mod, "baseline", lambda *_a, **_k: baseline_mod.Baseline(
        status="set", base=base, CT=Decimal("1000000000000"), PM=Decimal("1"), M=Decimal("1")))
    m = _machine(ws, root.node_id)
    # 원 단위 두 값(차이 10백만원)은 기준치와 정렬되므로 CT 이하로 잘린다
    cut = m.discrepancy_node(root, _fact(ws, ent, _cell(ws, a, 2)), _fact(ws, ent, _cell(ws, b, 3)))
    assert cut is not None and cut["rule"] == "below_tolerance"
    # % 두 값은 기준치와 정렬되지 않는다: 자르지 않고 불일치를 푸는 마디를 만든다
    p1, p2 = _fact(ws, ent, _cell(ws, ra, 1)), _fact(ws, ent, _cell(ws, rb, 1))
    assert m.discrepancy_node(root, p1, p2) is None
    kids = [n for n in agenda_store.load(ws).nodes.values() if n.origin == "code" and set(n.basis_claims) == {p1, p2}]
    assert len(kids) == 1


def test_same_calc_on_same_node_not_written_twice(ws, ingest_fixture, monkeypatch) -> None:
    from telescope_cli.actions import record
    ent = resolve.ensure(ws, "가상회사", "company", None, "public")
    a = ingest_fixture("match/source_a.xml", date="2026-03-01", entity="가상회사").doc_id
    n = agenda_store.add_node(ws, parent=None, kind="value", question="가상회사의 원가율", origin="user",
                              label="public", approved=True, target={"entities": [ent]})
    x, y = _fact(ws, ent, _cell(ws, a, 2), n.node_id), _fact(ws, ent, _cell(ws, a, 1), n.node_id)
    monkeypatch.setattr(baseline_mod, "baseline", lambda *_a, **_k: baseline_mod.Baseline(status="set", base=y))
    sig_before = record._sig_compute(ws, n)
    req = {"kind": "calc", "expr": "a / b * 100", "inputs": {"a": x, "b": y}, "subject": ent, "item": "원가율"}
    assert store.append(ws, req, Ctx(node_id=n.node_id)).ok
    # 이 마디의 계산이 낸 주장은 compute의 서명 입력에 들지 않는다: 같은 입력으로 다시 고르면 반복이다
    assert record._sig_compute(ws, n) == sig_before
    m = _machine(ws, n.node_id)
    assert m._reuse_existing(dict(req), Ctx(node_id=n.node_id))
    assert not m._reuse_existing({**req, "expr": "b / a * 100"}, Ctx(node_id=n.node_id))
    # 크기 재기로 같은 계산을 다시 내면 새 줄 없이 그 계산(결과 %)을 마디의 크기로 붙인다
    assert m._reuse_existing({**req, "as_size": True}, Ctx(node_id=n.node_id))
    calcs = [c for c in store.current(ws) if c["kind"] == "calc"]
    assert len(calcs) == 1 and agenda_store.get(ws, n.node_id).size.claim_id == calcs[0]["claim_id"]


def test_same_fact_on_another_node_is_attached_not_duplicated(ws, ingest_fixture) -> None:
    from telescope_cli.loop.machine import _Pending
    ent = resolve.ensure(ws, "가상회사", "company", None, "public")
    a = ingest_fixture("match/source_a.xml", date="2026-03-01", entity="가상회사").doc_id
    root = agenda_store.add_node(ws, parent=None, kind="locate", question="가상회사의 매출", origin="user",
                                 label="public", approved=True, target={"entities": [ent]})
    kid = agenda_store.add_node(ws, parent=root.node_id, kind="locate", question="가상회사의 매출액 위치",
                                origin="user", label="public", approved=True, target={"entities": [ent]})
    first = _fact(ws, ent, _cell(ws, a, 1), root.node_id)
    m = _machine(ws, root.node_id)
    out = _Pending()
    out.claims.append(({"kind": "fact", "loc": _cell(ws, a, 1), "speaker": "party", "nature": "actual",
                        "subject": ent}, Ctx(node_id=kid.node_id)))
    m.finish(kid, out, m.snapshot(), added=None, new_keys=None, failed=False, picked=None, ar=None)
    facts = [c for c in store.current(ws) if c["kind"] == "fact"]
    assert [c["claim_id"] for c in facts] == [first]
    cur = agenda_store.get(ws, kid.node_id)
    assert cur.attached == [first]
    assert [c["claim_id"] for c in close.node_claims(store.view(ws), cur)] == [first]


def test_synthesize_split_keeps_public_sentences_public(ws, ingest_fixture) -> None:
    from telescope_cli.steps import synthesize
    ent = resolve.ensure(ws, "가상회사", "company", None, "public")
    a = ingest_fixture("match/source_a.xml", date="2026-03-01", entity="가상회사").doc_id
    b = ingest_fixture("match/source_b.xml", date="2026-03-10", entity="가상회사", label="internal").doc_id
    n = agenda_store.add_node(ws, parent=None, kind="locate", question="가상회사의 매출", origin="user",
                              label="public", approved=True, target={"entities": [ent]})
    pub = store.get(ws, _fact(ws, ent, _cell(ws, a, 1), n.node_id))
    internal = store.get(ws, _fact(ws, ent, _cell(ws, b, 2), n.node_id))
    parts = synthesize.split(n, [pub, internal], [])
    assert [([c["claim_id"] for c in p], only) for p, _, only in parts] == [
        ([pub["claim_id"]], False), ([internal["claim_id"]], True)]
    # public 재료만 넣은 묶음은 public이다(문장 표시 = 가리킨 주장 + 걸음 표시)
    assert synthesize.build(ws, n, claims=parts[0][0]).label == labels.PUBLIC
    assert synthesize.build(ws, n, claims=parts[1][0]).label == labels.INTERNAL
    # 섞이지 않았으면 한 번이다
    assert len(synthesize.split(n, [pub], [])) == 1


def test_choose_shows_used_queries_and_default_skips_exhausted(ws, ingest_fixture) -> None:
    from telescope_cli.actions import registry
    from telescope_cli.loop import policy
    from telescope_cli.search.tokenize import nouns
    from telescope_cli.steps import choose
    ingest_fixture("match/source_a.xml", date="2026-03-01")
    n = agenda_store.add_node(ws, parent=None, kind="estimate", question="매출원가 감소 영향", origin="user",
                              label="public", approved=True)
    qs = nouns(n.question)[:5]
    for purpose in ("find", "counter"):
        ar = registry.execute(ws, n, "search", {"queries": qs, "purpose": purpose}, "ask")
        registry.log_call(ws, ar.call)
    opts = policy.options(ws, n, "ask")
    blank = [o for o in opts if o.action == "search" and "queries" in o.blanks]
    assert blank and all(o.sign({**o.args, "queries": qs}) in opts.executed for o in blank)
    # 기본 선택은 이미 실행한 검색어로 채운 선택지를 고르지 않는다
    d = policy.default_choice(opts, n)
    assert d is None or not ("queries" in d.args and d.action == "search" and d.sign() in opts.executed)
    text = choose.build(ws, n, opts).text()
    assert "이미 쓴 검색어: " + ", ".join(sorted(set(qs))) in text
    assert len(jsonl.read(ws.calls_file)) == 2
