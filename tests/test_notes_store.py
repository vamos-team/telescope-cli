from __future__ import annotations

import json

import pytest

from telescope_cli import jsonl
from telescope_cli.notes import store


def test_add_and_get_entity(ws) -> None:
    a = store.add_entity(ws, type="company", name="A사", codes={"corp_code": "00000001"}, label="public")
    b = store.add_entity(ws, type="person", name="홍길동", label="internal")
    assert (a, b) == ("e000001", "e000002")
    e = store.get_entity(ws, a)
    assert e["name"] == "A사" and e["codes"] == {"corp_code": "00000001"} and e["label"] == "public"
    assert e["first_claim"] is None and e["supersedes"] is None and e["attrs"] == {} and e["at"]
    assert [x["entity_id"] for x in store.current_entities(ws)] == [a, b]
    assert store.get_entity(ws, "e000099") is None


def test_entity_shape_rules(ws) -> None:
    for kw in ({"type": "planet"}, {"name": " "}, {"label": "secret"}, {"label": None},
               {"codes": {"corp_code": ""}}):
        args = {"type": "company", "name": "A사", "label": "public", **kw}
        with pytest.raises(ValueError):
            store.add_entity(ws, **args)
    assert not ws.entities_file.exists()


def test_superseded_entity_follows_to_current(ws) -> None:
    a = store.add_entity(ws, type="company", name="A사", label="public")
    jsonl.append(ws.entities_file, {"entity_id": "e000002", "type": "company", "name": "A사(신)", "codes": {},
                                    "attrs": {}, "label": "public", "first_claim": None, "supersedes": a,
                                    "run_id": None})
    assert store.get_entity(ws, a)["entity_id"] == "e000002"
    assert [e["entity_id"] for e in store.current_entities(ws)] == ["e000002"]


def test_alias_needs_label_and_keeps_per_alias_label(ws) -> None:
    a = store.add_entity(ws, type="company", name="A사", label="public")
    b = store.add_entity(ws, type="company", name="B사", label="public")
    with pytest.raises(ValueError):
        store.set_alias(ws, "에이", a, None)
    assert not ws.aliases_file.exists()
    store.set_alias(ws, "에이", a, "public")
    store.set_alias(ws, "에이코드", a, "internal")
    assert store.aliases_of(ws, a) == [("에이", "public"), ("에이코드", "internal")]
    data = json.loads(ws.aliases_file.read_text(encoding="utf-8"))
    assert data["에이"] == {"entity_id": a, "label": "public"}
    with pytest.raises(ValueError):
        store.set_alias(ws, "에이", b, "public")          # 다른 개체를 가리키는 별칭
    with pytest.raises(ValueError):
        store.set_alias(ws, "비", "e000099", "public")    # 없는 개체
    # 한번 internal인 별칭은 public으로 다시 적어도 internal이다(03의 U44)
    store.set_alias(ws, "에이코드", a, "public")
    assert dict(store.aliases_of(ws, a))["에이코드"] == "internal"
    assert not list(ws.notes_dir.glob(".aliases.*.tmp"))
