"""T07 보고 출력: 터미널 글의 첫 줄은 멈춤 종류, 마디와 주장 번호, 종류 표시."""

from __future__ import annotations

import json

from telescope_cli.report import render


def _rep():
    return {"stop_reason": "limit_calls", "as_of": "2026-12-05",
            "bounds": {"stop_kind": "budget", "notes": ["멈춤 기준은 보정되지 않은 기본값이다"],
                       "residual": {"may_change": True}, "held_candidates": []},
            "nodes": [{"node_id": "a0001", "kind": "locate", "status": "hold", "status_reason": "needs_info",
                       "question": "질문", "depth": 0}],
            "sentences": [{"node_id": "a0001", "text": "문장", "claims": ["c000001"], "tag": "fact", "by": "model",
                           "template": "{C1.value}"}],
            "evidence": [{"claim_id": "c000001", "kind": "fact", "quote": "인용 글"}],
            "status_lines": [], "unanswered": ["a0001"],
            "counts": {"steps": 3, "steps_failed": 1, "rejected": 0, "sentences_dropped": 0, "nodes_limit": 0}}


def test_terminal_and_json():
    text = render.to_terminal(_rep())
    first = text.splitlines()[0]
    assert "예산·한도" in first
    assert "결론이 바뀔 수 있다" in text
    assert "c000001" in text and "사실" in text and "인용 글" in text
    assert "a0001" in text
    assert json.loads(render.to_json(_rep()))["stop_reason"] == "limit_calls"


# ---------------------------------------------------------------- T13: Markdown

from pathlib import Path  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "export" / "report.json"
CANARIES = ["ZQXINTERNALQ", "ZQXCANARYQUOTE", "987,654,321", "zqxcanaryfile", "ZQXCANARYENT", "ZQXCUTQ",
            "49382716.05", "1500.5"]


def _fixture():
    return json.loads(FIX.read_text(encoding="utf-8"))


def test_markdown_contents_and_determinism():
    rep = _fixture()
    md = render.render_markdown(rep)
    assert md == render.render_markdown(rep)
    first = md.splitlines()[0]
    assert "frontier" in first
    for n in rep["nodes"]:
        assert f"[{n['node_id']}]" in md
    assert "[c000001] <사실>" in md and "<계산(가정 포함)>" in md and "<추정>" in md and "<제안>" in md
    assert "<사용자 전제>" in md and "<사실(밝힌 것)>" in md
    assert "당사자가 2026-11-14에 밝힌 전망" in md
    assert '인용: "1,234"' in md
    assert "2026-08-14 기준. 이후 자료는 확인하지 않았다" in md
    assert "재작성 표기 없음" in md and "확인하지 못한 것을 적지 않았다" in md
    assert "산식: (a - b) / b * 100" in md and "틀렸다고 볼 조건" in md and "범위: 문서 3건" in md
    assert "## 답하지 못한 질문" in md and "[a0003]" in md.split("## 답하지 못한 질문")[1]
    assert "기준 시점: 2026-12-05" in md and "api-a" in md and "3f9c1a" in md
    assert "걸음 실패 2" in md and "대조 탈락 5" in md and "버린 문장 1" in md
    # 웹 근거: 인용, 주소, 받은 시각만
    assert "https://news.example.invalid/a" in md and "2026-11-02T01:00:00Z" in md
    # 경계 표: 모든 cut과 코드 경계 마디가 한 줄씩
    for key in ("r-0002:cut0001", "r-0002:cut0002", "| a0003 | faded_out", "e000002"):
        assert key in md
    assert "## 라운드 (직접 효과 / 파급 효과)" in md and "멈춤 기준은 보정되지 않은 기본값이다" in md
    graph = md.split("```mermaid")[1].split("```")[0]
    edges = [ln for ln in graph.splitlines() if "-->" in ln or "-.->" in ln]
    assert edges and all("[c0" in e for e in edges)
    assert "0.12" in graph and "?" in graph


def test_stop_kinds_budget_and_bounded():
    rep = _fixture()
    rep["bounds"]["stop_kind"] = "budget"
    assert "결론이 바뀔 수 있다" in render.render_markdown(rep)
    rep["bounds"]["stop_kind"] = "bounded"
    md = render.render_markdown(rep)
    assert md.splitlines()[0].startswith("# 멈춤: bounded") and render.BOUNDED_HEADER in md


def test_public_only_removes_internal():
    rep = _fixture()
    md = render.render_markdown(rep, public_only=True)
    for s in CANARIES:
        assert s not in md, s
    # internal 묶음의 추정(c000006)과 internal 사실에 기댄 추정(c000011)이 빠진다
    assert "c000006" not in md and "c000011" not in md
    assert "공개본에서 뺀 것: 문장 3, 근거 4" in md and "c000007" not in md
    assert "(a0003)" in md                       # internal 질문은 번호만
    assert "e000003" in md and "가림" in md        # 그림의 internal 개체는 번호와 가림
    assert md == render.render_markdown(rep, public_only=True)


