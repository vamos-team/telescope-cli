"""보고의 결과 화면(HTML 파일 하나): 주요 절, 글의 escape, 관계망 그림, 공개본에서 internal이 빠지는지."""

from __future__ import annotations

import json
import re
from pathlib import Path

from telescope_cli.report import html as report_html
from telescope_cli.report.html import render_html

FIX = Path(__file__).parent / "fixtures" / "export" / "report.json"
#: 화면에 쓰지 않는 내부 용어
JARGON = ["마디", "걸음", "장부", "주장"]


def sample_report(graph: bool = True) -> dict:
    """지어낸 보고(02의 "보고" 모양). 회사와 수치는 모두 가상이다."""
    rep = {
        "report_id": "rp0001", "run_id": "r-0001", "root": "a0001", "as_of": "2026-12-05",
        "generated_at": "2026-12-06T04:00:00.000000Z", "stop_reason": "limit_calls",
        "models": {"agenda": "api-a", "extract": "local-a"}, "prompt_hashes": {"extract": "3f9c1a"},
        "contains_internal": True,
        "nodes": [
            {"node_id": "a0001", "parent": None, "kind": "estimate", "status": "open", "status_reason": None,
             "question": "가나상사의 공급 차질이 <우리> 매출에 주는 영향은?", "depth": 0, "label": "public"},
            {"node_id": "a0002", "parent": "a0001", "kind": "value", "status": "answered", "status_reason": "claims",
             "question": "가나상사의 2026년 3분기 매출은 얼마인가", "depth": 1, "label": "public"},
            {"node_id": "a0003", "parent": "a0001", "kind": "locate", "status": "not_found",
             "status_reason": "absence", "question": "다라물산과의 공급 계약 조건은 무엇인가", "depth": 1,
             "label": "public"},
            {"node_id": "a0004", "parent": "a0001", "kind": "value", "status": "limit", "status_reason": "faded_out",
             "question": "마바전자에 미치는 파급은 얼마인가", "depth": 1, "label": "public"},
            {"node_id": "a0005", "parent": "a0001", "kind": "value", "status": "answered", "status_reason": "claims",
             "question": "내부 계획의 ZQXSECRETQ 물량은 얼마인가", "depth": 1, "label": "internal"},
        ],
        "sentences": [
            {"node_id": "a0002", "text": "가나상사의 2026Q3 매출은 1,234 백만원이다.",
             "template": "{E1}의 {C1.period} 매출은 {C1.value}이다.", "claims": ["c000012"], "tag": "fact",
             "by": "model", "label": "public"},
            {"node_id": "a0002", "text": "전년 동기 대비 증가율은 12.18%이다.",
             "template": "전년 동기 대비 증가율은 {C2.value}이다.", "claims": ["c000016"], "tag": "calc",
             "by": "model", "label": "public"},
            {"node_id": "a0003", "text": "문서 14건에서 검색어 2개로 찾았으나 이 범위에서 찾지 못했다.", "template": None,
             "claims": ["c000020"], "tag": "absence", "by": "code", "label": "public"},
            {"node_id": "a0001", "text": "가나상사의 연간 매출은 5,000 백만원 안팎으로 본다.",
             "template": "{E1}의 연간 매출은 {C3.value} 안팎으로 본다.", "claims": ["c000030"], "tag": "estimate",
             "by": "model", "label": "public"},
            {"node_id": "a0001", "text": "대체 공급처를 <script>alert(1)</script> 검토할 것을 제안한다.",
             "template": "대체 공급처를 검토할 것을 제안한다.", "claims": ["c000031"], "tag": "proposal",
             "by": "model", "label": "public"},
            {"node_id": "a0005", "text": "내부 계획 물량은 777,888이다.", "template": "내부 계획 물량은 {C4.value}이다.",
             "claims": ["c000040"], "tag": "fact", "by": "model", "label": "internal"},
        ],
        "evidence": [
            {"claim_id": "c000012", "kind": "fact", "label": "public", "quote": "1,234",
             "loc": "dart-20261114-3f9c1a2b#s0013.r004.c02", "doc_title": "분기보고서 (2026.09)",
             "published_date": "2026-11-14", "author_role": "party", "assurance": "reviewed", "deps": [],
             "freshness_checked": True, "notes": ["재작성 표기 없음"]},
            {"claim_id": "c000015", "kind": "fact", "label": "public", "quote": "1,100",
             "loc": "dart-20261114-3f9c1a2b#s0013.r004.c03", "doc_title": "분기보고서 (2026.09)",
             "published_date": "2026-11-14", "deps": [], "freshness_checked": True, "notes": []},
            {"claim_id": "c000016", "kind": "calc", "label": "public", "published_date": "2026-11-14",
             "expr": "(a - b) / b * 100", "inputs": {"a": "c000012", "b": "c000015"},
             "result": {"value": "12.18", "unit": "%", "scale": "1", "currency": None, "basis": "consolidated",
                        "period": None}, "deps": ["c000012", "c000015"], "freshness_checked": True, "notes": []},
            {"claim_id": "c000018", "kind": "fact", "label": "public",
             "quote": "당사는 <b>다라물산</b>에 부품을 공급한다", "loc": "web-20261101-aa11bb22#s0002.u003",
             "doc_title": "기사 & 해설", "published_date": "2026-11-01", "url": "https://example.test/a?x=1&y=2",
             "fetched_at": "2026-12-05T01:00:00Z", "deps": [], "freshness_checked": True, "notes": []},
            {"claim_id": "c000020", "kind": "absence", "label": "public", "published_date": None,
             "scope_text": "문서 14건에서 검색어 2개로 찾았다.", "deps": [], "freshness_checked": True, "notes": []},
            {"claim_id": "c000030", "kind": "estimate", "label": "public", "published_date": "2026-11-14",
             "premises": ["4분기 계절성이 전년과 같다"], "falsifier": "4분기 매출이 10% 넘게 줄면 틀렸다",
             "counter_scope": "문서 14건", "deps": ["c000012"], "freshness_checked": True, "notes": []},
            {"claim_id": "c000031", "kind": "proposal", "label": "public", "published_date": "2026-11-14",
             "unverified": ["상대방의 동의"], "deps": ["c000030"], "freshness_checked": True, "notes": []},
            {"claim_id": "c000040", "kind": "fact", "label": "internal", "quote": "ZQXQUOTEQ 777,888",
             "loc": "local-20261120-cc33dd44#s0001.u001", "doc_title": "ZQXDOCQ 내부 계획", "published_date": "2026-11-20",
             "deps": [], "freshness_checked": True, "notes": []},
        ],
        "unanswered": ["a0001", "a0003", "a0004"],
        "counts": {"steps": 41, "steps_failed": 2, "rejected": 5, "sentences_dropped": 1, "nodes_limit": 1},
        "bounds": {
            "stop_kind": "budget",
            "baseline": {"status": "set", "decision_entity": "e000001", "base": "c000012", "base_item": "revenue",
                         "M": "12.34", "PM": "9.255", "CT": "0.617", "fallback": False, "sources": {"pct": "default"},
                         "label": "public"},
            "residual": {"R": None, "undetermined_because": "unmeasured_bound", "may_change": True},
            "boundary": [
                {"node_id": "a0004", "round": 1, "exposure": "0.4", "rule": "faded_out", "threshold": "CT",
                 "label": "public"},
                {"cut": "r-0001:cut0003", "rule": "no_signal", "node_id": "a0001",
                 "proposed": {"kind": "value", "question": "사아유통의 재고는?"},
                 "basis": ["c000018"], "label": "public"},
                {"entity": "e000007", "rule": "tail_share", "share": "0.17", "count": 9, "label": "public"},
            ],
            "held_out": ["r-0001:cut0003"],
            "rounds": [{"round": 0, "nodes": 3, "exposure_sum": "1234"}, {"round": 1, "nodes": 1, "exposure_sum": "0.4"}],
            "unmeasured": [], "defaults_only": True,
        },
    }
    if graph:
        rep["bounds"]["graph"] = {
            "nodes": [{"entity_id": "e000001", "name": "가나상사", "round": 0, "label": "public"},
                      {"entity_id": "e000007", "name": "다라물산", "round": 1, "label": "public"},
                      {"entity_id": "e000019", "name": "마바전자", "round": 2, "label": "public"},
                      {"entity_id": "e000020", "name": "ZQXENTQ 비밀상회", "round": 1, "label": "internal"}],
            "edges": [{"rel_id": "x000004", "src": "e000001", "dst": "e000007", "type": "supplies",
                       "ratio": "c000031", "ratio_value": "0.12", "claims": ["c000018"], "boundary": None,
                       "label": "public"},
                      {"rel_id": "x000005", "src": "e000007", "dst": "e000019", "type": "owns", "ratio": "unmeasured",
                       "ratio_value": None, "claims": ["c000018"], "boundary": "faded_out", "label": "public"},
                      {"rel_id": "x000006", "src": "e000001", "dst": "e000020", "type": "other",
                       "type_label": "ZQXRELQ", "ratio_value": "0.5", "claims": ["c000040"], "boundary": None,
                       "label": "internal"}]}
    return rep


