from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from telescope_cli.agenda import store
from telescope_cli.cli import app
from telescope_cli.ledger import store as ledger
from telescope_cli.ledger.schema import Ctx
from telescope_cli.notes import store as notes
from telescope_cli.ops import agenda, claims, material
from tests.conftest import FIXTURES

runner = CliRunner()


def tele(ws, *args):
    return runner.invoke(app, ["--workspace", str(ws.root), *args])


def _limits(ws, **kw):
    s = ws.settings
    s.limits = s.limits.model_copy(update=kw)
    ws.save_settings(s)


def _mode(ws, mode):
    s = ws.settings
    s.mode = mode
    ws.save_settings(s)


def nid(out):
    return out["node"]["node_id"]


def status(ws, node_id):
    n = store.get(ws, node_id)
    return n.status, n.status_reason


# ---------------------------------------------------------------- add, show, 표시


def test_add_root_and_child_with_target(ws) -> None:
    r = nid(agenda.add(ws, "뿌리 질문", kind="locate"))
    c = agenda.add(ws, "가사의 매출", kind="value", parent=r, target="가사", target_type="company")
    node = store.get(ws, nid(c))
    [e] = node.target.entities
    assert notes.get_entity(ws, e)["name"] == "가사" and notes.get_entity(ws, e)["type"] == "company"
    assert store.get(ws, r).trigger.type == "question" and store.get(ws, r).trigger.text == "뿌리 질문"
    assert node.origin == "user" and node.approved and node.label == "public"
    # 같은 이름은 같은 개체로 푼다
    again = agenda.add(ws, "가사의 고객", kind="locate", parent=r, target="가사 주식회사")
    assert store.get(ws, nid(again)).target.entities == [e]
    rows = agenda.show(ws)["nodes"]
    assert [x["node_id"] for x in rows] == [r, nid(c), nid(again)] and [x["indent"] for x in rows] == [0, 1, 1]
    with pytest.raises(ValueError):
        agenda.add(ws, "q", kind="value", parent=r, target="e000099")      # 없는 개체 번호
    with pytest.raises(ValueError):
        agenda.add(ws, "q", kind="summary")
    with pytest.raises(ValueError):
        agenda.add(ws, "  ", kind="value")


def test_local_mode_labels_question_and_entity(ws) -> None:
    _mode(ws, "local")
    r = nid(agenda.add(ws, "내부 질문", kind="locate", target="내부사"))
    node = store.get(ws, r)
    assert node.label == "internal"
    assert notes.get_entity(ws, node.target.entity)["label"] == "internal"
    _mode(ws, "external")
    # 공개 모드에서 고쳐도 표시는 합쳐져 internal로 남는다
    agenda.edit(ws, r, question="고친 질문")
    assert store.get(ws, r).label == "internal" and store.get(ws, r).trigger.text == "고친 질문"
    p = nid(agenda.add(ws, "공개 질문", kind="locate"))
    assert store.get(ws, p).label == "public"
    agenda.edit(ws, p, question="공개로 고침")
    assert store.get(ws, p).label == "public"


def test_add_set_stamps_children(ws) -> None:
    out = agenda.add(ws, "{대상}의 매출", kind="compare", set_name="후보", members=["가사", "나사", "가사"])
    s = nid(out)
    assert len(out["stamped"]) == 2 and out["trimmed"] == 0
    kids = store.load(ws).children(s)
    assert {k.question for k in kids} == {"가사의 매출", "나사의 매출"} and all(k.kind == "value" for k in kids)
    with pytest.raises(ValueError):
        agenda.add(ws, "대상 자리가 없다", kind="compare", set_name="후보", members=["가사"])
    with pytest.raises(ValueError):
        agenda.add(ws, "{대상}", kind="compare", set_name="후보")
    with pytest.raises(ValueError):
        agenda.add(ws, "{대상}", kind="compare", target="가사", set_name="s", members=["나사"])


def test_add_set_checks_limits_before_writing(ws) -> None:
    _limits(ws, max_nodes=3)
    before = len(store.load(ws))
    with pytest.raises(store.LimitError):
        agenda.add(ws, "{대상}의 매출", kind="compare", set_name="후보", members=["가사", "나사", "다사"])
    assert len(store.load(ws)) == before


