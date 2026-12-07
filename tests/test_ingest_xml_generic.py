from __future__ import annotations

import pytest

from telescope_cli.ingest import IngestError, xml_generic
from tests.conftest import fixture_bytes


def _secs(name: str):
    return {s.path: s for s in xml_generic.parse(fixture_bytes(name)).sections}


def _unit_texts(sec) -> list[str]:
    return [sec.text[s:e] for s, e in sec.units]


def test_nested_sections_order_parent_level() -> None:
    doc = xml_generic.parse(fixture_bytes("generic_basic.xml"))
    got = [(s.section_id, s.path, s.level, s.parent) for s in doc.sections]
    assert got == [
        ("s0001", "report", 1, None),
        ("s0002", "report/section[1]", 2, "s0001"),
        ("s0003", "report/section[2]", 2, "s0001"),
        ("s0004", "report/section[2]/item[1]", 3, "s0003"),
        ("s0005", "report/section[2]/item[2]", 3, "s0003"),
    ]


def test_titles() -> None:
    s = _secs("generic_basic.xml")
    assert s["report"].title == "가상 보고서"
    assert s["report/section[1]"].title == "사업의 개요"
    assert s["report/section[2]/item[1]"].title == "세부 항목"   # name도 제목이다
    assert s["report/section[2]"].title is None                  # 첫 자식이 제목 요소가 아니다
    assert s["report/section[2]/item[2]"].title is None


def test_inline_element_joined() -> None:
    s = _secs("generic_basic.xml")["report/section[1]"]
    assert "A사의 주요 고객은 B사다." in _unit_texts(s)


def test_child_text_not_in_parent() -> None:
    s = _secs("generic_basic.xml")
    assert s["report/section[2]"].text == ""
    assert "세부 항목" not in s["report"].text and "1,200" not in s["report"].text
    assert s["report"].text == "가상 보고서"


def test_paragraph_breaks_and_units() -> None:
    s = _secs("generic_basic.xml")["report/section[1]"]
    assert s.text.split("\n")[1] == "가. 사업의 개요"
    assert _unit_texts(s)[-1] == "마침 부호가 없는 문단"
    assert "기준일은 2026.09.30이다." in _unit_texts(s)


def test_numbers_attached_to_units() -> None:
    s = _secs("generic_basic.xml")["report/section[2]/item[2]"]
    nums = s.numbers[1]
    assert [(n["n"], n["raw"], n["value"]) for n in nums] == [("n1", "(1,234)", "-1234"), ("n2", "△56", "-56")]
    for n in nums:
        assert s.text[n["start"]:n["end"]] == n["raw"]


def test_sibling_index_and_namespace() -> None:
    data = (
        '<r:doc xmlns:r="urn:x"><r:part><r:p>하나</r:p><r:p>둘</r:p></r:part>'
        '<r:part><r:p>셋</r:p><r:q>넷</r:q></r:part><other><x>a</x></other></r:doc>'
    ).encode()
    paths = [s.path for s in xml_generic.parse(data).sections]
    assert paths == ["doc", "doc/part[1]", "doc/part[2]", "doc/other"]


def test_comments_and_pis_dropped() -> None:
    data = "<d><!-- 주석 --><?pi x?><p>본문<!-- 안 주석 -->이다.</p></d>".encode()
    assert xml_generic.parse(data).sections[0].text == "본문이다."


def test_table_section_and_caption_units() -> None:
    s = _secs("generic_table.xml")
    t = s["report/section/table"]
    assert t.kind == "table" and t.parent == "s0002" and t.table is not None
    assert _unit_texts(t) == ["(단위: 백만원)", "주1) 당기는 2026년 3분기다."]
    lines = t.text.split("\n")
    assert lines[:2] == ["(단위: 백만원)", "주1) 당기는 2026년 3분기다."]
    assert lines[2:] == ["매출액\t1,234\t1,100\t134", "영업이익\t(45)\t30\t△75", "당기순이익\t12.5\t-\t"]
    assert "구분" not in t.text  # 머리행은 행 줄에 넣지 않는다
    assert "1,234" not in s["report/section"].text


def test_table_tags_case_insensitive() -> None:
    data = b"<D><TABLE><TR><TH>a</TH></TR><TR><TD>1</TD></TR></TABLE></D>"
    t = xml_generic.parse(data).sections[1]
    assert t.kind == "table" and t.table.header == [["a"]] and t.table.rows == [["1"]]


def test_ragged_table_is_text() -> None:
    s = _secs("generic_table_ragged.xml")["doc/table"]
    assert s.kind == "text" and s.table is None and s.table_fallback
    assert _unit_texts(s) == ["칸 수가 다른 표", "가 1 2", "나 3"]