def _visible(doc: str) -> str:
    """style을 뺀 화면 글(태그 제거)."""
    doc = re.sub(r"<style>.*?</style>", "", doc, flags=re.S)
    return re.sub(r"<[^>]+>", " ", doc)


def test_main_sections_and_tiles():
    doc = render_html(sample_report())
    assert doc.startswith("<!doctype html>")
    for title in ("핵심 숫자", "답", "관계망", "어디까지 봤나"):
        assert f"<h2>{title}</h2>" in doc
    assert "예산·한도" in doc and "답이 끝난 보고가 아니다" in doc
    assert "기준 시점 2026-12-05" in doc
    tiles = dict((t, int(n)) for n, t in re.findall(r"<div class='tile'><b>(\d+)</b><span>([^<]+)</span>", doc))
    assert tiles == {"찾은 사실": 4, "계산": 1, "답하지 못한 질문": 3, "읽은 문서": 3}
    assert "api-a" in doc and "3f9c1a" in doc and "단계 실패 2" in doc and "확인에서 탈락한 내용 5" in doc


def test_no_external_resources_and_no_jargon():
    doc = render_html(sample_report())
    assert "<script" not in doc and "<link" not in doc and "@import" not in doc and "url(http" not in doc
    assert not re.search(r"(src|href)\s*=", doc)
    assert "@media print" in doc and "@media (max-width" in doc
    text = _visible(doc)
    for word in JARGON:
        assert word not in text, word


