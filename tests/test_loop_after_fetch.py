"""스모크 시험에서 나온 결함의 회귀 시험: 승인 대기 걸음과 적재 뒤의 idle, 중복 받기와 검색어, 나갈 검색어의 원문,
대상 이름을 검색어 재료로 넣기. 네트워크와 실제 모델은 쓰지 않는다."""

from __future__ import annotations

from telescope_cli import jsonl, runlog
from telescope_cli.actions import registry
from telescope_cli.actions import source as source_actions
from telescope_cli.actions.registry import ActionCtx, ActionResult
from telescope_cli.agenda import store as agenda_store
from telescope_cli.config import Config
from telescope_cli.loop import machine, permissions, policy
from tests.t06env import log_search, make_env, node


def _machine(env, root):
    run = runlog.start_run(env.ws, root=root, roles={}, prompt_hashes={}, config=Config())
    return machine.Machine(env.ws, machine.LoopIO(config=Config(), make_llm=lambda a: None), run, root)


def _tree(env):
    root = node(env, "A사의 매출과 고객은 무엇인가", target={"entities": [env.ent_a]})
    a = node(env, "A사의 매출은 얼마인가", parent=root.node_id, target={"entities": [env.ent_a]})
    b = node(env, "A사의 고객은 누구인가", parent=root.node_id, target={"entities": [env.ent_a]})
    for n in (a, b):
        agenda_store.update(env.ws, n.node_id, counters={"steps": 1, "idle": 1, "failures": 0})
    return root, a, b


def _fetch_args(ref="https://news.example.test/a1"):
    return {"connector": "web", "kind": "url", "ref": ref, "title": "가상 기사", "published_date": "2026-11-20",
            "params": {}}


def test_deferred_step_does_not_count_idle(tmp_path) -> None:
    env = make_env(tmp_path)
    root, a, _ = _tree(env)
    m = _machine(env, root.node_id)
    pend = {"kind": "fetch", "label": "public", "node_id": a.node_id, "status": "pending",
            "detail": {"action": "fetch", "args": _fetch_args()}}
    ar = ActionResult(pending=pend, data={"deferred": True})
    m.finish(agenda_store.get(env.ws, a.node_id), machine._Pending(), m.snapshot(), added=None, new_keys=None,
             failed=False, picked=None, ar=ar)
    assert agenda_store.get(env.ws, a.node_id).counters.idle == 1      # 승인 대기로 미룬 걸음은 세지 않는다
    assert m.run_idle == 0


def test_loaded_document_resets_idle_of_open_nodes(tmp_path) -> None:
    env = make_env(tmp_path)
    root, a, b = _tree(env)
    m = _machine(env, root.node_id)
    ar = ActionResult(data={"fetched": 1, "load": {"created": ["web-20261120-00000000"]}})
    m.finish(agenda_store.get(env.ws, a.node_id), machine._Pending(), m.snapshot(), added=None, new_keys=None,
             failed=False, picked=None, ar=ar)
    assert agenda_store.get(env.ws, a.node_id).counters.idle == 0
    assert agenda_store.get(env.ws, b.node_id).counters.idle == 0


def test_auto_absence_waits_for_search_on_new_corpus(tmp_path) -> None:
    """새 문서가 들어온 뒤에는 그 문서 묶음에서 다시 찾기 전에 모델 없는 부재 기록을 하지 않는다."""
    from telescope_cli.ops import material

    env = make_env(tmp_path)
    root, a, _ = _tree(env)
    m = _machine(env, root.node_id)
    log_search(env, a.node_id, [], query="매출")
    log_search(env, a.node_id, [], query="매출액 규모")
    assert m.absence_due(agenda_store.get(env.ws, a.node_id))
    extra = tmp_path / "extra.xml"
    extra.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<report><title>추가</title><section><title>구역</title>'
                     '<p>관계없는 문장이다.</p></section></report>', encoding="utf-8")
    material.add(env.ws, extra, date="2026-11-30", label="public")
    assert not m.absence_due(agenda_store.get(env.ws, a.node_id))
    log_search(env, a.node_id, [], query="매출")
    assert m.absence_due(agenda_store.get(env.ws, a.node_id))


