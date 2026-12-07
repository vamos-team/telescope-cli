"""T08 DART 연결 장치: 가짜 전송과 지어낸 고정 자료만 쓴다."""

from __future__ import annotations

import httpx
import pytest

from telescope_cli.connectors import base as cbase
from telescope_cli.connectors.base import ConnectorError, FindQuery
from telescope_cli.connectors.dart import DartConnector, assurance_of, period_of, reprt_code
from tests.dartfake import DART_KEY, KEY_ENV, FakeDart, dart, install  # noqa: F401 - 고정 장치

CODES = (("corp_code", "00000101"),)


def _conn() -> DartConnector:
    return cbase.by_name("dart")


def test_only_protocol_functions_are_public():
    public = {n for n in vars(DartConnector) if not n.startswith("_")}
    assert public <= {"name", "transport", "can_find", "find", "accepts", "fetch", "lookup", "lookup_types", "missing_keys", "core"}


def test_report_table_and_period():
    assert assurance_of("사업보고서 (2025.12)") == "audited"
    assert assurance_of("[기재정정]반기보고서 (2026.06)") == "reviewed"
    assert assurance_of("주요사항보고서(자기주식취득결정)") == "none"
    assert assurance_of("어떤 새 서식") == "unknown"
    assert period_of("분기보고서 (2026.09)") == "2026Q3"
    assert period_of("반기보고서 (2026.06)") == "2026H1"
    assert period_of("사업보고서 (2025.12)") == "2025"
    assert reprt_code("2026Q3") == ("2026", "11014")


def test_can_find_needs_code_and_scope():
    c = _conn()
    assert not c.can_find({"codes": {}}, {"sources": []})
    assert c.can_find({"codes": {"corp_code": "00000101"}}, {"sources": []})
    assert not c.can_find({"codes": {"corp_code": "00000101"}}, {"sources": ["local"]})


def test_find_pages_clips_as_of_and_keeps_queries_local(monkeypatch):
    fake = install(monkeypatch, FakeDart(page_size=2))
    out = _conn().find(FindQuery(codes=CODES, period_from="2025", period_to="2027", queries=("ZQXSECRET", "분기"),
                                 as_of="2026-12-05"))
    assert len(fake.requests) == 2                                   # 쪽 나눔을 끝까지
    p = fake.params()[0]
    assert p["end_de"] == "20261205" and p["bgn_de"] == "20250101"   # 끝 날짜는 as_of에서 자른다
    assert "ZQXSECRET" not in fake_text(fake) and "분기" not in fake_text(fake)
    # 검색어는 받은 목록을 거르는 데만 쓴다
    assert [c.ref for c in out if c.kind == "filing"] == ["20261114000123"]
    assert [c.kind for c in out] == ["filing", "financials"]


def test_find_all_rows_and_financial_candidates(dart):
    out = _conn().find(FindQuery(codes=CODES, as_of="2026-12-05"))
    kinds = [(c.kind, c.ref) for c in out]
    assert ("financials", "20260315000456") in kinds and ("filing", "20261020000045") in kinds
    assert not any(k == "financials" and r == "20261020000045" for k, r in kinds)
    f = next(c for c in out if c.kind == "filing")
    assert f.published_date == "2026-11-14" and f.params["period"] == "2026Q3" and f.params["loaded"] is False


def _row(name: str, rcept_no: str) -> dict:
    return {"corp_code": "00000101", "corp_name": "가나전자", "report_nm": name,
            "rcept_no": rcept_no, "rcept_dt": rcept_no[:8]}


def test_find_period_scope_reaches_later_filings(monkeypatch):
    rows = [_row("분기보고서 (2026.09)", "20261114000123"), _row("반기보고서 (2026.06)", "20260814000077"),
            _row("사업보고서 (2025.12)", "20260315000456"), _row("주요사항보고서(자기주식취득결정)", "20260801000001")]
    fake = install(monkeypatch, FakeDart(list_rows=rows))
    out = _conn().find(FindQuery(codes=CODES, period_from="2026Q3", period_to="2026Q3", as_of="2026-12-05"))
    p = fake.params()[0]
    assert p["bgn_de"] == "20260701" and p["end_de"] == "20261205"   # 접수일 창은 기간 끝을 넘어 as_of까지
    assert [c.ref for c in out if c.kind == "filing"] == ["20261114000123", "20260801000001"]
    out = _conn().find(FindQuery(codes=CODES, period_from="2025", period_to="2025", as_of="2026-12-05"))
    assert [c.ref for c in out if c.kind == "filing"] == ["20260315000456"]


def test_find_follows_all_pages_before_filtering(monkeypatch):
    rows = [_row("임원ㆍ주요주주특정증권등소유상황보고서", f"20260{1 + i // 28:01d}{1 + i % 28:02d}{i:06d}")
            for i in range(150)]
    rows.append(_row("사업보고서 (2025.12)", "20260315999999"))
    data = {"status": "000", "list": rows}
    fake = FakeDart(page_size=100)
    import json as _json
    orig = fake.__call__

    def call(req):
        if req.url.path.endswith("list.json"):
            n = int(dict(req.url.params).get("page_no", 1))
            fake.requests.append(req)
            body = {**data, "page_no": n, "total_page": 2, "list": rows[(n - 1) * 100:n * 100]}
            return httpx.Response(200, content=_json.dumps(body, ensure_ascii=False).encode())
        return orig(req)
    monkeypatch.setattr(_conn(), "transport", httpx.MockTransport(call))
    monkeypatch.setenv(KEY_ENV, DART_KEY)
    out = _conn().find(FindQuery(codes=CODES, queries=("사업보고서",), as_of="2026-12-05"))
    assert len(fake.requests) == 2
    assert [c.ref for c in out if c.kind == "filing"] == ["20260315999999"]


