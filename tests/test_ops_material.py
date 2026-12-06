from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from telescope_cli.cli import app
from telescope_cli.ingest import IngestError
from telescope_cli.connectors import ConnectorError
from telescope_cli.ops import material
from tests.conftest import FIXTURES

runner = CliRunner()


def test_add_and_docs(ws) -> None:
    out = material.add(ws, FIXTURES / "generic_table.xml", date="2026-11-28", label="internal", entity="A사",
                       period="2026Q3")
    [d] = out["docs"]
    assert not d["duplicate"] and d["sections"] == 3 and d["tables"] == 1 and d["text_tables"] == 0
    listing = material.docs(ws)["docs"]
    assert listing[0]["doc_id"] == d["doc_id"] and listing[0]["label"] == "internal" and listing[0]["entity"] == "A사"
    again = material.add(ws, FIXTURES / "generic_table.xml", date="2026-11-28", label="internal")
    assert again["docs"][0]["duplicate"]


def test_add_errors(ws, tmp_path: Path) -> None:
    with pytest.raises(ConnectorError):
        material.add(ws, tmp_path / "missing.xml", date="2026-11-28", label="public")
    with pytest.raises(IngestError):
        material.add(ws, FIXTURES / "generic_basic.xml", date="2026/11/28", label="public")
    with pytest.raises(IngestError):
        material.add(ws, FIXTURES / "generic_basic.xml", date="2026-11-28", label="public", fmt="pdf")
    with pytest.raises(ConnectorError):
        material.add(ws, FIXTURES / "generic_basic.xml", date="2026-11-28", label="nope")
    assert ws.doc_ids() == []


def test_show_and_search(ws) -> None:
    d = material.add(ws, FIXTURES / "generic_table.xml", date="2026-11-28", label="public")["docs"][0]["doc_id"]
    found = material.search(ws, ["매출액"])
    assert [h["loc"] for h in found["hits"]] == [f"{d}#s0002.u003", f"{d}#s0003.r001"]
    assert found["hits_by_query"] == [{"query": "매출액", "count": 2}]
    cell = material.show(ws, f"{d}#s0003.r001.c02")
    assert cell["text"] == "1,234" and cell["row_label"] == "매출액" and cell["headers"] == ["당기"]
    doc = material.show(ws, d)
    assert doc["meta"]["doc_id"] == d and len(doc["sections"]) == 3


def _cli(ws, *args):
    return runner.invoke(app, ["--workspace", str(ws.root), *args])


def test_cli_flow(ws) -> None:
    r = _cli(ws, "add", str(FIXTURES / "generic_table.xml"), "--date", "2026-11-28", "--label", "internal",
             "--entity", "A사", "--period", "2026Q3")
    assert r.exit_code == 0, r.output
    assert "구역 3  문장 단위" in r.output and "표 1" in r.output
    doc_id = json.loads(_cli(ws, "docs", "--json").output)["docs"][0]["doc_id"]
    r = _cli(ws, "search", "매출액")
    assert r.exit_code == 0 and f"{doc_id}#s0003.r001" in r.output
    r = _cli(ws, "show", f"{doc_id}#s0003.r001.c02")
    assert r.exit_code == 0 and "> 1,234" in r.output and "매출액" in r.output
    r = _cli(ws, "show", f"{doc_id}#s0002.u003")
    assert "> 매출액은 전기보다 늘었다." in r.output
    r = _cli(ws, "add", str(FIXTURES / "generic_table.xml"), "--date", "2026-11-28", "--label", "internal")
    assert "이미 적재한 원본" in r.output


def test_cli_label_required_and_after_as_of(ws) -> None:
    r = _cli(ws, "add", str(FIXTURES / "generic_basic.xml"), "--date", "2026-11-28")
    assert r.exit_code != 0
    r = _cli(ws, "add", str(FIXTURES / "generic_basic.xml"), "--date", "2026-12-20", "--label", "public")
    assert r.exit_code == 0 and "기준 시점" in r.output
    assert _cli(ws, "search", "매출", "--json").exit_code == 0
    assert json.loads(_cli(ws, "search", "매출", "--json").output)["hits"] == []