def test_public_only_json_has_no_internal_text():
    rep = _fixture()
    rep["status_lines"] = [{"node_id": "a0003", "status": "open", "status_reason": None,
                            "text": "열림: ZQXINTERNALQ 거래의 연간 규모는", "by": "code"}]
    rep["bounds"]["held_candidates"] = [{"cut_id": "r-0002:cut0002", "rule": "below_trivial", "label": "internal",
                                         "proposed": {"kind": "value", "question": "ZQXCUTQ"}}]
    out, removed = render.public_filter(rep)
    text = json.dumps(out, ensure_ascii=False)
    for s in [*CANARIES, "37037037.04", "2469135.80"]:
        assert s not in text, s
    assert "r-0002:cut0002" not in out["bounds"]["held_out"] and "r-0002:cut0001" in out["bounds"]["held_out"]
    assert removed["questions"] == 1 and removed["bounds"] >= 4
    assert out["bounds"]["residual"]["R"] == "가림"


# ---------------------------------------------------------------- T13: 내보내기(ops.session.export)


def _export_ws(ws, basic_doc):
    from telescope_cli.ledger import store

    def fact(u):
        r = store.append(ws, {"kind": "fact", "loc": f"{basic_doc}#s0002.{u}", "speaker": "party", "nature": "actual"})
        assert r.ok
        return r.claim_id
    a, b, c = fact("u004"), fact("u005"), fact("u003")
    rep = _fixture()
    rep["report_id"] = "rp0001"
    rep["sentences"] = [
        {"node_id": "a0001", "text": "문장 A", "template": "{C1.value}", "claims": [a], "tag": "fact", "by": "model", "label": "public"},
        {"node_id": "a0001", "text": "문장 B", "template": "{C1.value}", "claims": [b], "tag": "estimate", "by": "model", "label": "public"},
        {"node_id": "a0001", "text": "문장 C", "template": "{C1.item}", "claims": [c], "tag": "fact", "by": "model", "label": "public"},
    ]
    rep["evidence"] = [
        {"claim_id": a, "kind": "fact", "label": "public", "deps": [], "quote": "1,234", "loc": "x#s0001.u001", "notes": []},
        {"claim_id": b, "kind": "estimate", "label": "public", "deps": [a], "notes": []},
        {"claim_id": c, "kind": "fact", "label": "public", "deps": [], "quote": "매출 증가", "loc": "web-1#s0001.u001",
         "url": "https://news.example.invalid/a", "fetched_at": "2026-11-02T01:00:00Z", "notes": []},
    ]
    ws.reports_dir.mkdir(parents=True, exist_ok=True)
    ws.report_file("rp0001").write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    store.add_mark(ws, b, "review_needed", by="code", reason="corpus_changed")
    return a, b, c


def test_export_rechecks_rule1_and_is_stable(ws, basic_doc, tmp_path):
    from telescope_cli.ops import session
    import pytest
    with pytest.raises(ValueError):
        session.export(ws, "md")
    a, b, c = _export_ws(ws, basic_doc)
    raw = ws.report_file("rp0001").read_bytes()
    out = session.export(ws, "md")
    md = Path(out["path"]).read_text(encoding="utf-8")
    assert out["path"].endswith("rp0001.md") and out["sentences_stale"] == 1
    assert "문장 B" not in md and "문장 A" in md and "규칙 1로 뺀 문장 1" in md
    assert "https://news.example.invalid/a" in md
    assert ws.report_file("rp0001").read_bytes() == raw
    assert session.export(ws, "md")["path"] == out["path"] and Path(out["path"]).read_text(encoding="utf-8") == md
    pub = session.export(ws, "md", public_only=True)
    assert pub["path"] is None and "공개본에서 뺀 것" in pub["text"]
    js = session.export(ws, "json", out=tmp_path / "r.json")
    assert json.loads((tmp_path / "r.json").read_text())["counts"]["sentences_stale"] == 1
    assert ws.report_file("rp0001").read_bytes() == raw


def test_same_fact_under_several_nodes_shows_location_once():
    """같은 사실이 여러 마디에 붙어도 위치·주소는 처음 한 번만 보이고, 뒤에는 인용과 처음 마디만 보인다."""
    rep = _rep()
    rep["nodes"] = [{"node_id": "a0001", "kind": "locate", "status": "answered", "question": "질문", "depth": 0},
                    {"node_id": "a0002", "kind": "value", "status": "limit", "question": "다른 질문", "depth": 1}]
    rep["sentences"] = [{"node_id": nid, "text": "문장", "claims": ["c000001"], "tag": "fact", "by": "model",
                         "template": "{C1.value}"} for nid in ("a0001", "a0002")]
    rep["evidence"] = [{"claim_id": "c000001", "kind": "fact", "quote": "인용 글", "loc": "web-20261110-00000000#s0001.u001",
                        "url": "https://news.example.test/x", "fetched_at": "t", "published_date": "2026-11-10"}]
    text = render.to_terminal(rep)
    assert text.count("web-20261110-00000000#s0001.u001") == 1 and text.count("https://news.example.test/x") == 1
    assert text.count("인용 글") == 2 and "위 [a0001]의 같은 근거" in text
    md = render.render_markdown(rep)
    assert "위 [a0001]의 같은 근거" in md
