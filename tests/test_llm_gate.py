from __future__ import annotations

import builtins
from pathlib import Path

import pytest

from telescope_cli.llm import gate
from telescope_cli.llm.gate import GateBlocked, Route, check_label, estimate_tokens, route, send
from telescope_cli.steps.bundle import Bundle, mask_card
from tests.conftest import make_settings
from tests.fakes import FakeLLM


def bundle(*items, focus=None):
    b = Bundle(focus_label=focus)
    for text, label in items:
        b.add(text, label)
    return b


PUB = bundle(("공개 글", "public"), focus="public")
INT = bundle(("공개 글", "public"), ("내부 글", "internal"), focus="public")
INT_FOCUS = bundle(("내부 질문", "internal"), focus="internal")


def test_check_label_four_combinations() -> None:
    assert check_label("public", False) is None
    assert check_label("public", True) is None
    assert check_label("internal", False) is None
    assert check_label("internal", True) == "blocked_label"
    with pytest.raises(ValueError):
        check_label("secret", True)


# ---------------------------------------------------------------- route: 01의 표 여섯 줄


def test_row1_local_goes_to_internal_model(gate_config) -> None:
    s = make_settings(mode="local")
    for step in gate.STEP_TYPES:
        for b in (PUB, INT, INT_FOCUS):
            assert route(step, "investigate", b, "local", s, gate_config) == Route("local-a", False)


def test_row2_external_public_bundle_uses_role_alias(gate_config) -> None:
    s = make_settings(roles={"extract": "api-b"})
    assert route("extract", "extract", PUB, "external", s, gate_config) == Route("api-b", False)
    assert route("plan", "agenda", PUB, "external", s, gate_config) == Route("api-a", False)


def test_row3_internal_bundle_with_non_external_role_alias(gate_config) -> None:
    s = make_settings(roles={"extract": "local-b", "agenda": "local-b"})
    assert route("extract", "extract", INT, "external", s, gate_config) == Route("local-b", False)
    assert route("plan", "agenda", INT_FOCUS, "external", s, gate_config) == Route("local-b", False)


def test_row4_internal_focus_plan_choose_unmasked_internal_model(gate_config) -> None:
    s = make_settings()
    for step in ("plan", "choose"):
        assert route(step, "agenda", INT_FOCUS, "external", s, gate_config) == Route("local-a", False)
    none = make_settings(internal_model=None)
    for step in ("plan", "choose"):
        with pytest.raises(GateBlocked) as e:
            route(step, "agenda", INT_FOCUS, "external", none, gate_config)
        assert e.value.reason == "blocked_label"


def test_row5_public_focus_masked(gate_config) -> None:
    s = make_settings()
    for step in ("interpret", "plan", "choose"):
        assert route(step, "agenda", INT, "external", s, gate_config) == Route("api-a", True)
    # internal_model이 없어도 가림 보기로 간다
    assert route("plan", "agenda", INT, "external", make_settings(internal_model=None), gate_config) == \
        Route("api-a", True)


def test_row6_other_steps_internal_model_or_blocked(gate_config) -> None:
    s = make_settings()
    others = [t for t in gate.STEP_TYPES if t not in gate.MASKABLE]
    assert len(others) == 10
    for step in others:
        assert route(step, "extract", INT, "external", s, gate_config) == Route("local-a", False)
        with pytest.raises(GateBlocked) as e:
            route(step, "extract", INT, "external", make_settings(internal_model=None), gate_config)
        assert e.value.reason == "blocked_label"
    # 대상의 표시를 모르는 가림 대상 걸음은 가리지 않는다
    unknown = bundle(("내부", "internal"))
    assert route("choose", "investigate", unknown, "external", s, gate_config) == Route("local-a", False)


def test_route_reads_no_files(gate_config, monkeypatch) -> None:
    def boom(*a, **k):
        raise AssertionError("route가 파일을 읽었다")

    monkeypatch.setattr(builtins, "open", boom)
    monkeypatch.setattr(Path, "read_text", boom)
    monkeypatch.setattr(Path, "read_bytes", boom)
    s = make_settings()
    assert route("plan", "agenda", INT, "external", s, gate_config).masked
    assert route("plan", "agenda", INT, "local", make_settings(mode="local"), gate_config).alias == "local-a"


def test_route_rejects_unknown_step_role_mode(gate_config) -> None:
    s = make_settings()
    with pytest.raises(ValueError):
        route("summary", "agenda", PUB, "external", s, gate_config)
    with pytest.raises(ValueError):
        route("plan", "boss", PUB, "external", s, gate_config)
    with pytest.raises(ValueError):
        route("plan", "agenda", PUB, "hybrid", s, gate_config)


# ---------------------------------------------------------------- send


MSG = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]


def _send(ws, config, b, alias, llm, *, mode="external", settings=None, messages=MSG, **kw):
    return send(b, alias, ws, config, llm, messages=messages, schema={}, mode=mode,
                settings=settings or make_settings(mode=mode), **kw)


def test_send_ok_returns_what_was_used(gate_ws, gate_config) -> None:
    llm = FakeLLM(['{"a": 1}'], alias="api-a", external=True)
    sent = _send(gate_ws, gate_config, PUB, "api-a", llm)
    assert sent.reply.text == '{"a": 1}' and sent.alias == "api-a" and sent.external and sent.mode == "external"
    assert not sent.masked and sent.masked_count == 0 and llm.calls == 1


