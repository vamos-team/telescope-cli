from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from telescope_cli import jsonl
from telescope_cli.cli import app
from telescope_cli.ledger import store
from telescope_cli.ledger.schema import UNKNOWN
from telescope_cli.ops import claims

runner = CliRunner()


def tele(ws, *args):
    return runner.invoke(app, ["--workspace", str(ws.root), *args])


def est(based_on, call, **kw):
    req = {"kind": "estimate", "text": "연간 매출은 늘 것으로 본다", "based_on": based_on, "premises": ["p"],
           "value": {"label": "증가"}, "target_time": "2026", "falsifier": "f", "counter": {"calls": [call]}}
    req.update(kw)
    return req


# ---------------------------------------------------------------- claim add와 보기


def test_claim_add_cli(ws, basic_doc) -> None:
    r = tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "party", "--nature", "actual",
             "--item", "매출액")
    assert r.exit_code == 0, r.output
    assert "c000001" in r.output and "당기 매출은 1,200억원이다." in r.output
    r = tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u999", "--speaker", "party", "--nature", "actual")
    assert r.exit_code == 1 and "loc_not_found" in r.output and "u001~u009" in r.output
    assert len(store.load(ws)) == 1 and len(store.rejected(ws)) == 1


def test_claim_add_cli_bad_shape_exit_1(ws, basic_doc) -> None:
    r = tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "ceo", "--nature", "actual")
    assert r.exit_code == 1 and "오류" in r.output
    assert not ws.rejected_file.exists()


def test_claim_show_and_tree(ws, basic_doc, counter_call) -> None:
    f = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual")["claim"]["claim_id"]
    e = store.append(ws, est([f], counter_call())).claim_id
    r = tele(ws, "claim", f)
    assert r.exit_code == 0, r.output
    assert "인용: \"당기 매출은 1,200억원이다.\"" in r.output and "현재 판: 예" in r.output
    r = tele(ws, "claim", e, "--tree")
    assert r.exit_code == 0, r.output
    assert "사슬:" in r.output and "당기 매출은 1,200억원이다." in r.output   # 사실 옆에는 인용
    data = json.loads(tele(ws, "claim", "show", e, "--tree", "--json").output)
    assert [(r["claim"]["claim_id"], r["depth"]) for r in data["tree"]] == [(e, 0), (f, 1)]
    assert tele(ws, "claim", "c000099").exit_code == 1


def test_claim_show_supersede_lines(ws, basic_doc) -> None:
    a = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual")["claim"]["claim_id"]
    b = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual",
                         supersedes=a)["claim"]["claim_id"]
    out = claims.claim_show(ws, a)
    assert out["current"] is False and out["superseded_by"] == [b]
    assert claims.claim_show(ws, b)["supersedes"] == a
    assert "대체한 줄: " + b in tele(ws, "claim", a).output


# ---------------------------------------------------------------- 전제


def test_premise_like_copies_attrs(ws, table_doc) -> None:
    cell = claims.claim_add(ws, loc=f"{table_doc}#s0003.r001.c02", speaker="party", nature="actual")["claim"]
    out = claims.premise(ws, "내부 계획 매출", value="1500", like=cell["claim_id"])
    assert out["ok"]
    n = out["claim"]["num"]
    assert n["value"] == "1500" and n["unit"] == cell["num"]["unit"] and all(v is None for v in n["src"].values())


def test_premise_like_copies_given_attrs(ws) -> None:
    first = claims.premise(ws, "a", value="10", unit="원", scale="1000000", currency="KRW", basis="consolidated",
                           period="2026Q3")["claim"]
    second = claims.premise(ws, "b", value="12", like=first["claim_id"])["claim"]
    for k in ("unit", "scale", "currency", "basis", "period"):
        assert second["num"][k] == first["num"][k]
    assert second["period"] == "2026Q3"


def test_premise_without_attrs_is_unknown(ws) -> None:
    n = claims.premise(ws, "값만 준다", value="7")["claim"]["num"]
    for k in ("unit", "scale", "currency", "basis", "period"):
        assert n[k] == UNKNOWN
    none = claims.premise(ws, "금액 아님", value="3", currency="none", basis="none")["claim"]["num"]
    assert none["currency"] is None and none["basis"] is None