# ---------------------------------------------------------------- hold, drop, reopen


def test_drop_keeps_node_as_hold(ws) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="value", parent=r))
    b = nid(agenda.add(ws, "나", kind="value", parent=a))
    out = agenda.drop(ws, a)
    assert set(out["changed"]) == {a, b}
    assert status(ws, a) == ("hold", "user_drop") and status(ws, b) == ("hold", "user_drop")
    rows = {x["node_id"]: x for x in agenda.show(ws)["nodes"]}
    assert rows[a]["status"] == "hold" and rows[a]["status_reason"] == "user_drop" and len(rows) == 3
    r2 = tele(ws, "agenda", "show")
    assert r2.exit_code == 0 and a in r2.output
    agenda.reopen(ws, a)
    assert status(ws, a) == ("open", None) and status(ws, b) == ("open", None)
    agenda.hold(ws, b)
    assert status(ws, b) == ("hold", "user_hold")


def test_reopen_resets_counters(ws) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    store.update(ws, r, counters={"steps": 5, "idle": 2, "failures": 1})
    store.set_status(ws, r, "limit", "node_steps")
    agenda.reopen(ws, r)
    n = store.get(ws, r)
    assert n.status == "open" and (n.counters.steps, n.counters.idle, n.counters.failures) == (0, 0, 0)


# ---------------------------------------------------------------- move


def test_move_rules_and_renumber(ws) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="value", parent=r))
    b = nid(agenda.add(ws, "나", kind="value", parent=r))
    c = nid(agenda.add(ws, "다", kind="value", parent=r))
    a1 = nid(agenda.add(ws, "가-1", kind="value", parent=a))
    with pytest.raises(ValueError):
        agenda.move(ws, r, parent=a)                     # 뿌리
    with pytest.raises(ValueError):
        agenda.move(ws, a, parent=a1)                    # 자기 후손 밑
    with pytest.raises(ValueError):
        agenda.move(ws, a, parent=a)
    out = agenda.move(ws, a, parent=c)
    t = store.load(ws)
    assert t.need(a).parent == c and t.need(a).depth == 2 and t.need(a1).depth == 3
    assert [k.node_id for k in t.children(r)] == [b, c] and [k.order for k in t.children(r)] == [1, 2]
    assert a in out["changed"] and a1 in out["changed"]
    # 형제 사이의 자리
    agenda.move(ws, a, parent=r, order=1)
    assert [k.node_id for k in store.load(ws).children(r)] == [a, b, c]
    assert store.get(ws, a1).depth == 2


def test_move_limits(ws) -> None:
    _limits(ws, max_depth=2, max_children=2)
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="value", parent=r))
    b = nid(agenda.add(ws, "나", kind="value", parent=r))
    nid(agenda.add(ws, "가-1", kind="value", parent=a))
    before = ws.agenda_file.read_bytes()
    with pytest.raises(store.LimitError) as e:
        agenda.move(ws, a, parent=b)                      # 가-1이 깊이 3이 된다
    assert e.value.limit == "max_depth"
    r2 = nid(agenda.add(ws, "뿌리2", kind="locate"))
    agenda.add(ws, "x", kind="value", parent=r2)
    agenda.add(ws, "y", kind="value", parent=r2)
    before = ws.agenda_file.read_bytes()
    with pytest.raises(store.LimitError) as e:
        agenda.move(ws, b, parent=r2)
    assert e.value.limit == "max_children" and ws.agenda_file.read_bytes() == before


def test_move_stamped_refused(ws) -> None:
    s = nid(agenda.add(ws, "{대상}의 매출", kind="compare", set_name="후보", members=["가사"]))
    other = nid(agenda.add(ws, "뿌리", kind="locate"))
    [k] = store.load(ws).children(s)
    with pytest.raises(ValueError):
        agenda.move(ws, k.node_id, parent=other)


# ---------------------------------------------------------------- 장부와 닫기


