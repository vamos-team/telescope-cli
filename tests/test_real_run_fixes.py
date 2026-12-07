"""실제 실행에서 드러난 결함의 고침: 종류를 모르는 이름의 식별자 찾기, 종류 정하기, 문서 0건에서의 부재.

가짜 OpenDART만 쓴다. 회사 이름은 지어낸 것이다.
"""

from __future__ import annotations

import json

import pytest

from telescope_cli import jsonl
from telescope_cli.actions import registry, source
from telescope_cli.connectors import base as cbase
from telescope_cli.ledger import store as ls
from telescope_cli.ledger.schema import Ctx
from telescope_cli.loop import permissions
from telescope_cli.notes import resolve
from telescope_cli.notes import store as notes_store
from telescope_cli.ops import notes as notes_ops
from telescope_cli.ops import session
from telescope_cli.ops.claims import verify_all
from telescope_cli.workspace import create_workspace
from tests.dartfake import DART_KEY, FakeDart, dart, install  # noqa: F401 - 고정 장치
from tests.loopenv import loop_env
from tests.t06env import log_search, make_env, node, t06_config


def _other(env, name="가나전자") -> str:
    return resolve.ensure(env.ws, name, "other", None, "public")


def _old_noop_line(ws, eid: str) -> str:
    """예전 코드가 남긴 줄: 종류가 other라 장치가 아무 것도 하지 않았다(`args.type` 없음)."""
    return registry.log_call(ws, {
        "action": "lookup", "purpose": None, "signature": "00000000", "args": {"entity": eid, "connector": "dart"},
        "hits": [], "results": [], "read": None, "follow": None, "external": False, "query_label": "public",
        "approved": "n/a", "corpus_rev": "0-e3b0c442", "ok": True, "error": None, "seconds": 0.0, "node_id": None,
        "run_id": "r-0001", "step_id": None})


# ---------------------------------------------------------------- 1. 종류를 모르는 이름도 찾는다


def test_connector_lookup_other_and_company_only(dart):
    c = cbase.by_name("dart")
    assert [x.value for x in c.lookup("가나전자", "other")][:1] == ["00000101"]
    assert c.lookup("가나전자", "company", offline=True)
    for t in ("person", "org", "business", "market"):
        assert c.lookup("가나전자", t) == []


# ---------------------------------------------------------------- 2. 확정하면 other → company


