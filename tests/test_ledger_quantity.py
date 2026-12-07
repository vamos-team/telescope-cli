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


def _sentence_doc(ws, body: str) -> tuple[str, str]:
    from telescope_cli.ingest import store as ingest_store
    xml = f"<report><section><title>본문</title><p>{body}</p></section></report>".encode()
    d = ingest_store.ingest(ws, xml, connector="local", fmt="xml_generic", ext="xml", title="t", label="public",
                            published_date="2026-01-01", ref="t").doc_id
    sec = next(s["section_id"] for s in shape.list_sections(ws, d) if s["title"] == "본문")
    return d, sec


def _tokens(ws, d, sec) -> dict[str, str]:
    return {n["raw"]: f"{d}#{sec}.{u['unit_id']}.{n['n']}" for u in shape.load_units(ws, d, sec) for n in u["numbers"]}


def test_time_word_token_gets_no_money_unit(ws) -> None:
    """연도·기간 낱말 앞의 수(`2027년`, `3분기`)에 금액 단위를 붙이지 않는다. 규칙도, 모델이 가리킨 위치도."""
    from telescope_cli.ingest.numbers import time_word_after
    assert time_word_after("년 1월부터") == "년" and time_word_after("분기 매출") == "분기"
    assert time_word_after("억원 규모") is None and time_word_after("%이다") is None
    d, sec = _sentence_doc(ws, "가나다는 1,200억원 규모의 계약을 맺었다. 계약 기간은 2027년 1월부터 3년이다. "
                               "가나다의 3분기 매출은 850억원이다.")
    tok = _tokens(ws, d, sec)
    for raw in ("2027", "3"):          # "3"은 뒤에 나온 3분기의 3이다
        assert quantity.time_token(ws, tok[raw]), raw
    assert quantity.find_attrs(ws, tok["2027"]).values["unit"] == UNKNOWN
    assert quantity.find_attrs(ws, tok["850"]).values["unit"] == "원"
    u1 = tok["1,200"].split("#")[1].rsplit(".", 1)[0]          # 1,200억원 문장
    # 다른 문장의 억원을 2027년에 붙이는 요청은 탈락한다
    bad = fact(tok["2027"], num={"value": "2027", "unit": "원", "scale": "100000000", "currency": "KRW",
                                 "src": {"unit": f"#{u1}", "currency": f"#{u1}"}})
    r = store.append(ws, bad)
    assert not r.ok and r.reason == "value_mismatch"
    # 같은 문장의 850억원을 3분기의 3에 붙이는 요청도 탈락한다
    u3 = tok["850"].split("#")[1].rsplit(".", 1)[0]
    bad3 = fact(tok["3"], num={"value": "3", "unit": "원", "scale": "100000000", "currency": "KRW",
                               "src": {"unit": f"#{u3}", "currency": f"#{u3}"}})
    assert quantity.unit_allowed(ws, tok["3"], f"#{u3}", ("원", "100000000")) is not None
    assert not store.append(ws, bad3).ok
    # 850 자신의 억원은 받는다
    assert quantity.unit_allowed(ws, tok["850"], f"#{u3}", ("원", "100000000")) is None
    ok = store.append(ws, fact(tok["850"]))
    assert ok.ok and ok.claim["num"]["unit"] == "원"