def test_claim_add_closes_node_and_parent(ws, basic_doc) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "위치", kind="locate", parent=r))
    out = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a)
    assert out["ok"] and set(out["closed"]) == {a, r}
    assert status(ws, a) == ("answered", "claims") and status(ws, r) == ("answered", "claims")
    assert store.get(ws, a).closed_by == [out["claim"]["claim_id"]]
    assert agenda.show(ws)["nodes"][1]["claims"] == 1


def test_claim_add_refuses_missing_node_and_subject(ws, basic_doc) -> None:
    with pytest.raises(ValueError):
        claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node="a0042")
    with pytest.raises(ValueError):
        claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", subject="e000042")
    assert ledger.current(ws) == []


def test_claim_add_does_not_close_with_unread_results(ws, basic_doc) -> None:
    from telescope_cli import jsonl
    a = nid(agenda.add(ws, "위치", kind="locate"))
    jsonl.append(ws.calls_file, {"call_id": "k000001", "action": "search", "node_id": a, "ok": True,
                                 "results": [f"{basic_doc}#s0002"]})
    out = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a)
    assert out["ok"] and out["closed"] == [] and status(ws, a) == ("open", None)


def test_supersede_reopens_node_and_parent(ws, basic_doc) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "위치", kind="locate", parent=r))
    f = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a)
    fid = f["claim"]["claim_id"]
    # 다른 마디에 붙인 새 판이 대체한다: a는 더 이상 닫는 주장이 없다
    other = nid(agenda.add(ws, "다른", kind="locate"))
    out = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=other,
                           supersedes=fid)
    assert out["ok"] and {a, r} <= set(out["reopened"])
    assert status(ws, a) == ("open", None) and status(ws, r) == ("open", None)


def test_reject_reopens_options_node(ws, basic_doc, counter_call) -> None:
    o = nid(agenda.add(ws, "선택지", kind="options"))
    call = counter_call()
    f = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual")["claim"]["claim_id"]
    e = ledger.append(ws, {"kind": "estimate", "text": "늘 것으로 본다", "based_on": [f], "premises": ["p"],
                           "value": {"label": "증가"}, "target_time": "2026", "falsifier": "x",
                           "counter": {"calls": [call]}}).claim_id
    p = ledger.append(ws, {"kind": "proposal", "text": "늦춘다", "based_on": [e], "counter": {"calls": [call]},
                           "unverified": []}, Ctx(node_id=o, mode="external")).claim_id
    from telescope_cli.agenda import close
    close.apply(ws, o)
    assert status(ws, o) == ("answered", "claims") and store.get(ws, o).closed_by == [p]
    out = claims.reject(ws, e, "근거가 약하다")
    assert o in out["reopened"] and status(ws, o) == ("open", None)


# ---------------------------------------------------------------- scope, watch


def test_scope_reopens_not_found_and_rechecks_answered(ws, basic_doc) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="locate", parent=r))
    b = nid(agenda.add(ws, "나", kind="locate", parent=r))
    store.set_status(ws, b, "not_found", "absence", ["c000009"])
    claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a, period="2026Q3")
    assert status(ws, a) == ("answered", "claims")
    out = agenda.scope(ws, r, period_from="2025", period_to="2026")
    assert b in out["reopened"] and status(ws, b) == ("open", None)
    assert status(ws, a) == ("answered", "claims")          # 2026Q3은 2025~2026 안이다
    assert store.get(ws, b).scope.period_to == "2026"
    out = agenda.scope(ws, a, period_from="2024", period_to="2024")
    assert a in out["reopened"] and status(ws, a) == ("open", None)
    before = ws.agenda_file.read_bytes()
    with pytest.raises(ValueError):
        agenda.scope(ws, r, period_from="2027")              # 시작이 끝보다 뒤
    assert ws.agenda_file.read_bytes() == before
    with pytest.raises(ValueError):
        agenda.scope(ws, r)


def test_watch_and_off_change_order(ws) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="locate", parent=r))
    b = nid(agenda.add(ws, "나", kind="locate", parent=r, target="나사"))
    assert agenda.watch(ws, b)["ranked"] == [b, a]
    assert agenda.watch(ws, b, off=True)["ranked"] == [a, b]
    assert agenda.watch(ws, "나사")["ranked"] == [b, a]        # 개체 이름으로 지켜보기
    with pytest.raises(ValueError):
        agenda.watch(ws, "없는 이름")
    with pytest.raises((KeyError, ValueError)):
        agenda.watch(ws, "a0099")


