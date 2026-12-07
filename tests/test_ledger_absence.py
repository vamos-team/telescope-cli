from __future__ import annotations

from telescope_cli.actions import registry
from telescope_cli.ledger import absence
from tests.t06env import log_search, make_env, node


def _read(env, node_id, target, redo=()):
    return registry.log_call(env.ws, {
        "action": "read", "purpose": None, "signature": "11111111", "args": {"target": target}, "hits": [],
        "results": [target], "read": {"chunks": 1, "chunks_failed": len(redo), "chunks_skipped": 0, "redo": list(redo)},
        "follow": "ok", "external": False, "query_label": "public", "approved": "n/a", "corpus_rev": "x", "ok": True,
        "error": None, "seconds": 0.0, "node_id": node_id, "run_id": "r-0001", "step_id": None})


def test_reads_done(tmp_path) -> None:
    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가")
    secs = [f"{env.pub_doc}#s0002", f"{env.pub_doc}#s0003"]
    k = log_search(env, n.node_id, secs)
    call = next(c for c in absence.load_calls(env.ws) if c["call_id"] == k)
    assert not absence.reads_done(env.ws, call, 3)
    _read(env, n.node_id, secs[0])
    _read(env, n.node_id, secs[1], redo=[1])          # redo가 남은 읽기는 세지 않는다
    assert not absence.reads_done(env.ws, call, 3)
    _read(env, n.node_id, secs[1])
    assert absence.reads_done(env.ws, call, 3)
    assert absence.reads_done(env.ws, k, 1)
    empty = log_search(env, n.node_id, [])
    assert absence.reads_done(env.ws, empty, 3)


def test_scope_text_fixed(tmp_path) -> None:
    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가")
    secs = [f"{env.pub_doc}#s0002", f"{env.pub_doc}#s0003"]
    k = log_search(env, n.node_id, secs, purpose="counter", query="매출 감소")
    _read(env, n.node_id, secs[0])
    a = absence.scope_text(env.ws, [k])
    assert a == absence.scope_text(env.ws, [k])
    assert "문서 3건" in a and "매출 감소" in a and "구역 2개 가운데 1개를 읽었고 1개는 읽지 않았다" in a
    assert "없다" not in a


def test_proposal_label_merges_counter_query_label(tmp_path) -> None:
    """반증 탐색의 검색어 원문이 scope_text에 들므로 그 query_label이 제안의 표시에 합쳐진다."""
    from telescope_cli.ledger import store as ls
    from telescope_cli.ledger.schema import Ctx
    from telescope_cli.ops.claims import verify_all
    from tests.t06env import add_fact, log_search, make_env, node

    env = make_env(tmp_path)
    n = node(env, "A사의 대응 선택지는 무엇인가", kind="options", target={"entities": [env.ent_a]})
    f = add_fact(env, n.node_id, f"{env.pub_doc}#s0001.u001", subject=env.ent_a)
    k1 = log_search(env, n.node_id, [], purpose="counter", query="공개질의", query_label="public")
    est = ls.append(env.ws, {"kind": "estimate", "subject": env.ent_a, "text": "전망은 밝다", "based_on": [f],
                             "premises": ["전제"], "value": {"num": None, "low": None, "high": None, "label": "상승"},
                             "like": None, "target_time": "2026", "falsifier": "반대면 틀림",
                             "counter": {"calls": [k1], "claims": []}, "scenario": None},
                    Ctx(node_id=n.node_id, run_id="r-0001", step_id="r-0001:0001", bundle_label="public"))
    k2 = log_search(env, n.node_id, [f"{env.pub_doc}#s0002"], purpose="counter", query="숨은질의",
                    query_label="internal")
    pr = ls.append(env.ws, {"kind": "proposal", "subject": env.ent_a, "text": "줄인다", "based_on": [est.claim_id],
                            "counter": {"calls": [k1, k2], "claims": []}, "unverified": []},
                   Ctx(node_id=n.node_id, run_id="r-0001", step_id="r-0001:0002", bundle_label="public"))
    c = ls.view(env.ws).get(pr.claim_id)
    assert c["label"] == "internal" and "숨은질의" in c["counter"]["scope_text"]
    # 제안을 쓴 뒤의 읽기가 저장된 범위 문장을 어긋나게 만들지 않는다
    from telescope_cli.actions import registry
    registry.log_call(env.ws, {
        "action": "read", "purpose": None, "signature": "00000001", "args": {"target": f"{env.pub_doc}#s0002"},
        "hits": [], "results": [], "read": {"chunks": 1, "chunks_failed": 0, "chunks_skipped": 0, "redo": []},
        "follow": "ok", "external": False, "query_label": "public", "approved": "n/a", "corpus_rev": None,
        "ok": True, "error": None, "seconds": 0.0, "node_id": n.node_id, "run_id": "r-0001", "step_id": None})
    line = next(x for x in verify_all(env.ws)["lines"] if x["claim_id"] == pr.claim_id)
    assert not [p for p in line["problems"] if p.startswith("stored_mismatch")], line


