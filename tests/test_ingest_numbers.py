from __future__ import annotations

import pytest

from telescope_cli.ingest.numbers import find_numbers, parse_number


@pytest.mark.parametrize(
    "raw,value",
    [
        ("1,234", "1234"),
        ("(1,234)", "-1234"),
        ("(45)", "-45"),
        ("△1,234", "-1234"),
        ("△ 56", "-56"),
        ("▲7", "-7"),
        ("-1,234", "-1234"),
        ("−3", "-3"),
        ("12.50", "12.5"),
        ("0.003", "0.003"),
        ("12.5%", "12.5"),
        ("1,200억", "1200"),     # 단위 낱말을 곱하지 않는다
        ("3백만원", "3"),
        ("+5", "5"),
        ("+1,234", "1234"),
    ],
)
def test_parse_number(raw: str, value: str | None) -> None:
    assert parse_number(raw) == value


@pytest.mark.parametrize("raw", ["-", "", "  ", "—", "해당 없음", "제5기", "(12", "12)", "-(1)", "+-3", "+", None])
def test_not_a_number(raw) -> None:
    assert parse_number(raw) is None


def test_find_numbers_positions_and_ids() -> None:
    text = "매출은 1,200억원, 손실은 (1,234)이고 증감은 △56이다."
    nums = find_numbers(text, offset=100)
    assert [n["n"] for n in nums] == ["n1", "n2", "n3"]
    assert [(n["raw"], n["value"]) for n in nums] == [("1,200", "1200"), ("(1,234)", "-1234"), ("△56", "-56")]
    for n in nums:
        assert text[n["start"] - 100:n["end"] - 100] == n["raw"]


def test_find_numbers_dates_and_years_are_tokens() -> None:
    nums = find_numbers("2026-11-14에 2026년 3분기 실적을 냈다.")
    assert [n["value"] for n in nums] == ["2026", "11", "14", "2026", "3"]


def test_find_numbers_list_marker_parens_not_negative() -> None:
    nums = find_numbers("(1) 첫째, 주3) 참고")
    assert [n["value"] for n in nums] == ["1", "3"]


def test_find_numbers_unit_word_not_multiplied() -> None:
    assert find_numbers("1.5조원")[0]["value"] == "1.5"


def test_find_numbers_plus_sign() -> None:
    nums = find_numbers("증가 +5%, A+3, 매출1,200")
    assert [(n["raw"], n["value"]) for n in nums] == [("+5", "5"), ("3", "3"), ("1,200", "1200")]


def test_sign_and_paren_conflict() -> None:
    assert parse_number("+(1,234)") is None
    assert parse_number("-(1,234)") is None
    nums = find_numbers("증감 +(1,234)")
    assert all(n["value"] != "-1234" for n in nums)