# ---------------------------------------------------------------- 자료와 개체


def test_add_material_entity_line(ws) -> None:
    out = material.add(ws, FIXTURES / "generic_table.xml", date="2026-11-28", label="public", entity="A사",
                       entity_code="00000001")
    e = out["entity_id"]
    ent = notes.get_entity(ws, e)
    assert ent["name"] == "A사" and ent["codes"] == {"entity_code": "00000001"} and ent["label"] == "public"
    again = material.add(ws, FIXTURES / "generic_basic.xml", date="2026-11-28", label="public", entity="A사")
    assert again["entity_id"] == e and len(notes.current_entities(ws)) == 1


# ---------------------------------------------------------------- 명령


def test_cli_agenda_flow(ws, basic_doc) -> None:
    r = tele(ws, "agenda", "add", "뿌리 질문", "--kind", "locate", "--json")
    assert r.exit_code == 0, r.output
    root = json.loads(r.output)["node"]["node_id"]
    r = tele(ws, "agenda", "add", "하위", "--kind", "locate", "--parent", root, "--json")
    child = json.loads(r.output)["node"]["node_id"]
    assert tele(ws, "agenda", "add", "x", "--parent", root).exit_code != 0        # --kind 필수
    assert tele(ws, "agenda", "drop", child).exit_code == 0
    assert tele(ws, "agenda", "reopen", child).exit_code == 0
    r = tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "party", "--nature", "actual",
             "--node", child)
    assert r.exit_code == 0, r.output
    assert status(ws, child)[0] == "answered" and status(ws, root)[0] == "answered"
    r = tele(ws, "agenda", "show", "--json")
    assert {x["status"] for x in json.loads(r.output)["nodes"]} == {"answered"}
    assert tele(ws, "agenda", "move", root, "--parent", child).exit_code == 1
    assert tele(ws, "scope", child, "--from", "2025").exit_code == 0
    assert tele(ws, "watch", child).exit_code == 0
    assert tele(ws, "agenda", "edit", "a0099", "--question", "x").exit_code == 1


# ---------------------------------------------------------------- 검토에서 나온 결함의 회귀 테스트


def _search(ws, node_id, results):
    from telescope_cli import jsonl
    n = len(jsonl.read(ws.calls_file)) + 1
    jsonl.append(ws.calls_file, {"call_id": f"k{n:06d}", "action": "search", "node_id": node_id, "ok": True,
                                 "results": results})


def test_move_last_child_away_reopens_old_parent(ws, basic_doc) -> None:
    p = nid(agenda.add(ws, "뿌리", kind="locate"))
    c = nid(agenda.add(ws, "가", kind="locate", parent=p))
    q = nid(agenda.add(ws, "다른 뿌리", kind="locate"))
    claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=c)
    assert status(ws, p) == ("answered", "claims")
    out = agenda.move(ws, c, parent=q)
    assert p in out["reopened"] and status(ws, p) == ("open", None) and store.get(ws, p).closed_by == []
    assert status(ws, q) == ("answered", "claims")          # 새 부모는 닫힌 가지만 가져 닫힌다
    assert q in out["closed"]


def test_move_keeps_old_parent_closed_by_in_step(ws, basic_doc) -> None:
    p = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="locate", parent=p))
    b = nid(agenda.add(ws, "나", kind="locate", parent=p))
    q = nid(agenda.add(ws, "다른", kind="locate"))
    fa = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a)
    fb = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=b)
    assert set(store.get(ws, p).closed_by) == {fa["claim"]["claim_id"], fb["claim"]["claim_id"]}
    agenda.move(ws, a, parent=q)
    assert status(ws, p)[0] == "answered" and store.get(ws, p).closed_by == [fb["claim"]["claim_id"]]


def test_move_closed_branch_under_open_leaf_closes_it(ws, basic_doc) -> None:
    leaf = nid(agenda.add(ws, "잎", kind="locate"))
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    c = nid(agenda.add(ws, "가", kind="locate", parent=r))
    nid(agenda.add(ws, "나", kind="locate", parent=r))
    claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=c)
    agenda.move(ws, c, parent=leaf)
    assert status(ws, leaf) == ("answered", "claims")


