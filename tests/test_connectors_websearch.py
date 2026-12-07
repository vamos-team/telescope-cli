"""U9 검색 연결: 웹 검색 공급자(가짜 전송만), 설정 검사, 선택지, 표시와 승인, tele fetch --kind search, DART 공시 유형.

네트워크와 실제 키를 쓰지 않는다. 자료는 모두 지어낸 것이다.
"""

from __future__ import annotations

import json

import httpx
import pytest

from telescope_cli import jsonl
from telescope_cli.actions import registry
from telescope_cli.config import ConfigError, parse_config
from telescope_cli.connectors import ConnectorError
from telescope_cli.connectors import base as cbase
from telescope_cli.connectors.dart import filing_topics
from telescope_cli.loop import policy
from telescope_cli.ops import material
from tests.dartfake import DART_KEY, FakeDart, install
from tests.t06env import node as mk_node
from tests.loopenv import loop_env

ID_ENV, SECRET_ENV = "TELE_TEST_NAVER_ID", "TELE_TEST_NAVER_SECRET"
FAKE_ID, FAKE_SECRET = "naver-FAKE-id-0001", "naver-FAKE-secret-0002"
WEB_CONF = f'[connectors.web]\nsearch = "naver"\nid_env = "{ID_ENV}"\nsecret_env = "{SECRET_ENV}"\n'

NEWS = {"items": [
    {"title": "<b>가상회사</b>, 새 공급 계약 &quot;체결&quot;", "originallink": "https://news.example.test/n1",
     "link": "https://n.example.test/r/1", "description": "-", "pubDate": "Mon, 30 Nov 2026 09:00:00 +0900"},
    {"title": "가상회사 미래 기사", "originallink": "https://news.example.test/n2", "link": "",
     "description": "-", "pubDate": "Tue, 08 Dec 2026 09:00:00 +0900"},      # 기준 시점 뒤 → 버린다
]}
WEBKR = {"items": [{"title": "가상회사 소개", "link": "https://files.example.test/about", "description": "-"},
                   {"title": "같은 주소", "link": "https://news.example.test/n1", "description": "-"}]}


class FakeNaver:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        body = NEWS if req.url.path.endswith("news.json") else WEBKR
        return httpx.Response(200, content=json.dumps(body, ensure_ascii=False).encode())


@pytest.fixture
def naver(monkeypatch: pytest.MonkeyPatch, config_path):
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(WEB_CONF, encoding="utf-8")
    monkeypatch.setenv(ID_ENV, FAKE_ID)
    monkeypatch.setenv(SECRET_ENV, FAKE_SECRET)
    fake = FakeNaver()
    monkeypatch.setattr(cbase.by_name("web"), "transport", httpx.MockTransport(fake))
    return fake


def test_config_validates_search_keys() -> None:
    c = parse_config({"connectors": {"web": {"search": "naver", "id_env": ID_ENV, "secret_env": SECRET_ENV}}})
    assert {ID_ENV, SECRET_ENV} <= set(c.key_env_names())
    with pytest.raises(ConfigError, match="id_env"):
        parse_config({"connectors": {"web": {"search": "naver", "id_env": "abc-secret-value"}}})
    with pytest.raises(ConfigError, match="search"):
        parse_config({"connectors": {"web": {"search": "naver search!"}}})


def test_find_strips_titles_drops_after_as_of_and_sends_keys_in_headers(naver) -> None:
    conn = cbase.by_name("web")
    assert conn.can_find(None, None) and not conn.can_find(None, {"sources": ["dart"]})
    out = conn.find(cbase.FindQuery(queries=("가상회사 공급 계약",), as_of="2026-12-05"))
    assert [(c.ref, c.title, c.published_date) for c in out] == [
        ("https://news.example.test/n1", '가상회사, 새 공급 계약 "체결"', "2026-11-30"),
        ("https://files.example.test/about", "가상회사 소개", None)]
    assert out[0].kind == "url" and out[0].params["publisher"] == "news.example.test"
    r = naver.requests[0]
    assert r.headers["X-Naver-Client-Id"] == FAKE_ID and r.url.params["query"] == "가상회사 공급 계약"
    assert FAKE_SECRET not in str(r.url)


