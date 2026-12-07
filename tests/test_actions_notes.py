"""T12 행동: note_relation(→ resolve·relate 걸음 → 관계 노트), neighbors. 가짜 모델만 쓴다."""

from __future__ import annotations

from pathlib import Path

from telescope_cli import jsonl
from telescope_cli.actions import registry
from telescope_cli.agenda import store as agenda_store
from telescope_cli.loop import machine, policy
from telescope_cli.notes import query
from telescope_cli.notes import resolve
from telescope_cli.notes import store as notes_store
from telescope_cli.ops import material
from telescope_cli.workspace import create_workspace
from tests.loopenv import brains, io_for
from tests.t06env import Env, add_fact, set_limit, t06_config

FIX = Path(__file__).parent / "fixtures" / "notes"


def _env(tmp_path) -> tuple[Env, str, str]:
    cfg = t06_config()
    ws = create_workspace(tmp_path / "w", as_of="2026-12-05", model="api-a", internal_model="local-a", config=cfg)
    r = material.add(ws, FIX / "rel_ab.xml", date="2026-03-10", label="public", entity="A사")
    ent_b = resolve.ensure(ws, "B사", "company", None, "public")
    set_limit(ws, max_model_calls=40, node_steps=4)
    env = Env(ws, cfg, r["docs"][0]["doc_id"], "", "", r["entity_id"], ent_b)
    return env, r["docs"][0]["doc_id"], ent_b


def _node(env, ent):
    return agenda_store.add_node(env.ws, parent=None, kind="locate", question="A사의 거래처는 어디인가",
                                 target={"entities": [ent]}, origin="user", label="public", approved=True,
                                 trigger={"type": "question", "text": "q", "doc_id": None})


def test_note_relation_follows_relate(tmp_path):
    env, doc, ent_b = _env(tmp_path)
    n = _node(env, env.ent_a)
    cid = add_fact(env, n.node_id, f"{doc}#s0002.u002", subject=env.ent_a)
    ar = registry.execute(env.ws, n, "note_relation", {"refs": [cid]}, "ask", registry.ActionCtx())
    assert ar.follow is not None and ar.follow.step == "relate"
    assert set(ar.follow.inputs["entities"]) == {env.ent_a, ent_b}
    opts = policy.options(env.ws, n, "ask")
    assert any(o.action == "note_relation" for o in opts)


def test_loop_writes_relation_then_neighbors(tmp_path):
    env, doc, ent_b = _env(tmp_path)
    n = _node(env, env.ent_a)
    cid = add_fact(env, n.node_id, f"{doc}#s0002.u002", subject=env.ent_a)
    ext, loc, llms = brains(prefer=("note_relation", "neighbors", "propose_close"))
    io = io_for(env, llms)
    m = machine.Machine(env.ws, io, machine.open_run(env.ws, io, n.node_id), n.node_id)
    m.cycle(agenda_store.get(env.ws, n.node_id))
    rels = notes_store.current_relations(env.ws)
    assert len(rels) == 1
    r = rels[0]
    assert (r["type"], r["src"], r["dst"], r["claims"], r["label"]) == ("supplies", env.ent_a, ent_b, [cid], "public")
    # 이웃과 경로, 근거로 내려가기
    g = query.load(env.ws)
    assert [x["entity"] for x in query.neighbors(g, env.ent_a)] == [ent_b]
    assert query.paths(g, ent_b, env.ent_a)[0][0]["rel_id"] == r["rel_id"]
    # 같은 사실은 다시 선택지에 오르지 않고, 이웃 조회가 오른다
    opts = policy.options(env.ws, agenda_store.get(env.ws, n.node_id), "ask")
    names = [o.action for o in opts]
    assert "note_relation" not in names and "neighbors" in names
    m.cycle(agenda_store.get(env.ws, n.node_id))
    calls = [c for c in jsonl.read(env.ws.calls_file) if c["action"] == "neighbors"]
    assert calls and calls[-1]["results"] == [r["rel_id"]]


def test_relation_rejected_without_evidence(tmp_path):
    env, doc, ent_b = _env(tmp_path)
    import pytest
    with pytest.raises(notes_store.NoteRejected):
        notes_store.add_relation(env.ws, {"type": "supplies", "src": env.ent_a, "dst": ent_b, "claims": ["c000099"]})
    assert notes_store.current_relations(env.ws) == []


def test_cli_notes_path_and_pack(tmp_path, monkeypatch):
    import json as _json
    from typer.testing import CliRunner
    from telescope_cli.cli import app
    env, doc, ent_b = _env(tmp_path)
    n = _node(env, env.ent_a)
    cid = add_fact(env, n.node_id, f"{doc}#s0002.u002", subject=env.ent_a)
    notes_store.add_relation(env.ws, {"type": "supplies", "src": env.ent_a, "dst": ent_b, "claims": [cid]})
    monkeypatch.chdir(env.ws.root)
    r = CliRunner().invoke(app, ["notes", "path", "B사", env.ent_a, "--json"])
    assert r.exit_code == 0, r.output
    hop = _json.loads(r.output)["paths"][0][0]
    assert hop["evidence"][0]["quote"].startswith("A사는 B사에")
    r = CliRunner().invoke(app, ["notes", "--entity", "A사"])
    assert r.exit_code == 0 and "B사" in r.output
    pack = Path(__file__).parent / "fixtures" / "packs" / "good.yaml"
    r = CliRunner().invoke(app, ["pack", "add", str(pack), "--use"])
    assert r.exit_code == 0, r.output
    assert env.ws.settings.packs == ["example"]
    bad = Path(__file__).parent / "fixtures" / "packs" / "nolabel.yaml"
    r = CliRunner().invoke(app, ["pack", "add", str(bad)])
    assert r.exit_code != 0
