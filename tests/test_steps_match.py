"""T10: `match` 걸음. 모델은 후보 번호나 none만 내고, 번호표 밖의 번호는 받지 않는다."""

from __future__ import annotations

from telescope_cli.ledger import match as match_mod
from telescope_cli.ledger import store as ledger_store
from telescope_cli.steps import match as match_step
from telescope_cli.steps.base import run_step
from tests.t06env import add_fact, adapters, make_env, node, step_ctx


def _bundle(env):
    n = node(env, "A사의 매출은 어느 항목과 같은가", kind="match")
    left = add_fact(env, n.node_id, f"{env.pub_doc}#s0001.u001")
    cand = add_fact(env, n.node_id, f"{env.pub_doc}#s0002.u001")
    ev = match_mod.evaluate(env.ws, ledger_store.view(env.ws), left, [cand])
    b = match_step.build(env.ws, n, {"left": left, "cands": [cand], "evaluation": ev})
    return b, cand


def _run(env, b, reply):
    _, _, llms = adapters(reply)
    return run_step(match_step.SPEC, b, step_ctx(env, llms))


def test_pick_candidate_and_none(tmp_path) -> None:
    env = make_env(tmp_path)
    b, cand = _bundle(env)
    h = b.meta["cand_handles"][0]
    r = _run(env, b, {"pick": h, "rejected": []})
    assert match_step.pick_of(r, b) == cand
    r = _run(env, b, {"pick": "none", "rejected": []})
    assert match_step.pick_of(r, b) is None


def test_out_of_list_fails(tmp_path) -> None:
    env = make_env(tmp_path)
    b, _ = _bundle(env)
    r = _run(env, b, {"pick": "C99", "rejected": []})
    assert r.outcome == "failed" and match_step.pick_of(r, b) is False