def test_premise_argument_rules(ws, basic_doc) -> None:
    f = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual")["claim"]["claim_id"]
    with pytest.raises(ValueError):
        claims.premise(ws, "x", like=f)
    with pytest.raises(ValueError):
        claims.premise(ws, "x", unit="원")
    # like의 확인은 장부가 한다. 통과하지 못하면 탈락 기록에 남는다
    r = claims.premise(ws, "x", value="1", like=f)            # 수치 주장이 아니다
    assert not r["ok"] and r["reason"] == "ref_missing"
    r = claims.premise(ws, "x", value="1", like="c000099")
    assert not r["ok"] and r["reason"] == "ref_missing"
    with pytest.raises(ValueError):
        claims.premise(ws, "x", value="1", like=f, unit="원")   # like와 속성을 함께 주지 않는다
    with pytest.raises(ValueError):
        claims.premise(ws, "x", value="1_000")                 # 십진수 표기만 받는다


def test_premise_cli_about_and_mode(ws, basic_doc) -> None:
    f = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual")["claim"]["claim_id"]
    r = tele(ws, "premise", "매출은 더 낮다고 들었다", "--about", f)
    assert r.exit_code == 0, r.output
    assert "반박하는 주장" in r.output and "당기 매출은 1,200억원이다." in r.output
    s = ws.settings
    s.mode = "local"
    ws.save_settings(s)
    r = tele(ws, "premise", "내부에서 들었다", "--json")
    assert json.loads(r.output)["claim"]["label"] == "internal"
    r = tele(ws, "premise", "x", "--value", "1", "--like", f)
    assert r.exit_code == 1


# ---------------------------------------------------------------- 판단과 연결


@pytest.fixture
def chain(ws, basic_doc, counter_call):
    call = counter_call()
    f = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual")["claim"]["claim_id"]
    e = store.append(ws, est([f], call)).claim_id
    p = store.append(ws, {"kind": "proposal", "text": "투자를 늦춘다", "based_on": [e], "counter": {"calls": [call]},
                          "unverified": []}).claim_id
    return {"f": f, "e": e, "p": p}


def test_accept_reject(ws, chain) -> None:
    r = tele(ws, "accept", chain["e"], "--reason", "맞다")
    assert r.exit_code == 0 and store.marks_of(ws, chain["e"]).accepted
    r = tele(ws, "reject", chain["e"], "--reason", "근거가 약하다")
    assert r.exit_code == 0, r.output
    assert "보고에서 빠질 제안" in r.output and chain["p"] in r.output
    st = store.marks_of(ws, chain["e"])
    assert st.rejected and st.judgment["reason"] == "근거가 약하다" and st.judgment["by"] == "user"
    assert tele(ws, "reject", chain["e"]).exit_code != 0                    # 이유가 필요하다
    assert tele(ws, "accept", chain["f"]).exit_code == 1                   # 사실은 받지 않는다
    assert tele(ws, "reject", chain["p"], "--reason", "x").exit_code == 0
    assert claims.reject(ws, chain["p"], "다시")["dropped_proposals"] == []


def test_link_premise_fact(ws, chain) -> None:
    p = claims.premise(ws, "매출이 1,200억원이라고 들었다")["claim"]["claim_id"]
    r = tele(ws, "claim", "link", p, chain["f"], "--relation", "supports")
    assert r.exit_code == 0, r.output
    assert store.marks_of(ws, p).links[0]["relation"] == "supports"
    assert store.get(ws, p)["text"] == "매출이 1,200억원이라고 들었다"   # 전제 줄은 그대로
    assert tele(ws, "claim", "link", chain["f"], p, "--relation", "supports").exit_code == 1
    assert tele(ws, "claim", "link", p, chain["f"], "--relation", "conflicts").exit_code == 1


# ---------------------------------------------------------------- verify


def test_verify_ok(ws, chain) -> None:
    claims.premise(ws, "x", value="1", like=None)
    r = tele(ws, "verify")
    assert r.exit_code == 0, r.output
    assert f"{chain['f']} ok" in r.output and "어긋남 0" in r.output


def test_verify_after_supersede_and_rejection_ok(ws, basic_doc, chain) -> None:
    claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", supersedes=chain["f"])
    claims.reject(ws, chain["e"], "약함")
    assert claims.verify_all(ws)["ok"], claims.verify_all(ws)


