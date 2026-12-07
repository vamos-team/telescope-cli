from __future__ import annotations

import pytest

from telescope_cli.ingest import shape


@pytest.fixture
def basic(ws, ingest_fixture):
    return ingest_fixture("generic_basic.xml").doc_id


@pytest.fixture
def table(ws, ingest_fixture):
    return ingest_fixture("generic_table.xml").doc_id


@pytest.fixture
def merged(ws, ingest_fixture):
    return ingest_fixture("generic_table_merged.xml").doc_id


def test_loaders(ws, basic, table) -> None:
    assert shape.load_meta(ws, basic)["doc_id"] == basic
    assert [s["section_id"] for s in shape.list_sections(ws, basic)] == ["s0001", "s0002", "s0003", "s0004", "s0005"]
    assert [u["unit_id"] for u in shape.load_units(ws, basic, "s0004")] == ["u001", "u002", "u003"]
    assert shape.load_table(ws, basic, "s0002") is None
    t = shape.load_table(ws, table, "s0003")
    assert t["table"]["n_rows"] == 3 and len(t["header"]) == 1 and len(t["rows"]) == 3


def test_text_at_every_form(ws, basic, table) -> None:
    assert shape.text_at(ws, f"{basic}#s0002.u004") == "당기 매출은 1,200억원이다."
    assert shape.text_at(ws, f"{basic}#s0002.u004-u005") == "당기 매출은 1,200억원이다. 전기 대비 3.5% 늘었다!"
    assert shape.text_at(ws, f"{basic}#s0002.u004.n1") == "1,200"
    assert shape.text_at(ws, f"{basic}#s0004") == "세부 항목\n1. 첫째 목록이다.\n2. 둘째 목록이다."
    assert shape.text_at(ws, f"{table}#s0003.r001.c02") == "1,234"
    assert shape.text_at(ws, f"{table}#s0003.h01.c02") == "당기"
    assert shape.text_at(ws, f"{table}#s0003.r002") == "영업이익\t(45)\t30\t△75"
    assert shape.text_at(ws, f"{table}#s0003.u001") == "(단위: 백만원)"
    with pytest.raises(shape.LocError):
        shape.text_at(ws, table)
    with pytest.raises(shape.LocError):
        shape.text_at(ws, f"{table}#s0003.c02")


def test_value_at(ws, basic, table) -> None:
    assert shape.value_at(ws, f"{basic}#s0002.u004.n1") == "1200"
    assert shape.value_at(ws, f"{table}#s0003.r002.c02") == "-45"
    assert shape.value_at(ws, f"{table}#s0003.r003.c03") is None   # '-'
    assert shape.value_at(ws, f"{table}#s0003.r001.c01") is None   # 글자
    with pytest.raises(shape.LocError):
        shape.value_at(ws, f"{basic}#s0002.u004")


@pytest.mark.parametrize(
    "tail",
    ["s0099", "s0002.u099", "s0002.u004-u006", "s0002.u004.n9", "s0003.r009", "s0003.r001.c09",
     "s0003.h02.c01", "s0003.c05", "s0002.r001", "s0002.r001.c01"],
)
def test_exists_false(ws, table, tail) -> None:
    assert not shape.exists(ws, f"{table}#{tail}")


def test_exists_true_and_missing_doc(ws, basic, table) -> None:
    for loc in [basic, f"{basic}#s0001", f"{basic}#s0002.u001", f"{basic}#s0002.u004.n1", f"{table}#s0003.c04",
                f"{table}#s0003.r003", f"{table}#s0003.r003.c04", f"{table}#s0003.h01.c01"]:
        assert shape.exists(ws, loc), loc
    assert not shape.exists(ws, "local-20260101-00000000")
    assert not shape.exists(ws, "not a location")


def test_context_unit(ws, basic) -> None:
    c = shape.context(ws, f"{basic}#s0002.u004", around=1)
    assert c["text"] == "당기 매출은 1,200억원이다."
    assert [u["unit_id"] for u in c["before"]] == ["u003"]
    assert [u["unit_id"] for u in c["after"]] == ["u005"]
    assert c["section"]["title"] == "사업의 개요"


def test_context_cell(ws, table, merged) -> None:
    c = shape.context(ws, f"{table}#s0003.r001.c02")
    assert c["row_label"] == "매출액" and c["headers"] == ["당기"] and c["value"] == "1234"
    assert [x["text"] for x in c["caption"]] == ["(단위: 백만원)", "주1) 당기는 2026년 3분기다."]
    m = shape.context(ws, f"{merged}#s0002.r002.c01")
    assert m["text"] == "제품" and m["spans"] == [{"c": "c01", "from": "r001"}]
    assert shape.context(ws, f"{merged}#s0002.r001.c03")["headers"] == ["당기", "하반기"]
