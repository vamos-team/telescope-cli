from __future__ import annotations

import hashlib

from telescope_cli.search import catalog


def test_list_docs_filters(ws, ingest_fixture) -> None:
    a = ingest_fixture("generic_basic.xml", date="2026-10-01").doc_id
    b = ingest_fixture("generic_table.xml", date="2026-11-28").doc_id
    c = ingest_fixture("generic_table_merged.xml", date="2026-12-10").doc_id   # 기준 시점 이후
    ids = lambda **kw: [m["doc_id"] for m in catalog.list_docs(ws, **kw)]  # noqa: E731
    assert ids() == sorted([a, b, c])
    assert ids(include_after_as_of=False) == sorted([a, b])
    assert ids(published_from="2026-11-01") == sorted([b, c])
    assert ids(published_to="2026-11-28") == sorted([a, b])
    assert ids(doc_ids=[a]) == [a]
    assert ids(connectors=["dart"]) == []
    assert ids(connectors=["local"]) == sorted([a, b, c])


def test_list_sections_and_tables(ws, ingest_fixture) -> None:
    d = ingest_fixture("generic_table.xml").doc_id
    assert len(catalog.list_sections(ws, d)) == 3
    assert catalog.list_tables(ws, d) == [{"section_id": "s0003", "title": None, "path": "report/section/table",
                                           "n_rows": 3, "n_cols": 4, "header_rows": 1}]


def test_corpus_rev(ws, ingest_fixture) -> None:
    assert catalog.corpus_rev(ws) == f"0-{hashlib.sha256(b'').hexdigest()[:8]}"
    a = ingest_fixture("generic_basic.xml").doc_id
    b = ingest_fixture("generic_table.xml").doc_id
    expect = hashlib.sha256("\n".join(sorted([a, b])).encode()).hexdigest()[:8]
    assert catalog.corpus_rev(ws) == f"2-{expect}"