def test_key_numbers_rows_and_details():
    doc = render_html(sample_report())
    key = doc.split("id='key'")[1].split("</section>")[0]
    assert key.count("<details") == 4  # 수치 사실 셋(인용이 글인 사실은 빠진다)과 계산 하나
    row = key.split("id='ev-c000012'")[1].split("</details>")[0]
    assert "1,234 백만원" in row and "2026Q3" in row and "분기보고서 (2026.09)" in row and "2026-11-14" in row
    assert "“1,234”" in row and "dart-20261114-3f9c1a2b#s0013.r004.c02" in row and "재작성 표기 없음" in row
    calc = key.split("id='ev-c000016'")[1].split("</details>")[0]
    assert "12.18%" in calc and "(a - b) / b * 100" in calc and "입력 a" in calc and "c000015" in calc
    assert "ev-c000018" not in key and "ev-c000020" not in key


def test_answer_tags_and_refs():
    doc = render_html(sample_report())
    ans = doc.split("id='answer'")[1].split("</section>")[0]
    for cls, label in (("fact", "사실"), ("calc", "계산"), ("estimate", "추정"), ("proposal", "제안"),
                       ("absence", "찾지 못함")):
        assert f"<span class='tag {cls}'>{label}</span>" in ans
    assert "[c000012]" in ans and "[c000030]" in ans
    assert ans.count("class='line soft") == 2  # 추정과 제안만 따로 구분된다
    # 질문은 나무 순서 그대로다
    order = [ans.index(q) for q in ("공급 차질", "3분기 매출은", "공급 계약 조건", "파급은 얼마")]
    assert order == sorted(order)
    assert "영향이 여기서 사그라들었다" in ans