def test_send_external_not_allowed(gate_ws, gate_config) -> None:
    llm = FakeLLM([], alias="api-a", external=True)
    for settings, mode in ((make_settings(mode="local"), "local"),
                           (make_settings(mode="local", allow_external=False), "local")):
        with pytest.raises(GateBlocked) as e:
            send(PUB, "api-a", gate_ws, gate_config, llm, messages=MSG, schema={}, mode=mode, settings=settings)
        assert e.value.reason == "external_not_allowed"
    assert llm.calls == 0


def test_send_blocked_label(gate_ws, gate_config) -> None:
    llm = FakeLLM([], alias="api-a", external=True)
    with pytest.raises(GateBlocked) as e:
        _send(gate_ws, gate_config, INT, "api-a", llm)
    assert e.value.reason == "blocked_label"
    with pytest.raises(GateBlocked) as e:
        _send(gate_ws, gate_config, PUB, "api-a", llm, label="internal")    # NOTES.md를 붙인 글
    assert e.value.reason == "blocked_label"
    assert llm.calls == 0
    # 내부 별칭은 internal 묶음을 받는다
    inside = FakeLLM(['{}'], alias="local-a")
    _send(gate_ws, gate_config, INT, "local-a", inside)
    assert inside.calls == 1


def test_send_over_budget(gate_ws, gate_config) -> None:
    llm = FakeLLM([], alias="local-a")
    big = [{"role": "system", "content": "s"}, {"role": "user", "content": "가" * 16002}]    # 8000 토큰 × 2.0자
    with pytest.raises(GateBlocked) as e:
        _send(gate_ws, gate_config, PUB, "local-a", llm, messages=big)
    assert e.value.reason == "over_budget" and llm.calls == 0


def test_send_rereads_toml_mode_before_external_call(gate_ws, gate_config) -> None:
    s = gate_ws.settings
    s.mode = "local"
    gate_ws.save_settings(s)
    llm = FakeLLM(['{}'], alias="api-a", external=True)
    with pytest.raises(GateBlocked) as e:
        # 주기를 시작할 때 읽은 모드(ctx.mode)는 external이다
        send(PUB, "api-a", gate_ws, gate_config, llm, messages=MSG, schema={}, mode="external",
             settings=make_settings())
    assert e.value.reason == "external_not_allowed" and llm.calls == 0
    # 내부 별칭으로 가는 호출은 다시 읽은 모드와 관계없다
    inside = FakeLLM(['{}'], alias="local-a")
    send(PUB, "local-a", gate_ws, gate_config, inside, messages=MSG, schema={}, mode="external",
         settings=make_settings())
    assert inside.calls == 1


def test_local_internal_model_that_is_external(gate_ws, gate_config) -> None:
    s = make_settings(mode="local", internal_model="api-b")
    r = route("extract", "extract", PUB, "local", s, gate_config)
    assert r.alias == "api-b"
    llm = FakeLLM([], alias="api-b", external=True)
    with pytest.raises(GateBlocked) as e:
        send(PUB, r.alias, gate_ws, gate_config, llm, messages=MSG, schema={}, mode="local", settings=s)
    assert e.value.reason == "external_not_allowed" and llm.calls == 0


def test_masked_view_label_checked(gate_ws, gate_config) -> None:
    b = Bundle(focus_label="public")
    h = b.handles.issue("D", "local-20261128-0123abcd")
    b.add("내부 문서 제목", "internal", handle=h, card=mask_card(h, "document"))
    view = b.masked_view()
    assert view.label == "public"
    llm = FakeLLM(['{}'], alias="api-a", external=True)
    sent = _send(gate_ws, gate_config, view, "api-a", llm)
    assert sent.masked and sent.masked_count == 1
    # 가림 보기라고 표시했는데 internal 항목이 남은 묶음은 막는다
    bad = Bundle(focus_label="public", is_masked=True)
    bad.add("내부", "internal")
    with pytest.raises(GateBlocked) as e:
        _send(gate_ws, gate_config, bad, "local-a", FakeLLM([], alias="local-a"))
    assert e.value.reason == "blocked_label"


# ---------------------------------------------------------------- 토큰 추정


def test_estimate_tokens_uses_actual_ratio(gate_config) -> None:
    assert estimate_tokens("가" * 100, "local-a", gate_config) == 50          # 2.0자/토큰
    steps = [
        {"event": "step", "model": "local-a", "tokens_in": 100, "retried": False,
         "messages": [{"role": "user", "content": "가" * 400}]},                 # 4.0자/토큰
        {"event": "step", "model": "local-a", "tokens_in": 100, "retried": False,
         "messages": [{"role": "user", "content": "가" * 200}]},                 # 2.0자/토큰
        {"event": "step", "model": "api-a", "tokens_in": 1, "messages": [{"role": "user", "content": "x" * 99}]},
        {"event": "step", "model": "local-a", "tokens_in": None, "messages": []},
    ]
    assert estimate_tokens("가" * 300, "local-a", gate_config, steps) == 100   # 평균 3.0자/토큰
    assert estimate_tokens("", "local-a", gate_config, steps) == 0


def test_send_label_argument_cannot_lower_bundle_label(gate_ws, gate_config) -> None:
    llm = FakeLLM([], alias="api-a", external=True)
    with pytest.raises(GateBlocked) as e:
        _send(gate_ws, gate_config, INT, "api-a", llm, label="public")
    assert e.value.reason == "blocked_label" and llm.calls == 0
