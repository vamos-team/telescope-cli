from __future__ import annotations

import pytest

from telescope_cli.actions.registry import execute, finish_read, log_call
from telescope_cli.loop import policy
from tests.t06env import log_search, make_env, node


def _opts(env, n, **kw):
    return policy.options(env.ws, n, "ask", mode="external", settings=env.ws.settings, config=env.config, **kw)


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def test_deterministic_order_base_search_first_ask_user_last(env) -> None:
    n = node(env, "A사의 매출 구조는 어떠한가", target={"entities": [env.ent_a]})
    a, b = _opts(env, n), _opts(env, n)
    assert [(o.action, o.args, o.blanks) for o in a] == [(o.action, o.args, o.blanks) for o in b]
    assert a[0].action == "search" and not a[0].blanks
    assert a[-1].action == "ask_user"
    log_call(env.ws, execute(env.ws, n, "search", a[0].args, "ask").call)
    after = _opts(env, n)
    assert not any(o.action == "search" and not o.blanks for o in after)     # 기준 검색은 한 번만
    reads = [o for o in after if o.action == "read"]
    assert reads
    r = execute(env.ws, n, "read", reads[0].args, "ask")
    log_call(env.ws, finish_read(r.call, follow="ok"))
    assert reads[0].args not in [o.args for o in _opts(env, n) if o.action == "read"]


def test_cap_16(env) -> None:
    n = node(env, "매출은 얼마인가")
    locs = [f"{env.pub_doc}#s{i:04d}" for i in range(2, 4)] * 1
    for i in range(20):
        log_search(env, n.node_id, locs, query=f"검색{i}")
    # 읽을 구역이 둘뿐이라 문서 목차 등과 합쳐도 상한 안이다. 구역을 늘려 상한을 본다
    many = [f"{env.pub_doc}#s{i:04d}" for i in range(1, 4)] + [f"{env.int_doc}#s{i:04d}" for i in range(1, 3)]
    log_search(env, n.node_id, many * 4, query="많이")
    opts = _opts(env, n)
    assert len(opts) <= policy.MAX_OPTIONS and opts[-1].action == "ask_user"


def test_default_choice_skips_blanks(env) -> None:
    n = node(env, "매출은 얼마인가")
    opts = [o for o in _opts(env, n) if o.blanks]
    pick = policy.default_choice(opts, n)
    assert pick is not None and not (set(pick.blanks) & {"text", "kind", "refs"}) and pick.args["queries"]


def test_blocked_internal_read_without_internal_model(tmp_path) -> None:
    env = make_env(tmp_path, internal_model=None)
    n = node(env, "매출은 얼마인가")
    log_search(env, n.node_id, [f"{env.pub_doc}#s0002", f"{env.int_doc}#s0002"])
    opts = _opts(env, n)
    reads = [o.args["target"] for o in opts if o.action == "read"]
    assert f"{env.pub_doc}#s0002" in reads and f"{env.int_doc}#s0002" not in reads
    assert opts.blocked >= 1


def test_masked_drops_internal_blank_options(env) -> None:
    n = node(env, "내부 질문", label="internal")
    assert not [o for o in _opts(env, n, masked=True) if set(o.blanks) & {"queries", "text"}]