def test_drop_last_open_child_closes_parent(ws, basic_doc) -> None:
    p = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="locate", parent=p))
    b = nid(agenda.add(ws, "나", kind="locate", parent=p))
    claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a)
    assert status(ws, p) == ("open", None)
    out = agenda.drop(ws, b)
    assert p in out["closed"] and status(ws, p) == ("answered", "claims")


def test_scope_rewrites_closed_by_when_still_closed(ws, basic_doc) -> None:
    a = nid(agenda.add(ws, "가", kind="locate"))
    old = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a,
                           period="2024")["claim"]["claim_id"]
    new = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a,
                           period="2026Q3")["claim"]["claim_id"]
    assert store.get(ws, a).closed_by == [old]            # 이미 닫힌 마디는 새 주장으로 다시 닫지 않는다
    agenda.scope(ws, a, period_from="2026", period_to="2026")
    assert status(ws, a) == ("answered", "claims") and store.get(ws, a).closed_by == [new]


def test_edit_does_not_close_with_unread_results(ws, basic_doc) -> None:
    a = nid(agenda.add(ws, "위치", kind="locate"))
    _search(ws, a, [f"{basic_doc}#s0002"])
    claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a)
    assert status(ws, a) == ("open", None)
    agenda.edit(ws, a, question="고친 질문")
    assert status(ws, a) == ("open", None)


def test_move_does_not_close_old_parent_with_unread_results(ws, basic_doc) -> None:
    p = nid(agenda.add(ws, "뿌리", kind="locate"))
    c = nid(agenda.add(ws, "가", kind="locate", parent=p))
    q = nid(agenda.add(ws, "다른", kind="locate"))
    claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=p)
    _search(ws, p, [f"{basic_doc}#s0002"])
    agenda.move(ws, c, parent=q)
    assert status(ws, p) == ("open", None)


def test_limit_refusal_writes_no_entity(ws) -> None:
    _limits(ws, max_children=1)
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    agenda.add(ws, "가", kind="locate", parent=r)
    with pytest.raises(store.LimitError):
        agenda.add(ws, "나", kind="locate", parent=r, target="새회사")
    with pytest.raises(store.LimitError):
        agenda.add(ws, "{대상}의 값", kind="compare", parent=r, set_name="후보", members=["다사", "라사"])
    assert notes.current_entities(ws) == []


def test_edit_target_of_stamped_node_refused(ws) -> None:
    s = nid(agenda.add(ws, "{대상}의 매출", kind="compare", set_name="후보", members=["가사", "나사"]))
    k = store.load(ws).children(s)[0]
    with pytest.raises(ValueError):
        agenda.edit(ws, k.node_id, target="다사")
    from telescope_cli.agenda import expand
    assert expand.stamp(ws, s, [{"kind": "value", "question": "{대상}의 매출"}], "public").created == []


def test_ensure_refuses_marker_only_name(ws) -> None:
    from telescope_cli.notes import resolve
    for name in ("주식회사", "㈜", "(주)"):
        with pytest.raises(ValueError):
            resolve.ensure(ws, name, "company", None, "public")
    assert notes.current_entities(ws) == []
    assert tele(ws, "agenda", "add", "q", "--kind", "locate", "--target", "주식회사").exit_code == 1


# ---------------------------------------------------------------- 재검토에서 나온 결함의 회귀 테스트


def test_reopen_also_reopens_closed_middle_node(ws) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    m = nid(agenda.add(ws, "가운데", kind="locate", parent=r))
    a = nid(agenda.add(ws, "잎", kind="locate", parent=m))
    agenda.drop(ws, a)
    assert status(ws, m) == ("hold", "needs_info") and status(ws, r) == ("hold", "needs_info")
    out = agenda.reopen(ws, r)
    assert status(ws, a) == ("open", None) and status(ws, m) == ("open", None) and m in out["reopened_ancestors"]