def test_verify_catches_text_tamper(ws, basic_doc, chain) -> None:
    path = ws.text_file(basic_doc, "s0002")
    path.write_text(path.read_text(encoding="utf-8").replace("1,200억원", "9,999억원"), encoding="utf-8")
    out = claims.verify_all(ws)
    assert not out["ok"]
    bad = {x["claim_id"]: x["problems"] for x in out["lines"] if not x["ok"]}
    assert list(bad) == [chain["f"]] and "quote_mismatch" in bad[chain["f"]][0]
    assert any("text_sha256" in w for w in out["warnings"])
    r = tele(ws, "verify")
    assert r.exit_code == 1 and f"{chain['f']} quote_mismatch" in r.output


def test_verify_catches_label_tamper(ws, chain) -> None:
    raw = ws.claims_file.read_text(encoding="utf-8")
    lines = raw.splitlines()
    rec = json.loads(lines[1])
    assert rec["claim_id"] == chain["e"]
    rec["label"] = "internal"
    lines[1] = json.dumps(rec, ensure_ascii=False)
    ws.claims_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = claims.verify_all(ws)
    bad = {x["claim_id"]: x["problems"] for x in out["lines"] if not x["ok"]}
    assert list(bad) == [chain["e"]] and bad[chain["e"]][0].startswith("label:")
    assert tele(ws, "verify").exit_code == 1


def test_verify_catches_assumed_and_deps_tamper(ws, chain) -> None:
    lines = ws.claims_file.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[0])
    rec["assumed"] = True
    lines[0] = json.dumps(rec, ensure_ascii=False)
    rec = json.loads(lines[2])
    rec["deps"] = []
    lines[2] = json.dumps(rec, ensure_ascii=False)
    ws.claims_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    bad = {x["claim_id"]: x["problems"] for x in claims.verify_all(ws)["lines"] if not x["ok"]}
    assert set(bad) == {chain["f"], chain["p"]}
    assert any(p.startswith("assumed:") for p in bad[chain["f"]])
    assert any(p.startswith("deps:") for p in bad[chain["p"]])


def test_verify_warns_norm_version(ws, basic_doc) -> None:
    path = ws.meta_file(basic_doc)
    meta = json.loads(path.read_text())
    meta["norm_version"] = 99
    path.write_text(json.dumps(meta, ensure_ascii=False))
    out = claims.verify_all(ws)
    assert out["ok"] and any("norm_version" in w for w in out["warnings"])
    r = tele(ws, "verify")
    assert r.exit_code == 0 and "경고" in r.output


def test_verify_does_not_write(ws, chain) -> None:
    before = {p: p.read_bytes() for p in (ws.claims_file, ws.marks_file) if p.exists()}
    claims.verify_all(ws)
    assert {p: p.read_bytes() for p in before} == before
    assert not ws.rejected_file.exists()
    assert jsonl.read(ws.claims_file)


# ---------------------------------------------------------------- 검토에서 나온 회귀


def test_premise_like_internal_is_internal(ws, ingest_fixture) -> None:
    internal = ingest_fixture("generic_table.xml", date="2026-11-20", label="internal").doc_id
    cell = claims.claim_add(ws, loc=f"{internal}#s0003.r001.c02", speaker="party", nature="actual")["claim"]
    assert cell["label"] == "internal"
    p = claims.premise(ws, "더 높다고 들었다", value="2000", like=cell["claim_id"])["claim"]
    assert p["label"] == "internal" and p["like"] == cell["claim_id"] and p["deps"] == [cell["claim_id"]]
    assert p["num"]["unit"] == cell["num"]["unit"]
    assert claims.verify_all(ws)["ok"], claims.verify_all(ws)


def test_hand_item_takes_input_mode_label(ws, basic_doc) -> None:
    s = ws.settings
    s.mode = "local"
    ws.save_settings(s)
    c = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u004", speaker="party", nature="actual", item="내부 이름")
    assert c["claim"]["label"] == "internal"     # 공개 문서여도 사용자가 친 item은 local 모드의 글이다
    c2 = claims.claim_add(ws, loc=f"{basic_doc}#s0002.u005", speaker="party", nature="actual")
    assert c2["claim"]["label"] == "public"
    assert claims.verify_all(ws)["ok"], claims.verify_all(ws)