def test_record_absence_action(tmp_path) -> None:
    """조건 미달이면 min_search_unmet로 거부하고, 채우면 코드가 범위 문장을 쓴 부재가 장부에 들어간다."""
    from telescope_cli.ledger import store as ls
    from telescope_cli.ledger.schema import Ctx

    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가")
    sec = f"{env.pub_doc}#s0002"
    log_search(env, n.node_id, [sec], query="매출")
    ar = registry.execute(env.ws, n, "record_absence", {"kind": "not_found", "refs": []}, "ask")
    assert ar.data["reject"][0] == "min_search_unmet" and not ar.claim_requests
    log_search(env, n.node_id, [sec], query="매출액 규모")
    _read(env, n.node_id, sec)
    ar = registry.execute(env.ws, n, "record_absence", {"kind": "not_found", "refs": []}, "ask")
    assert ar.claim_requests, ar.data
    r = ls.append(env.ws, ar.claim_requests[0], Ctx(node_id=n.node_id))
    assert r.ok, r
    assert r.claim["scope_text"] and "없다" not in r.claim["scope_text"] and r.claim["corpus_rev"]


def test_corpus_changed_does_not_reopen_not_found_node(tmp_path) -> None:
    """자료가 늘어 부재에 corpus_changed 재검토가 붙어도 마디는 다시 열지 않는다(T10 요구 15). 알림에만 남는다."""
    from telescope_cli.agenda import close
    from telescope_cli.agenda import store as agenda_store
    from telescope_cli.ledger import store as ls
    from telescope_cli.ledger.schema import Ctx
    from telescope_cli.ops import material

    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가")
    sec = f"{env.pub_doc}#s0002"
    log_search(env, n.node_id, [sec], query="매출")
    log_search(env, n.node_id, [sec], query="매출액 규모")
    _read(env, n.node_id, sec)
    ar = registry.execute(env.ws, n, "record_absence", {"kind": "not_found", "refs": []}, "ask")
    assert ls.append(env.ws, ar.claim_requests[0], Ctx(node_id=n.node_id)).ok
    close.apply(env.ws, n.node_id)
    assert agenda_store.get(env.ws, n.node_id).status == "not_found"
    extra = tmp_path / "extra.xml"
    extra.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<report><title>추가 자료</title><section>'
                     '<title>추가 구역</title><p>관계없는 문장이다.</p></section></report>', encoding="utf-8")
    out = material.add(env.ws, extra, date="2026-11-30", label="public")
    kinds = {x["kind"] for x in out["notices"]}
    assert "corpus_changed" in kinds and "reopened" not in kinds, out["notices"]
    assert agenda_store.get(env.ws, n.node_id).status == "not_found"


def test_counter_requirement_counts_only_usable_connectors(tmp_path) -> None:
    """등록만 된 연결 장치는 세지 않는다. 문서가 있는 장치와 can_find가 참인 장치만 센다."""
    from telescope_cli.loop import bounds

    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가", target={"entities": [env.ent_a]})
    used = bounds.usable_connectors(env.ws, n)
    assert used == {"local"}          # 문서는 모두 local이고 A사에는 외부 식별자가 없다
    assert bounds.counter_requirement(env.ws, n, None)["available"] == 1


