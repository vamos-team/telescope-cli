"""T11 HTML 적재: 제목 단계의 구역, 제목 없는 문서, 스크립트 제거, 표, 문자 참조와 글자 집합."""

from __future__ import annotations

from pathlib import Path

from telescope_cli import jsonl
from telescope_cli.ingest import html, store
from telescope_cli.ops import material

FIX = Path(__file__).parent / "fixtures" / "web"


def _add(ws, name: str, **kw):
    return material.add(ws, FIX / name, date="2026-10-02", label="public", **kw)["docs"][0]


def test_headings_make_sections_with_parent(ws) -> None:
    d = _add(ws, "article_a.html")
    secs = {s["section_id"]: s for s in jsonl.read(ws.sections_file(d["doc_id"]))}
    got = [(s["path"], s["title"], s["level"], s["parent"], s["kind"]) for s in secs.values()]
    assert got == [
        ("body", "가상 기업 동향 노트", 0, None, "text"),
        ("h1[1]", "개요", 1, None, "text"),
        ("h1[1]/h2[1]", "사업 부문", 2, "s0002", "text"),
        ("h1[1]/h2[1]/table[1]", None, 3, "s0003", "table"),
        ("h1[1]/h2[2]", "위험 요인", 2, "s0002", "text"),
        ("h1[2]", "전망", 1, None, "text"),
    ]
    # 목록 항목과 인용은 문장 단위가 된다. 문자 참조(&amp;)는 한 번 풀린다
    shown = material.show(ws, f"{d['doc_id']}#s0003.u001")["text"]
    assert shown == "가상 부문의 비중은 12.5%다 & 유지되었다."
    assert material.show(ws, f"{d['doc_id']}#s0003.u004")["text"] == "경영진은 내년 계획을 밝혔다."


def test_table_rows_cols_and_merged_cells(ws) -> None:
    d = _add(ws, "article_a.html")
    cell = material.show(ws, f"{d['doc_id']}#s0004.r002.c01")
    assert cell["text"] == "가 부문" and cell["spans"] == [{"c": "c01", "from": "r001"}]
    neg = material.show(ws, f"{d['doc_id']}#s0004.r002.c02")
    assert neg["text"] == "(30)" and neg["value"] == "-30"
    assert neg["headers"] == ["당기"] and neg["caption"][0]["text"] == "부문별 매출 (단위: 억원)"


def test_no_heading_document_is_one_section(ws) -> None:
    d = _add(ws, "no_heading.html")
    [s] = jsonl.read(ws.sections_file(d["doc_id"]))
    assert (s["title"], s["path"]) == ("제목 없는 쪽", "body")
    # <br>은 공백이 되어 두 해가 한 수로 붙지 않는다
    assert material.show(ws, f"{d['doc_id']}#s0001.u003")["text"] == "2025 2026 연도를 나눈다."


def test_ragged_and_nested_tables_saved_as_text(ws) -> None:
    d = _add(ws, "ragged_table.html")
    assert d["tables"] == 0 and d["text_tables"] == 2
    kinds = [s["kind"] for s in jsonl.read(ws.sections_file(d["doc_id"]))]
    assert kinds == ["text", "text", "text"]


def test_scripts_styles_comments_dropped_and_charset_declared(ws) -> None:
    d = _add(ws, "scripted.html")
    text = ws.text_file(d["doc_id"], "s0001").read_text(encoding="utf-8")
    assert text == "보이는 문장이다 <끝>."
    all_text = "".join(p.read_text(encoding="utf-8") for p in (ws.doc_dir(d["doc_id"]) / "text").iterdir())
    for gone in ("스크립트 글자", "숨은 글", "font", "스크립트를 켜라", "틀 안의 글", "주석 글자"):
        assert gone not in all_text


def test_header_charset_wins_over_declaration() -> None:
    body = "<html><head><meta charset='utf-8'></head><body><p>가나다 문장이다.</p></body></html>"
    data = body.encode("euc-kr")
    assert html.parse(data, charset="euc-kr").sections[0].text == "가나다 문장이다."
    assert html.parse(data).sections[0].text != "가나다 문장이다."   # 선언(utf-8)만 믿으면 깨진다


def test_format_detected_by_head_and_overridable(ws, tmp_path) -> None:
    p = tmp_path / "page.bin"
    p.write_bytes((FIX / "no_heading.html").read_bytes())
    d = material.add(ws, p, date="2026-10-02", label="public")["docs"][0]
    assert store.detect_format("page.bin", p.read_bytes()) == "html"
    meta = ws.meta_file(d["doc_id"]).read_text()
    assert '"format": "html"' in meta and ws.raw_path(d["doc_id"], "html").exists()