def test_find_empty_and_error(monkeypatch):
    install(monkeypatch, FakeDart(list_name="list_empty.json"))
    assert _conn().find(FindQuery(codes=CODES, as_of="2026-12-05")) == []
    install(monkeypatch, FakeDart(list_name="list_error.json"))
    with pytest.raises(ConnectorError, match="020"):
        _conn().find(FindQuery(codes=CODES, as_of="2026-12-05"))


def test_no_key_no_request(monkeypatch):
    fake = install(monkeypatch, FakeDart())
    monkeypatch.delenv(KEY_ENV)
    with pytest.raises(ConnectorError, match=KEY_ENV):
        _conn().find(FindQuery(codes=CODES, as_of="2026-12-05"))
    assert fake.requests == []


def test_transport_error_redacts_key(monkeypatch):
    def boom(req):
        raise httpx.ConnectError(f"refused {req.url}", request=req)
    install(monkeypatch, FakeDart(fail=boom))
    with pytest.raises(ConnectorError) as e:
        _conn().find(FindQuery(codes=CODES, as_of="2026-12-05"))
    assert DART_KEY not in str(e.value) and "***" in str(e.value)


def test_accepts():
    c = _conn()
    assert c.accepts("20261114000123").kind == "filing"
    assert c.accepts("20261114000123", "financials").kind == "financials"
    assert c.accepts("2026111400012") is None
    assert c.accepts("./some.xml") is None


def test_fetch_filing_two_documents(dart):
    cand = cbase.Candidate("dart", "filing", "20261114000123", "분기보고서 (2026.09)", "2026-11-14",
                           {"entity": "가나전자", "entity_code": "00000101", "period": "2026Q3"})
    out = _conn().fetch(cand)
    assert len(out) == 2 and {f.ref for f in out} == {"20261114000123"}
    main, att = out
    assert main.attrs["author_role"] == "party" and main.attrs["assurance"] == "reviewed" and main.attrs["primary"] is True
    assert att.attrs["author_role"] == "auditor" and att.attrs["assurance"] == "reviewed"
    assert main.label == "public" and main.fmt == "xml_dart"


def test_fetch_broken_zip_and_xml(monkeypatch):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("20261114000123.xml", b"<DOCUMENT><P>ok</P></DOCUMENT>")
        zf.writestr("20261114000123_1.xml", b"<DOCUMENT><P>broken")
    bad_xml = buf.getvalue()
    install(monkeypatch, FakeDart(fail=lambda r: httpx.Response(200, content=b"PK\x03\x04garbage")))
    with pytest.raises(ConnectorError):
        _conn().fetch(cbase.Candidate("dart", "filing", "20261114000123"))
    # 실제 공시 원문은 형식이 어긋난 곳이 있다. 닫히지 않은 태그와 짝 없는 &는 읽을 수 있는 만큼 읽는다
    install(monkeypatch, FakeDart(fail=lambda r: httpx.Response(200, content=bad_xml)))
    assert len(_conn().fetch(cbase.Candidate("dart", "filing", "20261114000123"))) == 2


def test_dart_xml_with_bare_ampersand_is_read():
    from telescope_cli.ingest import xml_dart
    doc = xml_dart.parse("<DOCUMENT><TITLE>가</TITLE><P>연구 & 개발 비용은 10이다.</P></DOCUMENT>".encode())
    assert doc.sections


def test_fetch_financials(dart):
    cand = cbase.Candidate("dart", "financials", "20261114000123", None, None,
                           {"entity_code": "00000101", "period": "2026Q3"})
    out = _conn().fetch(cand)
    assert [f.attrs["basis"] for f in out] == ["consolidated", "separate"]
    assert all(f.fmt == "xml_generic" and f.ext == "json" and f.parse_data for f in out)
    assert out[0].attrs["assurance"] == "reviewed" and out[0].period == "2026Q3"
    assert b"<caption>" in out[0].parse_data and "제12기 3분기".encode() in out[0].parse_data
    with pytest.raises(ConnectorError, match="원문을 먼저"):
        _conn().fetch(cbase.Candidate("dart", "financials", "20261114000123"))


def test_lookup_cache_and_no_name_sent(dart):
    c = _conn()
    assert c.lookup("가나전자", "company", offline=True) is None          # 캐시 없음
    out = c.lookup("가나전자", "company")
    assert out[0].value == "00000101" and out[0].extra == {"stock_code": "900101"}
    assert "00000102" in {x.value for x in out}                          # 포함 관계도 후보
    assert "가나" not in fake_text(dart) and len(dart.requests) == 1
    assert c.lookup("가나전자", "company", offline=True)                   # 이제 캐시가 있다
    assert len(dart.requests) == 1
    assert c.lookup("가나전자", "person") == []


def fake_text(fake: FakeDart) -> str:
    from urllib.parse import unquote
    return unquote(fake.text())