def test_cli_errors(ws) -> None:
    r = _cli(ws, "show", "local-20260101-00000000#s0001")
    assert r.exit_code == 1 and "오류" in r.output
    r = _cli(ws, "add", str(FIXTURES / "generic_broken.xml"), "--date", "2026-11-28", "--label", "public")
    assert r.exit_code == 1 and "번째 줄" in r.output
    r = _cli(ws, "search", "a", "--from", "2026")
    assert r.exit_code == 1


def test_readd_with_other_label_refused(ws) -> None:
    material.add(ws, FIXTURES / "generic_basic.xml", date="2026-11-28", label="public")
    with pytest.raises(IngestError) as e:
        material.add(ws, FIXTURES / "generic_basic.xml", date="2026-11-28", label="internal")
    assert "public" in str(e.value) and "internal" in str(e.value)
    r = _cli(ws, "add", str(FIXTURES / "generic_basic.xml"), "--date", "2026-11-28", "--label", "internal")
    assert r.exit_code == 1
    r = _cli(ws, "add", str(FIXTURES / "generic_basic.xml"), "--date", "2026-11-30", "--label", "public")
    assert r.exit_code == 0 and "저장된 발행일은 2026-11-28" in r.output


def test_as_of_change_applies_to_search_and_docs(ws) -> None:
    material.add(ws, FIXTURES / "generic_table.xml", date="2026-11-20", label="public")
    assert material.search(ws, ["매출액"])["hits"]
    s = ws.settings
    s.as_of = "2026-11-01"
    ws.save_settings(s)
    assert material.search(ws, ["매출액"])["hits"] == []
    assert material.docs(ws)["docs"][0]["after_as_of"] is True


# ---------------------------------------------------------------- T08: tele fetch


from tests.dartfake import DART_KEY, FakeDart, dart, install  # noqa: E402,F401 - 고정 장치


def _files_text(ws) -> str:
    return "\n".join(p.read_bytes().decode("utf-8", "replace") for p in ws.root.rglob("*") if p.is_file())


def test_fetch_filing_dedup_and_call_log(ws, dart) -> None:
    from telescope_cli import jsonl
    out = material.fetch(ws, "20261114000123")
    assert len(out["docs"]) == 2 and out["new"] == 1
    metas = [json.loads(ws.meta_file(d["doc_id"]).read_text()) for d in out["docs"]]
    assert {m["ref"] for m in metas} == {"20261114000123"} and {m["connector"] for m in metas} == {"dart"}
    assert metas[0]["title"] == "분기보고서 (2026.09)" and metas[0]["period"] == "2026Q3"
    again = material.fetch(ws, "20261114000123")
    assert again["new"] == 0 and all(d["duplicate"] for d in again["docs"])
    assert len(ws.doc_ids()) == 2
    calls = [c for c in jsonl.read(ws.calls_file) if c["action"] == "fetch"]
    assert calls[0]["approved"] == "user" and calls[0]["external"] is True
    assert DART_KEY not in _files_text(ws)


def test_fetch_broken_leaves_nothing(ws, monkeypatch) -> None:
    import httpx
    install(monkeypatch, FakeDart(fail=lambda r: httpx.Response(200, content=b"PK\x03\x04broken")))
    with pytest.raises(ConnectorError):
        material.fetch(ws, "20261114000123")
    assert ws.doc_ids() == [] and not any(ws.raw_dir.iterdir())


def test_fetch_errors_redact_key(ws, monkeypatch) -> None:
    import httpx

    def boom(req):
        raise httpx.ReadTimeout(f"timeout {req.url}", request=req)
    install(monkeypatch, FakeDart(fail=boom))
    with pytest.raises(ConnectorError) as e:
        material.fetch(ws, "20261114000123")
    assert DART_KEY not in str(e.value) and DART_KEY not in _files_text(ws)
    with pytest.raises(ConnectorError):
        material.fetch(ws, "not-a-ref-or-file")


