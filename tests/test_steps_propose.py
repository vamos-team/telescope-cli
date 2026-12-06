from __future__ import annotations

import pytest

from telescope_cli.actions.registry import execute
from telescope_cli.ledger import store as ledger_store
from telescope_cli.ledger.schema import Ctx
from telescope_cli.steps import estimate, propose
from telescope_cli.steps.base import run_step
from tests.fakes import Repeater
from tests.t06env import make_env, step_ctx
from tests.test_steps_estimate import GOOD, _ready


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def _with_estimate(env):
    n, cid, k, follow = _ready(env)
    b = estimate.build(env.ws, n, follow)
    res = run_step(estimate.SPEC, b, step_ctx(env, {"api-a": Repeater(GOOD, alias="api-a", external=True)}))
    eid = ledger_store.append(env.ws, estimate.to_requests(res, b, n),
                              Ctx(node_id=n.node_id, run_id="r-0001", step_id="r-0001:0002",
                                  bundle_label=res.record["label"])).claim_id
    return n, cid, k, eid


def test_propose_request(env) -> None:
    n, cid, k, eid = _with_estimate(env)
    d = execute(env.ws, n, "draft_proposal", {}, "ask")
    pb = propose.build(env.ws, n, d.follow.inputs)
    eh = next(h for h, v in pb.handles.as_dict().items() if v == eid)
    ch = next(h for h, v in pb.handles.as_dict().items() if v == cid)
    ok_reply = {"based_on": [eh], "counter": [], "unverified": ["상대방의 동의"], "text": "{E1}은 생산 계획을 다시 본다"}
    pres = run_step(propose.SPEC, pb, step_ctx(env, {"api-a": Repeater(ok_reply, alias="api-a", external=True)}))
    preq = propose.to_requests(pres, pb, n)
    assert preq["based_on"] == [eid] and preq["counter"]["calls"] == [k]
    bad = run_step(propose.SPEC, pb, step_ctx(env, {"api-a": Repeater({**ok_reply, "based_on": [ch]},
                                                                    alias="api-a", external=True)}))
    assert bad.outcome == "failed" and bad.fail_reason == "out_of_list"
    assert getattr(ledger_store.append(env.ws, preq, Ctx(node_id=n.node_id, run_id="r-0001", step_id="r-0001:0003",
                                                         bundle_label=pres.record["label"])), "claim_id", None)
