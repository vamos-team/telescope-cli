from __future__ import annotations

from telescope_cli.ingest.tables import CellIn, RowIn, build_table


def _row(*cells, th=False, thead=False):
    return RowIn([c if isinstance(c, CellIn) else CellIn(str(c), th=th) for c in cells], in_thead=thead)


def test_header_from_thead_and_leading_th() -> None:
    t = build_table([
        _row("구분", "당기", thead=True),
        _row("", "금액", th=True),
        _row("매출액", "1,234"),
        _row("비용", "100", th=False),
    ])
    assert t is not None
    assert t.header == [["구분", "당기"], ["", "금액"]]
    recs = t.records("s0003", ["u001"])
    assert recs[0] == {"rec": "table", "section_id": "s0003", "n_rows": 2, "n_cols": 2, "header_rows": 2,
                       "caption_units": ["u001"]}
    assert [r["h"] for r in recs if r["rec"] == "header"] == ["h01", "h02"]
    rows = [r for r in recs if r["rec"] == "row"]
    assert [r["r"] for r in rows] == ["r001", "r002"]
    assert rows[0]["label"] == "매출액"
    assert rows[0]["cells"] == [{"c": "c01", "raw": "매출액", "value": None}, {"c": "c02", "raw": "1,234", "value": "1234"}]


def test_th_row_after_body_is_body() -> None:
    t = build_table([_row("a", "1"), _row("소계", "2", th=True)])
    assert t.header == [] and len(t.rows) == 2


def test_no_header() -> None:
    t = build_table([_row("a", "1")])
    assert t.records("s0001", [])[0]["header_rows"] == 0


def test_vertical_merge_spans() -> None:
    t = build_table([
        _row(CellIn("구분", th=True), CellIn("값", th=True)),
        _row(CellIn("제품", rowspan=3), CellIn("10")),
        _row(CellIn("20")),
        _row(CellIn("30")),
    ])
    assert t.rows == [["제품", "10"], ["제품", "20"], ["제품", "30"]]
    assert t.spans == [[], [{"c": "c01", "from": "r001"}], [{"c": "c01", "from": "r001"}]]


def test_vertical_merge_from_header() -> None:
    t = build_table([
        _row(CellIn("구분", rowspan=2, th=True), CellIn("당기", th=True)),
        _row(CellIn("10")),
    ])
    # 둘째 행은 td가 있어 본문이다. 첫 칸은 머리행에서 내려온 값이다.
    assert t.header == [["구분", "당기"]]
    assert t.rows == [["구분", "10"]]
    assert t.spans == [[{"c": "c01", "from": "h01"}]]


def test_horizontal_merge_filled_without_spans() -> None:
    t = build_table([_row(CellIn("상품"), CellIn("50", colspan=2)), _row("a", "1", "2")])
    assert t.rows == [["상품", "50", "50"], ["a", "1", "2"]]
    assert t.spans == [[], []]


def test_not_rectangular() -> None:
    assert build_table([_row("가", "1", "2"), _row("나", "3")]) is None
    assert build_table([_row(CellIn("x", rowspan=3)), _row("y")]) is None  # 병합이 표 밖으로
    assert build_table([]) is None
    assert build_table([RowIn([])]) is None


def test_overlapping_spans_rejected() -> None:
    assert build_table([
        _row(CellIn("a", rowspan=2), CellIn("b"), CellIn("c")),
        _row(CellIn("d", colspan=3)),
    ]) is None


def test_row_lines_and_whitespace() -> None:
    t = build_table([_row(" 매출\n액 ", "1,234")])
    assert t.row_lines() == ["매출 액\t1,234"]


def test_bad_span_attribute_values_treated_as_one() -> None:
    t = build_table([_row(CellIn("a", rowspan=0, colspan=-3), CellIn("b"))])
    assert t.rows == [["a", "b"]]


def test_too_many_columns_is_none() -> None:
    assert build_table([_row(*range(100))]) is None


def test_thead_row_anywhere_is_header() -> None:
    t = build_table([_row("a", "1"), _row("k", "v", th=True, thead=True), _row("b", "2")])
    assert t.header == [["k", "v"]] and t.rows == [["a", "1"], ["b", "2"]]


def test_header_ids_with_late_thead_and_span() -> None:
    t = build_table([
        _row(CellIn("구분", th=True), CellIn("값", th=True)),
        _row(CellIn("x", rowspan=2), CellIn("1")),
        _row(CellIn("2")),
    ])
    assert t.spans == [[], [{"c": "c01", "from": "r001"}]]


def test_huge_colspan_stops_early() -> None:
    import time
    start = time.monotonic()
    assert build_table([RowIn([CellIn("x", colspan=1000)])] * 5000) is None
    assert time.monotonic() - start < 1.0


def test_out_of_range_span_rejects_table() -> None:
    assert build_table([_row(CellIn("a", colspan=1000)), _row("b")]) is None
    assert build_table([_row(CellIn("a", colspan=100000)), _row("b")]) is None
