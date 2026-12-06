from __future__ import annotations

import pytest

from telescope_cli.ingest import shape
from telescope_cli.search import rg


def test_text_hit_to_unit(ws, ingest_fixture) -> None:
    d = ingest_fixture("generic_basic.xml").doc_id
    r = rg.search(ws, ["1,200억원"])
    assert r.counts == {"1,200억원": 1}
    [h] = r.hits
    assert h.loc == f"{d}#s0002.u004" and h.text == "당기 매출은 1,200억원이다."
    assert shape.text_at(ws, h.loc) == h.text


def test_korean_char_offsets(ws, ingest_fixture) -> None:
    d = ingest_fixture("generic_basic.xml").doc_id
    # 한 줄(문단)에 문장 여럿. 뒤쪽 문장의 한글 적중이 바이트가 아닌 글자 위치로 맞아야 한다.
    r = rg.search(ws, ["늘었다", "2026.09.30"])
    locs = {h.query: h.loc for h in r.hits}
    assert locs == {"늘었다": f"{d}#s0002.u005", "2026.09.30": f"{d}#s0002.u006"}


def test_table_row_and_caption_hits(ws, ingest_fixture) -> None:
    d = ingest_fixture("generic_table.xml").doc_id
    r = rg.search(ws, ["영업이익", "백만원", "매출액"])
    by_q = {}
    for h in r.hits:
        by_q.setdefault(h.query, []).append(h.loc)
    assert by_q["영업이익"] == [f"{d}#s0003.r002"]
    assert by_q["백만원"] == [f"{d}#s0003.u001"]
    assert by_q["매출액"] == [f"{d}#s0002.u003", f"{d}#s0003.r001"]
    assert r.counts == {"영업이익": 1, "백만원": 1, "매출액": 2}
    assert shape.exists(ws, by_q["영업이익"][0])


def test_scope_and_after_as_of(ws, ingest_fixture) -> None:
    a = ingest_fixture("generic_basic.xml", date="2026-10-01").doc_id
    b = ingest_fixture("generic_table.xml", date="2026-12-10").doc_id   # 기준 시점 이후
    assert {h.doc_id for h in rg.search(ws, ["매출"]).hits} == {a}
    assert {h.doc_id for h in rg.search(ws, ["매출"], include_after_as_of=True).hits} == {a, b}
    assert rg.search(ws, ["매출"], rg.Scope(doc_ids=(b,))).hits == []
    assert rg.search(ws, ["매출"], rg.Scope(published_from="2026-11-01"), include_after_as_of=True).counts["매출"] == 2
    assert rg.search(ws, ["매출"], rg.Scope(connectors=("dart",))).docs_searched == 0


def test_empty_result_vs_failure(ws, ingest_fixture, monkeypatch) -> None:
    ingest_fixture("generic_basic.xml")
    r = rg.search(ws, ["없는검색어"])
    assert r.counts == {"없는검색어": 0} and r.hits == [] and r.docs_searched == 1
    monkeypatch.setattr(rg.shutil, "which", lambda name: None)
    with pytest.raises(rg.RgNotFound) as e:
        rg.search(ws, ["매출"])
    assert "brew install ripgrep" in str(e.value)


def test_rg_error_is_raised(ws, ingest_fixture, monkeypatch) -> None:
    ingest_fixture("generic_basic.xml")

    class P:
        returncode = 2
        stdout = b""
        stderr = b"boom"

    monkeypatch.setattr(rg.subprocess, "run", lambda *a, **k: P())
    with pytest.raises(rg.SearchError) as e:
        rg.search(ws, ["매출"])
    assert "boom" in str(e.value)


def test_bad_queries(ws) -> None:
    for qs in ([], [""], ["  "], ["a\nb"], ["1", "2", "3", "4", "5", "6"]):
        with pytest.raises(ValueError):
            rg.search(ws, qs)


def test_fixed_strings_and_case(ws, ingest_fixture) -> None:
    ingest_fixture("generic_table.xml")
    assert rg.search(ws, ["(45)"]).counts["(45)"] == 1      # 정규식으로 읽지 않는다
    assert rg.search(ws, ["백만원)"]).counts["백만원)"] == 1


def test_no_docs_no_rg(ws, monkeypatch) -> None:
    monkeypatch.setattr(rg.shutil, "which", lambda name: None)
    assert rg.search(ws, ["매출"]).hits == []


def test_leading_bom_char_offsets(ws) -> None:
    from telescope_cli.ingest import store
    data = "<doc><sec><p>&#xFEFF;가나다 매출액 증가. 둘째 문장 순이익 감소.</p><p>x</p></sec></doc>".encode()
    d = store.ingest(ws, data, connector="local", fmt="xml_generic", ext="xml", title="b", label="public",
                     published_date="2026-11-28").doc_id
    r = rg.search(ws, ["둘째"])
    assert [h.loc for h in r.hits] == [f"{d}#s0002.u002"]
    assert "둘째" in shape.text_at(ws, r.hits[0].loc)