def test_broken_xml_has_line() -> None:
    with pytest.raises(IngestError) as e:
        xml_generic.parse(fixture_bytes("generic_broken.xml"))
    assert "7번째 줄" in str(e.value)
    with pytest.raises(IngestError):
        xml_generic.parse(b"")


def test_entities_not_resolved() -> None:
    doc = xml_generic.parse(fixture_bytes("generic_entity.xml"))
    text = doc.text
    assert "localhost" not in text and "내부개체글자" not in text
    assert "앞 글자 뒤 글자." in text


def test_deterministic() -> None:
    a = xml_generic.parse(fixture_bytes("generic_basic.xml"))
    b = xml_generic.parse(fixture_bytes("generic_basic.xml"))
    assert [(s.text, s.units) for s in a.sections] == [(s.text, s.units) for s in b.sections]


def _parse(x: str):
    return [(s.path, s.title, s.kind, s.text) for s in xml_generic.parse(x.encode()).sections]


def test_loose_text_next_to_section_stays_in_parent() -> None:
    assert _parse("<doc>서문<chap><title>1장</title><para>a</para><para>b</para></chap>맺음말</doc>") == [
        ("doc", None, "text", "서문\n맺음말"),
        ("doc/chap", "1장", "text", "1장\na\nb"),
    ]


def test_table_inside_inline_element_is_a_table() -> None:
    secs = _parse("<doc><sec>앞<span><table><tr><td>1</td></tr></table></span></sec></doc>")
    assert ("doc/sec", None, "text", "앞") in secs
    assert any(kind == "table" for _, _, kind, _ in secs)


def test_title_with_tail_is_own_paragraph() -> None:
    secs = _parse("<doc><sec><title>제목</title>본문 시작<sub><p>하위</p><p>둘</p></sub></sec></doc>")
    assert ("doc/sec", "제목", "text", "제목\n본문 시작") in secs


def test_empty_element_separates_numbers() -> None:
    secs = xml_generic.parse("<doc><p>매출 2025<br/>2026</p></doc>".encode()).sections
    assert secs[0].text == "매출 2025 2026"
    assert [n["value"] for n in secs[0].numbers[0]] == ["2025", "2026"]


def test_references_decoded_once() -> None:
    text = xml_generic.parse("<d><p>A&amp;lt;B &amp;amp; Banking&amp;regulation <![CDATA[a &amp; b &copy]]></p></d>".encode()).sections[0].text
    assert text == "A&lt;B &amp; Banking&regulation a &amp; b &copy"
    cells = xml_generic.parse("<d><table><tr><td>A&amp;lt;B</td></tr></table></d>".encode()).sections[1].table.rows
    assert cells == [["A&lt;B"]]


def test_title_with_entity_reference_keeps_tail() -> None:
    data = b"<!DOCTYPE doc [<!ENTITY e 'EEE'>]><doc><sec><title>A&e;B</title><p>x</p></sec></doc>"
    sec = xml_generic.parse(data).sections[1]
    assert sec.title == "AB" and sec.text.startswith("AB")


def test_nested_inline_tags_join() -> None:
    assert _parse("<doc><p>매출은 <b><i>1,234</i></b>억원이다.</p><p>둘째 문단.</p></doc>") == [
        ("doc", None, "text", "매출은 1,234억원이다.\n둘째 문단."),
    ]


def test_title_followed_by_text_is_section() -> None:
    assert _parse("<doc><sec><title>개요</title>본문이 바로 붙는다.</sec></doc>") == [
        ("doc", None, "text", ""),
        ("doc/sec", "개요", "text", "개요\n본문이 바로 붙는다."),
    ]
    assert ("r/section", "주요 매출처", "text", "주요 매출처\nA사 비중 12%") in _parse(
        "<r><section><title>주요 <em>매출처</em></title>A사 비중 12%</section></r>")


def test_breaking_element_separated_on_both_sides() -> None:
    assert _parse("<r><p>당기 <div>1,200</div>300 원</p></r>") == [("r", None, "text", "당기 1,200 300 원")]
    cells = xml_generic.parse("<r><table><tr><td>합계<p>1,200</p>300</td></tr></table></r>".encode()).sections[1]
    assert cells.table.rows == [["합계 1,200 300"]]


def test_pure_wrapper_is_section() -> None:
    assert _parse("<doc><x><y>a</y></x></doc>") == [("doc", None, "text", ""), ("doc/x", None, "text", "a")]


def test_deep_documents_parse_in_linear_time() -> None:
    import time
    times = []
    for depth in (20, 200):
        x = "<s>" * depth + "".join(f"<q><p>문장 {i}.</p><p>둘 {i}.</p></q>" for i in range(500)) + "</s>" * depth
        start = time.monotonic()
        xml_generic.parse(x.encode())
        times.append(time.monotonic() - start)
    assert times[1] < max(1.0, times[0] * 3)
