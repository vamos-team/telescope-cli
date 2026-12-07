from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from telescope_cli.connectors import Candidate, ConnectorError, FindQuery, registered
from telescope_cli.connectors.base import Connector
from telescope_cli.connectors.local import LocalConnector
from tests.conftest import FIXTURES


def test_registered_and_contract() -> None:
    conns = registered()
    assert any(isinstance(c, LocalConnector) for c in conns)
    for c in conns:
        assert isinstance(c, Connector)
    public = {n for n in vars(LocalConnector) if not n.startswith("_")}
    assert public <= {"name", "can_find", "find", "accepts", "fetch"}


def test_never_finds() -> None:
    c = LocalConnector()
    assert c.can_find("e000001", None) is False
    assert c.find(FindQuery(queries=("매출",))) == []


def test_accepts_files_only(tmp_path: Path) -> None:
    c = LocalConnector()
    cand = c.accepts(str(FIXTURES / "generic_basic.xml"))
    assert cand.kind == "file" and cand.connector == "local" and cand.title == "generic_basic.xml"
    assert c.accepts(str(tmp_path)) is None
    assert c.accepts(str(tmp_path / "missing.xml")) is None
    assert c.accepts(str(FIXTURES / "generic_basic.xml"), kind="url") is None


def _fetch(**params):
    c = LocalConnector()
    cand = c.accepts(str(FIXTURES / "generic_basic.xml"))
    return c.fetch(dataclasses.replace(cand, params=params))


def test_fetch_uses_user_values() -> None:
    [f] = _fetch(label="internal", published_date="2026-11-28", entity="A사", period="2026Q3")
    assert f.data == (FIXTURES / "generic_basic.xml").read_bytes()
    assert (f.label, f.published_date, f.entity, f.period) == ("internal", "2026-11-28", "A사", "2026Q3")
    assert f.ref == "generic_basic.xml" and f.title == "generic_basic.xml"
    assert f.fmt == "xml_generic" and f.ext == "xml" and f.url is None and f.attrs == {}


def test_fetch_requires_label_and_date() -> None:
    with pytest.raises(ConnectorError):
        _fetch(published_date="2026-11-28")
    with pytest.raises(ConnectorError):
        _fetch(label="public")
    with pytest.raises(ConnectorError):
        _fetch(label="public", published_date="2026-11-28", fmt="docx")


def test_fetch_rejects_other_extensions(tmp_path: Path) -> None:
    p = tmp_path / "x.docx"
    p.write_bytes(b"PK\x03\x04 binary")
    c = LocalConnector()
    cand = dataclasses.replace(c.accepts(str(p)), params={"label": "public", "published_date": "2026-11-28"})
    with pytest.raises(ConnectorError):
        c.fetch(cand)


def test_candidate_kind_checked() -> None:
    with pytest.raises(ValueError):
        Candidate(connector="local", kind="video", ref="x")