def test_same_fetch_and_query_queued_once(tmp_path) -> None:
    env = make_env(tmp_path)
    root, a, b = _tree(env)
    r1 = permissions.enqueue(env.ws, {"kind": "fetch", "label": "public", "node_id": a.node_id,
                                      "detail": {"action": "fetch", "args": _fetch_args()}})
    r2 = permissions.enqueue(env.ws, {"kind": "fetch", "label": "public", "node_id": b.node_id,
                                      "detail": {"action": "fetch", "args": _fetch_args()}})
    assert r1 == r2 and len(permissions.waiting(env.ws)) == 1
    assert permissions.fold(env.ws)[r1]["detail"]["nodes"] == [b.node_id]
    q = {"kind": "external_query", "label": "public", "detail": {"action": "find_source", "query": "web: 가상 검색"}}
    q1 = permissions.enqueue(env.ws, {**q, "node_id": a.node_id})
    q2 = permissions.enqueue(env.ws, {**q, "node_id": b.node_id})
    assert q1 == q2 and len(permissions.waiting(env.ws)) == 2
    # 거절하면 더한 마디도 다시 연다
    for n in (a, b):
        agenda_store.set_status(env.ws, n.node_id, "hold", "pending")
    out = permissions.decide(env.ws, q1, False)
    assert set(out["nodes"]) == {a.node_id, b.node_id}
    assert agenda_store.get(env.ws, b.node_id).status == "open"


def test_queued_candidate_not_offered_to_sibling(tmp_path) -> None:
    env = make_env(tmp_path)
    root, a, b = _tree(env)
    cand = {**_fetch_args(), "params": {}}
    for n in (a, b):
        registry.log_call(env.ws, {
            "action": "find_source", "purpose": "find", "signature": f"f{n.node_id}", "args": {}, "hits": [],
            "results": [cand], "read": None, "follow": None, "external": True, "query_label": "public",
            "approved": "user", "corpus_rev": None, "ok": True, "error": None, "seconds": 0.0, "node_id": n.node_id,
            "run_id": "r-0001", "step_id": None})
    calls = jsonl.read(env.ws.calls_file)
    assert any(o.action == "fetch" for o in policy.collect_options(env.ws, b, calls))
    permissions.enqueue(env.ws, {"kind": "fetch", "label": "public", "node_id": a.node_id,
                                 "detail": {"action": "fetch", "args": _fetch_args()}})
    assert not any(o.action == "fetch" for o in policy.collect_options(env.ws, b, calls))


def test_already_fetched_candidate_not_fetched_again(tmp_path, monkeypatch) -> None:
    env = make_env(tmp_path)
    root, a, b = _tree(env)
    registry.log_call(env.ws, {
        "action": "fetch", "purpose": None, "signature": "abcd0001", "args": _fetch_args(), "hits": [],
        "results": ["web-20261120-00000000"], "read": None, "follow": None, "external": True, "query_label": "public",
        "approved": "user", "corpus_rev": None, "ok": True, "error": None, "seconds": 0.0, "node_id": a.node_id,
        "run_id": "r-0001", "step_id": None})

    def boom(*_a, **_k):
        raise AssertionError("이미 받은 후보를 다시 받았다")
    monkeypatch.setattr(source_actions, "load", boom)
    ar = registry.execute(env.ws, b, "fetch", _fetch_args(), "ask", ActionCtx(level="ask", approved=True))
    assert ar.pending is None and ar.data["fetched"] == 0
    assert ar.call["external"] is False and ar.call["results"] == ["web-20261120-00000000"]


