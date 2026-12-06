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
