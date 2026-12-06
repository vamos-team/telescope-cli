from __future__ import annotations

import pytest

from telescope_cli.ids import Loc, doc_id, format_loc, next_id, parse_loc, step_id

FIRST = {
    "node": "a0001", "claim": "c000001", "mark": "m000001", "call": "k000001", "entity": "e000001",
    "relation": "x000001", "pending": "p000001", "run": "r-0001", "report": "rp0001",
    "section": "s0001", "unit": "u001", "number": "n1", "row": "r001", "col": "c01", "header": "h01",
}


@pytest.mark.parametrize("kind,first", FIRST.items())
def test_first_and_next(kind: str, first: str) -> None:
    assert next_id(kind, None) == first
    second = next_id(kind, first)
    assert second != first and next_id(kind, second) != second


def test_next_examples() -> None:
    assert next_id("claim", "c000012") == "c000013"
    assert next_id("number", "n9") == "n10"
    assert next_id("run", "r-0099") == "r-0100"
    assert step_id("r-0001", 17) == "r-0001:0017"


def test_bad_ids() -> None:
    with pytest.raises(ValueError):
        next_id("claim", "c12")
    with pytest.raises(ValueError):
        next_id("banana", None)
    with pytest.raises(ValueError):
        next_id("unit", "u999")  # 자릿수를 넘는다


def test_doc_id() -> None:
    assert doc_id("dart", "2026-11-14", "3F9C1A2B" + "0" * 56) == "dart-20261114-3f9c1a2b"
    with pytest.raises(ValueError):
        doc_id("Dart", "2026-11-14", "3f9c1a2b")
    with pytest.raises(ValueError):
        doc_id("dart", "20261114", "3f9c1a2b")


D = "dart-20261114-3f9c1a2b"
ALL_FORMS = {
    D: "doc",
    f"{D}#s0012": "section",
    f"{D}#s0012.u003": "unit",
    f"{D}#s0012.u003-u005": "unit_range",
    f"{D}#s0012.u003.n2": "number",
    f"{D}#s0013.r004": "row",
    f"{D}#s0013.c02": "col",
    f"{D}#s0013.r004.c02": "cell",
    f"{D}#s0013.h01.c02": "header_cell",
    f"{D}#s0013.u001": "unit",
}


@pytest.mark.parametrize("text,kind", ALL_FORMS.items())
def test_roundtrip_all_forms(text: str, kind: str) -> None:
    loc = parse_loc(text)
    assert loc.kind == kind
    assert format_loc(loc) == text


def test_short_form() -> None:
    with pytest.raises(ValueError):
        parse_loc("#s0012.u003")
    loc = parse_loc("#s0012.u003", doc_id=D)
    assert loc == Loc(D, section="s0012", unit="u003")
    assert format_loc(loc, short=True) == "#s0012.u003"
    with pytest.raises(ValueError):
        parse_loc("#s0012", doc_id="not a doc")


@pytest.mark.parametrize(
    "bad",
    [
        f"{D}#s0012.u003-u006",       # 4문장 범위
        f"{D}#s0012.u005-u003",       # 거꾸로
        f"{D}#s0012.u003-s0013.u001", # 다른 구역에 걸친 범위
        f"{D}#s0012.u003-u003",
        f"{D}#s12",
        f"{D}#s0000",
        f"{D}#s0012.u000",
        f"{D}#s0012.u003.n0",
        f"{D}#s0012.u003.n02",
        f"{D}#s0013.r004.c2",
        f"{D}#s0013.h01",
        "dart-2026114-3f9c1a2b",
        "",
        f"{D}#",
    ],
)
def test_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_loc(bad)


def test_three_sentence_range_ok() -> None:
    assert parse_loc(f"{D}#s0012.u001-u003").kind == "unit_range"