def test_add_under_held_node_keeps_grandparent_closed(ws, basic_doc) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="locate", parent=r))
    agenda.hold(ws, a)
    assert status(ws, r) == ("hold", "needs_info")         # 답한 자식이 없으면 닫지 않는다
    agenda.add(ws, "보류 밑의 새 마디", kind="locate", parent=a)
    assert status(ws, r) == ("hold", "needs_info")         # 보류 마디 위로는 다시 열지 않는다


def test_set_add_validates_every_member_before_writing(ws) -> None:
    for bad in (["가사", "e000099"], ["가사", "주식회사"], ["가사", "  "]):
        with pytest.raises(ValueError):
            agenda.add(ws, "{대상}의 매출", kind="compare", set_name="후보", members=bad)
    with pytest.raises(ValueError):
        agenda.add(ws, "{대상}의 매출", kind="compare", set_name="후보", members=["가사"], target_type="bogus")
    assert notes.current_entities(ws) == [] and len(store.load(ws)) == 0


def test_set_add_counts_members_by_entity(ws) -> None:
    _limits(ws, max_nodes=3)
    out = agenda.add(ws, "{대상}의 매출", kind="compare", set_name="후보", members=["가사", "가사 주식회사", "나사"])
    assert len(out["stamped"]) == 2 and len(store.load(ws)) == 3


def test_material_add_refuses_marker_only_entity_before_ingest(ws) -> None:
    from telescope_cli.ingest import IngestError
    with pytest.raises(IngestError):
        material.add(ws, FIXTURES / "generic_basic.xml", date="2026-11-28", label="public", entity="주식회사")
    assert ws.doc_ids() == [] and notes.current_entities(ws) == []


def test_parent_with_old_unread_search_closes_by_children(ws, basic_doc) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    _search(ws, r, [f"{basic_doc}#s0002"])                 # 잎이던 때의 탐색 결과
    a = nid(agenda.add(ws, "가", kind="locate", parent=r))
    b = nid(agenda.add(ws, "나", kind="locate", parent=r))
    claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", node=a)
    agenda.hold(ws, b)
    assert status(ws, r) == ("answered", "claims")


def test_public_child_under_internal_parent_stays_public(ws) -> None:
    _mode(ws, "local")
    p = nid(agenda.add(ws, "내부 뿌리", kind="locate"))
    _mode(ws, "external")
    c = nid(agenda.add(ws, "공개 하위 질문", kind="locate", parent=p))
    assert store.get(ws, p).label == "internal" and store.get(ws, c).label == "public"   # 부모 표시는 합치지 않는다


# ---------------------------------------------------------------- 추가 정보 필요(03의 D22)


def test_needs_info_and_reopen_limit_leaves(ws, basic_doc) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    m = nid(agenda.add(ws, "가운데", kind="locate", parent=r))
    a = nid(agenda.add(ws, "잎 가", kind="locate", parent=m))
    b = nid(agenda.add(ws, "잎 나", kind="locate", parent=m))
    c = nid(agenda.add(ws, "잎 다", kind="locate", parent=r))
    store.set_status(ws, a, "limit", "node_steps")
    store.set_status(ws, b, "limit", "no_options")
    agenda.hold(ws, c)
    # 사용자 보류는 마지막 열린 가지를 닫으며 부모를 다시 본다. m은 아직 open이라 r은 판정하지 않는다
    assert status(ws, r) == ("open", None)
    from telescope_cli.agenda import close
    close.apply(ws, m)
    assert status(ws, m) == ("hold", "needs_info") and status(ws, r) == ("hold", "needs_info")
    assert store.get(ws, m).closed_by == [] and store.get(ws, r).closed_by == []
    assert agenda.revisit_targets(store.load(ws)) == [a, b]
    assert agenda.revisit_targets(store.load(ws), m) == [a, b]
    # 사용자가 다시 열면 needs_info 밑의 limit 잎과 그 위가 열린다. 사용자 보류 c는 reopen(m)과 관계없다
    out = agenda.reopen(ws, m)
    assert {a, b, m} <= set(out["changed"]) and status(ws, a) == ("open", None) and status(ws, b) == ("open", None)
    assert status(ws, m) == ("open", None) and status(ws, r) == ("open", None) and r in out["reopened_ancestors"]
    assert store.get(ws, a).to_record()["counters"] == {"steps": 0, "idle": 0, "failures": 0}
    assert status(ws, c) == ("hold", "user_hold")
    # 잎 하나가 답하면 위가 answered로 닫힌다(c는 보류, b는 다시 한도)
    store.set_status(ws, b, "limit", "node_steps")
    tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "party", "--nature", "actual",
         "--node", a)
    assert status(ws, a)[0] == "answered" and status(ws, m)[0] == "answered" and status(ws, r)[0] == "answered"


