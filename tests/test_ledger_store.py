from __future__ import annotations

import re
from pathlib import Path

import pytest

from telescope_cli import jsonl
from telescope_cli.ledger import store
from telescope_cli.ledger.schema import Ctx

SRC = Path(__file__).resolve().parent.parent / "src" / "telescope_cli"


def fact(loc: str, **kw):
    return {"kind": "fact", "loc": loc, "speaker": "party", "nature": "actual", **kw}


def test_append_assigns_ids_and_ctx(ws, basic_doc, step_ctx) -> None:
    a = store.append(ws, fact(f"{basic_doc}#s0002.u004"), Ctx(node_id="a0003"))
    ctx = step_ctx("public")
    b = store.append(ws, fact(f"{basic_doc}#s0002.u005"), ctx.model_copy(update={"call_id": "k000007"}))
    assert (a.claim_id, b.claim_id) == ("c000001", "c000002")
    assert a.claim["node_id"] == "a0003" and a.claim["model"] is None and a.claim["at"]
    assert b.claim["run_id"] == "r-0001" and b.claim["step_id"] == "r-0001:0001"
    assert b.claim["model"] == "local-a" and b.claim["prompt_hash"] == "3f9c1a" and b.claim["call_id"] == "k000007"
    # 02의 공통 필드가 모두 있다
    for k in ("claim_id", "kind", "node_id", "subject", "item", "period", "published_date", "label", "assumed",
              "deps", "supersedes", "call_id", "run_id", "step_id", "model", "prompt_hash", "at"):
        assert k in a.claim


def test_rejection_record_carries_ctx(ws, basic_doc, step_ctx) -> None:
    r = store.append(ws, fact(f"{basic_doc}#s0002.u999"), step_ctx("public"))
    rec = store.rejected(ws)[-1]
    assert rec == r.record
    assert rec["reason"] == "loc_not_found" and rec["step_id"] == "r-0001:0001" and rec["model"] == "local-a"
    assert rec["detail"] and rec["at"]
    assert not ws.claims_file.exists()


def test_bad_shape_writes_nothing(ws, basic_doc) -> None:
    with pytest.raises(ValueError):
        store.append(ws, fact(f"{basic_doc}#s0002.u004", item="가" * 41))
    with pytest.raises(ValueError):
        store.append(ws, fact(f"{basic_doc}#s0002.u004", label="public"))
    assert not ws.claims_file.exists() and not ws.rejected_file.exists()


def test_reject_item(ws) -> None:
    rec = store.reject_item(ws, {"handle": "L99"}, "bad_handle", Ctx(node_id="a0001"), detail="번호표에 없다")
    assert rec["reason"] == "bad_handle" and rec["request"] == {"handle": "L99"} and rec["node_id"] == "a0001"
    with pytest.raises(ValueError):
        store.reject_item(ws, {}, "made_up_reason")
    assert len(store.rejected(ws)) == 1 and not ws.claims_file.exists()


def test_supersede_rules(ws, basic_doc, table_doc) -> None:
    a = store.append(ws, fact(f"{basic_doc}#s0002.u004")).claim_id
    b = store.append(ws, fact(f"{basic_doc}#s0002.u004", supersedes=a))
    assert b.ok and b.claim["supersedes"] == a
    assert not store.is_current(ws, a) and store.is_current(ws, b.claim_id)
    assert [c["claim_id"] for c in store.load(ws)] == [a, b.claim_id]   # 이전 줄이 남는다
    assert [c["claim_id"] for c in store.current(ws)] == [b.claim_id]
    # 현재 판이 아닌 줄의 대체는 거부한다
    r = store.append(ws, fact(f"{basic_doc}#s0002.u004", supersedes=a))
    assert r.reason == "ref_not_current" and b.claim_id in r.detail
    assert store.append(ws, fact(f"{basic_doc}#s0002.u004", supersedes="c000099")).reason == "ref_missing"
    p = store.append(ws, {"kind": "premise", "text": "x"}, Ctx(mode="external")).claim_id
    with pytest.raises(ValueError):
        store.append(ws, fact(f"{basic_doc}#s0002.u004", supersedes=p))
    # 대체하는 요청도 확인을 통과해야 한다
    assert store.append(ws, fact(f"{basic_doc}#s0002.u999", supersedes=b.claim_id)).reason == "loc_not_found"
    assert store.is_current(ws, b.claim_id)