def test_fetch_amended(ws, dart) -> None:
    from telescope_cli.actions import source
    from telescope_cli.connectors import Candidate
    params = {"entity": "가나전자", "entity_code": "00000101", "period": "2026Q3"}
    first = source.load(ws, Candidate("dart", "filing", "20261114000123", "분기보고서 (2026.09)", "2026-11-14", params))
    orig = first["created"][0]
    am = source.load(ws, Candidate("dart", "filing", "20261125000999", "[기재정정]분기보고서 (2026.09)", "2026-11-25",
                                   params))
    assert json.loads(ws.meta_file(am["created"][0]).read_text())["attrs"]["amends"] == orig
    # 원본이 없는 정정은 null
    from telescope_cli.workspace import create_workspace
    ws2 = create_workspace(ws.root.parent / "w2", as_of="2026-12-05", model="local-a", internal_model="local-a")
    am2 = source.load(ws2, Candidate("dart", "filing", "20261125000999", "[기재정정]분기보고서 (2026.09)",
                                     "2026-11-25", params))
    assert json.loads(ws2.meta_file(am2["created"][0]).read_text())["attrs"]["amends"] is None


def test_fetch_financials_show_and_raw(ws, dart) -> None:
    import hashlib
    from tests.dartfake import fx
    from telescope_cli.ops import notes as notes_ops
    first = material.fetch(ws, "20261114000123")
    with pytest.raises(ConnectorError, match="원문"):
        material.fetch(ws, "20260315000456", kind="financials")
    notes_ops.code(ws, first["entity_id"], set_="corp_code=00000101")     # 사용자가 식별자를 정한다
    out = material.fetch(ws, "20261114000123", kind="financials")
    assert out["new"] == 1 and len(out["created"]) == 2
    metas = [json.loads(ws.meta_file(d).read_text()) for d in out["created"]]
    assert [m["attrs"]["basis"] for m in metas] == ["consolidated", "separate"]
    m = metas[0]
    raw = ws.raw_path(m["doc_id"], "json").read_bytes()
    assert raw == fx("fnltt.json") and hashlib.sha256(raw).hexdigest() == m["sha256"] and m["format"] == "xml_generic"
    secs = material.show(ws, m["doc_id"])["sections"]
    tbl = next(s for s in secs if s["kind"] == "table")
    cell = material.show(ws, f"{m['doc_id']}#{tbl['section_id']}.r001.c02")
    assert "5000000000" in json.dumps(cell, ensure_ascii=False)
    cap = material.show(ws, f"{m['doc_id']}#{tbl['section_id']}.u001")
    assert "연결재무제표" in json.dumps(cap, ensure_ascii=False)


def test_after_as_of_fact_rejected(ws, dart) -> None:
    from telescope_cli.ledger import store as ledger_store
    from telescope_cli.ledger.schema import Ctx
    s = ws.settings
    ws.save_settings(s.model_copy(update={"as_of": "2026-11-01"}))
    out = material.fetch(ws, "20261114000123")
    assert out["after_as_of"] and any("근거로 쓰지 못한다" in x for x in out["lines"])
    doc = out["created"][0]
    r = ledger_store.append(ws, {"kind": "fact", "loc": f"{doc}#s0002.u001", "speaker": "party", "nature": "actual"},
                            Ctx())
    assert not r.ok and r.reason == "after_as_of"


def test_cli_fetch_and_notes_code(ws, dart) -> None:
    r = runner.invoke(app, ["--workspace", str(ws.root), "fetch", "20261114000123"])
    assert r.exit_code == 0, r.output
    assert "적재" in r.output and DART_KEY not in r.output
    r = runner.invoke(app, ["--workspace", str(ws.root), "notes", "code", "e000001", "--set", "corp_code=00000101"])
    assert r.exit_code == 0 and "corp_code=00000101" in r.output, r.output
    r = runner.invoke(app, ["--workspace", str(ws.root), "fetch", "20261114000123", "--kind", "financials"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["--workspace", str(ws.root), "fetch", "99999999999999"])
    assert r.exit_code == 1 and DART_KEY not in r.output
