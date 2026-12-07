from __future__ import annotations

import pytest

from telescope_cli.agenda import expand, store
from telescope_cli.notes import store as notes


def _limits(ws, **kw):
    s = ws.settings
    s.limits = s.limits.model_copy(update=kw)
    ws.save_settings(s)


@pytest.fixture
def members(ws):
    return [notes.add_entity(ws, type="company", name=n, label="public") for n in ("가사", "나사", "다사")]


def set_node(ws, members, label="public"):
    return store.add_node(ws, parent=None, kind="compare", question="비교", origin="user", label=label,
                          target={"set": {"name": "후보", "members": members}}, trigger={"type": "question"})


T2 = [{"kind": "value", "question": "{대상}의 매출"}, {"kind": "locate", "question": "{대상}의 주요 고객"}]


def test_stamp_members_times_templates(ws, members) -> None:
    s = set_node(ws, members)
    r = expand.stamp(ws, s.node_id, T2, "public")
    assert len(r.created) == 6 and r.trimmed == 0 and r.skipped == 0
    kids = store.load(ws).children(s.node_id)
    assert {(k.target.entity, k.stamp_slot) for k in kids} == {(m, t) for m in members for t in (1, 2)}
    first = kids[0]
    assert first.question == "가사의 매출" and first.kind == "value" and first.stamped_from == s.node_id
    assert first.depth == 1 and first.root == s.node_id
    assert [t.question for t in store.get(ws, s.node_id).templates] == [t["question"] for t in T2]
    # 두 번 찍어도 6개
    again = expand.stamp(ws, s.node_id, T2, "public")
    assert again.created == [] and again.skipped == 6
    assert len(store.load(ws).children(s.node_id)) == 6


def test_stamp_ignores_max_children_but_not_depth(ws, members) -> None:
    _limits(ws, max_children=2)
    s = set_node(ws, members)
    assert len(expand.stamp(ws, s.node_id, T2, "public").created) == 6
    _limits(ws, max_depth=1)
    top = store.add_node(ws, parent=None, kind="locate", question="q", origin="user", label="public",
                         trigger={"type": "question"})
    s2 = store.add_node(ws, parent=top.node_id, kind="compare", question="비교", origin="user", label="public",
                        target={"set": {"name": "후보", "members": members}})
    with pytest.raises(store.LimitError) as e:
        expand.stamp(ws, s2.node_id, T2, "public")
    assert e.value.limit == "max_depth"


def test_stamp_trims_templates_from_the_back(ws, members) -> None:
    _limits(ws, max_nodes=5)   # 집합 마디 1 + 남은 자리 4: 틀 하나(3개)만 들어간다
    s = set_node(ws, members)
    r = expand.stamp(ws, s.node_id, T2, "public")
    assert r.trimmed == 1 and len(r.created) == 3 and {k.stamp_slot for k in r.created} == {1}
    assert len(store.get(ws, s.node_id).templates) == 1


def test_stamp_nothing_when_no_template_fits(ws, members) -> None:
    _limits(ws, max_nodes=3)
    s = set_node(ws, members)
    before = ws.agenda_file.read_bytes()
    with pytest.raises(store.LimitError):
        expand.stamp(ws, s.node_id, T2, "public")
    assert ws.agenda_file.read_bytes() == before


def test_stamp_rules(ws, members) -> None:
    s = set_node(ws, members)
    with pytest.raises(ValueError):
        expand.stamp(ws, s.node_id, [{"kind": "value", "question": "대상 자리가 없다"}], "public")
    with pytest.raises(ValueError):
        expand.stamp(ws, s.node_id, [], "public")
    with pytest.raises(ValueError):
        expand.stamp(ws, s.node_id, T2 * 3, "public")        # max_children=5를 넘는 틀
    plain = store.add_node(ws, parent=None, kind="locate", question="q", origin="user", label="public",
                           trigger={"type": "question"})
    with pytest.raises(ValueError):
        expand.stamp(ws, plain.node_id, T2, "public")


def test_stamped_label_merges_set_template_and_entity(ws) -> None:
    pub = notes.add_entity(ws, type="company", name="공개사", label="public")
    sec = notes.add_entity(ws, type="company", name="내부사", label="internal")
    s = set_node(ws, [pub, sec])
    r = expand.stamp(ws, s.node_id, T2[:1], "public")
    by_entity = {k.target.entity: k.label for k in r.created}
    assert by_entity == {pub: "public", sec: "internal"}
    s2 = set_node(ws, [pub])
    assert expand.stamp(ws, s2.node_id, T2[:1], "internal").created[0].label == "internal"
    s3 = set_node(ws, [pub], label="internal")
    assert expand.stamp(ws, s3.node_id, T2[:1], "public").created[0].label == "internal"


def test_collect(ws, members) -> None:
    s = set_node(ws, members)
    expand.stamp(ws, s.node_id, T2, "public")
    kids = {(k.target.entity, k.stamp_slot): k for k in store.load(ws).children(s.node_id)}
    store.set_status(ws, kids[(members[0], 1)].node_id, "answered", "claims", ["c000001"])
    t = expand.collect(ws, s.node_id)
    assert [c["slot"] for c in t.columns] == [1, 2]
    assert [r["entity_id"] for r in t.rows] == members and t.rows[0]["name"] == "가사"
    done, still = t.rows[0]["cells"]
    assert done["status"] == "answered" and done["closed_by"] == ["c000001"]
    assert still["status"] == "open" and "closed_by" not in still


def test_stamp_again_with_fewer_templates_keeps_columns(ws, members) -> None:
    s = set_node(ws, members)
    expand.stamp(ws, s.node_id, T2, "public")
    r = expand.stamp(ws, s.node_id, T2[:1], "public")
    assert r.created == [] and len(r.templates) == 2
    t = expand.collect(ws, s.node_id)
    assert [c["slot"] for c in t.columns] == [1, 2] and all(None not in row["cells"] for row in t.rows)
    with pytest.raises(ValueError):
        expand.stamp(ws, s.node_id, [{"kind": "value", "question": "{대상}의 이익"}], "public")
    before = ws.agenda_file.read_bytes()
    r = expand.stamp(ws, s.node_id, [*T2, {"kind": "value", "question": "{대상}의 이익"}], "public")
    assert len(r.created) == 3 and len(r.templates) == 3
    assert ws.agenda_file.read_bytes().startswith(before)