def test_text_is_escaped():
    doc = render_html(sample_report())
    assert "<script>alert(1)</script>" not in doc and "&lt;script&gt;alert(1)&lt;/script&gt;" in doc
    assert "&lt;우리&gt;" in doc and "<우리>" not in doc
    assert "<b>다라물산</b>" not in doc
    rep = sample_report()
    rep["evidence"][0]["quote"] = "1,234 <img src=x onerror=alert(1)>"
    rep["evidence"][0]["doc_title"] = "보고서' onmouseover='x"
    rep["bounds"]["graph"]["nodes"][0]["name"] = "</text><script>x</script>"
    doc = render_html(rep)
    assert "<img" not in doc and "<script" not in doc and "' onmouseover='x" not in doc


def test_graph_absent_and_present():
    none = render_html(sample_report(graph=False))
    assert "관계가 아직 없다" in none and "<svg" not in none
    rep = sample_report()
    rep["bounds"]["graph"] = {"nodes": [{"entity_id": "e000001", "name": "가나상사", "round": 0}], "edges": []}
    assert "관계가 아직 없다" in render_html(rep)
    doc = render_html(sample_report())
    svg = doc.split("<svg")[1].split("</svg>")[0]
    for name in ("가나상사", "다라물산", "마바전자"):
        assert name in svg
    assert "공급 · 비율 0.12" in svg and "보유 · 비율 미확인" in svg
    assert "stroke-dasharray" in svg and "#c2410c" in svg and "영향이 여기서 사그라들었다" in svg
    assert "직접 관련 (0단계)" in svg and "파급 2단계" in svg
    # 라운드 0이 가장 왼쪽 층이다
    xs = {m.group(2): int(m.group(1)) for m in re.finditer(r"<rect x='(\d+)' y='\d+' width='150'[^>]*/><text[^>]*>([^<]+)<", svg)}
    assert xs["가나상사"] < xs["다라물산"] < xs["마바전자"]


def test_coverage_section():
    doc = render_html(sample_report())
    cov = doc.split("id='coverage'")[1].split("</section>")[0]
    assert "마바전자에 미치는 파급은 얼마인가" in cov and "영향이 여기서 사그라들었다" in cov
    assert "사아유통의 재고는?" in cov and "더 볼 만한 신호가 없었다" in cov
    assert "다라물산의 나머지 상대방 9곳" in cov
    assert "직접 효과" in cov and "파급 효과 1단계" in cov
    assert "남은 조사로 결론이 바뀔 수 있다" in cov and "크기를 재지 못한 부분이 있다" in cov
    assert "다라물산과의 공급 계약 조건은 무엇인가" in cov.split("답하지 못한 질문")[1]