def test_child_reopened_turns_needs_info_parent_open(ws) -> None:
    from telescope_cli.agenda import close
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="locate", parent=r))
    store.set_status(ws, a, "limit", "node_steps")
    close.apply(ws, r)
    assert status(ws, r) == ("hold", "needs_info")
    store.set_status(ws, a, "open", None)
    changed = close.apply(ws, r)
    assert [n.node_id for n in changed] == [r] and status(ws, r) == ("open", None)
    # 사용자가 손으로 보류한 마디는 코드가 풀지 않는다
    store.set_status(ws, a, "limit", "node_steps")
    agenda.hold(ws, r)
    assert close.apply(ws, r) == [] and status(ws, r) == ("hold", "user_hold")


def test_waiting_child_does_not_make_needs_info(ws) -> None:
    from telescope_cli.agenda import close
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "가", kind="locate", parent=r))
    b = nid(agenda.add(ws, "나", kind="locate", parent=r))
    store.set_status(ws, a, "limit", "node_steps")
    store.set_status(ws, b, "hold", "pending")
    assert close.apply(ws, r) == [] and status(ws, r) == ("open", None)
    d, missing = close.check(ws, store.get(ws, r))
    assert d is None and b in missing[0]
    store.set_status(ws, b, "hold", "user_drop")
    close.apply(ws, r)
    assert status(ws, r) == ("hold", "needs_info")
    # needs_info 마디의 자식이 승인 대기가 되면 다시 판정하지 않고 열어 둔다
    store.set_status(ws, b, "hold", "ask_user")
    close.apply(ws, r)
    assert status(ws, r) == ("open", None)
    # 사이에 승인 대기가 있으면 그 밑은 다시 찾기 대상이 아니다
    assert agenda.revisit_targets(store.load(ws)) == []


def test_entity_code_added_later_keeps_entity_number(ws, basic_doc) -> None:
    out = agenda.add(ws, "매출처", kind="locate", target="가사", target_type="company")
    e = out["node"]["target"]["entities"][0]
    tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "party", "--nature", "actual",
         "--node", out["node"]["node_id"], "--subject", e)
    res = tele(ws, "add", str(FIXTURES / "generic_table.xml"), "--date", "2026-11-28", "--label", "public",
               "--entity", "가사", "--entity-code", "00000001")
    assert res.exit_code == 0, res.output
    ent = notes.get_entity(ws, e)
    assert ent["codes"] == {"entity_code": "00000001"} and len(notes.current_entities(ws)) == 1
    assert status(ws, out["node"]["node_id"])[0] == "answered"           # 마디와 주장의 대상이 그대로 맞는다


def test_reopen_user_held_node_over_limit_leaves(ws) -> None:
    from telescope_cli.agenda import close
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    x = nid(agenda.add(ws, "가운데", kind="locate", parent=r))
    a = nid(agenda.add(ws, "잎", kind="locate", parent=x))
    store.set_status(ws, a, "limit", "node_steps")
    close.apply(ws, x)
    agenda.hold(ws, x)
    assert status(ws, x) == ("hold", "user_hold") and status(ws, r) == ("hold", "needs_info")
    agenda.reopen(ws, x)
    # 사용자가 다시 연 보류 마디 밑의 멈춘 잎도 다시 연다
    assert status(ws, a) == ("open", None) and status(ws, x) == ("open", None) and status(ws, r) == ("open", None)


def test_reopen_root_held_without_limit_leaves_goes_back_to_needs_info(ws) -> None:
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    a = nid(agenda.add(ws, "잎", kind="locate", parent=r))
    store.set_status(ws, a, "hold", "user_drop")
    from telescope_cli.agenda import close
    close.apply(ws, r)
    assert status(ws, r) == ("hold", "needs_info")
    # drop한 잎은 reopen(r)이 연다. 열 것이 있으면 open이다
    agenda.reopen(ws, r)
    assert status(ws, a) == ("open", None) and status(ws, r) == ("open", None)