def test_missing_env_vars_give_korean_error_and_no_request(naver, monkeypatch) -> None:
    monkeypatch.delenv(SECRET_ENV)
    with pytest.raises(ConnectorError, match=f"환경 변수 {SECRET_ENV}"):
        cbase.by_name("web").find(cbase.FindQuery(queries=("가상회사",)))
    assert naver.requests == []


def test_policy_offers_web_search_and_internal_query_waits(tmp_path, naver) -> None:
    env = loop_env(tmp_path)
    n = mk_node(env, "가상회사의 공급 계약 상대방은 누구인가")
    opts = [o for o in policy.options(env.ws, n, "collect") if o.action == "find_source"]
    assert [o.args["connector"] for o in opts] == ["web", "web"]
    assert opts[0].args["entity"] is None and len(opts[0].args["queries"]) == 1 and opts[1].blanks == ("queries",)
    # internal 검색어는 collect에서도 원문을 보이는 승인 대기로 간다
    secret = mk_node(env, "ZQXWEBCANARY 공급 계약", label="internal")
    args = {"connector": "web", "entity": None, "period": None, "queries": ["ZQXWEBCANARY 공급 계약"],
            "purpose": "find"}
    ar = registry.execute(env.ws, secret, "find_source", args, "collect",
                          registry.ActionCtx(level="collect", run_id="r-0001", mode="external", query_label="internal"))
    assert ar.pending["kind"] == "external_query" and "ZQXWEBCANARY" in ar.pending["detail"]["query"]
    assert naver.requests == []
    # public 검색어는 collect에서 나가고, 결과는 받기 선택지(낸 곳을 보인다)가 된다
    ar = registry.execute(env.ws, n, "find_source", {**args, "queries": ["가상회사 공급 계약"]}, "collect",
                          registry.ActionCtx(level="collect", run_id="r-0001", mode="external", query_label="public"))
    call = ar.call
    assert call["ok"] and call["external"] and call["query_label"] == "public" and len(call["results"]) == 2
    registry.log_call(env.ws, call)
    fetch = [o for o in policy.options(env.ws, n, "collect") if o.action == "fetch"]
    assert fetch and "news.example.test" in fetch[0].desc


def test_tele_fetch_kind_search(tmp_path, naver) -> None:
    env = loop_env(tmp_path)
    out = material.fetch(env.ws, "가상회사 공급 계약", kind="search")
    assert len(out["candidates"]) == 2 and any("https://news.example.test/n1" in x for x in out["lines"])
    call = jsonl.read(env.ws.calls_file)[-1]
    assert call["action"] == "find_source" and call["approved"] == "user" and call["external"]
    env.ws.save_settings(env.ws.settings.model_copy(update={"mode": "local"}))
    with pytest.raises(ConnectorError, match="local"):
        material.fetch(env.ws, "가상회사", kind="search")


def test_not_configured_search_kind_fails_cleanly(tmp_path) -> None:
    env = loop_env(tmp_path)
    with pytest.raises(ConnectorError, match="설정되지 않았다"):
        material.fetch(env.ws, "가상회사", kind="search")


def test_dart_topic_picks_filing_type(monkeypatch) -> None:
    assert filing_topics(["공급", "계약"]) == (("I",), ("공급계약", "판매"))
    assert filing_topics(["분기"]) == ((), ())
    rows = [{"corp_code": "00000101", "corp_name": "가나전자", "report_nm": "단일판매ㆍ공급계약체결",
             "rcept_no": "20261001000011", "rcept_dt": "20261001"},
            {"corp_code": "00000101", "corp_name": "가나전자", "report_nm": "분기보고서 (2026.09)",
             "rcept_no": "20261114000123", "rcept_dt": "20261114"}]
    fake = install(monkeypatch, FakeDart(list_rows=rows))
    monkeypatch.setenv("TELE_DART_KEY", DART_KEY)
    out = cbase.by_name("dart").find(cbase.FindQuery(codes=(("corp_code", "00000101"),), queries=("공급계약",),
                                                     as_of="2026-12-05"))
    assert [c.ref for c in out] == ["20261001000011"]
    assert fake.params()[0]["pblntf_ty"] == "I" and "공급계약" not in fake.text()


