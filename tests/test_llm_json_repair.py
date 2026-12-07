from __future__ import annotations

from telescope_cli.llm.json_repair import extract_json


def test_plain_and_fenced() -> None:
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('```json\n{"a": [1, 2]}\n```') == {"a": [1, 2]}
    assert extract_json('```\n{"a": "x"}\n```') == {"a": "x"}


def test_surrounding_prose() -> None:
    text = '다음이 답이다.\n{"option": "O2", "reason": "괄호 } 를 글 안에"}\n이상이다.'
    assert extract_json(text) == {"option": "O2", "reason": "괄호 } 를 글 안에"}


def test_first_balanced_object_wins() -> None:
    assert extract_json('{"a": 1} 그리고 {"b": 2}') == {"a": 1}
    assert extract_json('잘못된 {가 있다. {"ok": true}') == {"ok": True}


def test_trailing_commas() -> None:
    assert extract_json('{"a": [1, 2,], "b": {"c": 3,},}') == {"a": [1, 2], "b": {"c": 3}}
    assert extract_json('{"s": "끝에 쉼표, ]"}') == {"s": "끝에 쉼표, ]"}     # 문자열 안은 그대로


def test_unclosed_brackets() -> None:
    assert extract_json('{"a": [1, 2') == {"a": [1, 2]}
    assert extract_json('```json\n{"picks": [{"units": ["L1"]},') == {"picks": [{"units": ["L1"]}]}
    assert extract_json('{"a": {"b": 1') == {"a": {"b": 1}}


def test_unfixable_is_none() -> None:
    assert extract_json("") is None
    assert extract_json(None) is None
    assert extract_json("JSON이 없다") is None
    assert extract_json('{"a": "닫히지 않은 문자열') is None
    assert extract_json('{"a":') is None                 # 값을 지어내지 않는다
    assert extract_json("[1, 2, 3]") is None             # 객체가 아니다
    assert extract_json('{"a": 1]') is None


def test_backticks_inside_string_values_are_kept() -> None:
    assert extract_json('{"text": "see ```abc here"}') == {"text": "see ```abc here"}
    assert extract_json('```json\n{"a": 1}') == {"a": 1}                    # 닫히지 않은 울타리