def test_revisit_targets_from_node_below_needs_info(ws) -> None:
    from telescope_cli.agenda import close
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    m = nid(agenda.add(ws, "가운데", kind="locate", parent=r))
    a = nid(agenda.add(ws, "가", kind="locate", parent=m))
    b = nid(agenda.add(ws, "나", kind="locate", parent=m))
    store.set_status(ws, a, "limit", "node_steps")
    store.set_status(ws, b, "limit", "node_steps")
    close.apply(ws, m)
    tree = store.load(ws)
    assert agenda.revisit_targets(tree, a) == [a] and agenda.revisit_targets(tree, m) == [a, b]
    # 사이에 사용자 보류가 있으면 위의 needs_info에서 내려오지 않는다(reopen은 그 보류를 함께 연다)
    agenda.hold(ws, m)
    close.apply(ws, r)
    tree = store.load(ws)
    assert agenda.revisit_targets(tree) == [] and agenda.revisit_targets(tree, a) == []
    assert agenda.revisit_targets(tree, m, through_user_hold=True) == [a, b]
    agenda.reopen(ws, m)
    assert status(ws, a) == ("open", None) and status(ws, b) == ("open", None)


def test_needs_info_node_that_lost_children_becomes_open_leaf(ws, basic_doc) -> None:
    from telescope_cli.agenda import close
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    p = nid(agenda.add(ws, "가", kind="locate", parent=r))
    q = nid(agenda.add(ws, "나", kind="locate", parent=r))
    c = nid(agenda.add(ws, "다", kind="locate", parent=p))
    store.set_status(ws, c, "limit", "node_steps")
    close.apply(ws, p)
    assert status(ws, p) == ("hold", "needs_info")
    out = agenda.move(ws, c, parent=q)
    assert status(ws, p) == ("open", None) and p in out["reopened"]
    assert status(ws, q) == ("hold", "needs_info")


def test_reopen_and_scope_leave_no_stuck_open_parent(ws, basic_doc) -> None:
    from telescope_cli.agenda import close
    # 1. 승인 대기 마디 밑의 사용자 보류는 열지 않는다
    r = nid(agenda.add(ws, "뿌리", kind="locate"))
    p = nid(agenda.add(ws, "가", kind="locate", parent=r))
    q = nid(agenda.add(ws, "나", kind="locate", parent=p))
    agenda.hold(ws, q)
    store.set_status(ws, p, "hold", "pending")
    agenda.reopen(ws, r)
    assert status(ws, q) == ("hold", "user_hold")
    # 2. 사용자 보류였던 후손 밑의 한도 잎도 연다
    y = nid(agenda.add(ws, "다", kind="locate", parent=r))
    y1 = nid(agenda.add(ws, "라", kind="locate", parent=y))
    store.set_status(ws, y1, "limit", "node_steps")
    close.apply(ws, y)
    agenda.hold(ws, y)
    agenda.reopen(ws, r)
    assert status(ws, y) == ("open", None) and status(ws, y1) == ("open", None)
    # 3. scope로 다시 연 자식 있는 마디는 다시 판정된다
    x = nid(agenda.add(ws, "마", kind="locate", parent=r))
    x1 = nid(agenda.add(ws, "바", kind="locate", parent=x))
    agenda.drop(ws, x1)
    store.set_status(ws, x, "limit", "node_steps")
    agenda.scope(ws, x, period_from="2026", period_to="2026")
    assert status(ws, x) == ("hold", "needs_info")
    # 4. 자식이 모두 답한 부모를 reopen하면 다시 answered로 돌아간다(U51)
    s = nid(agenda.add(ws, "새 뿌리", kind="locate"))
    a = nid(agenda.add(ws, "사", kind="locate", parent=s))
    tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "party", "--nature", "actual", "--node", a)
    assert status(ws, s)[0] == "answered"
    agenda.reopen(ws, s)
    assert status(ws, s)[0] == "answered"
