from __future__ import annotations

import pytest

from telescope_cli.actions.registry import ActionCtx, execute, finish_read, log_call
from tests.t06env import make_env, node, set_limit


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def test_search_excludes_after_as_of(env) -> None:
    n = node(env, "매출은 얼마인가")
    r = execute(env.ws, n, "search", {"queries": ["매출", "LATERMARK"]}, "ask")
    assert r.call["ok"] and r.call["results"]
    assert not any(x.startswith(env.later_doc) for x in r.call["results"])
    assert r.call["corpus_rev"] and r.call["query_label"] == "public"


def test_read_split_over_two_reads(env) -> None:
    n = node(env, "매출은 얼마인가")
    target = next(x for x in execute(env.ws, n, "search", {"queries": ["ZQXCANARYBODY"]}, "ask").call["results"])
    set_limit(env.ws, max_chunks_per_read=1)
    r1 = execute(env.ws, n, "read", {"target": target}, "ask", ActionCtx(chunk_chars=40))
    assert len(r1.follow.inputs["chunks"]) == 1 and r1.call["read"]["chunks_skipped"] >= 1
    log_call(env.ws, finish_read(r1.call, follow="ok"))
    r2 = execute(env.ws, n, "read", {"target": target}, "ask", ActionCtx(chunk_chars=40))
    assert r2.skipped is None
    assert r2.follow.inputs["chunks"][0]["index"] != r1.follow.inputs["chunks"][0]["index"]


def test_outline_and_recall(env) -> None:
    n = node(env, "매출은 얼마인가")
    o = execute(env.ws, n, "outline", {"doc": env.pub_doc}, "ask")
    assert o.call["ok"] and len(o.call["results"]) >= 2
    r = execute(env.ws, n, "recall", {"queries": ["매출"]}, "ask")
    assert r.call["ok"] and r.call["results"] == []
