"""T07 보고 출력: 터미널 글의 첫 줄은 멈춤 종류, 마디와 주장 번호, 종류 표시."""

from __future__ import annotations

import json

from telescope_cli.report import render


def _rep():
    return {"stop_reason": "limit_calls", "as_of": "2026-12-05",
            "bounds": {"stop_kind": "budget", "notes": ["멈춤 기준은 보정되지 않은 기본값이다"],
                       "residual": {"may_change": True}, "held_candidates": []},
            "nodes": [{"node_id": "a0001", "kind": "locate", "status": "hold", "status_reason": "needs_info",
                       "question": "질문", "depth": 0}],
            "sentences": [{"node_id": "a0001", "text": "문장", "claims": ["c000001"], "tag": "fact", "by": "model",
                           "template": "{C1.value}"}],
            "evidence": [{"claim_id": "c000001", "kind": "fact", "quote": "인용 글"}],
            "status_lines": [], "unanswered": ["a0001"],
            "counts": {"steps": 3, "steps_failed": 1, "rejected": 0, "sentences_dropped": 0, "nodes_limit": 0}}


def test_terminal_and_json():
    text = render.to_terminal(_rep())
    first = text.splitlines()[0]
    assert "예산·한도" in first
    assert "결론이 바뀔 수 있다" in text
    assert "c000001" in text and "사실" in text and "인용 글" in text
    assert "a0001" in text
    assert json.loads(render.to_json(_rep()))["stop_reason"] == "limit_calls"
