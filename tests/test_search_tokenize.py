from telescope_cli.search import tokenize
from telescope_cli.search.tokenize import nouns, proper_nouns, tokens


def test_nouns_order_and_merge() -> None:
    text = "A사의 주요 매출처는 B사다. 매출 증가율은 3.5%다."
    got = nouns(text)
    assert got[:4] == ["A사", "주요", "매출처", "B사"]
    assert "증가율" in got
    assert all(len(n) >= 2 for n in got)
    assert len(got) == len(set(got))


def test_tokens_cut_from_source() -> None:
    text = "거래처 ZQXNAME와의 계약 금액"
    for t in tokens(text):
        assert text[t.start:t.end] == t.form


def test_proper_nouns() -> None:
    assert proper_nouns("A사는 B사에 부품을 판다. 매출은 1,200이다.") == ["A사", "B사"]


def test_loaded_once() -> None:
    nouns("매출")
    first = tokenize._KIWI
    nouns("매출 구조")
    assert tokenize._KIWI is first and first is not None
    assert nouns("") == [] and nouns("   ") == []