def test_public_only_drops_internal():
    full = render_html(sample_report())
    for canary in ("ZQXSECRETQ", "ZQXQUOTEQ", "ZQXDOCQ", "ZQXENTQ", "ZQXRELQ", "777,888"):
        assert canary in full, canary
    doc = render_html(sample_report(), public_only=True)
    for canary in ("ZQXSECRETQ", "ZQXQUOTEQ", "ZQXDOCQ", "ZQXENTQ", "ZQXRELQ", "777,888"):
        assert canary not in doc, canary
    assert "공개본" in doc and "가림" in doc and "1,234" in doc
    assert "공개본에서 뺀 것: 문장 1, 근거 1, 가린 질문 1" in doc
    # 인자를 고치지 않는다
    rep = sample_report()
    before = json.dumps(rep, ensure_ascii=False, sort_keys=True)
    render_html(rep, public_only=True)
    assert json.dumps(rep, ensure_ascii=False, sort_keys=True) == before


def test_export_fixture_public_only_has_no_canary():
    """Markdown 내보내기와 같은 지어낸 보고로도 공개본에 internal 글자가 남지 않는다."""
    if not FIX.exists():
        return
    rep = json.loads(FIX.read_text(encoding="utf-8"))
    from tests.test_report_render import CANARIES
    doc = render_html(rep, public_only=True)
    for canary in CANARIES:
        assert canary not in doc, canary
    assert "<h2>답</h2>" in render_html(rep)


def test_empty_report_and_determinism():
    doc = render_html({})
    assert "조사 결과" in doc and "숫자로 된 근거가 아직 없다" in doc and "관계가 아직 없다" in doc
    assert render_html(sample_report()) == render_html(sample_report())
    assert report_html.__all__ == ["render_html"]


def test_cut_rows_show_proposed_question_and_real_shapes():
    """실제 보고의 모양: cut 줄은 낸 질문 번호(node_id)도 가진다. 그래도 만들려던 질문을 보인다."""
    rep = sample_report()
    rep["bounds"]["boundary"].append({"node_id": "a0001", "rule": "open", "status": "open", "exposure": "unknown"})
    rep["bounds"]["boundary"].append({"cut": "r-0001:cut0009", "rule": "below_trivial", "node_id": "a0001",
                                      "proposed": {"kind": "value", "question": "ZQXNOLABELQ"}})
    rep["bounds"]["baseline"].update(M="50000000", base_item="pretax_income")
    doc = render_html(rep)
    cov = doc.split("id='coverage'")[1].split("</section>")[0]
    assert "(열지 않은 질문) 사아유통의 재고는?" in cov and "조사가 끝나기 전에 멈췄다" in cov
    assert "50,000,000" in cov and "세전이익" in cov and "pretax_income" not in cov and "ZQXNOLABELQ" in cov
    # 공개본: 표시가 없는 줄의 글은 내지 않고 번호만 보인다
    pub = render_html(rep, public_only=True)
    assert "ZQXNOLABELQ" not in pub and "r-0001:cut0009" in pub and "사아유통의 재고는?" in pub


def test_item_from_template_and_bad_value_recovery():
    rep = sample_report()
    rep["sentences"][0].update(text="항목 매출액의 값은 1,234 백만원이다.", template="항목 {C1.item}의 값은 {C1.value}이다.")
    key = render_html(rep).split("id='ev-c000012'")[1].split("</details>")[0]
    assert "<span>매출액</span>" in key and "1,234 백만원" in key
    # 틀이 문장과 어긋나 긴 글이 되찾아지면 값으로 쓰지 않고 인용으로 돌아간다
    rep["sentences"][0].update(text="가나상사의 매출은 표에 1,234로 적혀 있다고 길게 풀어 쓴 문장이 이어진다.", template="{E1}의 매출은 {C1.value}")
    key = render_html(rep).split("id='ev-c000012'")[1].split("</details>")[0]
    assert "<span class='kval'>1,234</span>" in key


def test_odd_shapes_do_not_crash():
    rep = sample_report()
    rep["nodes"][1]["depth"] = "x"
    rep["bounds"]["graph"] = {"nodes": [{"name": "이름만"}], "edges": [{"type": "owns"}]}
    assert "<h2>관계망</h2>" in render_html(rep)
