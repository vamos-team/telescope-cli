"""T07 한도 계수기: 실행 기록을 접어서 센다."""

from __future__ import annotations

from telescope_cli import runlog
from telescope_cli.loop.limits import Counters, step_calls
from telescope_cli.workspace import Limits


def test_step_calls():
    assert step_calls({"model": None}) == 0
    assert step_calls({"model": "a", "fail_reason": "blocked_label"}) == 0
    assert step_calls({"model": "a", "retried": True}) == 2
    assert step_calls({"model": "a"}) == 1


def test_exceeded_with_reserve():
    lim = Limits(max_model_calls=10, max_fetch=2)
    c = Counters(model_calls=7)
    assert c.exceeded(lim) is None
    assert c.exceeded(lim, reserve=3) == "limit_calls"
    assert c.calls_left(lim, 2) == 1
    assert Counters(fetch=2).exceeded(lim) == "limit_fetch"
    assert Counters().exceeded(lim) is None


def test_from_run_folds_log(tmp_path):
    from tests.t06env import make_env
    env = make_env(tmp_path)
    run = runlog.start_run(env.ws, root=None, roles={}, prompt_hashes={}, config=env.config)
    from telescope_cli.loop.machine import aborted_record
    rec = aborted_record(f"{run.run_id}:0001")
    rec.update(model="local-a", outcome="failed", fail_reason="schema", retried=True)
    runlog.write_step(env.ws, run.run_id, rec, env.config)
    c = Counters.from_run(env.ws, run.run_id, env.config)
    assert (c.steps, c.steps_failed, c.model_calls) == (1, 1, 2)
