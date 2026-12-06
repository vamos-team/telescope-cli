from __future__ import annotations

import pytest

from telescope_cli.config import ConfigError, parse_config
from telescope_cli.ingest import store
from telescope_cli.steps.bundle import (
    Bundle, Handles, budget, card_line, mask_card, merge_by_loc, number_rows, number_units, split_table,
    split_units, trim_claims,
)
from tests.conftest import FIXTURES


@pytest.fixture
def load(ws):
    def _load(name: str, label: str = "public") -> str:
        data = (FIXTURES / name).read_bytes()
        return store.ingest(ws, data, connector="local", fmt="xml_generic", ext="xml", title=name, label=label,
                            published_date="2026-11-28", ref=name).doc_id
    return _load


# ---------------------------------------------------------------- 묶음과 표시


def test_add_requires_label() -> None:
    b = Bundle()
    with pytest.raises(ValueError):
        b.add("표시 없는 글", None)
    with pytest.raises(ValueError):
        b.add("틀린 표시", "secret")
    assert b.label == "public" and b.items == ()


def test_one_internal_item_makes_bundle_internal() -> None:
    b = Bundle()
    b.add("가", "public")
    assert b.label == "public"
    b.add("나", "internal")
    assert b.label == "internal"
    assert b.text() == "가\n나"


def test_handle_must_exist_and_card_must_match() -> None:
    b = Bundle()
    with pytest.raises(ValueError):
        b.add("x", "public", handle="D1")
    h = b.handles.issue("D", "local-20261128-0123abcd")
    with pytest.raises(ValueError):
        b.add("x", "internal", handle=h, card={"kind": "document"})          # mask_card로 만들지 않았다
    with pytest.raises(ValueError):
        b.add("x", "internal", handle=h, card=mask_card("D9", "document"))


def test_masked_view() -> None:
    b = Bundle(focus_label="public")
    d1 = b.handles.issue("D", "local-20261128-0123abcd")
    d2 = b.handles.issue("D", "local-20261128-89abcdef")
    b.add("공개 문서 제목", "public", handle=d1)
    b.add("내부 문서 제목 비밀", "internal", handle=d2,
          card=mask_card(d2, "document", size={"sections": 3, "units": 40, "rows": 2}, published="2026-11"))
    b.add("카드 없는 내부 글", "internal")
    v = b.masked_view()
    assert v.label == "public" and v.masked_count == 2 and v.is_masked
    assert v.handles is b.handles and v.handles.resolve(d2) == "local-20261128-89abcdef"   # 번호표는 그대로
    assert "비밀" not in v.text() and "카드 없는" not in v.text() and "공개 문서 제목" in v.text()
    assert "[D2] 가림 | document | 구역 3, 문장 40, 행 2 | 2026-11" in v.text()
    assert b.label == "internal" and len(b.items) == 3                    # 원래 묶음은 그대로
    assert v.focus_label == "public"


def test_mask_card_has_only_02_fields() -> None:
    c = mask_card("A3", "node", status="open", counts={"fact": 3, "calc": 1})
    assert set(c) == {"handle", "masked", "kind", "size", "status", "counts", "published"}
    assert card_line(c) == "[A3] 가림 | node | 상태 open | calc 1, fact 3"
    for bad in (dict(kind="report"), dict(published="2026-11-14"), dict(size={"title": 1}),
                dict(status="매출처 목록"), dict(counts={"매출": 1})):
        args = {"kind": "document", **bad}
        with pytest.raises(ValueError):
            mask_card("D1", args.pop("kind"), **args)
    with pytest.raises(ValueError):
        mask_card("doc-1", "document")
    with pytest.raises(TypeError):
        mask_card("D1", "document", title="제목")                          # 제목을 받는 인자는 없다


# ---------------------------------------------------------------- 번호표


def test_handles_issue_and_resolve() -> None:
    h = Handles()
    doc = "local-20261128-0123abcd"
    assert h.issue("L", f"{doc}#s0002.u004") == "L1"
    assert h.issue("L", f"{doc}#s0002.u005") == "L2"
    assert h.issue("L", f"{doc}#s0002.u004") == "L1"                       # 같은 것에는 같은 번호
    assert h.resolve("L1.n2") is None                                      # 올리지 않은 수치 토큰은 풀리지 않는다
    h.add_numbers("L1", ["n1", "n2"])
    assert h.issue("C", "c000012") == "C1"
    r = h.issue("R", f"{doc}#s0003.r004")
    k = h.issue("K", f"{doc}#s0003.c02")
    hh = h.issue("H", f"{doc}#s0003.h01")
    assert h.resolve("L1") == f"{doc}#s0002.u004" and h.resolve("C1") == "c000012"
    assert h.resolve("L1.n2") == f"{doc}#s0002.u004.n2"
    assert h.resolve(f"{r}.{k}") == f"{doc}#s0003.r004.c02"
    assert h.resolve(f"{hh}.{k}") == f"{doc}#s0003.h01.c02"
    for bad in ("L9", "L1.K1", "R1.n1", "C1.n1", "X1", "", None, 3, "L1.n0"):
        assert h.resolve(bad) is None
    other = h.issue("K", "local-20261128-89abcdef#s0001.c01")
    assert h.resolve(f"{r}.{other}") is None                               # 다른 표의 열
    assert h.as_dict()["R1"] == f"{doc}#s0003.r004"
    with pytest.raises(ValueError):
        h.issue("Z", "x")