def test_find_source_query_is_plain_and_carries_subject(tmp_path, monkeypatch) -> None:
    """검색어로 찾는 장치에 나가는 검색어에 대상 이름을 재료로 넣고, 승인 대기에는 원문을 그대로 보인다."""
    from telescope_cli.connectors import web
    from telescope_cli.tui import repl

    env = make_env(tmp_path)
    root, a, _ = _tree(env)
    monkeypatch.setattr(web.WebConnector, "can_find", lambda self, e, s: True)
    args = {"connector": "web", "entity": None, "period": None, "queries": ["매출 규모"], "purpose": "find"}
    ar = registry.execute(env.ws, a, "find_source", args, "ask", ActionCtx(level="ask"))
    assert ar.pending is not None and ar.pending["kind"] == "external_query"
    d = ar.pending["detail"]
    assert d["args"]["queries"] == ["A사 매출 규모"]
    assert d["query"] == "web: A사 매출 규모" and not d["query"].startswith("{")
    text = repl.Chat._describe(None, {"req_id": "p000001", "kind": "external_query", "node_id": a.node_id,
                                      "detail": d})
    assert "web: A사 매출 규모" in text and "{" not in text
    # 이름이 이미 든 검색어는 그대로 둔다
    same, lab = source_actions.with_subject(env.ws, a, {**args, "queries": ["A사 고객"]})
    assert same["queries"] == ["A사 고객"] and lab is None
    # 예전 줄의 JSON 원문도 풀어 보인다
    assert repl._plain_query({"query": '{"codes": {}, "connector": "web", "period": null, "queries": ["가", "나"]}'}) \
        == "web: 가 / 나"


def _absence_tree(env, tmp_path):
    from telescope_cli.agenda import close
    from telescope_cli.ledger import store as ls
    from telescope_cli.ledger.schema import Ctx

    root = node(env, "A사의 매출은 얼마인가")
    a = node(env, "A사의 매출은 어디에 있나", parent=root.node_id)
    sec = f"{env.pub_doc}#s0002"
    log_search(env, a.node_id, [sec], query="매출")
    log_search(env, a.node_id, [sec], query="매출액 규모")
    registry.log_call(env.ws, {
        "action": "read", "purpose": None, "signature": "11111111", "args": {"target": sec}, "hits": [],
        "results": [sec], "read": {"chunks": 1, "chunks_failed": 0, "chunks_skipped": 0, "redo": []},
        "follow": "ok", "external": False, "query_label": "public", "approved": "n/a", "corpus_rev": "x", "ok": True,
        "error": None, "seconds": 0.0, "node_id": a.node_id, "run_id": "r-0001", "step_id": None})
    ar = registry.execute(env.ws, a, "record_absence", {"kind": "not_found", "refs": []}, "ask")
    assert ls.append(env.ws, ar.claim_requests[0], Ctx(node_id=a.node_id)).ok
    close.apply(env.ws, a.node_id)
    close.apply(env.ws, root.node_id)
    assert agenda_store.get(env.ws, root.node_id).status == "answered"
    return root, a


def test_report_drops_review_needed_absence_like_export(tmp_path) -> None:
    from telescope_cli.ops import material, session
    from telescope_cli.report import build, render

    env = make_env(tmp_path)
    root, a = _absence_tree(env, tmp_path)
    rep = build.build(env.ws, None, root.node_id)
    assert any(s["tag"] == "absence" for s in rep["sentences"])
    extra = tmp_path / "extra.xml"
    extra.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<report><title>추가</title><section><title>구역</title>'
                     '<p>관계없는 문장이다.</p></section></report>', encoding="utf-8")
    material.add(env.ws, extra, date="2026-11-30", label="public")      # 부재에 review_needed(corpus_changed)
    rep = build.build(env.ws, None, root.node_id)
    assert not any(s["tag"] == "absence" for s in rep["sentences"])
    assert rep["counts"]["sentences_dropped"] == 1
    term = render.to_terminal(rep)
    assert "버린 문장 1" in term
    out = session.export(env.ws, "md", report_id=rep["report_id"])
    md = (env.ws.reports_dir / f"{rep['report_id']}.md").read_text(encoding="utf-8")
    assert out["sentences_stale"] == 0 and "버린 문장 1," in md


def test_absence_only_answer_is_visible(tmp_path) -> None:
    from telescope_cli.report import build, render

    env = make_env(tmp_path)
    root, a = _absence_tree(env, tmp_path)
    rep = build.build(env.ws, None, root.node_id, write=False,
                      bounds={"stop_kind": "answered", "cuts": 0})
    rn = next(n for n in rep["nodes"] if n["node_id"] == root.node_id)
    assert rn["basis"] == "absence_only" and rn["child_status"] == {"not_found": 1}
    term = render.to_terminal(rep)
    assert "멈춤: 답함(부재만" in term
    assert f"[{root.node_id}] locate | answered(claims) [부재만. 하위: 찾지 못함 1]" in term
    md = render.render_markdown(rep)
    assert "답함 [부재만. 하위: 찾지 못함 1]" in md and "(답함(부재만" in md


