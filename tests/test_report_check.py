from telescope_cli.report.check import check_step_text, check_text, to_real
from telescope_cli.steps.bundle import Handles


def _handles() -> Handles:
    h = Handles()
    h.issue("C", "c000030")
    h.issue("E", "e000001")
    return h


def test_placeholders_pass_and_convert() -> None:
    h = _handles()
    text = "{E1}의 연간 매출은 {C1.value} 수준으로 본다."
    assert check_text(text, h) is None
    assert to_real(text, h) == "{e000001}의 연간 매출은 {c000030.value} 수준으로 본다."


def test_digit_outside_placeholder_is_bad_text() -> None:
    assert check_text("매출은 1,200억원이다", _handles()) == "bad_text"
    assert check_text("{C1.period}에 3배가 된다", _handles()) == "bad_text"


def test_unknown_handle_and_bad_field() -> None:
    h = _handles()
    assert check_text("{C9.value}로 본다", h) == "bad_handle"
    assert check_text("{E1.value}로 본다", h) == "bad_text"
    assert check_text("{C1.secret}로 본다", h) == "bad_text"


def test_proper_noun_must_be_allowed() -> None:
    h = _handles()
    assert check_text("B사와의 거래가 늘 것으로 본다", h) == "bad_text"
    assert check_text("B사와의 거래가 늘 것으로 본다", h, ["주요 매출처는 B사다"]) is None
    extra = {"claims": {"C1": {"quote": "주요 매출처는 B사다", "item": "매출처"}}, "names": []}
    assert check_step_text("B사와의 거래가 {C1.value} 수준이다", h, extra) is None
    assert check_step_text("Q사와의 거래가 {C1.value} 수준이다", h, extra) == "bad_text"