def test_reads(ws, basic_doc) -> None:
    a = store.append(ws, fact(f"{basic_doc}#s0002.u004"), Ctx(node_id="a0001")).claim_id
    b = store.append(ws, fact(f"{basic_doc}#s0002.u005"), Ctx(node_id="a0002")).claim_id
    c = store.append(ws, fact(f"{basic_doc}#s0002.u004", supersedes=a), Ctx(node_id="a0001")).claim_id
    assert store.get(ws, b)["claim_id"] == b and store.get(ws, "c000099") is None
    assert [x["claim_id"] for x in store.by_node(ws, "a0001")] == [c]
    assert [x["claim_id"] for x in store.by_node(ws, "a0001", current_only=False)] == [a, c]
    assert store.view(ws).superseded_by == {a: [c]}


# ---------------------------------------------------------------- 표시 줄


@pytest.fixture
def est_id(ws, basic_doc, counter_call):
    f = store.append(ws, fact(f"{basic_doc}#s0002.u004")).claim_id
    return store.append(ws, {
        "kind": "estimate", "text": "t", "based_on": [f], "premises": ["p"], "value": {"label": "증가"},
        "target_time": "2026", "falsifier": "f", "counter": {"calls": [counter_call()]},
    }).claim_id


def test_judgment_last_line_wins(ws, est_id) -> None:
    store.add_mark(ws, est_id, "accepted", by="user")
    store.add_mark(ws, est_id, "rejected", by="user", reason="근거 약함")
    st = store.marks_of(ws, est_id)
    assert st.rejected and not st.accepted and st.judgment["reason"] == "근거 약함"
    store.add_mark(ws, est_id, "accepted", by="user", reason="다시 보니 맞다")
    assert store.marks_of(ws, est_id).accepted
    assert [m["mark_id"] for m in jsonl.read(ws.marks_file)] == ["m000001", "m000002", "m000003"]


def test_mark_rules(ws, basic_doc, est_id) -> None:
    f = store.get(ws, "c000001")["claim_id"]
    with pytest.raises(ValueError):
        store.add_mark(ws, f, "accepted", by="user")            # 사실에는 판단을 붙이지 않는다
    with pytest.raises(ValueError):
        store.add_mark(ws, est_id, "rejected", by="user")       # 기각에는 이유
    with pytest.raises(ValueError):
        store.add_mark(ws, "c000099", "review_needed", by="code", reason="superseded")
    with pytest.raises(ValueError):
        store.add_mark(ws, est_id, "review_needed", by="code", reason="because")
    with pytest.raises(ValueError):
        store.add_mark(ws, est_id, "link", by="user", link_to="c000099", relation="supports")
    with pytest.raises(ValueError):
        store.add_mark(ws, est_id, "link", by="user", link_to=f)   # relation 없음
    with pytest.raises(ValueError):
        store.add_mark(ws, est_id, "link", by="user", link_to=est_id, relation="supports")
    with pytest.raises(ValueError):
        store.add_mark(ws, est_id, "watch", by="user")             # 지켜보기는 개체나 마디
    with pytest.raises(ValueError):
        store.add_mark(ws, est_id, "accepted", by="robot")
    assert not ws.marks_file.exists()


