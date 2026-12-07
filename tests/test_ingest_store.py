from __future__ import annotations

import hashlib
import json

import pytest

from telescope_cli import jsonl
from telescope_cli.ingest import IngestError, store
from telescope_cli.ingest.normalize import NORM_VERSION
from tests.conftest import fixture_bytes


def test_files_and_meta(ws, ingest_fixture) -> None:
    r = ingest_fixture("generic_table.xml", label="internal", entity="A사", period="2026Q3")
    data = fixture_bytes("generic_table.xml")
    sha = hashlib.sha256(data).hexdigest()
    assert r.doc_id == f"local-20261128-{sha[:8]}" and not r.duplicate
    d = ws.doc_dir(r.doc_id)
    for name in ("meta.json", "sections.jsonl", "units.jsonl", "tables", "text"):
        assert (d / name).exists(), name
    assert ws.raw_path(r.doc_id, "xml").read_bytes() == data
    meta = json.loads(ws.meta_file(r.doc_id).read_text())
    assert set(meta) == {
        "doc_id", "connector", "format", "title", "label", "entity", "entity_code", "published_date", "period",
        "attrs", "ref", "url", "fetched_at", "fact_eligible", "ineligible_reason", "after_as_of",
        "sha256", "text_sha256", "norm_version", "added_at",
    }
    assert meta["label"] == "internal" and meta["entity"] == "A사" and meta["period"] == "2026Q3"
    assert meta["attrs"] == {"author_role": "unknown", "primary": "unknown", "assurance": "unknown",
                             "basis": "unknown", "amends": None}
    assert meta["fact_eligible"] is True and meta["after_as_of"] is False and meta["norm_version"] == NORM_VERSION
    assert meta["sha256"] == sha
    texts = [(d / "text" / f"{s['section_id']}.txt").read_text() for s in jsonl.read(ws.sections_file(r.doc_id))]
    assert meta["text_sha256"] == hashlib.sha256("\n".join(texts).encode()).hexdigest()
    assert (r.sections, r.tables, r.text_tables) == (3, 1, 0)


def test_sections_units_tables_records(ws, ingest_fixture) -> None:
    r = ingest_fixture("generic_table.xml")
    secs = jsonl.read(ws.sections_file(r.doc_id))
    assert [s["kind"] for s in secs] == ["text", "text", "table"]
    t = secs[2]
    assert t["unit_count"] == 2 and t["char_count"] == len(ws.text_file(r.doc_id, "s0003").read_text())
    units = jsonl.read(ws.units_file(r.doc_id))
    assert {u["section_id"] for u in units} == {"s0001", "s0002", "s0003"}
    tbl = jsonl.read(ws.table_file(r.doc_id, "s0003"))
    assert [x["rec"] for x in tbl] == ["table", "header", "row", "row", "row"]
    assert tbl[0]["caption_units"] == ["u001", "u002"]
    assert tbl[3]["cells"][1] == {"c": "c02", "raw": "(45)", "value": "-45"}
    assert tbl[4]["cells"][2] == {"c": "c03", "raw": "-", "value": None}
    assert tbl[4]["cells"][3] == {"c": "c04", "raw": "", "value": None}


def test_ragged_table_saved_as_text(ws, ingest_fixture) -> None:
    r = ingest_fixture("generic_table_ragged.xml")
    assert r.tables == 0 and r.text_tables == 1
    secs = jsonl.read(ws.sections_file(r.doc_id))
    assert secs[1]["kind"] == "text"
    assert not ws.table_file(r.doc_id, secs[1]["section_id"]).exists()


def test_broken_xml_leaves_nothing(ws) -> None:
    with pytest.raises(IngestError):
        store.ingest(ws, fixture_bytes("generic_broken.xml"), connector="local", fmt="xml_generic", ext="xml",
                     title="x", label="public", published_date="2026-11-28")
    assert list(ws.raw_dir.iterdir()) == []
    assert [p for p in ws.docs_dir.iterdir() if p.name != ".ingest.lock"] == []


def test_failure_after_raw_cleans_up(ws, monkeypatch) -> None:
    def boom(*a, **k):
        raise OSError("rename failed")

    monkeypatch.setattr(store.os, "rename", boom)
    with pytest.raises(IngestError):
        store.ingest(ws, fixture_bytes("generic_basic.xml"), connector="local", fmt="xml_generic", ext="xml",
                     title="x", label="public", published_date="2026-11-28")
    assert list(ws.raw_dir.iterdir()) == []
    assert [p for p in ws.docs_dir.iterdir() if p.name != ".ingest.lock"] == []