def test_marks_and_claims_in_same_second_verify_ok(ws, chain, counter_call) -> None:
    """판단 줄과 주장 줄이 같은 초에 적혀도 쓴 순서대로 다시 확인한다."""
    claims.reject(ws, chain["e"], "약함")
    claims.accept(ws, chain["e"])
    r = store.append(ws, {"kind": "proposal", "text": "다시", "based_on": [chain["e"]],
                          "counter": {"calls": [counter_call()]}, "unverified": []})
    assert r.ok
    out = claims.verify_all(ws)
    assert out["ok"], out
    ats = [c["at"] for c in store.load(ws)] + [m["at"] for m in jsonl.read(ws.marks_file)]
    assert len(set(ats)) == len(ats)          # 시각이 겹치지 않는다


def test_supersede_and_depend_on_same_claim_rejected(ws, chain, counter_call) -> None:
    r = store.append(ws, est([chain["e"]], counter_call(), supersedes=chain["e"]))
    assert not r.ok and r.reason == "ref_not_current"
    # 손으로 꾸민 줄은 verify가 구조 문제로 잡는다
    e = store.get(ws, chain["e"])
    bad = {**e, "claim_id": "c000099", "supersedes": chain["e"], "deps": [chain["e"]], "based_on": [chain["e"]]}
    with ws.claims_file.open("a", encoding="utf-8") as fh:  # 장부를 일부러 망가뜨린다
        fh.write(json.dumps(bad, ensure_ascii=False) + "\n")
    line = [x for x in claims.verify_all(ws)["lines"] if x["claim_id"] == "c000099"][0]
    assert any("기대기도 한다" in p for p in line["problems"])


def test_verify_reports_unreadable_and_malformed_lines(ws, chain) -> None:
    with ws.claims_file.open("a", encoding="utf-8") as fh:  # 장부를 일부러 망가뜨린다
        fh.write("이건 JSON이 아니다\n")
        fh.write(json.dumps({"claim_id": "c000098", "kind": "fact", "at": "2026-12-06T00:00:00.000000Z"}) + "\n")
        fh.write(json.dumps({"claim_id": "c000097", "kind": "estimate", "based_on": 5,
                             "at": "2026-12-06T00:00:00.000000Z"}) + "\n")
    out = claims.verify_all(ws)
    assert not out["ok"]
    probs = [p for x in out["lines"] if not x["ok"] for p in x["problems"]]
    assert any(p.startswith("unreadable: claims.jsonl") for p in probs)
    bad = {x["claim_id"]: x for x in out["lines"] if x["claim_id"] in ("c000098", "c000097")}
    assert all(p.startswith("schema:") for x in bad.values() for p in x["problems"]) and len(bad) == 2
    # 원래 줄은 여전히 통과한다
    assert [x for x in out["lines"] if x["claim_id"] == chain["f"]][0]["ok"]
    r = tele(ws, "verify")
    assert r.exit_code == 1


@pytest.mark.filterwarnings("ignore::UserWarning")
@pytest.mark.parametrize("bad", [
    {"claim_id": "c000010", "kind": "premise", "text": "x", "supersedes": ["c000001"]},
    {"claim_id": "c000010", "kind": "premise", "text": "x", "deps": 5},
    {"claim_id": ["c000010"], "kind": "fact"},
    [1, 2],
])
def test_wrong_types_do_not_crash_commands(ws, chain, bad) -> None:
    with ws.claims_file.open("a", encoding="utf-8") as fh:  # 장부를 일부러 망가뜨린다
        fh.write(json.dumps(bad) + "\n")
    r = tele(ws, "verify")
    assert r.exit_code == 1, r.output
    assert r.exception is None or isinstance(r.exception, SystemExit), r.exception   # 예외로 죽지 않는다
    for args in (("claim", chain["p"], "--tree"), ("premise", "y")):
        r = tele(ws, *args)
        assert r.exit_code == 0, (args, r.output, r.exception)


@pytest.mark.filterwarnings("ignore::UserWarning")
def test_verify_checks_marks(ws, chain) -> None:
    with ws.marks_file.open("a", encoding="utf-8") as fh:  # 표시 줄을 일부러 망가뜨린다
        fh.write("{}\n")
        fh.write(json.dumps({"mark_id": "m000090", "target": "c009999", "mark": "rejected", "by": "user",
                             "reason": "x", "at": "2026-12-06T00:00:00.000000Z"}) + "\n")
        fh.write(json.dumps({"mark_id": "m000091", "target": chain["e"], "mark": "nonsense", "by": "user"}) + "\n")
    out = claims.verify_all(ws)
    probs = [p for x in out["lines"] for p in x["problems"]]
    assert not out["ok"]
    assert sum(p.startswith("mark:") for p in probs) == 3 and any("c009999" in p for p in probs)