def test_links_accumulate_and_watch(ws, basic_doc, est_id) -> None:
    f = "c000001"
    store.add_mark(ws, est_id, "link", by="user", link_to=f, relation="supports")
    store.add_mark(ws, est_id, "link", by="user", link_to=f, relation="contradicts")
    assert [m["relation"] for m in store.marks_of(ws, est_id).links] == ["supports", "contradicts"]
    assert len(store.marks_of(ws, f).links) == 2
    store.add_mark(ws, "e000001", "watch", by="user")
    store.add_mark(ws, "a0002", "watch", by="user")
    store.add_mark(ws, "e000001", "unwatch", by="user")
    assert not store.marks_of(ws, "e000001").watched and store.marks_of(ws, "a0002").watched
    store.add_mark(ws, est_id, "review_needed", by="code", reason="corpus_changed")
    assert store.marks_of(ws, est_id).review_needed
    store.add_mark(ws, est_id, "reviewed", by="user")
    assert not store.marks_of(ws, est_id).review_needed


# ---------------------------------------------------------------- 쓰는 길


_WRITE_HINT = re.compile(r"\b(append|append_many|append_new|write_text|write_bytes|open)\b")


def test_only_store_writes_claims_and_rejected() -> None:
    offenders = []
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        text = path.read_text(encoding="utf-8")
        for n, line in enumerate(text.splitlines(), 1):
            if ("claims_file" in line or "rejected_file" in line) and _WRITE_HINT.search(line):
                if rel != "ledger/store.py":
                    offenders.append(f"{rel}:{n}: {line.strip()}")
    assert offenders == []
    store_src = (SRC / "ledger" / "store.py").read_text(encoding="utf-8")
    assert "jsonl.append_new(ws.claims_file" in store_src and "jsonl.append(ws.rejected_file" in store_src
    # 다른 모듈이 장부 파일 경로를 변수로 빼서 쓰지 않는지도 본다
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        if rel in ("ledger/store.py", "workspace.py"):
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"=\s*ws\.(claims_file|rejected_file)\b", text), rel


# ---------------------------------------------------------------- 잠금


def test_lock_blocks_other_threads_and_reenters_same_thread(ws) -> None:
    import threading
    import time

    order = []
    entered = threading.Event()

    def holder():
        with store._ledger_lock(ws):
            with store._ledger_lock(ws):          # 같은 스레드는 다시 들어간다
                entered.set()
                time.sleep(0.2)
                order.append("a")

    def other():
        entered.wait()
        with store._ledger_lock(ws):              # 다른 스레드는 기다린다
            order.append("b")

    t1, t2 = threading.Thread(target=holder), threading.Thread(target=other)
    t1.start(); t2.start(); t1.join(); t2.join()  # noqa: E702
    assert order == ["a", "b"]


def test_lock_does_not_leak_when_open_fails(ws, monkeypatch) -> None:
    real = jsonl.os.open

    def boom(path, *a, **k):
        if str(path).endswith(".ledger.lock"):
            raise OSError("열 수 없다")
        return real(path, *a, **k)

    monkeypatch.setattr(jsonl.os, "open", boom)
    with pytest.raises(OSError):
        with store._ledger_lock(ws):
            pass
    monkeypatch.setattr(jsonl.os, "open", real)
    calls = []
    monkeypatch.setattr(jsonl.fcntl, "flock", lambda fd, op: calls.append(op))
    with store._ledger_lock(ws):
        pass
    assert calls      # 다음 쓰기는 다시 파일 잠금을 잡는다


def test_estimate_beyond_horizon_rejected(ws, basic_doc, counter_call) -> None:
    """시계(01): as_of + forward_quarters분기를 넘는 추정은 rejected.jsonl에 out_of_horizon으로 남는다."""
    f = store.append(ws, fact(f"{basic_doc}#s0002.u004")).claim_id
    req = {"kind": "estimate", "text": "t", "based_on": [f], "premises": ["p"], "value": {"label": "증가"},
           "target_time": "2031", "falsifier": "f", "counter": {"calls": [counter_call()]}}
    r = store.append(ws, req)
    assert not r.ok
    rej = jsonl.read(ws.rejected_file)
    assert rej[-1]["reason"] == "out_of_horizon"
    assert store.append(ws, {**req, "target_time": "2028Q2"}).ok