def test_same_file_twice(ws, ingest_fixture) -> None:
    a = ingest_fixture("generic_basic.xml")
    b = ingest_fixture("generic_basic.xml", date="2026-11-30", label="internal")
    assert b.duplicate and b.doc_id == a.doc_id
    assert ws.doc_ids() == [a.doc_id]
    assert len(list(ws.raw_dir.iterdir())) == 1


def test_after_as_of_is_stored(ws, ingest_fixture) -> None:
    r = ingest_fixture("generic_basic.xml", date="2026-12-06")
    assert r.after_as_of
    assert json.loads(ws.meta_file(r.doc_id).read_text())["after_as_of"] is True
    assert ingest_fixture("generic_table.xml", date="2026-12-05").after_as_of is False


def test_external_entity_not_resolved(ws, ingest_fixture) -> None:
    r = ingest_fixture("generic_entity.xml")
    text = ws.text_file(r.doc_id, "s0001").read_text()
    assert "localhost" not in text and "내부개체글자" not in text


def test_parse_data_separate_from_raw(ws) -> None:
    raw = b'{"status": "000", "list": []}'
    r = store.ingest(ws, raw, connector="dart", fmt="xml_generic", ext="json", title="수치", label="public",
                     published_date="2026-11-14", parse_data=fixture_bytes("generic_table.xml"))
    assert r.doc_id.endswith(hashlib.sha256(raw).hexdigest()[:8])
    assert ws.raw_path(r.doc_id, "json").read_bytes() == raw
    meta = json.loads(ws.meta_file(r.doc_id).read_text())
    assert meta["sha256"] == hashlib.sha256(raw).hexdigest() and meta["format"] == "xml_generic"


@pytest.mark.parametrize(
    "kw",
    [
        {"label": "secret"},
        {"published_date": "2026-13-01"},
        {"published_date": "20261128"},
        {"fmt": "pdf"},
        {"period": "2026Q5"},
        {"period": "2026-12-31/2026-01-01"},
        {"attrs": {"assurance": "maybe"}},
        {"attrs": {"color": "red"}},
        {"ext": "../x"},
    ],
)
def test_bad_arguments(ws, kw) -> None:
    args = dict(connector="local", fmt="xml_generic", ext="xml", title="x", label="public",
                published_date="2026-11-28")
    args.update(kw)
    with pytest.raises(IngestError):
        store.ingest(ws, fixture_bytes("generic_basic.xml"), **args)
    assert ws.doc_ids() == []


def test_attrs_and_periods_accepted(ws) -> None:
    r = store.ingest(ws, fixture_bytes("generic_basic.xml"), connector="local", fmt="xml_dart", ext="xml",
                     title="x", label="public", published_date="2026-11-28", period="2026-01-01/2026-09-30",
                     attrs={"author_role": "auditor", "primary": True, "assurance": "audited",
                            "amends": "dart-20261114-3f9c1a2b"})
    meta = json.loads(ws.meta_file(r.doc_id).read_text())
    assert meta["attrs"]["primary"] is True and meta["attrs"]["amends"] == "dart-20261114-3f9c1a2b"
    assert meta["format"] == "xml_dart"


def test_raw_not_modified(ws, ingest_fixture) -> None:
    r = ingest_fixture("generic_basic.xml")
    p = ws.raw_path(r.doc_id, "xml")
    before = (p.stat().st_mtime_ns, p.read_bytes())
    ingest_fixture("generic_basic.xml")
    assert (p.stat().st_mtime_ns, p.read_bytes()) == before


def test_failed_raw_write_leaves_no_part(ws, monkeypatch) -> None:
    from pathlib import Path

    real = Path.write_bytes

    def broken(self, data):
        if self.name.endswith(".part"):
            real(self, data[:10])
            raise OSError(28, "No space left on device")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", broken)
    with pytest.raises(IngestError):
        store.ingest(ws, fixture_bytes("generic_basic.xml"), connector="local", fmt="xml_generic", ext="xml",
                     title="x", label="public", published_date="2026-11-28")
    assert list(ws.raw_dir.iterdir()) == []
    assert [p for p in ws.docs_dir.iterdir() if p.name != ".ingest.lock"] == []


def test_duplicate_reports_stored_values(ws, ingest_fixture) -> None:
    ingest_fixture("generic_basic.xml", label="public", date="2026-11-28")
    r = ingest_fixture("generic_basic.xml", label="internal", date="2026-11-30")
    assert r.duplicate and r.stored_label == "public" and r.stored_published_date == "2026-11-28"