def _add_extra(env, tmp_path, name="extra.xml"):
    from telescope_cli.ops import material
    extra = tmp_path / name
    extra.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<report><title>추가 자료</title><section>'
                     '<title>추가 구역</title><p>관계없는 문장이다.</p></section></report>', encoding="utf-8")
    return material.add(env.ws, extra, date="2026-11-30", label="public")


def test_absence_rejects_search_on_stale_corpus(tmp_path) -> None:
    """탐색 뒤 문서가 새로 들어오면 그 탐색으로는 부재를 적지 못한다. 다시 찾으면 적을 수 있고 corpus_rev는 탐색의 것이다."""
    from telescope_cli.ledger import store as ls
    from telescope_cli.ledger.schema import Ctx
    from telescope_cli.search import catalog

    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가")
    sec = f"{env.pub_doc}#s0002"
    k1 = log_search(env, n.node_id, [sec], query="매출")
    k2 = log_search(env, n.node_id, [sec], query="매출액 규모")
    _read(env, n.node_id, sec)
    _add_extra(env, tmp_path)
    # 행동: 지금 문서 묶음의 탐색이 없으므로 전제 조건부터 걸린다
    ar = registry.execute(env.ws, n, "record_absence", {"kind": "not_found", "refs": []}, "ask")
    assert ar.skipped == "precondition" and not ar.claim_requests
    # 장부: 낡은 탐색을 근거로 직접 적어도 min_search_unmet로 탈락한다
    r = ls.append(env.ws, {"kind": "absence", "type": "not_found", "calls": [k1, k2], "structural_basis": None,
                           "subject": None, "item": "매출", "period": None}, Ctx(node_id=n.node_id))
    assert not r.ok and r.reason == "min_search_unmet", r
    # 같은 검색어로 다시 찾을 수 있다(문서가 바뀌어 같은 서명이 소진되지 않는다)
    assert registry.signature_for(env.ws, n, "search", {"queries": ["매출"]}) not in registry.executed(env.ws, n.node_id)
    log_search(env, n.node_id, [sec], query="매출")
    log_search(env, n.node_id, [sec], query="매출액 규모")
    ar = registry.execute(env.ws, n, "record_absence", {"kind": "not_found", "refs": []}, "ask")
    assert ar.claim_requests and k1 not in ar.claim_requests[0]["calls"], ar.data
    r = ls.append(env.ws, ar.claim_requests[0], Ctx(node_id=n.node_id))
    assert r.ok and r.claim["corpus_rev"] == catalog.corpus_rev(env.ws)
    assert "문서 4건" in r.claim["scope_text"]


def test_verify_catches_absence_corpus_rev_mismatch(tmp_path) -> None:
    """적힌 corpus_rev가 근거 탐색의 것과 다르면 tele verify가 잡는다."""
    import json
    from telescope_cli.ledger import store as ls
    from telescope_cli.ledger.schema import Ctx
    from telescope_cli.ops.claims import verify_all

    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가")
    sec = f"{env.pub_doc}#s0002"
    log_search(env, n.node_id, [sec], query="매출")
    log_search(env, n.node_id, [sec], query="매출액 규모")
    _read(env, n.node_id, sec)
    ar = registry.execute(env.ws, n, "record_absence", {"kind": "not_found", "refs": []}, "ask")
    r = ls.append(env.ws, ar.claim_requests[0], Ctx(node_id=n.node_id))
    assert r.ok
    line = next(x for x in verify_all(env.ws)["lines"] if x["claim_id"] == r.claim_id)
    assert line["ok"], line
    p = env.ws.root / "ledger" / "claims.jsonl"
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    for row in rows:
        if row.get("claim_id") == r.claim_id:
            row["corpus_rev"] = "9-deadbeef"           # 낡은 탐색에 지금 문서 묶음을 적은 것처럼
    p.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")
    line = next(x for x in verify_all(env.ws)["lines"] if x["claim_id"] == r.claim_id)
    assert any("corpus_rev" in pr for pr in line["problems"]), line
