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


def test_ensure_label_is_given_label(ws) -> None:
    e = resolve.ensure(ws, "내부 이름", "other", None, "internal")
    assert store.get_entity(ws, e)["label"] == "internal"
