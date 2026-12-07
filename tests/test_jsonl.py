from __future__ import annotations

import json
import multiprocessing as mp
from decimal import Decimal
from pathlib import Path

import pytest

from telescope_cli import jsonl

N_PER_PROC = 150


def _worker(path: str, tag: str) -> None:
    for i in range(N_PER_PROC):
        jsonl.append_new(Path(path), "claim_id", "claim", {"tag": tag, "i": i, "pad": "가" * 200})


def test_concurrent_append_new_no_duplicates(tmp_path: Path) -> None:
    path = tmp_path / "claims.jsonl"
    ctx = mp.get_context("spawn")
    procs = [ctx.Process(target=_worker, args=(str(path), t)) for t in ("a", "b")]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 * N_PER_PROC
    recs = [json.loads(line) for line in lines]  # 깨진 줄이 없다
    ids = [r["claim_id"] for r in recs]
    assert len(set(ids)) == len(ids)
    assert sorted(ids) == [f"c{n:06d}" for n in range(1, 2 * N_PER_PROC + 1)]


def test_append_adds_at_and_does_not_mutate(tmp_path: Path) -> None:
    rec = {"x": 1}
    out = jsonl.append(tmp_path / "f.jsonl", rec)
    assert "at" in out and "at" not in rec
    assert jsonl.append(tmp_path / "f.jsonl", {"at": "keep"})["at"] == "keep"


def test_append_many_and_read(tmp_path: Path) -> None:
    p = tmp_path / "f.jsonl"
    assert jsonl.read(p) == []
    jsonl.append_many(p, [{"i": 1}, {"i": 2}])
    assert [r["i"] for r in jsonl.read(p)] == [1, 2]


def test_truncated_last_line_dropped(tmp_path: Path) -> None:
    p = tmp_path / "f.jsonl"
    jsonl.append(p, {"i": 1})
    with p.open("a", encoding="utf-8") as f:
        f.write('{"i": 2, "cut')
    with pytest.warns(UserWarning):
        assert [r["i"] for r in jsonl.read(p)] == [1]
    # 다음 추가는 끊긴 조각과 섞이지 않는다
    jsonl.append(p, {"i": 3})
    with pytest.warns(UserWarning):
        assert [r["i"] for r in jsonl.read(p)] == [1, 3]


def test_append_new_continues_after_max(tmp_path: Path) -> None:
    p = tmp_path / "agenda.jsonl"
    a = jsonl.append_new(p, "node_id", "node", {"status": "open"})
    jsonl.append(p, {"node_id": a, "status": "answered"})
    b = jsonl.append_new(p, "node_id", "node", {"status": "open"})
    assert (a, b) == ("a0001", "a0002")


def test_fold_last(tmp_path: Path) -> None:
    recs = [
        {"node_id": "a0001", "status": "open"},
        {"node_id": "a0002", "status": "open"},
        {"node_id": "a0001", "status": "answered"},
    ]
    folded = jsonl.fold_last(recs, "node_id")
    assert folded["a0001"]["status"] == "answered"
    assert list(folded) == ["a0002", "a0001"]


def test_current_follows_chain() -> None:
    recs = [
        {"claim_id": "c000001", "supersedes": None},
        {"claim_id": "c000002", "supersedes": "c000001"},
        {"claim_id": "c000003", "supersedes": "c000002"},
        {"claim_id": "c000004", "supersedes": None},
    ]
    assert [r["claim_id"] for r in jsonl.current(recs, "claim_id")] == ["c000003", "c000004"]


def test_no_overwrite_api() -> None:
    for name in ("write", "overwrite", "delete", "remove", "update", "replace"):
        assert not hasattr(jsonl, name)


def test_numbers() -> None:
    assert jsonl.num_str(Decimal("1234.500")) == "1234.5"
    assert jsonl.num_str(12) == "12"
    assert jsonl.num_str("0.10") == "0.1"
    assert jsonl.num_str(Decimal("-0")) == "0"
    assert jsonl.to_decimal("1234.5") == Decimal("1234.5")
    with pytest.raises(TypeError):
        jsonl.num_str(0.1)
    with pytest.raises(ValueError):
        jsonl.to_decimal("1,234")
    with pytest.raises(TypeError):
        jsonl.to_decimal(5)  # type: ignore[arg-type]


def test_decimal_written_as_string(tmp_path: Path) -> None:
    p = tmp_path / "f.jsonl"
    jsonl.append(p, {"value": Decimal("1.50")})
    assert jsonl.read(p)[0]["value"] == "1.5"
