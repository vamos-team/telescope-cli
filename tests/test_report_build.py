"""T07 보고 조립: 모든 마디와 상태, 버린 문장 수, 쓰이지 않은 닫는 주장의 틀 문장, 이후 자료 확인(규칙 9)."""

from __future__ import annotations

from telescope_cli.agenda import close
from telescope_cli.report import build as report_build
from tests.t06env import add_fact, jsonl, make_env, node


def _env(tmp_path):
    env = make_env(tmp_path)
    root = node(env, "A사의 매출은 어디에 있나", target={"entities": [env.ent_a]})
    kid = node(env, "A사의 위험은 무엇인가", parent=root.node_id, target={"entities": [env.ent_a]})
    cid = add_fact(env, kid.node_id, f"{env.pub_doc}#s0002.u003", subject=env.ent_a)
    close.apply(env.ws, kid.node_id)
    return env, root, kid, cid


def test_build_nodes_template_and_drops(tmp_path):
    env, root, kid, cid = _env(tmp_path)
    drafts = {kid.node_id: [{"text": "매출은 1,200억원", "claims": [cid], "handles": {"C1": cid}, "by": "model"},
                            {"text": "{C1.value}", "claims": ["c999999"], "handles": {"C1": "c999999"}, "by": "model"}]}
    rep = report_build.build(env.ws, None, root.node_id, drafts=drafts, stop_reason="all_closed")
    assert {n["node_id"] for n in rep["nodes"]} == {root.node_id, kid.node_id}
    assert rep["counts"]["sentences_dropped"] == 2
    tpl = [s for s in rep["sentences"] if s["by"] == "code" and cid in s["claims"]]
    assert tpl and "1,200" in tpl[0]["text"]                       # 쓰이지 않은 닫는 주장의 틀 문장
    assert any(e["claim_id"] == cid and e.get("quote") for e in rep["evidence"])
    assert env.ws.report_file(rep["report_id"]).exists()


def test_freshness_rule_9(tmp_path):
    env, root, kid, cid = _env(tmp_path)
    claim = {"claim_id": cid, "run_id": "r-0001", "subject": env.ent_a, "published_date": "2026-11-14"}
    assert not report_build.freshness(env.ws, "r-0002", claim, [])
    assert "이후 자료는 확인하지 않았다" in report_build.stale_note(claim)
    calls = [{"run_id": "r-0002", "ok": True, "action": "search",
              "args": {"scope": {"entity": env.ent_a, "period_to": None}}}]
    assert report_build.freshness(env.ws, "r-0002", claim, calls)
    assert report_build.freshness(env.ws, "r-0001", claim, [])      # 이번 실행의 주장
    rep = report_build.build(env.ws, "r-0009", root.node_id, write=False)
    ev = next(e for e in rep["evidence"] if e["claim_id"] == cid)
    assert ev["freshness_checked"] is False
    assert not jsonl.read(env.ws.reports_dir / "x.json")             # write=False면 쓰지 않는다


def test_parent_closed_by_child_claims_gets_no_duplicate_template(tmp_path):
    """위 마디가 자식의 주장으로 닫혀도 틀 문장을 자식의 모델 문장과 겹쳐 붙이지 않는다(규칙 6).
    틀 문장은 그 주장으로 닫힌 가장 아래 마디에 한 번만 붙는다."""
    env, root, kid, cid = _env(tmp_path)
    close.apply(env.ws, root.node_id)
    from telescope_cli.agenda import store as agenda_store
    assert cid in agenda_store.get(env.ws, root.node_id).closed_by
    drafts = {kid.node_id: [{"text": "{C1.value}", "claims": [cid], "handles": {"C1": cid}, "by": "model"}]}
    rep = report_build.build(env.ws, None, root.node_id, drafts=drafts, write=False)
    mine = [s for s in rep["sentences"] if cid in s["claims"] and "이후 자료" not in s["text"]]
    assert [s["by"] for s in mine] == ["model"]
    assert all(s["node_id"] == kid.node_id for s in mine)
    # 모델 문장이 없으면 틀 문장은 하나이고 자식 마디에 붙는다
    rep = report_build.build(env.ws, None, root.node_id, write=False)
    tpl = [s for s in rep["sentences"] if cid in s["claims"] and s["by"] == "code" and s["tag"] != "absence"
           and "이후 자료" not in s["text"]]
    assert len(tpl) == 1 and tpl[0]["node_id"] == kid.node_id


def test_stale_note_without_published_date() -> None:
    note = report_build.stale_note({"kind": "absence", "published_date": None, "at": "2026-12-07T04:00:00.000000Z"})
    assert note.startswith("2026-12-07 기준") and "None" not in note
