from __future__ import annotations

from telescope_cli.notes import resolve, store


def test_normalize_name() -> None:
    n = resolve.normalize_name
    assert n("㈜에이사") == n("에이사 주식회사") == n("에이 사") == "에이사"
    assert n("ＡＢＣ Inc.") == n("abc") == n("ABC Co., Ltd.") == "abc"
    assert n("Costco") == "costco"           # 이름 안의 co는 떼지 않는다
    assert n("(유)가나") == "가나"


def test_resolve_order_codes_alias_name(ws) -> None:
    a = store.add_entity(ws, type="company", name="가나 주식회사", codes={"corp_code": "00000001"}, label="public")
    b = store.add_entity(ws, type="company", name="다라", label="public")
    store.set_alias(ws, "가나코", b, "public")
    # ① 식별자: 키와 관계없이 값이 같으면 그 개체(이름이 달라도)
    assert resolve.resolve(ws, "엉뚱한 이름", codes={"entity_code": "00000001"}) == a
    # ② 별칭이 이름보다 먼저
    assert resolve.resolve(ws, "가나코") == b
    # ③ 정규화한 이름
    assert resolve.resolve(ws, "㈜가나") == a
    assert resolve.resolve(ws, "가나", type="person") is None
    assert resolve.resolve(ws, "가나", type="company") == a
    # ④ 없으면 None. 비슷한 이름은 합치지 않는다
    assert resolve.resolve(ws, "가나다") is None
    assert resolve.resolve(ws, "가") is None
    assert resolve.resolve(ws, "") is None


def test_ensure_creates_once(ws) -> None:
    a = resolve.ensure(ws, "마바사", "company", None, "public")
    assert resolve.ensure(ws, "마바사 주식회사", "company", None, "public") == a
    assert resolve.ensure(ws, "마바사", "company", {"entity_code": "9"}, "public") == a
    c = resolve.ensure(ws, "마바사아", "company", None, "public")
    assert c != a and len(store.current_entities(ws)) == 2
    assert store.get_entity(ws, c)["label"] == "public"


def test_ensure_adds_code_to_name_only_entity(ws) -> None:
    a = resolve.ensure(ws, "마바사", "company", None, "public")
    # 이름만으로 만든 개체에 나중에 식별자를 주면 같은 번호로 붙는다
    assert resolve.ensure(ws, "마바사", "company", {"entity_code": "9"}, "internal") == a
    e = store.get_entity(ws, a)
    assert e["codes"] == {"entity_code": "9"} and e["code_labels"] == {"entity_code": "internal"}
    assert e["label"] == "public"                                         # 이름의 표시는 그대로
    assert resolve.resolve(ws, None, codes={"entity_code": "9"}) == a
    # 별칭으로 찾아도 같다
    store.set_alias(ws, "엠비에스", a, "public")
    assert resolve.ensure(ws, "엠비에스", "company", {"corp_code": "77"}, "public") == a
    assert store.get_entity(ws, a)["codes"] == {"entity_code": "9", "corp_code": "77"}
    assert len(store.current_entities(ws)) == 1


def test_ensure_conflicting_code_makes_new_entity(ws) -> None:
    a = resolve.ensure(ws, "마바사", "company", {"entity_code": "9"}, "public")
    b = resolve.ensure(ws, "마바사", "company", {"entity_code": "8"}, "public")
    assert b != a and store.get_entity(ws, b)["codes"] == {"entity_code": "8"}
    assert store.get_entity(ws, a)["codes"] == {"entity_code": "9"}       # 앞 개체는 바뀌지 않는다
    # 식별자로는 각자에게, 이름만으로는 번호가 앞선 개체로 풀린다
    assert resolve.ensure(ws, "마바사", "company", {"entity_code": "8"}, "public") == b
    assert resolve.resolve(ws, "마바사") == a


def test_ensure_label_is_given_label(ws) -> None:
    e = resolve.ensure(ws, "내부 이름", "other", None, "internal")
    assert store.get_entity(ws, e)["label"] == "internal"


def test_malformed_alias_entries_are_skipped(ws) -> None:
    import json

    import pytest
    a = store.add_entity(ws, type="company", name="가나", label="public")
    ws.notes_dir.mkdir(parents=True, exist_ok=True)
    ws.aliases_file.write_text(json.dumps({"갑": "e000001", "을": ["e000001"], "병": {"label": "public"},
                                           "정": {"entity_id": a, "label": "public"}}), encoding="utf-8")
    with pytest.warns(UserWarning):
        assert resolve.resolve(ws, "갑") is None and resolve.resolve(ws, "정") == a
    with pytest.warns(UserWarning):
        store.set_alias(ws, "무", a, "public")
    raw = json.loads(ws.aliases_file.read_text(encoding="utf-8"))
    assert raw["갑"] == "e000001" and raw["무"]["entity_id"] == a              # 틀린 줄도 지우지 않는다
    with pytest.warns(UserWarning), pytest.raises(ValueError):
        store.set_alias(ws, "갑", a, "public")
