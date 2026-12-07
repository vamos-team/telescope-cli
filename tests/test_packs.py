"""T12 지식 묶음: 읽기와 검사, 자리, 부재 조건, 출처 우선순위, 멈춤 기준의 방향, 표시."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from telescope_cli import packs
from telescope_cli.agenda import store as agenda_store
from telescope_cli.ledger import absence
from telescope_cli.ledger import conflict
from telescope_cli.steps import plan as plan_step
from tests.t06env import make_env

FIX = Path(__file__).parent / "fixtures" / "packs"
REPO = Path(__file__).parents[1]


def _use(env, *names):
    env.ws.packs_dir.mkdir(parents=True, exist_ok=True)
    for n in names:
        shutil.copy(FIX / f"{n}.yaml", env.ws.pack_file(n))
    s = env.ws.settings
    env.ws.save_settings(s.model_copy(update={"packs": list(names)}))


def test_example_pack_is_valid_and_neutral():
    p = packs.read_pack(REPO / "packs" / "example.yaml")
    assert p.label == "public" and p.slots


@pytest.mark.parametrize("name", ["nolabel", "badstep", "badprio"])
def test_malformed_packs_rejected(name):
    with pytest.raises(packs.PackError):
        packs.read_pack(FIX / f"{name}.yaml")


def test_no_pack_loop_same(tmp_path):
    env = make_env(tmp_path)
    assert not packs.load_packs(env.ws)
    assert absence._pack_absence(env.ws) == (2, 3)


def test_slots_hints_absence_and_close(tmp_path):
    env = make_env(tmp_path)
    _use(env, "good")
    pk = packs.load_packs(env.ws)
    n = agenda_store.add_node(env.ws, parent=None, kind="locate", question="주요 고객은 누구인가",
                              target={"entities": [env.ent_a]}, origin="user", label="public", approved=True,
                              trigger={"type": "question", "text": "q", "doc_id": None})
    assert packs.close_extra(pk, n) == 1
    qs = [q for q, _ in absence.baseline_queries(env.ws, n)]
    assert "주요 매출처" in qs
    assert absence._pack_absence(env.ws) == (3, 3)      # 엄격하게만
    assert packs.slot_attrs(pk, "company")[0] == ("거래 비중", "public")


def test_internal_pack_masked_out_of_external_plan(tmp_path):
    env = make_env(tmp_path)
    _use(env, "secret")
    n = agenda_store.add_node(env.ws, parent=None, kind="locate", question="A사의 고객은",
                              target={"entities": [env.ent_a]}, origin="user", label="public", approved=True,
                              trigger={"type": "question", "text": "q", "doc_id": None})
    b = plan_step.build(env.ws, n)
    full = "\n".join(i.text for i in b.items)
    assert "ZQXPACKQ" in full
    masked = b.masked_view()
    assert not any(x in "\n".join(i.text for i in masked.items) for x in ("ZQXPACKQ", "ZQXPACKATTR"))


def test_priority_and_display_order(tmp_path):
    env = make_env(tmp_path)
    _use(env, "good")
    pk = packs.load_packs(env.ws)
    assert packs.priority_order(pk, packs.topic_of({"nature": "actual"}))[0] == "assurance"
    assert packs.priority_order(packs.Packs(), "figure") == ["published_date"]
    cs = [{"claim_id": "c1", "published_date": "2025-01-01"}, {"claim_id": "c2", "published_date": "2026-01-01"}]
    out = conflict.display_order(env.ws, cs)
    assert [c["claim_id"] for c in out] == ["c2", "c1"] and len(out) == 2


def test_bounds_only_widen(tmp_path):
    env = make_env(tmp_path)
    env.ws.packs_dir.mkdir(parents=True, exist_ok=True)
    env.ws.pack_file("b").write_text("name: b\nlabel: public\nbounds: {round_theta: '0.01', max_rounds: 1}\n",
                                     encoding="utf-8")
    s = env.ws.settings
    env.ws.save_settings(s.model_copy(update={"packs": ["b"]}))
    with pytest.warns(UserWarning):
        got, warns, _ = packs.bounds_overrides(env.ws, packs.load_packs(env.ws))
    assert got.get("round_theta") == "0.01" and "max_rounds" not in got and warns
