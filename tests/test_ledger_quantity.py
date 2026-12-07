"""T09: 수치 속성(규칙으로 찾기, src 확인, usable, align)."""

from __future__ import annotations

import pytest

from telescope_cli.ingest import shape
from telescope_cli.ledger import quantity, store
from telescope_cli.ledger.schema import UNKNOWN, Ctx


def fact(loc: str, **kw):
    return {"kind": "fact", "loc": loc, "speaker": "party", "nature": "actual", **kw}


@pytest.fixture
def docs(ingest_fixture):
    a = ingest_fixture("numbers/statement_a.xml", date="2026-03-01", period="2025").doc_id
    b = ingest_fixture("numbers/statement_b.xml", date="2026-03-02").doc_id
    n = ingest_fixture("numbers/no_unit.xml", date="2026-03-03").doc_id
    return {"a": a, "b": b, "n": n}


def _table(ws, doc):
    return next(s["section_id"] for s in shape.list_sections(ws, doc) if s["kind"] == "table")


def test_caption_unit_and_header_period_with_src(ws, docs) -> None:
    sec = _table(ws, docs["a"])
    r = store.append(ws, fact(f"{docs['a']}#{sec}.r001.c02"))
    assert r.ok
    n = r.claim["num"]
    assert (n["unit"], n["scale"], n["currency"], n["basis"], n["period"]) == ("원", "1000000", "KRW", "consolidated", "2025")
    assert n["src"]["unit"] == f"#{sec}.u001" and n["src"]["period"] == f"#{sec}.h01.c02"
    assert r.claim["item"] == "매출액" and quantity.usable(r.claim)
    # 전기 표기는 문서 기간이 연도일 때 전년으로 읽는다
    prev = store.append(ws, fact(f"{docs['a']}#{sec}.r001.c03")).claim
    assert prev["num"]["period"] == "2024"


def test_no_unit_is_unknown_and_not_usable(ws, docs) -> None:
    sec = _table(ws, docs["n"])
    c = store.append(ws, fact(f"{docs['n']}#{sec}.r001.c02")).claim
    assert c["num"]["unit"] == UNKNOWN and not quantity.usable(c)


def test_not_marked_restated_is_usable(ws, docs) -> None:
    sec = _table(ws, docs["b"])
    c = store.append(ws, fact(f"{docs['b']}#{sec}.r001.c02")).claim
    assert c["num"]["restated"] == "not_marked" and c["num"]["src"]["restated"] is None
    assert quantity.usable(c)


def test_src_without_mark_is_rejected(ws, docs) -> None:
    sec = _table(ws, docs["a"])
    bad = fact(f"{docs['a']}#{sec}.r001.c02",
               num={"value": "1234", "unit": "주", "scale": "1", "src": {"unit": f"#{sec}.u001"}})
    r = store.append(ws, bad)
    assert not r.ok and r.reason == "value_mismatch"
    missing = fact(f"{docs['a']}#{sec}.r001.c02", num={"value": "1234", "period": "2025", "src": {"period": None}})
    assert store.append(ws, missing).reason == "loc_not_found"


def test_same_distance_two_values_unknown(ws, ingest_fixture) -> None:
    import tests.conftest  # noqa: F401
    from telescope_cli.ingest import store as ingest_store
    xml = ("<report><section><title>표</title><table><caption>(단위: 백만원, 단위: 천원)</caption>"
           "<thead><tr><th>구분</th><th>2025</th></tr></thead><tbody><tr><td>가</td><td>10</td></tr></tbody>"
           "</table></section></report>").encode()
    d = ingest_store.ingest(ws, xml, connector="local", fmt="xml_generic", ext="xml", title="t", label="public",
                            published_date="2026-01-01", ref="t").doc_id
    sec = _table(ws, d)
    f = quantity.find_attrs(ws, f"{d}#{sec}.r001.c02")
    assert f.values["unit"] == UNKNOWN and f.values["period"] == "2025"


def test_align_scales_and_rejects(ws, docs) -> None:
    sa, sb = _table(ws, docs["a"]), _table(ws, docs["b"])
    a = store.append(ws, fact(f"{docs['a']}#{sa}.r001.c02")).claim       # 1,234 백만원 연결 2025
    b = store.append(ws, fact(f"{docs['b']}#{sb}.r001.c02")).claim       # 500,000 천원 별도 2025
    assert "basis" in quantity.align([a, b])
    a2 = store.append(ws, fact(f"{docs['a']}#{sa}.r001.c03")).claim      # 2024
    assert "기간" in quantity.align([a, a2], "add")
    got = quantity.align([a, a2], "sub")
    assert not isinstance(got, str) and got.period is None
    assert quantity.same_period("2025", "2024", "sub") and not quantity.same_period("2025", "2024", "add")


def test_unit_with_ending_and_other_number_unit(ws, ingest_fixture) -> None:
    from telescope_cli.ingest.numbers import find_marks
    for t in ("1,200억원이고", "300명이며", "1,200억원에서", "1,200억원으로서"):
        assert any(a == "unit" for a, *_ in find_marks(t)), t
    for t in ("3개월", "5주년", "임원이고", "원가"):
        assert not any(a == "unit" for a, *_ in find_marks(t)), t
    doc = ingest_fixture("numbers/sentence_units.xml", date="2026-03-04").doc_id
    sec = next(s["section_id"] for s in shape.list_sections(ws, doc) if s["title"] == "문장 속 수치")
    units = shape.load_units(ws, doc, sec)
    got = {}
    for u in units:
        for n in u["numbers"]:
            got[n["raw"]] = quantity.find_attrs(ws, f"{doc}#{sec}.{u['unit_id']}.{n['n']}").values
    assert got["300"]["unit"] == "명"
    assert (got["1,200"]["unit"], got["1,200"]["currency"]) == ("원", "KRW")
    assert got["40"]["unit"] == UNKNOWN           # 다른 수에 붙은 %를 가져오지 않는다
    assert all(got[k]["unit"] == "%" for k in ("12", "15"))