def test_number_units_inserts_number_marks(ws, load) -> None:
    doc = load("generic_basic.xml")
    h = Handles()
    lines = number_units(ws, f"{doc}#s0002", h)
    assert lines and all(line.startswith(f"[{hd}] ") for hd, line in lines)
    assert all(doc not in line for _, line in lines)
    marked = [line for _, line in lines if "{n1}" in line]
    assert marked, lines
    assert h.resolve(lines[0][0]) == f"{doc}#s0002.u001"


def test_number_rows_table(ws, load) -> None:
    doc = load("generic_table.xml")
    h = Handles()
    t = number_rows(ws, f"{doc}#s0003", h)
    text = "\n".join(t.lines())
    assert "[R1] 매출액 | K2: 1,234 | K3: 1,100 | K4: 134" in text
    assert "[H1] 구분 | K2: 당기 | K3: 전기 | K4: 증감" in text
    assert doc not in text
    assert h.resolve("R1.K2") == f"{doc}#s0003.r001.c02"
    assert h.resolve("H1.K2") == f"{doc}#s0003.h01.c02"
    assert t.caption and "(단위: 백만원)" in t.caption[0][1]


# ---------------------------------------------------------------- 예산과 나누기


def _alias(tokens=1000, cpt=2.0):
    return parse_config({"models": {"x": {"adapter": "command", "command": ["x"], "max_input_tokens": tokens,
                                          "chars_per_token": cpt}}}).model("x")


def test_budget_shares_and_prompt_cap() -> None:
    b = budget(_alias(), "p" * 100)
    assert b.total == 2000 and b.card == 200 and b.reserve == 200 and b.body == 2000 - 100 - 200 - 200
    assert b.body >= 0.55 * b.total
    assert budget(_alias(), "p" * 500).body == 1100                        # 25% 딱 맞으면 받는다
    with pytest.raises(ConfigError):
        budget(_alias(), "p" * 501)


def test_split_units_overlap_two_and_merge(ws, load) -> None:
    doc = load("steps/long_section.xml")
    h = Handles()
    units = number_units(ws, f"{doc}#s0002", h)
    assert len(units) == 41                                                # 구역 제목 + 40문장
    chunks = split_units(units, 400, head="문서 카드 | 긴 구역")
    assert len(chunks) > 2
    for a, b in zip(chunks, chunks[1:]):
        assert a[-2:] == b[:2]                                             # 2문장 겹침
    for c in chunks:
        assert len("문서 카드 | 긴 구역") + 1 + sum(len(line) + 1 for _, line in c) <= 400 or len(c) == 1
    picked = [{"loc": h.resolve(hd)} for c in chunks for hd, _ in c]
    merged = merge_by_loc(picked)
    assert len(merged) == 41 and [m["loc"] for m in merged] == [h.resolve(hd) for hd, _ in units]


def test_split_units_never_emits_overlap_only_chunk() -> None:
    size = lambda u: len(u) + 1  # noqa: E731
    chunks = split_units(["aa", "aa", "aa", "aaaa"], 10, size=size)
    assert chunks == [["aa", "aa", "aa"], ["aa", "aaaa"]]                 # 겹침을 1로 줄여 새 문장을 담는다
    for a, b in zip(chunks, chunks[1:]):
        assert b[-1] not in a or len(b) == 1
    units = [(f"L{i}", "가" * 3) for i in range(1, 8)]
    chunks = split_units(units, 16)                                       # 문장 셋이 들어가면 2개 겹침
    for a, b in zip(chunks, chunks[1:]):
        assert a[-2:] == b[:2] and len(b) > 2
    assert [u for u in units if not any(u in c for c in chunks)] == []


def test_split_units_progress_with_tiny_budget() -> None:
    units = [(f"L{i}", "가" * 50) for i in range(1, 6)]
    chunks = split_units(units, 60)
    assert [len(c) for c in chunks] == [1, 1, 1, 1, 1]
    assert [u for c in chunks for u in c] == units
    with pytest.raises(ValueError):
        split_units(units, 0)


def test_split_wide_table_by_column_groups(ws, load) -> None:
    doc = load("steps/wide_table.xml")
    h = Handles()
    t = number_rows(ws, f"{doc}#s0003", h)
    full = split_table(t, 10_000)
    assert len(full) == 1 and "K12" in "\n".join(full[0])
    chunks = split_table(t, 260, head="문서 카드")
    assert len(chunks) > 1
    for c in chunks:
        assert any(line.startswith("[H1]") for line in c)                 # 머리행을 조각마다 다시 넣는다
        assert any("(단위: 백만원)" in line for line in c)                  # 표 설명도
        rows = [line for line in c if line.startswith("[R")]
        assert all(line.split(" | ")[0].startswith("[R") and "가상 항목" in line for line in rows)   # 첫 열
    seen = {part.split(":")[0] for c in chunks for line in c if line.startswith("[R1]") for part in line.split(" | ")[1:]}
    assert seen == {f"K{j}" for j in range(2, 13)}                        # 모든 열이 어느 조각엔가 있다


def test_trim_claims() -> None:
    cards = [
        {"text": "a" * 10, "attached": False, "at": "2026-12-01T00:00:00.000000Z"},
        {"text": "b" * 10, "attached": True, "at": "2026-11-01T00:00:00.000000Z"},
        {"text": "c" * 10, "attached": False, "at": "2026-12-05T00:00:00.000000Z"},
    ]
    kept, cut = trim_claims(cards, 22)
    assert [c["text"][0] for c in kept] == ["b", "c"] and cut == 1         # 붙은 것 → 최근 것
    kept, cut = trim_claims(cards, 100)
    assert len(kept) == 3 and cut == 0
