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
