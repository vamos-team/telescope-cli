"""T07 멈춤 기준(drafts/stop-criteria-proposal의 T07 단계): 정보 열쇠, 전파 1회, 시계, 멈춤 종류."""

from __future__ import annotations

from dataclasses import dataclass, field

from telescope_cli.loop import bounds


def test_info_key_same_value_other_doc_is_not_new():
    a = {"kind": "fact", "subject": "e1", "item": "매출", "period": "2026Q3", "num": {"value": "1200", "basis": None},
         "loc": "d1#s1.u1"}
    b = dict(a, loc="d2#s4.u2", claim_id="c2")
    assert bounds.new_keys([a], [b]) == set()
    c = dict(a, num={"value": "1300", "basis": None})
    assert bounds.new_keys([a], [c])


def test_horizon():
    assert bounds.horizon_end("2026-12-05") == "2028-12-05"
    assert bounds.beyond_horizon("2029", "2026-12-05")
    assert not bounds.beyond_horizon("2027Q2", "2026-12-05")
    assert not bounds.beyond_horizon("2020", "2026-12-05")
    assert not bounds.beyond_horizon(None, "2026-12-05")


@dataclass
class _Opt:
    action: str
    args: dict = field(default_factory=dict)


def test_cut_option_already_propagated():
    assert bounds.cut_option(_Opt("neighbors", {"entity": "e1"}), {"e1"}, set()) == "already_propagated"
    assert bounds.cut_option(_Opt("neighbors", {"entity": "e2"}), {"e1"}, set()) is None
    key = ("e1", "dart", "2026")
    assert bounds.cut_option(_Opt("find_source", {"entity": "e1", "connector": "dart", "period": "2026"}), set(),
                             {key}) == "already_propagated"
    assert bounds.cut_option(_Opt("search", {}), {"e1"}, {key}) is None


def test_stop_kind():
    assert bounds.stop_kind("limit_calls", "open", []) == "budget"
    assert bounds.stop_kind("all_closed", "answered", []) == "answered"
    assert bounds.stop_kind("waiting_user", "hold", []) == "waiting"
    assert bounds.stop_kind("user_stop", "open", []) == "user"


def test_input_hash_changes_with_corpus(tmp_path):
    from pathlib import Path

    from telescope_cli.ops import material
    from tests.t06env import make_env
    env = make_env(tmp_path)
    h1 = bounds.input_hash(env.ws)
    assert h1 == bounds.input_hash(env.ws)
    material.add(env.ws, Path(__file__).parent / "fixtures" / "loop" / "extra.xml", date="2026-11-01", label="public")
    assert bounds.input_hash(env.ws) != h1


def test_stop_kind_frontier_and_user():
    # 01의 표 6: 실행의 no_new_claims와 열쇠 기준 idle로 멈춘 마디는 frontier
    assert bounds.stop_kind("no_new_claims", "open", []) == "frontier"
    assert bounds.stop_kind("no_new_claims", "open", ["no_new_claims"]) == "frontier"
    assert bounds.stop_kind("all_closed", "hold", ["no_new_claims"]) == "frontier"
    # step_failures가 섞이면 budget(표 7), 예산 사유면 budget(표 5)
    assert bounds.stop_kind("all_closed", "hold", ["no_new_claims", "step_failures"]) == "budget"
    assert bounds.stop_kind("no_new_claims", "open", ["node_steps"]) == "budget"
    # 끝난 실행 없이 만든 보고는 user(표 2)
    assert bounds.stop_kind(None, "open", []) == "user"


def test_derived_claims_have_no_key():
    """입력 조합만 바꾼 계산이나 scenario만 바꾼 추정은 새 정보가 아니다."""
    calc1 = {"kind": "calc", "subject": "e1", "inputs": {"a": "c1", "b": "c2"}}
    calc2 = dict(calc1, inputs={"a": "c1", "b": "c3"})
    est1 = {"kind": "estimate", "node_id": "a1", "scenario": {"variable": "v", "branch": "1"}}
    est2 = dict(est1, scenario={"variable": "v", "branch": "2"})
    for c in (calc1, est1, {"kind": "proposal"}, {"kind": "match"}, {"kind": "absence"}):
        assert bounds.info_key(c) is None
    assert bounds.new_keys([est1, calc1], [est2, calc2]) == set()
    # 수치 사실의 열쇠에는 값이 들어가지 않는다
    a = {"kind": "fact", "subject": "e1", "item": "매출", "period": "2026Q3", "num": {"value": "1200", "basis": None}}
    assert bounds.info_key(a) == bounds.info_key(dict(a, num={"value": "1300", "basis": None}))


def test_branch_cut_horizon_and_rounds():
    assert bounds.question_periods("2035년 3분기 매출은 얼마인가") == ["2035Q3"]
    kw = dict(as_of="2026-12-05", quarters=8, max_rounds=2)
    assert bounds.branch_cut(question="2035년 매출은 어떤가", round_=0, **kw) == "out_of_horizon"
    assert bounds.branch_cut(question="2027년 매출은 어떤가", round_=0, **kw) is None
    assert bounds.branch_cut(question="매출은 어떤가", round_=3, **kw) == "max_rounds"
    assert bounds.branch_cut(question="매출은 어떤가", round_=1, target="e1", done_entities={"e1"},
                             **kw) == "already_propagated"
