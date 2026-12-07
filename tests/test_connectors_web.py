"""T11 웹 연결 장치: 사본, 넘겨 가기, 거부, 발행일, 규약, 권한과 표시. 가짜 전송과 가짜 이름 풀이만 쓴다."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

import httpx
import pytest

from telescope_cli import jsonl, runlog
from telescope_cli.actions import registry
from telescope_cli.connectors import ConnectorError
from telescope_cli.connectors import base as cbase
from telescope_cli.connectors import web as webmod
from telescope_cli.ledger import store as ledger
from telescope_cli.loop import machine, permissions, policy
from telescope_cli.notes import resolve
from telescope_cli.notes import store as notes_store
from telescope_cli.ops import material, session
from tests import pdfmake
from tests.fakes import OutOfList, Repeater, SchemaBreaker, Silent
from tests.loopenv import Brain, io_for, loop_env
from tests.t06env import node as mk_node
from tests.t06env import set_limit

FIX = Path(__file__).parent / "fixtures" / "web"
SRC = Path(__file__).parent.parent / "src" / "telescope_cli"
PUBLIC_IP = "9.9.9.9"
HOSTS = {"news.example.test": PUBLIC_IP, "files.example.test": PUBLIC_IP, "intra.example.test": "10.0.0.5",
         "home.example.test": "127.0.0.1", "link.example.test": "169.254.1.1"}


class FakeWeb:
    def __init__(self) -> None:
        self.routes: dict[str, httpx.Response | Exception] = {}
        self.requests: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        r = self.routes.get(str(req.url))
        if isinstance(r, Exception):
            raise r
        return r if r is not None else httpx.Response(404)

    def html(self, url: str, body: bytes, ctype: str = "text/html; charset=utf-8") -> None:
        self.routes[url] = httpx.Response(200, headers={"content-type": ctype}, content=body)


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> FakeWeb:
    fake = FakeWeb()
    conn = cbase.by_name("web")
    monkeypatch.setattr(conn, "transport", httpx.MockTransport(fake))

    def resolver(host: str) -> list[str]:
        if host not in HOSTS:
            raise ConnectorError(f"주소의 호스트를 풀지 못했다: {host}")
        return [HOSTS[host]]

    monkeypatch.setattr(conn, "resolver", resolver)
    monkeypatch.setattr(webmod, "_now", lambda: dt.datetime(2026, 11, 30, 1, 2, 3, tzinfo=dt.timezone.utc))
    return fake


ARTICLE = (FIX / "article_a.html").read_bytes()
NO_DATE = (FIX / "ragged_table.html").read_bytes()


def _no_files(ws) -> bool:
    raw = list(ws.raw_dir.glob("*")) if ws.raw_dir.exists() else []
    return ws.doc_ids() == [] and raw == []


# ---------------------------------------------------------------- 받기


def test_copy_bytes_sha_and_meta(ws, web) -> None:
    web.html("https://news.example.test/a", ARTICLE)
    out = material.fetch(ws, "https://news.example.test/a")
    [d] = out["docs"]
    meta = json.loads(ws.meta_file(d["doc_id"]).read_text())
    raw = ws.raw_path(d["doc_id"], "html").read_bytes()
    assert raw == ARTICLE and meta["sha256"] == hashlib.sha256(ARTICLE).hexdigest()
    assert (meta["connector"], meta["format"], meta["label"]) == ("web", "html", "public")
    assert meta["url"] == meta["ref"] == "https://news.example.test/a"
    assert meta["fetched_at"] == "2026-11-30T01:02:03.000000Z" and meta["title"] == "가상 기업 동향 노트"
    assert meta["attrs"] == {"author_role": "unknown", "primary": "unknown", "assurance": "unknown",
                             "basis": "unknown", "amends": None}
    call = jsonl.read(ws.calls_file)[-1]
    assert call["external"] and call["ok"] and call["approved"] == "user"
    assert any("문서 안의 발행일 표기" in line for line in out["lines"])
    # 같은 사본을 두 번 받아도 문서가 늘지 않는다
    again = material.fetch(ws, "https://news.example.test/a")
    assert again["docs"][0]["duplicate"] and len(ws.doc_ids()) == 1


def test_redirects_followed_up_to_limit(ws, web) -> None:
    web.routes["http://news.example.test/old"] = httpx.Response(301, headers={"location": "/r1"})
    web.routes["http://news.example.test/r1"] = httpx.Response(302, headers={"location": "https://files.example.test/doc"})
    web.routes["https://files.example.test/doc"] = httpx.Response(
        200, headers={"content-type": "application/pdf"}, content=(Path(__file__).parent / "fixtures/pdf/text_layer.pdf").read_bytes())
    out = material.fetch(ws, "http://news.example.test/old")
    meta = json.loads(ws.meta_file(out["docs"][0]["doc_id"]).read_text())
    assert (meta["ref"], meta["url"], meta["format"]) == ("http://news.example.test/old", "https://files.example.test/doc", "pdf")
    assert meta["published_date"] == "2026-01-05"   # PDF 문서 정보의 작성일
    for i in range(6):
        web.routes[f"https://news.example.test/loop{i}"] = httpx.Response(302, headers={"location": f"/loop{i + 1}"})
    with pytest.raises(ConnectorError, match="넘겨 가기"):
        material.fetch(ws, "https://news.example.test/loop0")


@pytest.mark.parametrize("url", ["https://intra.example.test/x", "http://127.0.0.1/x", "https://home.example.test/",
                                 "https://link.example.test/", "http://[::1]/x", "http://192.168.0.9/"])
def test_private_addresses_rejected_before_connecting(ws, web, url) -> None:
    web.html(url, ARTICLE)
    with pytest.raises(ConnectorError, match="공인 주소"):
        material.fetch(ws, url)
    assert web.requests == [] and _no_files(ws)
    call = jsonl.read(ws.calls_file)[-1]
    assert call["external"] is True and call["ok"] is False


def test_redirect_to_private_rejected(ws, web) -> None:
    web.routes["https://news.example.test/go"] = httpx.Response(302, headers={"location": "http://intra.example.test/doc"})
    web.html("http://intra.example.test/doc", ARTICLE)
    with pytest.raises(ConnectorError, match="공인 주소"):
        material.fetch(ws, "https://news.example.test/go")
    assert [str(r.url) for r in web.requests] == ["https://news.example.test/go"] and _no_files(ws)


def test_type_size_transport_failures_leave_no_files(ws, web, monkeypatch) -> None:
    web.routes["https://news.example.test/j"] = httpx.Response(200, headers={"content-type": "application/json"},
                                                               content=b"{}")
    with pytest.raises(ConnectorError, match="응답 종류"):
        material.fetch(ws, "https://news.example.test/j")
    monkeypatch.setattr(webmod, "MAX_BYTES", 100)
    web.html("https://news.example.test/big", ARTICLE)
    with pytest.raises(ConnectorError, match="크기 상한"):
        material.fetch(ws, "https://news.example.test/big")
    web.routes["https://news.example.test/down"] = httpx.ConnectError("refused")
    with pytest.raises(ConnectorError, match="전송 실패"):
        material.fetch(ws, "https://news.example.test/down")
    assert _no_files(ws)
    calls = jsonl.read(ws.calls_file)
    assert len(calls) == 3 and all(c["external"] and not c["ok"] for c in calls)


def test_only_http_and_https() -> None:
    conn = cbase.by_name("web")
    assert conn.accepts("ftp://news.example.test/a") is None and conn.accepts("file:///etc/x") is None
    assert conn.accepts("https://news.example.test/a").kind == "url"
    assert conn.accepts("https://news.example.test/a", kind="filing") is None


# ---------------------------------------------------------------- 발행일


def test_publish_date_three_ways_and_after_as_of(ws, web) -> None:
    web.html("https://news.example.test/a", ARTICLE)
    web.html("https://news.example.test/b", NO_DATE)
    web.html("https://news.example.test/c", NO_DATE + b" ")
    a = material.fetch(ws, "https://news.example.test/a", date="2026-09-30")
    assert json.loads(ws.meta_file(a["docs"][0]["doc_id"]).read_text())["published_date"] == "2026-09-30"
    assert any("--date에서" in line for line in a["lines"])
    b = material.fetch(ws, "https://news.example.test/b")
    mb = json.loads(ws.meta_file(b["docs"][0]["doc_id"]).read_text())
    assert mb["published_date"] == "2026-11-30" and mb["after_as_of"] is False
    assert any("받은 날짜에서" in line for line in b["lines"])
    # 받은 날짜가 기준 시점보다 뒤면 그 위치의 사실은 after_as_of로 탈락한다
    ws.save_settings(ws.settings.model_copy(update={"as_of": "2026-11-29"}))
    c = material.fetch(ws, "https://news.example.test/c")
    doc = c["docs"][0]["doc_id"]
    assert json.loads(ws.meta_file(doc).read_text())["after_as_of"] is True
    r = ledger.append(ws, {"kind": "fact", "loc": f"{doc}#s0002.u001", "speaker": "third_party", "nature": "report"})
    assert r.reason == "after_as_of"


def test_ask_url_sets_trigger_doc(tmp_path, web) -> None:
    env = loop_env(tmp_path)
    web.html("https://news.example.test/a", ARTICLE)
    llms = {"api-a": Brain(alias="api-a", external=True, children=[]),
            "local-a": Brain(alias="local-a", external=False, children=[])}
    out = session.ask(env.ws, "이 글의 매출 위치는 어디인가", url="https://news.example.test/a",
                      config=env.config, make_llm=lambda a: llms[a])
    from telescope_cli.agenda import store as agenda_store
    root = agenda_store.get(env.ws, out["root"])
    meta = json.loads(env.ws.meta_file(root.trigger.doc_id).read_text())
    assert root.trigger.type == "document" and meta["connector"] == "web"
    # 받기가 실패하면 실행을 열지 않는다
    runs = len(list(env.ws.runs_dir.glob("*.jsonl")))
    with pytest.raises(ConnectorError):
        session.ask(env.ws, "실패", url="https://intra.example.test/x", config=env.config, make_llm=lambda a: llms[a])
    assert len(list(env.ws.runs_dir.glob("*.jsonl"))) == runs


def test_report_shows_url_and_fetched_at(ws, web) -> None:
    from telescope_cli.report import render
    web.html("https://news.example.test/a", ARTICLE)
    doc = material.fetch(ws, "https://news.example.test/a")["docs"][0]["doc_id"]
    r = ledger.append(ws, {"kind": "fact", "loc": f"{doc}#s0002.u001", "speaker": "third_party", "nature": "report"})
    assert r.ok
    report = {"nodes": [{"node_id": "a0001", "kind": "locate", "status": "answered", "question": "q", "depth": 0}],
              "sentences": [{"node_id": "a0001", "text": "t", "claims": [r.claim["claim_id"]], "tag": "fact",
                             "by": "model", "template": "t"}],
              "evidence": [{"claim_id": r.claim["claim_id"], "kind": "fact", "quote": r.claim["quote"],
                            "loc": r.claim["loc"], "published_date": "2026-10-02",
                            "url": "https://news.example.test/a", "fetched_at": "2026-11-30T01:02:03.000000Z"}]}
    text = render.to_terminal(report)
    assert "주소: https://news.example.test/a (받은 시각 2026-11-30T01:02:03.000000Z)" in text
    assert "전기보다 늘었다" not in text      # 인용 범위 밖의 사본 글은 내지 않는다


# ---------------------------------------------------------------- 규약


def test_web_cannot_find_so_no_find_source_option(tmp_path, web) -> None:
    env = loop_env(tmp_path)
    conn = cbase.by_name("web")
    assert conn.can_find({"codes": {"x": "1"}}, None) is False and conn.find(cbase.FindQuery()) == []
    eid = resolve.ensure(env.ws, "가상회사", "company", None, "public")
    n = mk_node(env, "가상회사의 자료", target={"entities": [eid]})
    opts = policy.options(env.ws, n, "auto")
    assert not any(o.action == "find_source" and o.args.get("connector") == "web" for o in opts)


def test_no_url_or_connector_branches_outside_connectors_and_ingest() -> None:
    bad = []
    for p in SRC.rglob("*.py"):
        if "connectors" in p.parts or "ingest" in p.parts:
            continue
        text = p.read_text(encoding="utf-8")
        if re.search(r"""startswith\(\s*["']https?""", text) or re.search(r"""["']https?://["']""", text):
            bad.append(f"{p.name}:http")
        for nm in ("web", "html", "pdf"):
            if re.search(rf"""==\s*["']{nm}["']|["']{nm}["']\s*==|in\s*\(["']{nm}["']""", text):
                bad.append(f"{p.name}:{nm}")
    assert bad == []


# ---------------------------------------------------------------- 권한과 표시(루프가 낸 웹 후보)


class _UrlFinder(cbase.Connector):
    """`find`가 주소 후보를 내는 가짜 연결 장치. 받기는 웹 연결 장치에 맡긴다."""
    name = "zzurl"

    def can_find(self, entity, scope):
        return "zz" in ((entity or {}).get("codes") or {})

    def find(self, query):
        return [cbase.Candidate("web", "url", "https://news.example.test/a", "가상 기사", None, {}),
                cbase.Candidate("web", "url", "https://news.example.test/b", "가상 기사 2", None, {})]

    def accepts(self, ref, kind=None):
        return None

    def fetch(self, candidate):
        raise ConnectorError("받지 않는다")


@pytest.fixture
def finder():
    cbase.register(_UrlFinder())
    yield
    cbase.unregister("zzurl")


def _brains(prefer):
    return {"api-a": Brain(alias="api-a", external=True, children=[], prefer=prefer),
            "local-a": Brain(alias="local-a", external=False, children=[], prefer=prefer)}


def _setup(tmp_path, level, **limits):
    env = loop_env(tmp_path)
    s = env.ws.settings
    env.ws.save_settings(s.model_copy(update={"permission": level,
                                              "bounds": s.bounds.model_copy(update={"enabled": False})}))
    if limits:
        set_limit(env.ws, **limits)
    eid = resolve.ensure(env.ws, "가상회사", "company", None, "public")
    notes_store.add_code(env.ws, eid, "zz", "1", "public")
    return env, eid


def _start(env, llms, eid):
    from telescope_cli import labels
    from telescope_cli.agenda import store as agenda_store
    out = machine.start(env.ws, io_for(env, llms), text="가상회사의 기사를 찾는다",
                        label=labels.for_input(env.ws.settings.mode), yes=False)
    agenda_store.update(env.ws, out["root"], target={"entities": [eid]})
    return out


def test_loop_web_fetch_waits_in_ask_then_runs_after_approval(tmp_path, web, finder) -> None:
    env, eid = _setup(tmp_path, "ask")
    web.html("https://news.example.test/a", ARTICLE)
    llms = _brains(("fetch", "find_source", "propose_close"))
    out = _start(env, llms, eid)
    # find_source는 승인 대기다. 승인한 뒤 루프가 낸 받기도 대기로 간다
    for _ in range(3):
        machine.resume(env.ws, io_for(env, llms))
        waiting = [p for p in permissions.waiting(env.ws) if p["node_id"] == out["root"]]
        if any(p["kind"] == "fetch" for p in waiting):
            break
        assert web.requests == []
        for p in waiting:
            session.approve(env.ws, p["req_id"])
    [req] = [p for p in permissions.waiting(env.ws) if p["kind"] == "fetch"]
    assert req["detail"]["connector"] == "web" and web.requests == []
    session.approve(env.ws, req["req_id"])
    machine.resume(env.ws, io_for(env, llms))
    assert [str(r.url) for r in web.requests][:1] == [req["detail"]["ref"]]
    done = permissions.fold(env.ws)[req["req_id"]]
    call = next(c for c in jsonl.read(env.ws.calls_file) if c["call_id"] == done["call_id"])
    assert call["action"] == "fetch" and call["external"] and call["approved"] == "user"
    assert any(m["connector"] == "web" for m in material.docs(env.ws)["docs"])


def test_internal_query_waits_even_in_collect(tmp_path, finder) -> None:
    env, eid = _setup(tmp_path, "collect")
    n = mk_node(env, "ZQXWEBCANARY 검토", label="internal", target={"entities": [eid]})
    qs, ql = policy.base_queries(env.ws, n)
    args = {"connector": "zzurl", "entity": eid, "period": None, "queries": qs, "purpose": "find"}
    ar = registry.execute(env.ws, n, "find_source", args, "collect",
                          registry.ActionCtx(level="collect", run_id="r-0001", mode="external", query_label=ql))
    assert ar.pending["kind"] == "external_query" and ar.pending["label"] == "internal"
    assert "ZQXWEBCANARY" in ar.pending["detail"]["query"]


def test_web_fetch_counts_toward_max_fetch(tmp_path, web, finder) -> None:
    env, eid = _setup(tmp_path, "collect", max_fetch=1)
    web.html("https://news.example.test/a", ARTICLE)
    web.html("https://news.example.test/b", NO_DATE)
    llms = _brains(("fetch", "find_source", "propose_close"))
    _start(env, llms, eid)
    res = machine.resume(env.ws, io_for(env, llms))
    assert res["stop_reason"] == "limit_fetch"
    assert len(web.requests) == 1
    assert sum(1 for m in material.docs(env.ws)["docs"] if m["connector"] == "web") == 1


@pytest.mark.parametrize("broken", [SchemaBreaker, OutOfList, Silent,
                                    lambda **kw: Repeater({"option": "O99", "reason": "r"}, **kw)])
def test_broken_models_no_unapproved_web_access(tmp_path, web, finder, broken) -> None:
    env, eid = _setup(tmp_path, "ask")
    web.html("https://news.example.test/a", ARTICLE)
    material.fetch(env.ws, "https://news.example.test/a")       # 사용자가 직접 받은 사본
    before = len(web.requests)
    _start(env, _brains(("propose_close",)), eid)
    llms = {"api-a": broken(alias="api-a", external=True), "local-a": broken(alias="local-a", external=False)}
    res = machine.resume(env.ws, io_for(env, llms))
    assert res["stop_reason"] in runlog.STOP_REASONS
    assert len(web.requests) == before
    assert all(c["approved"] == "user" for c in jsonl.read(env.ws.calls_file) if c.get("external"))
    # 장부에 든 줄은 모두 다시 확인해도 통과한다
    from telescope_cli.ops import claims as ops_claims
    assert all(line["ok"] for line in ops_claims.verify_all(env.ws)["lines"])
