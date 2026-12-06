from __future__ import annotations

import pytest

from telescope_cli.ingest.normalize import NORM_VERSION, join_paragraphs, normalize, normalize_inline, split_units


def _units(text: str) -> list[str]:
    return [text[s:e] for s, e in split_units(text)]


def test_norm_version() -> None:
    assert NORM_VERSION == 1


def test_normalize_whitespace_only_no_second_unescape() -> None:
    # 문자 참조는 파서가 한 번 푼다. 정규화는 다시 풀지 않는다.
    assert normalize_inline("  R&amp;D \t 비용\n  &#44032;  ") == "R&amp;D 비용 &#44032;"
    assert normalize_inline("Banking&regulation &not x") == "Banking&regulation &not x"
    assert normalize("첫 문단\n\n   \n 둘째   문단 ") == "첫 문단\n둘째 문단"
    assert join_paragraphs(["", " a ", "b\nc"]) == "a\nb c"


def test_numbers_dot_not_split() -> None:
    t = "증가율은 1.5%다. 기준은 2026.09 말이다."
    assert _units(t) == ["증가율은 1.5%다.", "기준은 2026.09 말이다."]


@pytest.mark.parametrize("marker", ["가.", "1.", "12.", "II.", "(1.", "a."])
def test_list_markers_not_split(marker: str) -> None:
    t = f"{marker} 사업의 개요\n다음 줄."
    assert _units(t) == [f"{marker} 사업의 개요", "다음 줄."]


def test_marker_mid_unit() -> None:
    # 단위 중간의 목록 번호는 자르지 않는다
    assert _units("1. 개요 2. 범위") == ["1. 개요 2. 범위"]
    assert _units("가. 매출 나. 비용") == ["가. 매출 나. 비용"]
    # 한 글자 낱말로 끝나는 문장은 자른다
    assert _units("하는 것. 다음 문장.") == ["하는 것.", "다음 문장."]
    assert _units("A, B 등. 그 밖") == ["A, B 등.", "그 밖"]


def test_paragraph_without_terminal() -> None:
    assert _units("마침 부호 없는 문단\n둘째 문단") == ["마침 부호 없는 문단", "둘째 문단"]


def test_terminals_and_closers() -> None:
    assert _units('그는 "끝났다." 라고 했다! 정말? 네.') == ['그는 "끝났다."', "라고 했다!", "정말?", "네."]
    assert _units("(괄호 문장이다.) 다음.") == ["(괄호 문장이다.)", "다음."]
    assert _units("끝...  다음") == ["끝...", "다음"]


def test_deterministic_and_clean() -> None:
    t = "가. 개요\n A사는 부품을 만든다.  매출은 1,200억원이다!\n\n1. 목록 ?  끝"
    a, b = split_units(t), split_units(t)
    assert a == b
    prev_end = 0
    covered = set()
    for s, e in a:
        assert s >= prev_end and e > s
        piece = t[s:e]
        assert piece == piece.strip() and not piece[0].isspace() and not piece[-1].isspace()
        covered.update(range(s, e))
        prev_end = e
    assert {i for i, ch in enumerate(t) if not ch.isspace()} <= covered


def test_empty() -> None:
    assert split_units("") == []
    assert split_units("   \n  ") == []


def test_spaced_dates_not_split() -> None:
    assert _units("보고기간 종료일은 2026. 12. 31. 이다. 다음 문장.") == ["보고기간 종료일은 2026. 12. 31. 이다.", "다음 문장."]
    assert _units("매출은 2026년이다. 3분기는 늘었다.") == ["매출은 2026년이다.", "3분기는 늘었다."]
