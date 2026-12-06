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
