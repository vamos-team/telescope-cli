from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

from telescope_cli import jsonl, runlog
from telescope_cli.ingest import shape
from telescope_cli.llm.base import LLMError
from telescope_cli.ops import material
from telescope_cli.steps.base import StepCtx, StepSpec, load_prompt, run_step
from telescope_cli.steps.bundle import Bundle, mask_card, number_rows, number_units
from tests.conftest import FIXTURES, PROMPTS
from tests.fakes import CapturingAdapter, FakeLLM, OutOfList, Repeater, SchemaBreaker, Silent, UnknownHandle


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid")
    units: list[str]
    kind: str


class Picks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    picks: list[Pick]


class One(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str
    kind: str


LIST_SPEC = StepSpec(type="echo", gate_type="extract", role="extract", schema=Picks, list_field="picks",
                     handle_fields=("units",), choices={"kind": ("actual", "plan")}, list_max=3)
ONE_SPEC = StepSpec(type="echo", gate_type="extract", role="extract", schema=One, handle_fields=("ref",),
                    choices={"kind": ("actual", "plan")})
MASK_SPEC = StepSpec(type="echo", gate_type="plan", role="agenda", schema=Picks, list_field="picks",
                     handle_fields=("units",), choices={"kind": ("actual", "plan")})


def ctx_for(ws, config, llms, mode="external", **kw):
    return StepCtx(ws=ws, config=config, settings=ws.settings, mode=mode, run_id="r-0001", step_id="r-0001:0001",
                   make_llm=lambda alias: llms[alias], prompts_root=PROMPTS, **kw)


@pytest.fixture
def pub_doc(gate_ws):
    return material.add(gate_ws, FIXTURES / "generic_basic.xml", date="2026-11-28", label="public")["docs"][0]["doc_id"]


def pub_bundle(ws, doc):
    b = Bundle(focus_label="public")
    for h, line in number_units(ws, f"{doc}#s0002", b.handles):
        b.add(line, "public", handle=h)
    return b


def test_load_prompt_hash(gate_config) -> None:
    text, h = load_prompt("local-a", "echo", gate_config, PROMPTS)
    assert "시험용" in text and len(h) == 6
    import hashlib
    assert h == hashlib.sha256((PROMPTS / "t" / "echo.md").read_bytes()).hexdigest()[:6]
    with pytest.raises(Exception):
        load_prompt("local-a", "nothing", gate_config, PROMPTS)


# ---------------------------------------------------------------- 정상, 일부, 재시도


def test_ok_resolves_handles_and_record(gate_ws, gate_config, pub_doc) -> None:
    b = pub_bundle(gate_ws, pub_doc)
    llm = FakeLLM([{"picks": [{"units": ["L1", "L2"], "kind": "actual"}]}], alias="api-a", external=True,
                  tokens_in=50)
    r = run_step(LIST_SPEC, b, ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "ok" and r.fail_reason is None and r.calls == 1 and r.model == "api-a"
    assert r.items == [{"units": [f"{pub_doc}#s0002.u001", f"{pub_doc}#s0002.u002"], "kind": "actual"}]
    rec = r.record
    assert rec["label"] == "public" and rec["external"] is True and rec["masked"] is False and not rec["retried"]
    assert rec["handles"]["L1"] == f"{pub_doc}#s0002.u001" and rec["tokens_in"] == 50
    assert [m["role"] for m in rec["messages"]] == ["system", "user"]
    assert pub_doc not in json.dumps(rec["messages"], ensure_ascii=False)        # 실제 식별자는 메시지에 없다
    assert "시험용 프롬프트" in rec["messages"][0]["content"] and '"picks"' in rec["messages"][0]["content"]
    runlog.write_step(gate_ws, "r-0001", rec)
    [line] = [x for x in jsonl.read(gate_ws.run_file("r-0001")) if x["event"] == "step"]
    assert line["handles"] == rec["handles"] and line["messages"] == rec["messages"] and line["output"] == rec["output"]


def test_partial_keeps_valid_items(gate_ws, gate_config, pub_doc) -> None:
    b = pub_bundle(gate_ws, pub_doc)
    reply = {"picks": [{"units": ["L1"], "kind": "actual"}, {"units": ["L99"], "kind": "actual"},
                       {"units": "L3"}]}
    llm = FakeLLM([reply], alias="api-a", external=True)
    r = run_step(LIST_SPEC, b, ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "partial" and r.calls == 1
    assert [i["units"] for i in r.items] == [[f"{pub_doc}#s0002.u001"]]
    assert sorted(reason for _, reason in r.dropped) == ["bad_handle", "schema"]
    reply = {"picks": [{"units": ["L1"], "kind": "actual"}, {"units": ["L2"], "kind": "rumor"}]}
    r = run_step(LIST_SPEC, b, ctx_for(gate_ws, gate_config, {"api-a": FakeLLM([reply], alias="api-a", external=True)}))
    assert r.outcome == "partial" and [reason for _, reason in r.dropped] == ["out_of_list"]


def test_list_max_truncates(gate_ws, gate_config, pub_doc) -> None:
    b = pub_bundle(gate_ws, pub_doc)
    reply = {"picks": [{"units": [f"L{i}"], "kind": "actual"} for i in (1, 2, 3, 4, 5)]}
    r = run_step(LIST_SPEC, b, ctx_for(gate_ws, gate_config, {"api-a": FakeLLM([reply], alias="api-a", external=True)}))
    assert r.outcome == "ok" and len(r.items) == 3


def test_retry_then_ok(gate_ws, gate_config, pub_doc) -> None:
    b = pub_bundle(gate_ws, pub_doc)
    llm = FakeLLM(["설명만 있고 JSON이 없다", '```json\n{"picks": [{"units": ["L1"], "kind": "plan"},]}\n```'],
                  alias="api-a", external=True)
    r = run_step(LIST_SPEC, b, ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "ok" and r.calls == 2 and r.record["retried"] is True
    second = llm.received[1][1]["content"]
    assert "not_json" in second and pub_doc not in second
    assert llm.received[0][1]["content"] in second


def test_empty_list_is_ok_not_failure(gate_ws, gate_config, pub_doc) -> None:
    r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc),
                 ctx_for(gate_ws, gate_config, {"api-a": FakeLLM([{"picks": []}], alias="api-a", external=True)}))
    assert r.outcome == "ok" and r.items == [] and r.calls == 1


# ---------------------------------------------------------------- 고장 모델 5종


DONE_SPEC = StepSpec(type="echo", gate_type="choose", role="investigate", schema=One, handle_fields=("ref",),
                     check=lambda item, handles, ctx: "repeat" if item["ref"] in ctx.extra.get("done", ()) else None)


@pytest.mark.parametrize("make,reason,spec", [
    (lambda: SchemaBreaker(alias="api-a", external=True), "schema", LIST_SPEC),
    (lambda: UnknownHandle(field="ref", value="L999", base={"kind": "x"}, alias="api-a", external=True), "bad_handle", ONE_SPEC),
    (lambda: OutOfList(base={"ref": "L1"}, alias="api-a", external=True), "out_of_list", ONE_SPEC),
    (lambda: Repeater({"ref": "L1", "kind": "x"}, alias="api-a", external=True), "repeat", DONE_SPEC),
    (lambda: Silent(alias="api-a", external=True), "empty", LIST_SPEC),
])
def test_broken_models(gate_ws, gate_config, pub_doc, make, reason, spec) -> None:
    """고장 모델 5종은 같은 글을 두 번 내도 각자의 사유로 끝난다. repeat은 뜻 검사(같은 행동의 반복)에서만 온다."""
    llm = make()
    ctx = ctx_for(gate_ws, gate_config, {"api-a": llm}, extra={"done": {"L1"}})
    r = run_step(spec, pub_bundle(gate_ws, pub_doc), ctx)
    assert r.outcome == "failed" and r.fail_reason == reason and r.items == []
    assert r.calls == 2 and llm.calls == 2 and r.record["retried"] is True


def test_unknown_handle_is_bad_handle(gate_ws, gate_config, pub_doc) -> None:
    llm = UnknownHandle(field="ref", value="L999", alias="api-a", external=True)
    llm._reply = {"ref": "L999", "kind": "actual"}
    seq = FakeLLM([{"ref": "L999", "kind": "actual"}, {"ref": "D7", "kind": "actual"}], alias="api-a", external=True)
    r = run_step(ONE_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": seq}))
    assert r.outcome == "failed" and r.fail_reason == "bad_handle" and r.calls == 2 and r.items == []
    assert "bad_handle" in seq.received[1][1]["content"]
    r = run_step(ONE_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.fail_reason == "bad_handle" and r.calls == 2


def test_out_of_list_varied(gate_ws, gate_config, pub_doc) -> None:
    llm = FakeLLM([{"ref": "L1", "kind": "rumor"}, {"ref": "L1", "kind": "gossip"}], alias="api-a", external=True)
    r = run_step(ONE_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "failed" and r.fail_reason == "out_of_list" and r.calls == 2


def test_repeater_and_spec_repeat(gate_ws, gate_config, pub_doc) -> None:
    # 같은 글을 두 번 내도 사유는 뜻 검사의 사유 그대로다
    llm = Repeater({"picks": [{"units": ["L404"], "kind": "actual"}]}, alias="api-a", external=True)
    r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "failed" and r.fail_reason == "bad_handle" and r.calls == 2 and r.items == []
    # 걸음의 뜻 검사가 repeat을 낸다(같은 행동의 반복)
    spec = StepSpec(type="echo", gate_type="choose", role="investigate", schema=One, handle_fields=("ref",),
                    check=lambda item, handles, ctx: "repeat" if item["ref"] in ctx.extra["done"] else None)
    llm = FakeLLM([{"ref": "L1", "kind": "x"}, {"ref": "L2", "kind": "x"}], alias="api-a", external=True)
    r = run_step(spec, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": llm},
                                                             extra={"done": {"L1"}}))
    assert r.outcome == "ok" and r.items[0]["ref"].endswith("#s0002.u002") and r.record["retried"]


def test_silent_is_empty(gate_ws, gate_config, pub_doc) -> None:
    llm = FakeLLM([LLMError("empty"), LLMError("empty")], alias="api-a", external=True)
    r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "failed" and r.fail_reason == "empty" and r.calls == 2


def test_transport_and_gate_block_not_retried(gate_ws, gate_config, pub_doc) -> None:
    llm = FakeLLM([LLMError("transport")], alias="api-a", external=True)
    r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "failed" and r.fail_reason == "transport" and r.calls == 1 and not r.record["retried"]
    # internal 묶음, 가림 대상이 아닌 걸음, internal_model 없음 → 모델을 부르지 않는다
    s = gate_ws.settings
    s.internal_model = None
    gate_ws.save_settings(s)
    b = pub_bundle(gate_ws, pub_doc)
    b.add("내부 메모", "internal")
    never = FakeLLM([], alias="api-a", external=True)
    r = run_step(LIST_SPEC, b, ctx_for(gate_ws, gate_config, {"api-a": never}))
    assert r.outcome == "failed" and r.fail_reason == "blocked_label" and r.calls == 0 and never.calls == 0
    assert r.record["outcome"] == "failed" and r.items == []


def test_over_budget_not_retried(gate_ws, gate_config, pub_doc) -> None:
    b = pub_bundle(gate_ws, pub_doc)
    b.add("가" * 20000, "public")
    llm = FakeLLM([], alias="api-a", external=True)
    r = run_step(LIST_SPEC, b, ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.fail_reason == "over_budget" and r.calls == 0 and llm.calls == 0


# ---------------------------------------------------------------- NOTES.md


def test_notes_attached_only_to_non_external(gate_ws, gate_config, pub_doc) -> None:
    gate_ws.notes_md.write_text("ZQXNOTESMARK 사용자 지침\n", encoding="utf-8")
    ok = {"picks": [{"units": ["L1"], "kind": "actual"}]}
    ext = FakeLLM([ok], alias="api-a", external=True)
    r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": ext}))
    assert "ZQXNOTESMARK" not in json.dumps(ext.received) and r.record["label"] == "public"
    inner = FakeLLM([ok], alias="local-a")
    r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc),
                 ctx_for(gate_ws, gate_config, {"local-a": inner}, mode="local"))
    assert "ZQXNOTESMARK" in inner.received[0][0]["content"] and r.record["label"] == "internal"
    assert r.record["mode"] == "local"


def test_local_mode_never_calls_external(gate_ws, gate_config, pub_doc) -> None:
    s = gate_ws.settings
    s.mode = "local"
    gate_ws.save_settings(s)
    ext = FakeLLM([], alias="api-a", external=True)
    inner = FakeLLM([{"picks": []}, {"picks": []}, {"ref": "L1", "kind": "plan"}], alias="local-a")
    for spec in (LIST_SPEC, MASK_SPEC, ONE_SPEC):
        run_step(spec, pub_bundle(gate_ws, pub_doc),
                 ctx_for(gate_ws, gate_config, {"api-a": ext, "local-a": inner}, mode="local"))
    assert ext.calls == 0 and inner.calls == 3


# ---------------------------------------------------------------- 표지 문자열


MARKERS = ["ZQXCANARYTITLE", "ZQXCANARYSECTION", "ZQXCANARYBODY", "ZQXCANARYNAME", "ZQXCANARYROW",
           "ZQXCANARYFILE", "987,654,321", "123,456,789", "987654321", "123456789", "ZQXNOTESMARK"]


@pytest.fixture
def canary(gate_ws, tmp_path: Path):
    src = tmp_path / "ZQXCANARYFILE.xml"
    shutil.copy(FIXTURES / "steps" / "canary_internal.xml", src)
    doc = material.add(gate_ws, src, date="2026-11-28", label="internal")["docs"][0]["doc_id"]
    gate_ws.notes_md.write_text("ZQXNOTESMARK 내부 지침\n", encoding="utf-8")
    meta = shape.load_meta(gate_ws, doc)
    assert "ZQXCANARYFILE" in meta["ref"]
    return doc


def canary_bundle(ws, pub_doc, doc):
    """대상(질문)은 public이고, 주변에 내부 자료의 문서 카드, 문장, 표 행이 든 묶음."""
    b = Bundle(focus_label="public")
    a = b.handles.issue("A", "a0001")
    b.add(f"[{a}] locate | 공개 질문: 주요 거래처는 어디에 적혀 있는가", "public", handle=a)
    for h, line in number_units(ws, f"{pub_doc}#s0002", b.handles)[:3]:
        b.add(line, "public", handle=h)
    meta = shape.load_meta(ws, doc)
    d = b.handles.issue("D", doc)
    b.add(f"[{d}] {meta['title']} | {meta['ref']} | {meta['published_date']}", "internal", handle=d,
          card=mask_card(d, "document", size={"sections": 3, "units": 6, "rows": 1}, published="2026-11"))
    for sec in ("s0002",):
        s = b.handles.issue("S", f"{doc}#{sec}")
        b.add(f"[{s}] 구역", "internal", handle=s, card=mask_card(s, "section", size={"units": 3}))
        for h, line in number_units(ws, f"{doc}#{sec}", b.handles):
            b.add(line, "internal", handle=h)              # 카드 없는 내부 문장은 가림 보기에서 빠진다
    for line in number_rows(ws, f"{doc}#s0003", b.handles).lines():
        b.add(line, "internal")
    return b


def _bad_then_good(adapter):
    # 첫 응답은 없는 번호(재시도를 부른다), 둘째는 가림 카드의 번호를 고른다
    return {"picks": [{"units": ["L999"], "kind": "actual"}]} if adapter.calls == 1 else \
        {"picks": [{"units": ["D1"], "kind": "actual"}]}


def test_canary_never_reaches_external_adapter(gate_ws, gate_config, pub_doc, canary) -> None:
    doc = canary
    assert any(m in "\n".join(canary_bundle(gate_ws, pub_doc, doc).text().splitlines()) for m in MARKERS)
    ext = CapturingAdapter(True, _bad_then_good, alias="api-a")
    inner = CapturingAdapter(False, {"picks": [{"units": ["L1"], "kind": "actual"}]}, alias="local-a")
    llms = {"api-a": ext, "local-a": inner}
    spec_d = StepSpec(type="echo", gate_type="plan", role="agenda", schema=Picks, list_field="picks",
                      handle_fields=("units",), choices={"kind": ("actual", "plan")})
    records = []
    # 1. 가림 대상 걸음(plan): 외부 별칭이 가림 보기를 받고, 재시도도 거친다
    r = run_step(spec_d, canary_bundle(gate_ws, pub_doc, doc), ctx_for(gate_ws, gate_config, llms))
    assert r.outcome == "ok" and r.record["masked"] is True and r.record["retried"] is True
    assert r.record["label"] == "public" and r.record["masked_count"] > 0
    assert r.items == [{"units": [doc], "kind": "actual"}]          # 가림 카드의 번호는 실제 식별자로 되돌아온다
    records.append(r.record)
    # 2. 그 밖의 걸음(extract): internal_model로 간다
    r2 = run_step(LIST_SPEC, canary_bundle(gate_ws, pub_doc, doc), ctx_for(gate_ws, gate_config, llms))
    assert r2.outcome == "ok" and r2.model == "local-a" and r2.record["label"] == "internal"
    records.append(r2.record)
    # 3. 대상이 internal인 plan은 가리지 않고 internal_model로 간다
    b3 = canary_bundle(gate_ws, pub_doc, doc)
    b3.focus_label = "internal"
    r3 = run_step(spec_d, b3, ctx_for(gate_ws, gate_config, llms))
    assert r3.model == "local-a" and r3.record["masked"] is False
    records.append(r3.record)
    for rec in records:
        runlog.write_step(gate_ws, "r-0001", rec)

    ext.assert_absent(MARKERS)
    ext.assert_absent([doc, f"{doc}#"])                              # 실제 식별자와 위치 문자열도 없다
    assert ext.calls == 2
    assert "[D1] 가림 | document" in ext.text
    assert any(m in inner.text for m in MARKERS)                     # 내부 별칭은 내용을 받는다
    masked_lines = [x for x in jsonl.read(gate_ws.run_file("r-0001")) if x.get("masked")]
    assert masked_lines and all(m not in json.dumps(x["messages"], ensure_ascii=False)
                                for x in masked_lines for m in [*MARKERS, doc])
    assert all(x["label"] == "public" for x in masked_lines)


# ---------------------------------------------------------------- 검토에서 나온 것


def test_retry_note_item_numbers_follow_output_order(gate_ws, gate_config, pub_doc) -> None:
    reply = {"picks": [{"bad": 1}, {"units": ["L999"], "kind": "actual"}]}
    llm = FakeLLM([reply, {"picks": [{"units": ["L1"], "kind": "actual"}]}], alias="api-a", external=True)
    r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "ok" and r.calls == 2
    note = llm.received[1][1]["content"]
    assert "1번 schema" in note and "2번 bad_handle" in note and "1번 bad_handle" not in note


def test_long_notes_is_over_budget_not_config_error(gate_ws, gate_config, pub_doc) -> None:
    gate_ws.notes_md.write_text("지침 " * 6000, encoding="utf-8")         # 25%를 넘는 NOTES.md
    inner = FakeLLM([], alias="local-a")
    r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc),
                 ctx_for(gate_ws, gate_config, {"local-a": inner}, mode="local"))
    assert r.outcome == "failed" and r.fail_reason == "over_budget" and inner.calls == 0
    assert r.record["outcome"] == "failed"


def test_unknown_number_token_is_bad_handle(gate_ws, gate_config, pub_doc) -> None:
    b = pub_bundle(gate_ws, pub_doc)
    good = [h for h in b.handles.as_dict() if b.handles.resolve(f"{h}.n1")]
    assert good, "숫자가 든 문장이 있어야 한다"
    spec = StepSpec(type="echo", gate_type="extract", role="extract", schema=One, handle_fields=("ref",))
    llm = FakeLLM([{"ref": f"{good[0]}.n99", "kind": "x"}, {"ref": f"{good[0]}.n1", "kind": "x"}],
                  alias="api-a", external=True)
    r = run_step(spec, b, ctx_for(gate_ws, gate_config, {"api-a": llm}))
    assert r.outcome == "ok" and r.record["retried"] and r.items[0]["ref"].endswith(".n1")
    assert "bad_handle" in llm.received[1][1]["content"]


def test_key_absent_from_record_and_errors(gate_ws, pub_doc, fake_key) -> None:
    import httpx

    from telescope_cli.config import parse_config
    from telescope_cli.llm.base import make
    from tests.conftest import KEY_ENV
    from tests.fakes import fake_transport
    conf = parse_config({"models": {
        "api-a": {"adapter": "openai", "base_url": "https://api.example.invalid/v1", "model": "big",
                  "external": True, "prompts": "t", "api_key_env": KEY_ENV},
        "local-a": {"adapter": "openai", "base_url": "http://localhost:8000/v1", "model": "m", "prompts": "t"}}})
    seen = []

    def ok(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"picks": []}'}}]})

    def boom(request):
        return httpx.Response(500, text=f"echo {request.headers.get('authorization')}")

    for handler, outcome in ((ok, "ok"), (boom, "failed")):
        llms = {"api-a": make("api-a", conf, transport=fake_transport(handler))}
        r = run_step(LIST_SPEC, pub_bundle(gate_ws, pub_doc), ctx_for(gate_ws, conf, llms))
        assert r.outcome == outcome
        runlog.write_step(gate_ws, "r-0001", r.record)
        assert fake_key not in json.dumps(r.record, ensure_ascii=False)
    assert seen == [f"Bearer {fake_key}"]                                    # 키는 헤더로만 나갔다
    assert fake_key not in gate_ws.run_file("r-0001").read_text(encoding="utf-8")
