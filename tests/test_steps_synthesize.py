from __future__ import annotations

import pytest

from telescope_cli.steps import synthesize
from telescope_cli.steps.base import run_step
from tests.fakes import Repeater
from tests.t06env import make_env, step_ctx
from tests.test_steps_propose import _with_estimate


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)



def test_synthesize_candidates(env) -> None:
    n, cid, k, eid = _with_estimate(env)
    sb = synthesize.build(env.ws, n, child_sentences=[("하위 문장", "public")])
    sh = next(h for h, v in sb.handles.as_dict().items() if v == cid)
    sres = run_step(synthesize.SPEC, sb, step_ctx(env, {"api-a": Repeater(
        {"sentences": [{"text": "{E1}의 매출은 {" + sh + ".value}이다", "claims": [sh], "tag": "fact"},
                       {"text": "엉뚱", "claims": ["C99"], "tag": "fact"}]}, alias="api-a", external=True)}))
    out = synthesize.to_requests(sres, sb)
    assert [s["claims"] for s in out] == [[cid]] and sres.outcome == "partial"
