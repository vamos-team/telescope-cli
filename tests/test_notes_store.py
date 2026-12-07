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
    assert e["first_claim"] is None and "supersedes" not in e and e["attrs"] == {} and e["at"]
    assert e["code_labels"] == {} and e["code_candidates"] == []
    assert [x["entity_id"] for x in store.current_entities(ws)] == [a, b]
    assert store.get_entity(ws, "e000099") is None


def test_entity_shape_rules(ws) -> None:
    for kw in ({"type": "planet"}, {"name": " "}, {"label": "secret"}, {"label": None},
               {"codes": {"corp_code": ""}}):
        args = {"type": "company", "name": "A사", "label": "public", **kw}
        with pytest.raises(ValueError):
            store.add_entity(ws, **args)
    assert not ws.entities_file.exists()


def test_entity_edit_keeps_id_and_last_line_wins(ws) -> None:
    a = store.add_entity(ws, type="company", name="A사", label="public")
    b = store.add_entity(ws, type="company", name="B사", label="public")
    store.update_entity(ws, a, attrs={"메모": "x"})
    store.update_entity(ws, a, first_claim="c000003")
    e = store.get_entity(ws, a)
    assert e["entity_id"] == a and e["attrs"] == {"메모": "x"} and e["first_claim"] == "c000003"
    assert [x["entity_id"] for x in store.current_entities(ws)] == [a, b]
    assert len(jsonl.read(ws.entities_file)) == 4                        # 고칠 때마다 같은 번호의 새 줄
    for bad in ({"name": "C사"}, {"type": "person"}, {"label": "internal"}, {"at": "x"},
                {"supersedes": b}):
        with pytest.raises(ValueError):
            store.update_entity(ws, a, **bad)
    with pytest.raises(ValueError):
        store.update_entity(ws, "e000099", attrs={})
    # 모양이 틀린 뒷줄은 건너뛰고 앞선 맞는 줄이 현재다
    jsonl.append(ws.entities_file, {"entity_id": a, "type": "planet", "name": "A사", "label": "public"})
    assert store.get_entity(ws, a)["first_claim"] == "c000003"


def test_add_code_confirms_candidate_and_rejects_others(ws) -> None:
    a = store.add_entity(ws, type="company", name="A사", label="internal")
    b = store.add_entity(ws, type="company", name="B사", codes={"corp_code": "00000009"}, label="public")
    store.update_entity(ws, a, code_candidates=[
        {"key": "corp_code", "value": "00000001", "name": "A사", "call_id": "k000002"},
        {"key": "corp_code", "value": "00000002", "name": "A사홀딩스", "call_id": "k000002"},
        {"key": "stock_code", "value": "000001", "call_id": "k000002"}])
    with pytest.raises(ValueError):
        store.add_code(ws, a, "corp_code", "00000001", None)              # 표시가 없다
    with pytest.raises(ValueError):
        store.add_code(ws, a, "corp_code", "00000009", "public")          # 다른 개체의 식별자
    e = store.add_code(ws, a, "corp_code", "00000001", "public")
    assert e["entity_id"] == a and e["codes"] == {"corp_code": "00000001"}
    assert e["code_labels"] == {"corp_code": "public"}
    st = {(c["key"], c["value"]): c["status"] for c in e["code_candidates"]}
    assert st == {("corp_code", "00000001"): "confirmed", ("corp_code", "00000002"): "rejected",
                  ("stock_code", "000001"): "candidate"}
    with pytest.raises(ValueError):
        store.add_code(ws, a, "corp_code", "00000002", "public")          # 같은 키에 다른 값
    # 같은 값을 다시 더하면 표시만 합친다(한번 internal이면 internal)
    assert store.add_code(ws, a, "corp_code", "00000001", "internal")["code_labels"]["corp_code"] == "internal"
    assert store.add_code(ws, a, "corp_code", "00000001", "public")["code_labels"]["corp_code"] == "internal"
    # 없는 키의 표시는 개체의 표시로 본다
    assert store.code_label(store.get_entity(ws, b), "corp_code") == "public"
    assert store.code_label(store.get_entity(ws, a), "stock_code") == "internal"
    with pytest.raises(ValueError):                                       # codes에 없는 키의 표시
        store.update_entity(ws, a, code_labels={"stock_code": "public"})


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