def test_with_subject_prefixes_each_query_without_name(tmp_path) -> None:
    env = make_env(tmp_path)
    root, a, _ = _tree(env)
    args = {"connector": "web", "entity": None, "period": None, "queries": ["A사", "영향", "수치"], "purpose": "find"}
    out, lab = source_actions.with_subject(env.ws, a, args)
    assert out["queries"] == ["A사", "A사 영향", "A사 수치"] and lab == "public"


def test_existing_fact_picked_in_other_node_is_found_not_absent(tmp_path) -> None:
    """다른 마디에 이미 있는 사실을 이 마디의 읽기가 고르면: 다시 적지 않고 이 마디에 붙이고(`claims` 사건의 `reused`),
    이 마디의 새 근거로 세며(idle 0), 이 마디를 부재로 닫지 않는다."""
    from telescope_cli.ledger.schema import Ctx
    from tests.t06env import add_fact

    env = make_env(tmp_path)
    root, a, b = _tree(env)
    loc = f"{env.pub_doc}#s0002.u003"
    cid = add_fact(env, a.node_id, loc, subject=env.ent_a)
    m = _machine(env, root.node_id)
    log_search(env, b.node_id, [f"{env.pub_doc}#s0002"], query="고객")
    log_search(env, b.node_id, [f"{env.pub_doc}#s0002"], query="고객 거래처")
    out = machine._Pending()
    out.claims.append(({"kind": "fact", "loc": loc, "subject": env.ent_a, "speaker": "party", "nature": "actual"},
                       Ctx(node_id=b.node_id, run_id=m.run_id)))
    m.finish(agenda_store.get(env.ws, b.node_id), out, m.snapshot(), added=None, new_keys=None, failed=False,
             picked=None, ar=None)
    cur = agenda_store.get(env.ws, b.node_id)
    assert cid in cur.attached and cur.counters.idle == 0
    ev = runlog.events(env.ws, m.run_id, "claims")[-1]
    assert ev["added"] == [] and ev["reused"] == [cid]
    # 찾은 사실이 있으니 모델 없는 부재 기록도, 고른 부재 기록도 하지 않는다
    assert not m.absence_due(cur)
    ar = registry.execute(env.ws, cur, "record_absence", {"kind": "not_found", "refs": []}, "ask")
    assert not ar.claim_requests


def test_approved_query_consumes_queued_option_signature(tmp_path, monkeypatch) -> None:
    """나갈 인자가 올릴 때 다듬어져(대상 이름 더하기) 실행한 인자의 서명이 달라도, 승인해 실행한 호출은 대기에 올린
    선택지의 서명으로 남는다. 그래야 같은 선택지가 다시 나와 같은 승인 요청이 되풀이되지 않는다."""
    env = make_env(tmp_path)
    root, a, _ = _tree(env)
    args = {"connector": "web", "entity": None, "period": None, "queries": ["A사 매출"], "purpose": "find"}
    rid = permissions.enqueue(env.ws, {"kind": "external_query", "label": "public", "node_id": a.node_id,
                                       "detail": {"action": "find_source", "query": "web: A사 매출", "args": args,
                                                  "signature": "deadbeef"}})
    permissions.decide(env.ws, rid, True)
    m = _machine(env, root.node_id)

    def fake_execute(ws, node, name, a_, level, ctx=None):
        call = registry.base_call(ws, node, name, "0badf00d", a_, ctx)
        return ActionResult(call={**call, "external": True, "results": []})

    monkeypatch.setattr(registry, "execute", fake_execute)
    assert m.run_approved() == [rid]
    last = jsonl.read(env.ws.calls_file)[-1]
    assert last["signature"] == "deadbeef"
    assert "deadbeef" in registry.executed(env.ws, a.node_id)
    assert permissions.fold(env.ws)[rid]["status"] == "done"