# ---------------------------------------------------------------- 검토에서 나온 결함의 회귀 시험


def _found(env, node_id: str, query: str, query_label: str, title: str, ref: str) -> None:
    registry.log_call(env.ws, {
        "action": "find_source", "purpose": "find", "signature": "s" + ref[-6:],
        "args": {"connector": "web", "entity": None, "period": None, "queries": [query], "purpose": "find"},
        "hits": [], "results": [{"connector": "web", "kind": "url", "ref": ref, "title": title,
                                 "published_date": "2026-11-30", "params": {"publisher": "news.example.test"}}],
        "external": True, "query_label": query_label, "approved": "user", "ok": True, "error": None,
        "node_id": node_id, "run_id": "r-0001"})


def test_fetch_option_from_internal_query_is_internal_and_masked(tmp_path, naver) -> None:
    """internal 검색어로 찾은 후보의 제목(검색어를 되풀이한다)은 public 줄로 외부 choose에 실리지 않는다."""
    from telescope_cli.steps import choose
    env = loop_env(tmp_path)
    n = mk_node(env, "가상회사의 공급 계약 상대방은 누구인가")
    _found(env, n.node_id, "ZQXCANARY 인수", "internal", "ZQXCANARY 인수 검토 보도", "https://news.example.test/c1")
    _found(env, n.node_id, "가상회사 공급", "public", "가상회사 공급 기사", "https://news.example.test/p1")
    opts = policy.options(env.ws, n, "collect")
    fetch = {o.args["ref"]: o for o in opts if o.action == "fetch"}
    assert fetch["https://news.example.test/c1"].label == "internal"
    assert fetch["https://news.example.test/c1"].target_label == "internal"
    assert fetch["https://news.example.test/p1"].label == "public"
    view = choose.build(env.ws, n, opts).masked_view()
    assert "ZQXCANARY" not in view.text() and "가상회사 공급 기사" in view.text()


def test_web_search_is_not_once_per_workspace(tmp_path, naver) -> None:
    """검색어로 찾는 장치는 (개체, 연결 장치, 기간)의 한 번 규칙에 들지 않는다. 반복은 마디의 서명이 거른다."""
    from telescope_cli.loop import bounds
    env = loop_env(tmp_path)
    a = mk_node(env, "가상회사의 공급 계약 상대방은 누구인가")
    _found(env, a.node_id, "관련 거래 관계 가상회사", "public", "기사", "https://news.example.test/x1")
    b = mk_node(env, "가상회사의 매출액은 얼마인가")
    done = bounds.found_sources(env.ws)
    web = [o for o in policy.options(env.ws, b, "collect") if o.action == "find_source"]
    assert web and all(bounds.cut_option(o, set(), done) is None for o in web)
    # 식별자로 찾는 장치는 그대로 한 번이다
    key = ("e1", "dart", "2026")
    assert bounds.cut_option(policy.Option("find_source", {"entity": "e1", "connector": "dart", "period": "2026"}),
                             set(), {key}) == "already_propagated"


def test_missing_search_keys_hide_web_options_and_are_reported(tmp_path, naver, monkeypatch) -> None:
    from telescope_cli.ops import session
    env = loop_env(tmp_path)
    n = mk_node(env, "가상회사의 공급 계약 상대방은 누구인가")
    monkeypatch.delenv(SECRET_ENV)
    assert not cbase.by_name("web").can_find(None, None)
    assert not [o for o in policy.options(env.ws, n, "collect") if o.action == "find_source"]
    lines = session.connector_check(env.ws)
    assert any(f"export {SECRET_ENV}=<키>" in x and "web" in x for x in lines)
    assert not any(FAKE_ID in x or FAKE_SECRET in x for x in lines)
