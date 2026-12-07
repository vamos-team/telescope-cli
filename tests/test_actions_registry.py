from __future__ import annotations

import ast
from pathlib import Path

import pytest

from telescope_cli import jsonl
from telescope_cli.actions import registry
from telescope_cli.actions.registry import ActionArgError, ActionCtx, UnknownAction, execute, log_call
from tests.t06env import make_env, node, snapshot

ACTIONS = Path(__file__).resolve().parents[1] / "src" / "telescope_cli" / "actions"


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def _run_log(env, n, name, args, level="ask", **kw):
    r = execute(env.ws, n, name, args, level, ActionCtx(run_id="r-0001", **kw))
    if r.call is not None:
        log_call(env.ws, r.call)
    return r


def test_nine_registered_and_unknown_rejected() -> None:
    assert set(registry.names()) >= {"search", "outline", "read", "recall", "draft_estimate", "draft_proposal",
                                     "propose_branch", "propose_close", "ask_user"}
    with pytest.raises(UnknownAction):
        registry.get("fetch_everything")


def test_bad_args(env) -> None:
    n = node(env, "A사의 매출은 얼마인가")
    with pytest.raises(ActionArgError):
        execute(env.ws, n, "search", {"queries": []}, "ask")
    with pytest.raises(ActionArgError):
        execute(env.ws, n, "search", {"queries": ["a", "b", "c", "d", "e", "f"]}, "ask")
    with pytest.raises(ActionArgError):
        execute(env.ws, n, "read", {"target": env.pub_doc}, "ask")


def test_repeat_and_query_order(env) -> None:
    n = node(env, "A사의 매출은 얼마인가")
    first = _run_log(env, n, "search", {"queries": ["매출", "A사"]})
    assert first.skipped is None and first.call["ok"]
    again = execute(env.ws, n, "search", {"queries": [" A사", "매출", "매출"]}, "ask")
    assert again.skipped == "repeat"
    assert registry.signature("a0001", "search", {"queries": ["b", "a"]}) == \
        registry.signature("a0001", "search", {"queries": ["a ", "b", "a"]})


def test_failed_follow_retried_once(env) -> None:
    n = node(env, "A사의 매출은 얼마인가")
    target = f"{env.pub_doc}#s0002"
    for _ in range(2):
        r = execute(env.ws, n, "read", {"target": target}, "ask")
        assert r.skipped is None
        log_call(env.ws, registry.finish_read(r.call, follow="failed"))
    assert execute(env.ws, n, "read", {"target": target}, "ask").skipped == "repeat"


def test_failed_chunk_only_redone(env) -> None:
    n = node(env, "A사의 매출은 얼마인가")
    target = f"{env.pub_doc}#s0002"
    ctx = ActionCtx(chunk_chars=30)
    r = execute(env.ws, n, "read", {"target": target}, "ask", ctx)
    chunks = [c["index"] for c in r.follow.inputs["chunks"]]
    assert len(chunks) >= 2
    log_call(env.ws, registry.finish_read(r.call, failed=[chunks[1]], follow="partial"))
    r2 = execute(env.ws, n, "read", {"target": target}, "ask", ActionCtx(chunk_chars=30))
    assert r2.skipped is None
    assert [c["index"] for c in r2.follow.inputs["chunks"]] == [chunks[1]]
    log_call(env.ws, registry.finish_read(r2.call, follow="ok"))
    assert execute(env.ws, n, "read", {"target": target}, "ask", ActionCtx(chunk_chars=30)).skipped == "repeat"


def test_ask_user_signature_ignores_text(env) -> None:
    a = registry.signature_for(env.ws, node(env, "질문"), "ask_user", {"text": "하나"})
    tree_node = node(env, "질문 둘")
    assert registry.signature_for(env.ws, tree_node, "ask_user", {"text": "하나"}) == \
        registry.signature_for(env.ws, tree_node, "ask_user", {"text": "전혀 다른 글"})
    assert a != registry.signature_for(env.ws, tree_node, "ask_user", {"text": "하나"})


def test_revisited_reruns_when_corpus_changed(env) -> None:
    n = node(env, "A사의 매출은 얼마인가")
    _run_log(env, n, "search", {"queries": ["매출"]})
    assert execute(env.ws, n, "search", {"queries": ["매출"]}, "ask", ActionCtx(revisited=True)).skipped == "repeat"
    calls = jsonl.read(env.ws.calls_file)
    calls[-1]["corpus_rev"] = "1-deadbeef"           # 그 사이 다른 자료가 적재된 것처럼
    assert registry.signature_for(env.ws, n, "search", {"queries": ["매출"]}) not in \
        registry.executed(env.ws, n.node_id, revisited=True, calls=calls)
    # 다시 열지 않은 마디에서도 문서가 바뀐 뒤의 같은 search는 다시 돌릴 수 있다(부재가 지금 문서의 탐색만 쓰므로)
    assert registry.signature_for(env.ws, n, "search", {"queries": ["매출"]}) not in \
        registry.executed(env.ws, n.node_id, revisited=False, calls=calls)
    # 문서가 그대로면 다시 열지 않은 마디에서 같은 search는 걸러진다
    assert registry.signature_for(env.ws, n, "search", {"queries": ["매출"]}) in \
        registry.executed(env.ws, n.node_id, revisited=False)


def test_actions_do_not_call_models_or_write(env, monkeypatch) -> None:
    from telescope_cli.llm import base, gate
    from tests.fakes import FakeLLM

    fake = FakeLLM([])
    monkeypatch.setattr(base, "make", lambda *a, **k: fake)
    monkeypatch.setattr(gate, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("모델을 불렀다")))
    n = node(env, "A사의 매출은 얼마인가", kind="estimate")
    before = snapshot(env.ws)
    for name, args in (("search", {"queries": ["매출"]}), ("outline", {"doc": env.pub_doc}),
                       ("read", {"target": f"{env.pub_doc}#s0002"}), ("recall", {"queries": ["매출"]}),
                       ("draft_estimate", {}), ("draft_proposal", {}), ("propose_close", {"kind": "answered"}),
                       ("propose_branch", {"text": "하위", "kind": "value", "refs": []}),
                       ("ask_user", {"text": "무엇인가"})):
        execute(env.ws, n, name, args, "ask")
    assert snapshot(env.ws) == before
    assert fake.calls == 0


def test_actions_do_not_import_llm() -> None:
    banned = {"telescope_cli.llm.base", "telescope_cli.llm.openai_compat", "telescope_cli.llm.command",
              "telescope_cli.steps.base"}
    for path in ACTIONS.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for nd in ast.walk(tree):
            if isinstance(nd, ast.ImportFrom):
                mod = nd.module or ""
                full = ("telescope_cli." + mod.lstrip(".").replace("..", "")) if nd.level else mod
                names = {a.name for a in nd.names}
                assert not any(full.endswith(b.split("telescope_cli.")[1]) for b in banned), (path.name, mod)
                if full.endswith("llm") or mod == "llm":
                    assert names <= {"gate"} and path.name == "source.py", (path.name, names)
                if full.endswith("llm.gate"):
                    assert names <= {"check_label"}, (path.name, names)