def test_code_confirm_sets_type_company(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _other(env)
    r = source.lookup_entity(env.ws, eid, level="collect", mode="external")
    assert r["status"] == "confirmed"
    e = notes_store.get_entity(env.ws, eid)
    assert e["type"] == "company" and e["codes"]["corp_code"] == "00000101" and e["entity_id"] == eid
    call = [c for c in jsonl.read(env.ws.calls_file) if c["action"] == "lookup"][-1]
    assert call["args"]["type"] == "other"


def test_approve_pick_sets_type_company(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _other(env, "마바산업")
    r = source.lookup_entity(env.ws, eid, level="collect", mode="external")
    assert r["status"] == "pending" and notes_store.get_entity(env.ws, eid)["type"] == "other"
    session.approve(env.ws, r["req_id"], pick=1)
    assert notes_store.get_entity(env.ws, eid)["type"] == "company"


def test_notes_code_pick_sets_type_company(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _other(env, "사아물류")
    assert source.lookup_entity(env.ws, eid, level="collect", mode="external")["status"] == "candidates"
    notes_ops.code(env.ws, eid, pick=1)
    e = notes_store.get_entity(env.ws, eid)
    assert e["type"] == "company" and e["codes"]["corp_code"] == "00000301"


def test_user_set_code_keeps_type(tmp_path, dart):
    """후보에 없는 값을 사용자가 적은 것은 종류를 정하지 않는다."""
    env = loop_env(tmp_path)
    eid = _other(env, "자차기획")
    source.set_code(env.ws, eid, "corp_code", "00000999", "public")
    assert notes_store.get_entity(env.ws, eid)["type"] == "other"


def test_update_entity_type_only_from_other_once(tmp_path):
    env = make_env(tmp_path)
    eid = _other(env, "타파상사")
    assert notes_store.update_entity(env.ws, eid, type="company")["type"] == "company"
    with pytest.raises(ValueError, match="other일 때만"):
        notes_store.update_entity(env.ws, eid, type="org")
    assert notes_store.update_entity(env.ws, eid, type="company")["type"] == "company"   # 같은 값은 바꾸는 것이 아니다
    with pytest.raises(ValueError):
        notes_store.update_entity(env.ws, eid, type="none-such")
    for field, value in (("name", "다른이름"), ("label", "internal")):
        with pytest.raises(ValueError, match="고칠 수 없는"):
            notes_store.update_entity(env.ws, eid, **{field: value})
    # 처음부터 종류가 있는 개체는 바꾸지 못한다
    with pytest.raises(ValueError, match="other일 때만"):
        notes_store.update_entity(env.ws, env.ent_a, type="org")


# ---------------------------------------------------------------- 3. 같은 이름이 여럿이면 묻는다(종목 코드 있는 것이 앞)


def test_same_name_many_asks_with_listed_first(tmp_path):
    env = make_env(tmp_path)
    eid = _other(env, "하거나건설")
    k = _old_noop_line(env.ws, eid)
    cands = [cbase.CodeCandidate("corp_code", "00000701", "하거나건설"),
             cbase.CodeCandidate("corp_code", "00000702", "하거나건설", {"stock_code": "900702"}),
             cbase.CodeCandidate("corp_code", "00000703", "(주)하거나건설")]
    r = source.apply_candidates(env.ws, eid, cands, k)
    assert r["status"] == "pending"
    e = notes_store.get_entity(env.ws, eid)
    assert e["codes"] == {} and e["type"] == "other"
    listed = permissions.fold(env.ws)[r["req_id"]]["detail"]["candidates"]
    assert [c["value"] for c in listed] == ["00000702", "00000701", "00000703"]


def test_single_exact_listed_confirms(tmp_path):
    env = make_env(tmp_path)
    eid = _other(env, "하거나건설")
    k = _old_noop_line(env.ws, eid)
    cands = [cbase.CodeCandidate("corp_code", "00000702", "하거나건설", {"stock_code": "900702"}),
             cbase.CodeCandidate("corp_code", "00000704", "하거나건설홀딩스")]
    assert source.apply_candidates(env.ws, eid, cands, k)["status"] == "confirmed"
    e = notes_store.get_entity(env.ws, eid)
    assert e["codes"] == {"corp_code": "00000702", "stock_code": "900702"} and e["type"] == "company"


# ---------------------------------------------------------------- 4. 아무 것도 하지 않은 조회는 세지 않는다


def test_old_noop_lookup_line_not_counted(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = _other(env)
    _old_noop_line(env.ws, eid)
    assert not source.looked_up(env.ws, eid)                 # 옛 줄만 있으면 다시 조회한다
    assert source.lookup_entity(env.ws, eid, level="collect", mode="external")["status"] == "confirmed"
    assert source.looked_up(env.ws, eid)


def test_new_lookup_without_match_counts(tmp_path, dart):
    """이제는 실제로 찾아본 것이므로 결과가 없어도 조회한 것이다(실행마다 되풀이하지 않는다)."""
    env = loop_env(tmp_path)
    eid = _other(env, "카타파하")
    source.lookup_entity(env.ws, eid, level="collect", mode="external")       # 목록을 받는다(external)
    eid2 = _other(env, "거너더러")
    r = source.lookup_entity(env.ws, eid2, level="ask", mode="external")      # 캐시에서 찾는다(external 아님)
    assert r["status"] == "candidates" and len(r["call_ids"]) == 1
    assert source.looked_up(env.ws, eid2)


def test_old_noop_line_counts_for_company(tmp_path):
    """종류가 company인 개체의 결과 0건 줄은 실제 조회다."""
    env = make_env(tmp_path)
    _old_noop_line(env.ws, env.ent_a)
    assert source.looked_up(env.ws, env.ent_a)


def test_old_line_that_did_something_counts(tmp_path):
    """옛 줄이라도 실패했거나 밖으로 나갔으면 아무 것도 하지 않은 조회가 아니다."""
    env = make_env(tmp_path)
    for i, change in enumerate(({"ok": False, "error": "전송 실패"}, {"external": True})):
        eid = _other(env, f"고노도로{i}")
        k = _old_noop_line(env.ws, eid)
        rows = [json.loads(x) for x in env.ws.calls_file.read_text(encoding="utf-8").splitlines() if x.strip()]
        for row in rows:
            if row["call_id"] == k:
                row.update(change)
        env.ws.calls_file.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")
        assert source.looked_up(env.ws, eid)


def test_unsupported_type_leaves_no_call(tmp_path, dart):
    env = loop_env(tmp_path)
    eid = resolve.ensure(env.ws, "나다라", "person", None, "public")
    r = source.lookup_entity(env.ws, eid, level="collect", mode="external")
    assert r["status"] == "none" and r["call_ids"] == [] and dart.requests == []
    assert not source.looked_up(env.ws, eid)


# ---------------------------------------------------------------- 5. 문서 0건에서는 부재를 적지 않는다


def _absence_req(k1: str, k2: str) -> dict:
    return {"kind": "absence", "type": "not_found", "calls": [k1, k2], "structural_basis": None, "subject": None,
            "item": "매출", "period": None}


def test_absence_rejected_on_empty_corpus(tmp_path):
    cfg = t06_config()
    ws = create_workspace(tmp_path / "empty", as_of="2026-12-05", model="api-a", internal_model="local-a", config=cfg)
    env = type("E", (), {"ws": ws})()
    n = node(env, "가나전자의 매출은 얼마인가")
    k1 = log_search(env, n.node_id, [], query="매출")
    k2 = log_search(env, n.node_id, [], query="가나전자 매출액 규모")
    assert jsonl.read(ws.calls_file)[-1]["corpus_rev"].startswith("0-")
    r = ls.append(ws, _absence_req(k1, k2), Ctx(node_id=n.node_id))
    assert not r.ok and r.reason == "min_search_unmet"
    assert "문서가 없는 워크스페이스에서는 부재를 적지 않는다" in r.detail
    assert not jsonl.read(ws.claims_file)


def test_verify_flags_absence_from_empty_corpus(tmp_path):
    """이미 적힌 부재도 근거 탐색이 문서 0건에서 돈 것이면 tele verify가 같은 검사로 잡는다."""
    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가")
    k1 = log_search(env, n.node_id, [], query="매출")
    k2 = log_search(env, n.node_id, [], query="매출액 규모")
    r = ls.append(env.ws, _absence_req(k1, k2), Ctx(node_id=n.node_id))
    assert r.ok, r
    line = next(x for x in verify_all(env.ws)["lines"] if x["claim_id"] == r.claim_id)
    assert line["ok"], line
    # 문서 0건일 때 적힌 것처럼 탐색 기록과 주장의 corpus_rev를 바꾼다
    for path in (env.ws.calls_file, env.ws.claims_file):
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        for row in rows:
            if row.get("call_id") in (k1, k2) or row.get("claim_id") == r.claim_id:
                row["corpus_rev"] = "0-e3b0c442"
        path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")
    line = next(x for x in verify_all(env.ws)["lines"] if x["claim_id"] == r.claim_id)
    assert not line["ok"] and any("문서가 없는 워크스페이스" in p for p in line["problems"]), line
