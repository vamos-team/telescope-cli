"""T08 find_source, fetch, lookup: 권한, 표시, 승인 대기, 한도, 연결 장치 규약. 가짜 OpenDART와 가짜 모델만 쓴다."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from telescope_cli import jsonl, runlog
from telescope_cli.actions import registry
from telescope_cli.actions import source
from telescope_cli.agenda import store as agenda_store
from telescope_cli.connectors import base as cbase
from telescope_cli.loop import machine, permissions, policy
from telescope_cli.notes import resolve
from telescope_cli.notes import store as notes_store
from telescope_cli.ops import material, session
from tests.dartfake import DART_KEY, FakeDart, dart, install  # noqa: F401 - 고정 장치
from tests.fakes import OutOfList, Repeater, SchemaBreaker, Silent
from tests.loopenv import CANARIES, Brain, io_for, loop_env
from tests.t06env import node as mk_node
from tests.t06env import set_limit

SRC = Path(__file__).parent.parent / "src" / "telescope_cli"


def _level(ws, level: str) -> None:
    ws.save_settings(ws.settings.model_copy(update={"permission": level}))


def _company(env, name="가나전자", label="public") -> str:
    return resolve.ensure(env.ws, name, "company", None, label)


def _coded(env, label="public") -> str:
    eid = _company(env, label=label)
    notes_store.add_code(env.ws, eid, "corp_code", "00000101", "public")
    return eid


def _ctx(env, level, **kw):
    return registry.ActionCtx(level=level, run_id="r-0001", mode=kw.pop("mode", "external"), **kw)


def _find_args(eid, queries=()):
    return {"connector": "dart", "entity": eid, "period": None, "queries": list(queries), "purpose": "find"}


# ---------------------------------------------------------------- 식별자 찾기


def test_lookup_single_confirms_same_entity(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _company(env)
    n = mk_node(env, "가나전자의 매출은 얼마인가", target={"entities": [eid]}, kind="value")
    # 캐시가 없고 ask면 목록 받기를 승인 대기로
    r = source.lookup_entity(env.ws, eid, level="ask", mode="external")
    assert r["status"] == "need_list" and dart.requests == []
    r = source.lookup_entity(env.ws, eid, level="collect", mode="external")
    assert r["status"] == "confirmed"
    e = notes_store.get_entity(env.ws, eid)
    assert e["codes"] == {"corp_code": "00000101", "stock_code": "900101"} and e["code_labels"]["corp_code"] == "public"
    assert agenda_store.get(env.ws, n.node_id).target.entities == [eid]       # 번호가 그대로다
    assert all("가나" not in str(req.url) and "%EA%B0%80" not in str(req.url) for req in dart.requests)
    call = [c for c in jsonl.read(env.ws.calls_file) if c["action"] == "lookup"][-1]
    assert call["external"] and call["query_label"] == "public" and call["args"]["entity"] == eid
    # 확정 뒤에는 can_find가 참이라 find_source 선택지에 오른다
    opts = policy.options(env.ws, agenda_store.get(env.ws, n.node_id), "collect")
    assert any(o.action == "find_source" and o.args["entity"] == eid for o in opts)


def test_lookup_two_candidates_pick_and_deny(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _company(env, "마바산업")
    r = source.lookup_entity(env.ws, eid, level="collect", mode="external")
    assert r["status"] == "pending"
    req = permissions.fold(env.ws)[r["req_id"]]
    assert req["kind"] == "code" and len(req["detail"]["candidates"]) == 2
    with pytest.raises(ValueError, match="--pick"):
        session.approve(env.ws, r["req_id"])
    out = session.approve(env.ws, all_=True)
    assert r["req_id"] in out["skipped_ids"]                                  # --all은 code를 건너뛴다
    session.approve(env.ws, r["req_id"], pick=2)
    assert notes_store.get_entity(env.ws, eid)["codes"]["corp_code"] == "00000202"


def test_lookup_no_exact_keeps_candidates(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _company(env, "사아물류")
    r = source.lookup_entity(env.ws, eid, level="collect", mode="external")
    assert r["status"] == "candidates"
    e = notes_store.get_entity(env.ws, eid)
    assert e["codes"] == {} and [c["value"] for c in e["code_candidates"]] == ["00000301"]
    assert not permissions.waiting(env.ws)


def test_lookup_deny_rejects(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _company(env, "마바산업")
    r = source.lookup_entity(env.ws, eid, level="collect", mode="external")
    session.deny(env.ws, r["req_id"])
    assert {c["status"] for c in notes_store.get_entity(env.ws, eid)["code_candidates"]} == {"rejected"}


def test_notes_code_set_replaces_with_rejected(tmp_path, dart):
    from telescope_cli.ops import notes as notes_ops
    env = loop_env(tmp_path)
    eid = _coded(env)
    out = notes_ops.code(env.ws, eid, set_="corp_code=00000999")
    assert out["codes"]["corp_code"] == "00000999"
    assert {"value": "00000101", "status": "rejected"}.items() <= next(
        c for c in out["candidates"] if c["value"] == "00000101").items()


# ---------------------------------------------------------------- find_source 권한과 표시


def test_find_source_ask_waits_then_collect_runs(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _coded(env)
    n = mk_node(env, "가나전자의 공시", target={"entities": [eid]})
    ar = registry.execute(env.ws, n, "find_source", _find_args(eid), "ask", _ctx(env, "ask"))
    assert ar.pending["kind"] == "external_query" and ar.call is None and dart.requests == []
    assert ar.node_requests[0]["status"] == "hold"
    ar = registry.execute(env.ws, n, "find_source", _find_args(eid), "collect", _ctx(env, "collect"))
    assert ar.call["external"] and ar.call["approved"] == "auto" and ar.call["ok"]
    assert ar.call["results"] and dart.requests


def test_internal_args_always_wait(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _coded(env)
    notes_store.set_alias(env.ws, "ZQXALIAS2", eid, "internal")
    n = mk_node(env, "ZQXCANARYBODY 검토", label="internal", target={"entities": [eid]})
    qs, ql = policy.base_queries(env.ws, n)
    assert ql == "internal"
    for level in ("collect", "auto"):
        ar = registry.execute(env.ws, n, "find_source", _find_args(eid, qs), level,
                              _ctx(env, level, query_label=ql))
        assert ar.pending and ar.pending["label"] == "internal"
        assert "ZQXCANARYBODY" in ar.pending["detail"]["query"]               # 원문을 보인다
    assert dart.requests == []


def test_local_mode_and_toml_switch_mid_step(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _coded(env)
    n = mk_node(env, "가나전자의 공시", target={"entities": [eid]})
    ar = registry.execute(env.ws, n, "find_source", _find_args(eid), "auto", _ctx(env, "auto", mode="local"))
    assert ar.pending and ar.pending["detail"]["why"] == "local"
    # ctx.mode는 external이어도 tele.toml이 local로 바뀌었으면 나가지 않는다
    env.ws.save_settings(env.ws.settings.model_copy(update={"mode": "local"}))
    ar = registry.execute(env.ws, n, "find_source", _find_args(eid), "auto", _ctx(env, "auto", mode="external"))
    assert ar.pending and dart.requests == []


def test_approve_all_skips_internal_and_local_queries(tmp_path):
    env = loop_env(tmp_path)
    a = permissions.enqueue(env.ws, {"kind": "external_query", "label": "internal", "node_id": None,
                                     "detail": {"query": "x"}})
    b = permissions.enqueue(env.ws, {"kind": "external_query", "label": "public", "node_id": None,
                                     "detail": {"query": "y"}})
    out = session.approve(env.ws, all_=True)
    assert out["approved"] == [b] and out["skipped_ids"] == [a]
    c = permissions.enqueue(env.ws, {"kind": "external_query", "label": "public", "node_id": None,
                                     "detail": {"query": "z"}})
    env.ws.save_settings(env.ws.settings.model_copy(update={"mode": "local"}))
    out = session.approve(env.ws, all_=True)
    assert set(out["skipped_ids"]) == {a, c} and out["approved"] == []


# ---------------------------------------------------------------- 루프: 승인, 거절, 한도


def _run_env(tmp_path, level, **limits):
    env = loop_env(tmp_path)
    _level(env.ws, level)
    if limits:
        set_limit(env.ws, **limits)
    return env


def _ask_root(env, llms, eid, text="가나전자의 분기 공시를 찾는다"):
    from telescope_cli import labels
    out = machine.start(env.ws, io_for(env, llms), text=text, label=labels.for_input(env.ws.settings.mode), yes=False)
    agenda_store.update(env.ws, out["root"], target={"entities": [eid]})
    return out


def _brains(prefer):
    ext = Brain(alias="api-a", external=True, children=[], prefer=prefer)
    loc = Brain(alias="local-a", external=False, children=[], prefer=prefer)
    return {"api-a": ext, "local-a": loc}


def test_loop_ask_waits_approve_runs_deny_not_again(tmp_path, dart):
    env = _run_env(tmp_path, "ask")
    s = env.ws.settings     # 기준치 마디(T09)의 대기 없이 뿌리의 승인 흐름만 본다
    env.ws.save_settings(s.model_copy(update={"bounds": s.bounds.model_copy(update={"enabled": False})}))
    eid = _coded(env)
    llms = _brains(("find_source", "propose_close"))
    out = _ask_root(env, llms, eid)
    res = machine.resume(env.ws, io_for(env, llms))
    assert res["stop_reason"] == "waiting_user" and dart.requests == []
    # 기준치 마디(T09)의 검색어 대기도 있을 수 있다. 뿌리의 것만 본다
    [req] = [p for p in permissions.waiting(env.ws) if p["kind"] == "external_query" and p["node_id"] == out["root"]]
    root = agenda_store.get(env.ws, out["root"])
    assert (root.status, root.status_reason) == ("hold", "pending")
    session.approve(env.ws, req["req_id"])
    res = machine.resume(env.ws, io_for(env, llms))
    done = permissions.fold(env.ws)[req["req_id"]]
    assert done["status"] == "done" and done["call_id"] and dart.requests
    call = next(c for c in jsonl.read(env.ws.calls_file) if c["call_id"] == done["call_id"])
    assert call["approved"] == "user" and call["external"]
    assert res["report"] is not None


def test_loop_denied_signature_not_offered_again(tmp_path, dart):
    env = _run_env(tmp_path, "ask")
    eid = _coded(env)
    llms = _brains(("find_source", "propose_close"))
    out = _ask_root(env, llms, eid)
    machine.resume(env.ws, io_for(env, llms))
    # 기준치 마디(T09)의 검색어 대기도 있을 수 있다. 뿌리의 것만 본다
    [req] = [p for p in permissions.waiting(env.ws) if p["kind"] == "external_query" and p["node_id"] == out["root"]]
    session.deny(env.ws, req["req_id"])
    root = agenda_store.get(env.ws, out["root"])
    assert root.status == "open"
    opts = policy.options(env.ws, root, "ask")
    assert not any(o.action == "find_source" for o in opts)


def test_loop_collect_fetch_limit_still_reports(tmp_path, dart):
    env = _run_env(tmp_path, "collect", max_fetch=1)
    eid = _coded(env)
    llms = _brains(("fetch", "find_source", "propose_close"))
    _ask_root(env, llms, eid)
    res = machine.resume(env.ws, io_for(env, llms))
    assert res["stop_reason"] == "limit_fetch" and res["report"] is not None
    acts = [e for e in runlog.events(env.ws, res["run_id"], "action") if e["name"] == "fetch"]
    assert sum(e.get("fetched", 0) for e in acts) == 1
    assert any(m.get("connector") == "dart" for m in material.docs(env.ws)["docs"])


def test_loop_identify_before_review(tmp_path, dart):
    env = _run_env(tmp_path, "collect")
    eid = _company(env)
    n = mk_node(env, "가나전자의 공시", target={"entities": [eid]})
    llms = _brains(("propose_close",))
    m = machine.Machine(env.ws, io_for(env, llms), machine.open_run(env.ws, io_for(env, llms), n.node_id), n.node_id)
    m.identify()
    assert notes_store.get_entity(env.ws, eid)["codes"]["corp_code"] == "00000101"
    # 이미 찾은 개체는 다시 찾지 않는다
    before = len(dart.requests)
    m.identify()
    assert len(dart.requests) == before


@pytest.mark.parametrize("broken", [SchemaBreaker, OutOfList, Silent,
                                    lambda **kw: Repeater({"option": "O99", "reason": "r"}, **kw)])
def test_broken_choose_no_unapproved_external(tmp_path, dart, broken):
    env = _run_env(tmp_path, "ask")
    eid = _coded(env)
    good = _brains(("propose_close",))
    _ask_root(env, good, eid)
    llms = {"api-a": broken(alias="api-a", external=True), "local-a": broken(alias="local-a", external=False)}
    res = machine.resume(env.ws, io_for(env, llms))
    assert res["stop_reason"] in runlog.STOP_REASONS
    assert not [r for r in dart.requests if not r.url.path.endswith("corpCode.xml")]
    calls = [c for c in jsonl.read(env.ws.calls_file) if c.get("external")]
    assert all(c["approved"] == "user" for c in calls)


def test_masked_choose_find_source_has_no_canary(tmp_path, dart):
    """local에서 입력한 계기(internal 뿌리)에서 external로 돌아온 뒤에도 나간 인자에 표지와 계기 글이 없다."""
    env = _run_env(tmp_path, "auto")
    eid = _coded(env)
    llms = _brains(("find_source", "propose_close"))
    # 기준치 마디(T09)가 공개 검색어로 같은 대상을 먼저 찾으면 뿌리의 검색어가 나오지 않는다. 뿌리만 본다
    s = env.ws.settings
    env.ws.save_settings(s.model_copy(update={"bounds": s.bounds.model_copy(update={"enabled": False})}))
    env.ws.save_settings(env.ws.settings.model_copy(update={"mode": "local"}))
    _ask_root(env, llms, eid, text="ZQXLOCALTEXT 가나전자 내부 검토")
    env.ws.save_settings(env.ws.settings.model_copy(update={"mode": "external"}))
    machine.resume(env.ws, io_for(env, llms))
    sent = "\n".join(str(r.url) for r in dart.requests)
    assert not [c for c in [*CANARIES, "ZQXLOCALTEXT"] if c in sent]
    # 계기 글이 internal이라 코드가 채운 기준 검색어의 find_source는 auto에서도 승인 대기다
    assert any(p["kind"] == "external_query" and p["label"] == "internal" for p in permissions.waiting(env.ws))


# ---------------------------------------------------------------- 규약


class _FakeConn(cbase.Connector):
    name = "zzfake"

    def can_find(self, entity, scope):
        return "zz" in ((entity or {}).get("codes") or {})

    def find(self, query):
        return [cbase.Candidate(self.name, "filing", "zz-1", "가짜 문서", "2026-11-01", {})]

    def accepts(self, ref, kind=None):
        return cbase.Candidate(self.name, "filing", ref, "가짜 문서", "2026-11-01", {}) if ref.startswith("zz:") else None

    def fetch(self, candidate):
        data = b"<report><title>T</title><p>zz fake body.</p></report>"
        return [cbase.Fetched(data=data, ext="xml", fmt="xml_generic", title="가짜", published_date="2026-11-01",
                              label="public", attrs={"assurance": "none", "primary": False})]


def test_fake_connector_plugs_in_without_loop_changes(tmp_path):
    env = loop_env(tmp_path)
    cbase.register(_FakeConn())
    try:
        eid = _company(env, "가짜회사")
        notes_store.add_code(env.ws, eid, "zz", "1", "public")
        n = mk_node(env, "가짜회사 자료", target={"entities": [eid]})
        opts = policy.options(env.ws, n, "collect")
        assert any(o.action == "find_source" and o.args["connector"] == "zzfake" for o in opts)
        out = material.fetch(env.ws, "zz:abc")
        assert out["new"] == 1
    finally:
        cbase.unregister("zzfake")


def test_no_connector_name_branches_outside_connectors():
    names = {"dart", "web"}   # "local"은 전송 모드 이름과 겹쳐 뺀다
    bad = []
    for p in SRC.rglob("*.py"):
        if "connectors" in p.parts:
            continue
        text = p.read_text(encoding="utf-8")
        for nm in names:
            if re.search(rf"""==\s*["']{nm}["']|["']{nm}["']\s*==|in\s*\(["']{nm}["']""", text):
                bad.append(f"{p.name}:{nm}")
    assert bad == []


def test_keys_never_written(tmp_path, dart):
    env = _run_env(tmp_path, "collect")
    eid = _coded(env)
    llms = _brains(("fetch", "find_source", "propose_close"))
    _ask_root(env, llms, eid)
    machine.resume(env.ws, io_for(env, llms))
    for p in env.ws.root.rglob("*"):
        if p.is_file():
            assert DART_KEY.encode() not in p.read_bytes(), p
