from telescope_cli.report.check import check_step_text, check_text, to_real
from telescope_cli.steps.bundle import Handles


def _handles() -> Handles:
    h = Handles()
    h.issue("C", "c000030")
    h.issue("E", "e000001")
    return h


def test_placeholders_pass_and_convert() -> None:
    h = _handles()
    text = "{E1}의 연간 매출은 {C1.value} 수준으로 본다."
    assert check_text(text, h) is None
    assert to_real(text, h) == "{e000001}의 연간 매출은 {c000030.value} 수준으로 본다."


def test_digit_outside_placeholder_is_bad_text() -> None:
    assert check_text("매출은 1,200억원이다", _handles()) == "bad_text"
    assert check_text("{C1.period}에 3배가 된다", _handles()) == "bad_text"


def test_unknown_handle_and_bad_field() -> None:
    h = _handles()
    assert check_text("{C9.value}로 본다", h) == "bad_handle"
    assert check_text("{E1.value}로 본다", h) == "bad_text"
    assert check_text("{C1.secret}로 본다", h) == "bad_text"


def test_proper_noun_must_be_allowed() -> None:
    h = _handles()
    assert check_text("B사와의 거래가 늘 것으로 본다", h) == "bad_text"
    assert check_text("B사와의 거래가 늘 것으로 본다", h, ["주요 매출처는 B사다"]) is None
    extra = {"claims": {"C1": {"quote": "주요 매출처는 B사다", "item": "매출처"}}, "names": []}
    assert check_step_text("B사와의 거래가 {C1.value} 수준이다", h, extra) is None
    assert check_step_text("Q사와의 거래가 {C1.value} 수준이다", h, extra) == "bad_text"


# ---------------------------------------------------------------- T07: 보고 문장 규칙 1, 4, 8


def _ledger_env(tmp_path):
    from tests.t06env import add_fact, make_env, node
    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 어디에 있나", target={"entities": [env.ent_a]})
    actual = add_fact(env, n.node_id, f"{env.pub_doc}#s0002.u003", subject=env.ent_a)
    outlook = add_fact(env, n.node_id, f"{env.pub_doc}#s0003.u002", subject=env.ent_a, nature="outlook")
    return env, n, actual, outlook


def _check(env, text, mapping, claims):
    from telescope_cli.ledger import store as ledger_store
    from telescope_cli.notes import store as notes_store
    from telescope_cli.report.check import check_sentence
    ents = {e["entity_id"]: e for e in notes_store.current_entities(env.ws)}
    return check_sentence({"text": text, "handles": mapping, "claims": claims, "by": "model"},
                          ledger_store.view(env.ws), ents)


def test_sentence_rules_pass_fill_and_drop(tmp_path) -> None:
    from telescope_cli.ledger import store as ledger_store
    from telescope_cli.ops import claims as claim_ops
    env, n, actual, outlook = _ledger_env(tmp_path)
    ok, why = _check(env, "{E1}: {C1.value}", {"C1": actual, "E1": env.ent_a}, [actual])
    assert why is None and ok["tag"] == "fact" and "1,200" in ok["text"] and ok["claims"] == [actual]
    # 자리표시 밖의 숫자
    assert _check(env, "매출은 1,200억원", {"C1": actual}, [actual]) == (None, "bad_text")
    # 없는 주장
    assert _check(env, "{C1.value}", {"C1": "c999999"}, ["c999999"])[1] == "claim_missing"
    # outlook 사실은 머리말과 fact_stated
    ok, _ = _check(env, "{C1.value}", {"C1": outlook}, [outlook])
    assert ok["tag"] == "fact_stated" and "밝힌 전망" in ok["text"]
    # actual과 섞으면 버린다
    assert _check(env, "{C1.value} {C2.value}", {"C1": actual, "C2": outlook}, [actual, outlook])[1] == "mixed_stated"
    # 사실과 전제를 섞으면 버린다(규칙 4)
    prem = claim_ops.premise(env.ws, "매출이 줄어든다고 들었다")["claim"]["claim_id"]
    assert _check(env, "{C1.value} {C2.value}", {"C1": actual, "C2": prem}, [actual, prem])[1] == "mixed_kinds"
    # 재검토 표시
    ledger_store.add_mark(env.ws, actual, "review_needed", by="code", reason="corpus_changed")
    assert _check(env, "{C1.value}", {"C1": actual}, [actual])[1] == "review_needed"



def test_contains_internal_counts_conflict_partner(tmp_path) -> None:
    """불일치의 상대 주장이 internal이면 보고에 그 인용이 실리므로 contains_internal이 참이다."""
    from telescope_cli.agenda import close
    from telescope_cli.ledger import store as ls
    from telescope_cli.report import build
    from tests.t06env import add_fact, make_env, node

    env = make_env(tmp_path)
    n = node(env, "A사의 매출은 얼마인가")
    pub = add_fact(env, n.node_id, f"{env.pub_doc}#s0001.u001", subject=env.ent_a)
    close.apply(env.ws, n.node_id)
    intl = add_fact(env, None, f"{env.int_doc}#s0002.u001", subject=env.ent_a)
    ls.add_mark(env.ws, pub, "link", by="code", link_to=intl, relation="conflicts")
    rep = build.build(env.ws, None, n.node_id, write=False)
    assert any(s["claims"] == [pub] for s in rep["sentences"]), rep["sentences"]
    assert any(e["claim_id"] == intl for e in rep["evidence"])
    assert rep["contains_internal"] is True


def test_calc_and_estimate_value_keep_scale() -> None:
    """계산과 추정의 `{C.value}`는 배수를 함께 보인다. 배수를 빼면 백만 배 틀린 수가 된다."""
    from telescope_cli.report.check import claim_field
    calc = {"kind": "calc", "result": {"value": "5000", "unit": "원", "scale": "1000000"}}
    assert claim_field(calc, "value") == "5000백만원"
    assert claim_field({"kind": "calc", "result": {"value": "12.5", "unit": "%", "scale": "1"}}, "value") == "12.5%"
    est = {"kind": "estimate", "value": {"num": "30", "low": None, "high": None, "label": None},
           "unit": "원", "scale": "100000000"}
    assert claim_field(est, "value") == "30억원"
    assert claim_field({**est, "unit": "unknown", "scale": "unknown"}, "value") == "30"


def test_quote_value_must_end_the_sentence(tmp_path) -> None:
    """수치가 아닌 사실의 `{C.value}`는 인용 문장 전체다. 그 뒤에 글이 이어지면 문장이 겹치므로 버린다."""
    env, n, actual, _ = _ledger_env(tmp_path)
    ok, why = _check(env, "항목의 값은 {C1.value}이다.", {"C1": actual}, [actual])
    assert ok is None and why == "value_not_numeric"
    ok, why = _check(env, "{E1}: {C1.value}", {"C1": actual, "E1": env.ent_a}, [actual])
    assert why is None and ok["text"].endswith("다.") and not ok["text"].endswith(".이다.")
    ok, why = _check(env, "근거 문장은 {C1.value}", {"C1": actual}, [actual])
    assert why is None
