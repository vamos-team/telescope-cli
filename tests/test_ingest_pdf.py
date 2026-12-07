"""T11 PDF 적재: 쪽별 구역, 글자 층 검사, 암호 걸린 PDF, XML·HTML과 같은 모양."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from telescope_cli import jsonl
from telescope_cli.ingest import IngestError, html, pdf, store, xml_generic
from telescope_cli.ledger import store as ledger
from telescope_cli.ops import material
from tests import pdfmake

FIX = Path(__file__).parent / "fixtures" / "pdf"


def test_pages_are_sections(ws) -> None:
    out = material.add(ws, FIX / "text_layer.pdf", date="2026-01-01", label="internal")
    [d] = out["docs"]
    assert d["sections"] == 2 and d["tables"] == 0 and d["fact_eligible"] is True
    meta = json.loads(ws.meta_file(d["doc_id"]).read_text())
    assert (meta["format"], meta["connector"], meta["label"]) == ("pdf", "local", "internal")
    assert ws.raw_path(d["doc_id"], "pdf").read_bytes() == (FIX / "text_layer.pdf").read_bytes()
    secs = jsonl.read(ws.sections_file(d["doc_id"]))
    assert [(s["path"], s["title"], s["kind"]) for s in secs] == [("page[1]", None, "text"), ("page[2]", None, "text")]
    shown = material.show(ws, f"{d['doc_id']}#s0001.u002")
    assert shown["text"] == "It rose from the prior period."


def test_no_text_layer_is_listed_but_not_fact_eligible(ws) -> None:
    out = material.add(ws, FIX / "no_text_layer.pdf", date="2026-01-01", label="public")
    doc = out["docs"][0]["doc_id"]
    meta = json.loads(ws.meta_file(doc).read_text())
    assert meta["fact_eligible"] is False and meta["ineligible_reason"] == "no_text_layer"
    listed = {d["doc_id"]: d for d in material.docs(ws)["docs"]}
    assert listed[doc]["ineligible_reason"] == "no_text_layer"
    r = ledger.append(ws, {"kind": "fact", "loc": f"{doc}#s0001.u001", "speaker": "party", "nature": "actual"})
    assert r.reason == "not_fact_eligible"
    assert jsonl.read(ws.rejected_file)[-1]["reason"] == "not_fact_eligible" and jsonl.read(ws.claims_file) == []


def test_encrypted_and_broken_rejected_without_files(ws) -> None:
    with pytest.raises(IngestError, match="암호"):
        material.add(ws, FIX / "encrypted.pdf", date="2026-01-01", label="public")
    with pytest.raises(IngestError):
        store.ingest(ws, b"%PDF-1.4 garbage", connector="local", fmt="pdf", ext="pdf", title="x", label="public",
                     published_date="2026-01-01")
    assert ws.doc_ids() == []
    assert not ws.raw_dir.exists() or list(ws.raw_dir.glob("*")) == []


def test_hints_from_document_info() -> None:
    h = pdf.hints((FIX / "text_layer.pdf").read_bytes())
    assert h == {"title": "Sample Quarterly Note", "published_date": "2026-01-05"}


def test_same_sentence_same_shape_across_formats() -> None:
    sent = "Revenue for the period was 1,200 units. It rose from the prior period."
    x = xml_generic.parse(f"<doc><p>{sent}</p></doc>".encode())
    h = html.parse(f"<html><body><p>{sent}</p></body></html>".encode())
    p = pdf.parse(pdfmake.build([["Revenue for the period was 1,200", "units. It rose from the prior period."]]))
    shapes = [(s.text, s.units, s.numbers) for s in (x.sections[0], h.sections[0], p.sections[0])]
    assert shapes[0] == shapes[1] == shapes[2]
    assert shapes[0][1] == [(0, 39), (40, 70)]