def test_verify_warns_bad_meta(ws, chain, basic_doc) -> None:
    (ws.root / "docs" / basic_doc / "meta.json").write_text("[1, 2]", encoding="utf-8")
    out = claims.verify_all(ws)
    assert any("객체가 아니다" in w for w in out["warnings"])


def test_premise_value_ascii_digits_only(ws) -> None:
    for v in ("١٢", "１２"):
        with pytest.raises(ValueError):
            claims.premise(ws, "x", value=v)


def _rewrite(path, fn):
    """장부 파일의 줄을 일부러 고친다(손으로 고친 장부를 흉내 낸다)."""
    recs = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
    path.write_text("".join(json.dumps(fn(r), ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")


@pytest.mark.filterwarnings("ignore::UserWarning")
@pytest.mark.parametrize("mark", [
    {"mark_id": "m000050", "target": "c000001", "mark": "link", "by": "user"},
    {"mark_id": "m000050", "target": "c000001", "mark": "link", "by": "user", "relation": "supports"},
    {"mark_id": "m000050", "target": "zzz", "mark": "rejected", "by": "user", "reason": "x"},
    {"mark_id": "hello", "target": "c000002", "mark": "accepted", "by": "user"},
    {"mark_id": "m000050", "target": "c000001", "mark": "accepted", "by": "user"},   # 사실에 판단
])
def test_bad_marks_reported_and_show_survives(ws, chain, mark) -> None:
    with ws.marks_file.open("a", encoding="utf-8") as fh:  # 표시 줄을 일부러 망가뜨린다
        fh.write(json.dumps(mark) + "\n")
    out = claims.verify_all(ws)
    assert not out["ok"] and any(p.startswith("mark:") for x in out["lines"] for p in x["problems"])
    for cid in (chain["f"], chain["e"]):
        r = tele(ws, "claim", "show", cid, "--tree")
        assert r.exit_code == 0, (r.output, r.exception)


@pytest.mark.filterwarnings("ignore::UserWarning")
@pytest.mark.parametrize("change", [
    lambda r: {**r, "claim_id": "hello"} if r["claim_id"] == "c000002" else r,
    lambda r: {**r, "assumed": 0} if r["claim_id"] == "c000001" else r,
    lambda r: {**r, "num": {"raw": "가", "value": "1"}} if r["claim_id"] == "c000001" else r,
])
def test_bad_claim_fields_reported_and_show_survives(ws, chain, change) -> None:
    _rewrite(ws.claims_file, change)
    out = claims.verify_all(ws)
    assert not out["ok"]
    r = tele(ws, "claim", "show", chain["p"], "--tree")
    assert r.exception is None or isinstance(r.exception, SystemExit), r.exception


@pytest.mark.parametrize("breakit", ["no_section_id", "meta_dir"])
def test_broken_doc_files_do_not_crash_verify(ws, chain, basic_doc, breakit) -> None:
    d = ws.root / "docs" / basic_doc
    if breakit == "no_section_id":
        with (d / "sections.jsonl").open("a", encoding="utf-8") as fh:
            fh.write("{}\n")
    else:
        (d / "meta.json").unlink()
        (d / "meta.json").mkdir()
    r = tele(ws, "verify")
    assert r.exception is None or isinstance(r.exception, SystemExit), r.exception


@pytest.fixture
def stepped(ws, chain, counter_call, step_ctx):
    e = store.append(ws, est([chain["f"]], counter_call()), step_ctx("internal", 2)).claim
    assert e["label"] == "internal" and e["step_id"]
    return e


@pytest.mark.filterwarnings("ignore::UserWarning")
@pytest.mark.parametrize("change", [
    {"label": "public", "step_id": None},                  # 걸음을 지워 묶음 표시를 숨긴다
    {"prompt_hash": None},
    {"run_id": None},
])
def test_stored_ctx_pairs_checked(ws, stepped, change) -> None:
    _rewrite(ws.claims_file, lambda r: {**r, **change} if r["claim_id"] == stepped["claim_id"] else r)
    assert not claims.verify_all(ws)["ok"]


def test_step_line_without_label_fails_verify(ws, stepped) -> None:
    _rewrite(ws.run_file("r-0001"), lambda r: {k: v for k, v in r.items() if k != "label"})
    line = [x for x in claims.verify_all(ws)["lines"] if x["claim_id"] == stepped["claim_id"]][0]
    assert not line["ok"] and any(p.startswith("label:") for p in line["problems"])


@pytest.mark.filterwarnings("ignore::UserWarning")
@pytest.mark.parametrize("mark", [
    {"mark_id": "m000060", "target": "a0001", "mark": "link", "by": "user", "link_to": "c000001",
     "relation": "supports"},
    {"mark_id": "m000060", "target": "e000001", "mark": "rejected", "by": "user", "reason": "x"},
    {"mark_id": "m000060", "target": "c000001", "mark": "watch", "by": "user"},
])
def test_mark_target_kind_checked(ws, chain, mark) -> None:
    with ws.marks_file.open("a", encoding="utf-8") as fh:  # 표시 줄을 일부러 망가뜨린다
        fh.write(json.dumps(mark) + "\n")
    assert not claims.verify_all(ws)["ok"]


def test_duplicate_mark_id_reported(ws, chain) -> None:
    claims.accept(ws, chain["e"])
    first = jsonl.read(ws.marks_file)[0]
    with ws.marks_file.open("a", encoding="utf-8") as fh:  # 같은 번호를 일부러 다시 쓴다
        fh.write(json.dumps({**first, "at": "2026-12-07T00:00:00.000000Z"}) + "\n")
    out = claims.verify_all(ws)
    assert any("두 줄" in p for x in out["lines"] for p in x["problems"])


def test_claim_add_on_bad_meta_is_error_not_crash(ws, basic_doc) -> None:
    (ws.root / "docs" / basic_doc / "meta.json").write_text("[]", encoding="utf-8")
    r = tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "party", "--nature", "actual")
    assert r.exit_code == 1 and isinstance(r.exception, SystemExit), (r.output, r.exception)


# ---------------------------------------------------------------- tele set의 표시와 마디(T09 검토)


def _mode(ws, mode):
    s = ws.settings
    s.mode = mode
    ws.save_settings(s)


def test_set_premise_keeps_internal_label(ws) -> None:
    from telescope_cli.ledger.schema import Ctx
    p = store.append(ws, {"kind": "premise", "text": "secret-local-text",
                          "num": {"value": "10", "unit": "원", "scale": "1", "currency": "KRW",
                                  "basis": "consolidated", "period": "2025"}}, Ctx(mode="local")).claim
    assert p["label"] == "internal"
    _mode(ws, "external")
    out = claims.set_value(ws, p["claim_id"], value="11")
    new = store.view(ws).get(out["claim"]["claim_id"])
    assert new["label"] == "internal" and new["text"] == "secret-local-text"
    assert claims.verify_all(ws)["ok"]


def test_set_estimate_keeps_step_label_and_node(ws, chain, counter_call, step_ctx) -> None:
    e = store.append(ws, est([chain["f"]], counter_call()), step_ctx("internal", 3, node_id="a0001")).claim
    assert e["label"] == "internal"
    out = claims.set_value(ws, e["claim_id"], value="6")
    new = store.view(ws).get(out["claim"]["claim_id"])
    assert new["label"] == "internal" and new["node_id"] == "a0001"
    assert claims.verify_all(ws)["ok"]


def test_set_estimate_value_takes_input_mode(ws, chain) -> None:
    _mode(ws, "local")
    out = claims.set_value(ws, chain["e"], value="6")
    assert store.view(ws).get(out["claim"]["claim_id"])["label"] == "internal"
    assert claims.verify_all(ws)["ok"]


def test_claim_add_subject_by_name(ws, basic_doc) -> None:
    """`--subject`는 `watch`, `bound entity`처럼 개체 이름도 받는다. 없는 이름은 개체를 만들지 않고 실패한다."""
    from telescope_cli.notes import resolve, store as notes_store
    eid = resolve.ensure(ws, "A사", "company", None, "public")
    r = tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "party", "--nature", "actual",
             "--subject", "A사")
    assert r.exit_code == 0, r.output
    assert store.load(ws)[-1]["subject"] == eid
    n = len(notes_store.current_entities(ws))
    r = tele(ws, "claim", "add", "--loc", f"{basic_doc}#s0002.u004", "--speaker", "party", "--nature", "actual",
             "--subject", "없는회사")
    assert r.exit_code == 1 and "없는 개체다" in r.output
    assert len(notes_store.current_entities(ws)) == n
