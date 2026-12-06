from __future__ import annotations

from telescope_cli.ingest import xml_dart, xml_generic
from tests.conftest import fixture_bytes


def test_same_as_generic_until_sample() -> None:
    data = fixture_bytes("dart_basic.xml")
    a, b = xml_dart.parse(data), xml_generic.parse(data)
    assert [(s.path, s.title, s.kind, s.text, s.units) for s in a.sections] == \
           [(s.path, s.title, s.kind, s.text, s.units) for s in b.sections]


def test_uppercase_tags() -> None:
    secs = xml_dart.parse(fixture_bytes("dart_basic.xml")).sections
    by_path = {s.path: s for s in secs}
    assert by_path["DOCUMENT/SECTION-1[1]"].title == "I. 회사의 개요"
    sec2 = by_path["DOCUMENT/SECTION-1[2]"]
    assert sec2.text == "II. 재무에 관한 사항"
    assert [sec2.text[s:e] for s, e in sec2.units] == ["II. 재무에 관한 사항"]
    t = by_path["DOCUMENT/SECTION-1[2]/TABLE"]
    assert t.kind == "table" and t.table.rows == [["매출액", "2,345"]]
