"""보고를 터미널 글과 JSON으로 낸다. Markdown은 T13이다."""

from __future__ import annotations

import json
from typing import Any

TAG_KO = {"fact": "사실", "fact_stated": "사실(밝힌 것)", "match": "대응", "absence": "부재", "calc": "계산",
          "calc_assumed": "계산(가정 포함)", "estimate": "추정", "proposal": "제안", "premise": "사용자 전제"}
BOUNDED_HEADER = "측정된 노출과 구조 상한 기준으로, 남은 가지가 판단 주체의 중요성 미만이다"
STOP_KIND_KO = {"answered": "답함", "bounded": "중요성 경계", "frontier": "코드 경계", "budget": "예산·한도",
                "waiting": "사용자 대기", "user": "사용자 멈춤"}


def to_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


def to_terminal(report: dict[str, Any]) -> str:
    lines: list[str] = []
    b = report.get("bounds") or {}
    kind = b.get("stop_kind")
    lines.append(f"멈춤: {STOP_KIND_KO.get(kind, kind or '-')} (stop_reason {report.get('stop_reason') or '-'})")
    if kind == "bounded":
        lines.append("  " + BOUNDED_HEADER)
    for note in b.get("notes") or []:
        lines.append(f"  {note}")
    res = b.get("residual") or {}
    if res.get("R") is not None:
        lines.append(f"  남은 영향 R: {res['R']}" + (". 남은 조사로 결론이 바뀔 수 있다" if res.get("may_change") else ""))
    elif res.get("may_change"):
        lines.append(f"  남은 영향 R: 판정 불가({res.get('undetermined_because') or '-'}). 남은 조사로 결론이 바뀔 수 있다")
    ev = {e["claim_id"]: e for e in report.get("evidence") or []}
    by_node: dict[str, list[dict[str, Any]]] = {}
    for s in report.get("sentences") or []:
        by_node.setdefault(s.get("node_id") or "", []).append(s)
    status = {x["node_id"]: x for x in report.get("status_lines") or []}
    for n in report.get("nodes") or []:
        indent = "  " * int(n.get("depth") or 0)
        lines.append(f"{indent}[{n['node_id']}] {n['kind']} | {n['status']}"
                     + (f"({n['status_reason']})" if n.get("status_reason") else "") + f" | {n['question']}")
        for s in by_node.get(n["node_id"], []):
            lines.append(f"{indent}  - {s['text']} [{', '.join(s['claims'])}] <{TAG_KO.get(s['tag'], s['tag'])}>")
            if s.get("by") == "code" and s.get("template") is None:
                continue
            for cid in s["claims"]:
                e = ev.get(cid)
                if e and e.get("kind") == "fact":
                    lines.append(f"{indent}      인용: \"{e.get('quote')}\" ({e.get('loc')}, 발행 {e.get('published_date')})")
                    if e.get("url"):
                        # 웹 사본은 인용 문구와 주소, 받은 시각만 보인다(사본의 글은 내지 않는다. 미정: U11)
                        lines.append(f"{indent}      주소: {e['url']} (받은 시각 {e.get('fetched_at') or '-'})")
                    for note in e.get("notes") or []:
                        lines.append(f"{indent}      {note}")
        if n["node_id"] in status:
            lines.append(f"{indent}  * {status[n['node_id']]['text']}")
    if report.get("unanswered"):
        lines.append("답하지 못한 질문: " + ", ".join(report["unanswered"]))
    c = report.get("counts") or {}
    lines.append(f"걸음 {c.get('steps', 0)}  걸음 실패 {c.get('steps_failed', 0)}  대조 탈락 {c.get('rejected', 0)}  "
                 f"버린 문장 {c.get('sentences_dropped', 0)}  한도 마디 {c.get('nodes_limit', 0)}")
    rows = [r for r in b.get("boundary") or [] if r.get("cut")]
    if rows:
        lines.append("보류된 확장 후보: " + ", ".join(f"{r['rule']}" for r in rows))
    lines.append(f"기준 시점: {report.get('as_of')}  보고: {report.get('report_id') or '-'}")
    return "\n".join(lines)


__all__ = ["to_json", "to_terminal"]
