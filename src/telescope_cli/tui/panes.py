"""칸마다 보일 글. `ops`의 조회 함수가 돌려준 dict만 받아 글로 바꾼다(판정하지 않는다)."""

from __future__ import annotations

import json
from typing import Any

STATUS_KO = {"open": "열림", "answered": "답함", "not_found": "찾지 못함", "hold": "보류", "limit": "한도"}


def status_line(st: dict[str, Any], running: bool = False) -> str:
    bits = [f"모드 {st.get('mode')}", f"권한 {st.get('permission')}", f"단계 {st.get('stage') or '-'}",
            f"멈춤 {st.get('stop_reason') or '-'}", f"승인 대기 {st.get('pending', 0)}"]
    if running:
        bits.append("조사 중")
    if st.get("warning"):
        bits.append(st["warning"])
    return " | ".join(bits)


def node_line(r: dict[str, Any]) -> str:
    st = STATUS_KO.get(r["status"], r["status"])
    if r.get("status_reason") and r["status_reason"] != "claims":
        st += f"({r['status_reason']})"
    bits = [f"{r['node_id']} {r['kind']} {st}", f"주장 {r.get('claims', 0)}"]
    if r.get("size") is not None:
        bits.append(f"크기 {r['size']}")
    exp = r.get("exposure")
    bits.append(f"노출 {exp}" if exp not in (None, "unknown") else "노출 미측정")
    if r.get("signals"):
        bits.append("신호 " + ",".join(r["signals"]))
    bits.append(f"R{r.get('round', 0)}")
    if r.get("watched"):
        bits.append("지켜봄")
    tag = "[internal] " if r.get("label") == "internal" else ""
    return "  " * int(r.get("indent") or 0) + tag + " ".join(bits) + f" | {r['question']}"


def claim_line(c: dict[str, Any]) -> str:
    tag = "[internal] " if c.get("label") == "internal" else ""
    flags = "".join([" 재검토" if c.get("review_needed") else "", " 기각" if c.get("rejected") else ""])
    body = c.get("quote") or c.get("text") or c.get("item") or ""
    return f"{tag}{c['claim_id']} {c['kind']}{flags} | {body}"


def claim_detail(out: dict[str, Any]) -> str:
    c = out["claim"]
    lines = [f"{c['claim_id']} {c['kind']}  표시 {c.get('label')}  발행 {c.get('published_date') or '-'}"]
    if c.get("quote"):
        lines.append(f"인용: \"{c['quote']}\"  ({c.get('loc')})")
    if c.get("expr"):
        lines.append(f"산식: {c['expr']}  입력: {json.dumps(c.get('inputs'), ensure_ascii=False)}  "
                     f"결과: {(c.get('result') or {}).get('value')}")
    if c.get("text"):
        lines.append(f"글: {c['text']}")
    for row in out.get("tree") or []:
        cc = row["claim"]
        if row["depth"] == 0:
            continue
        lines.append("  " * row["depth"] + f"└ {cc.get('claim_id')} {cc.get('kind', '?')}"
                     + ("" if row.get("current", True) else " (대체됨)"))
    return "\n".join(lines)


def pending_line(r: dict[str, Any]) -> str:
    d = r.get("detail") or {}
    if r.get("kind") == "external_query":
        what = f"나갈 검색어: {d.get('query')}"
    elif r.get("kind") == "fetch":
        what = f"받을 자료: {d.get('title')} ({d.get('connector')})"
    else:
        what = json.dumps(d, ensure_ascii=False)
    tag = "[internal] " if r.get("label") == "internal" else ""
    return f"{tag}{r['req_id']} {r['kind']} | {what}"


def bounds_text(v: dict[str, Any]) -> str:
    lines = [f"멈춤: {v.get('stop_kind') or '-'} (보고 {v.get('report_id') or '-'})", *v.get("head", [])[1:], "",
             "관계망:", *v.get("graph", []), "", "경계:"]
    for r in v.get("boundary") or []:
        where = r.get("cut") or r.get("node_id") or r.get("entity")
        val = r.get("exposure") or r.get("share") or "-"
        lines.append(f"  {where} {r.get('rule')} 값 {val} 문턱 {r.get('threshold') or '-'}"
                     f" 근거 {', '.join(r.get('basis') or []) or '-'}")
    lines.append("보류된 확장 후보(고르고 Enter로 살린다): " + (", ".join(v.get("held_out") or []) or "없음"))
    return "\n".join(lines)


__all__ = ["bounds_text", "claim_detail", "claim_line", "node_line", "pending_line", "status_line"]
