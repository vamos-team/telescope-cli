"""보고를 터미널 글, JSON, Markdown으로 낸다. 모델을 부르지 않고 보고에 저장된 값만 쓴다(같은 보고 → 같은 글)."""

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


CHILD_KO = {"open": "열림", "answered": "답함", "not_found": "찾지 못함", "hold": "보류", "limit": "한도"}


def _root_node(report: dict[str, Any]) -> dict[str, Any] | None:
    nodes = report.get("nodes") or []
    return next((n for n in nodes if n.get("node_id") == report.get("root")), nodes[0] if nodes else None)


def basis_note(n: dict[str, Any] | None) -> str:
    """답한 마디가 부재만으로 닫혔으면 그 표시와 자식 상태별 수(닫는 규칙은 그대로, 보이기만 한다)."""
    if not n or n.get("basis") != "absence_only":
        return ""
    kids = n.get("child_status") or {}
    tail = ", ".join(f"{CHILD_KO.get(k, k)} {v}" for k, v in sorted(kids.items()))
    return " [부재만" + (f". 하위: {tail}" if tail else "") + "]"


def stop_kind_text(kind: str | None, root: dict[str, Any] | None) -> str:
    text = STOP_KIND_KO.get(kind, kind or "-")
    if kind == "answered" and root and root.get("basis") == "absence_only":
        text += "(부재만. 사실이나 계산 없이 하위 질문이 찾지 못함·한도로 끝났다)"
    return text


def to_terminal(report: dict[str, Any]) -> str:
    lines: list[str] = []
    b = report.get("bounds") or {}
    kind = b.get("stop_kind")
    lines.append(f"멈춤: {stop_kind_text(kind, _root_node(report))} (stop_reason {report.get('stop_reason') or '-'})")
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
    shown_at: dict[str, str] = {}
    for n in report.get("nodes") or []:
        indent = "  " * int(n.get("depth") or 0)
        lines.append(f"{indent}[{n['node_id']}] {n['kind']} | {n['status']}"
                     + (f"({n['status_reason']})" if n.get("status_reason") else "") + basis_note(n)
                     + f" | {n['question']}")
        for s in by_node.get(n["node_id"], []):
            lines.append(f"{indent}  - {s['text']} [{', '.join(s['claims'])}] <{TAG_KO.get(s['tag'], s['tag'])}>")
            if s.get("by") == "code" and s.get("template") is None:
                continue
            for cid in s["claims"]:
                e = ev.get(cid)
                if e and e.get("kind") == "fact" and cid in shown_at:
                    # 같은 사실이 여러 마디에 붙었으면 위치·주소·주석은 처음 한 번만 보이고 뒤에는 인용만 다시 보인다
                    lines.append(f"{indent}      인용: \"{e.get('quote')}\" (위 [{shown_at[cid]}]의 같은 근거)")
                    continue
                if e and e.get("kind") == "fact":
                    shown_at[cid] = n["node_id"]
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
                 f"버린 문장 {c.get('sentences_dropped', 0)}  한도 마디 {c.get('nodes_limit', 0)}"
                 + (f"  문장에 쓰지 않은 주장 {c['uncited_claims']}" if c.get("uncited_claims") else ""))
    rows = [r for r in b.get("boundary") or [] if r.get("cut")]
    if rows:
        lines.append("보류된 확장 후보: " + ", ".join(f"{r['rule']}" for r in rows))
    lines.append(f"기준 시점: {report.get('as_of')}  보고: {report.get('report_id') or '-'}")
    return "\n".join(lines)




# ---------------------------------------------------------------- T13: Markdown 내보내기

STATUS_KO = {"open": "열림", "answered": "답함", "not_found": "이 범위에서 찾지 못함", "hold": "보류", "limit": "한도 도달"}
REASON_KO = {"needs_info": "추가 정보 필요", "pending": "승인 대기", "ask_user": "사용자 답 대기", "user_hold": "사용자 보류",
             "user_drop": "사용자가 뺌"}
NO_CALIBRATION = "멈춤 기준은 보정되지 않은 기본값이다"
MAY_CHANGE = "남은 조사로 결론이 바뀔 수 있다"
NO_BASELINE = "기준치 미확정: 크기 기반 판정을 쓰지 않았다. 멈춤은 구조 조건(전파 1회, 포화)과 횟수 상한에 따른 것이다"
#: 경계 표시로 그리는 관계 선의 규칙(02의 `graph`의 경계 규칙)
EDGE_BOUNDARY = ("faded_out", "ratio_unknown", "tail_share", "already_propagated")
INTERNAL = "internal"
MASKED = "가림"


def _is_internal(x: Any) -> bool:
    return isinstance(x, dict) and (x.get("label") or INTERNAL) == INTERNAL


def _cell(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, (list, tuple)):
        return ", ".join(_cell(x) for x in v) or "-"
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    return str(v).replace("|", "\\|").replace("\n", " ")


def _table(head: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows]
    return out


def _internal_claims(evidence: list[dict[str, Any]]) -> set[str]:
    """`label`이 internal인 주장과, 기댄 주장 사슬에 internal이 있는 주장(근거 목록의 `deps`로 따라간다)."""
    by_id = {e["claim_id"]: e for e in evidence}
    bad = {cid for cid, e in by_id.items() if _is_internal(e)}
    changed = True
    while changed:
        changed = False
        for cid, e in by_id.items():
            if cid not in bad and any(d in bad for d in e.get("deps") or []):
                bad.add(cid)
                changed = True
    return bad


def _baseline_hidden(b: dict[str, Any]) -> bool:
    bl = b.get("baseline") or {}
    return _is_internal(bl) and bl.get("status") == "set"


def _public_bounds(b: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """멈춤 기준 블록의 공개본: internal 기준선의 값(M, PM, CT, 기준치, 인용), 그에 기댄 남은 영향·노출·누출 몫,
    internal 경계 줄과 보류 후보, internal 개체 이름과 관계를 가린다. 뺀 수를 함께 돌려준다."""
    if not b:
        return b, 0
    out = dict(b)
    n = 0
    hide = _baseline_hidden(b)
    if hide:
        bl = dict(b["baseline"])
        for k in ("decision_entity", "base", "base_item", "base_quote", "base_published", "M", "PM", "CT"):
            if bl.get(k) is not None:
                bl[k] = MASKED
        out["baseline"] = bl
        n += 1
        res = dict(b.get("residual") or {})
        if res.get("R") is not None:
            res["R"] = MASKED
        out["residual"] = res
        out["rounds"] = [{**r, "exposure_sum": MASKED if r.get("exposure_sum") is not None else None}
                         for r in b.get("rounds") or []]
        if b.get("leakage"):
            out["leakage"] = {**b["leakage"], "out_of_scope_share": MASKED}
    bad_cuts: set[str] = set()
    rows = []
    for r in b.get("boundary") or []:
        if r.get("label") == INTERNAL:
            n += 1
            if r.get("cut"):
                bad_cuts.add(r["cut"])
            continue
        if hide:
            r = {**r, **{k: MASKED for k in ("exposure", "share", "value") if r.get(k) not in (None, "unknown")}}
        rows.append(r)
    out["boundary"] = rows
    held = []
    for c in b.get("held_candidates") or []:
        if _is_internal(c):
            n += 1
            if c.get("cut_id"):
                bad_cuts.add(c["cut_id"])
            continue
        held.append(c)
    out["held_candidates"] = held
    out["held_out"] = [c for c in b.get("held_out") or [] if c not in bad_cuts]
    g = b.get("graph")
    if g:
        ents, rels = _graph_parts(b)
        new_ents = []
        for e in ents:
            if _is_internal(e):
                n += 1
                e = {**e, "name": MASKED}
            new_ents.append(e)
        new_rels = []
        for rel in rels:
            if _is_internal(rel):
                n += 1
                rel = {**rel, "type": MASKED, "type_label": None, "ratio": None, "ratio_value": None,
                       "attrs": None, "claims": []}
            new_rels.append(rel)
        out["graph"] = {**{k: v for k, v in g.items() if k not in ("entities", "nodes", "relations", "edges")},
                        "entities": new_ents, "relations": new_rels}
    return out, n


def public_filter(report: dict[str, Any]) -> tuple[dict[str, Any], dict[str, int]]:
    """`--public-only`의 공통 거르개(JSON과 Markdown이 함께 쓴다). internal 주장을 가리키는 문장과 근거, 사슬에
    internal이 있는 근거, internal 비교 표를 빼고, internal 마디(표시가 없으면 internal로 본다)의 질문은 번호로
    바꾸며, 멈춤 기준 블록의 internal 값과 이름을 가린다."""
    ev = list(report.get("evidence") or [])
    bad = _internal_claims(ev)
    sents = [s for s in report.get("sentences") or []
             if not _is_internal(s) and not any(c in bad for c in s.get("claims") or [])]
    kept_ev = [e for e in ev if e["claim_id"] not in bad]
    tables = [t for t in report.get("compare_tables") or [] if not _is_internal(t)]
    hidden_nodes = {n["node_id"] for n in report.get("nodes") or [] if _is_internal(n)}
    nodes = [{**n, "question": f"({n['node_id']})"} if n["node_id"] in hidden_nodes else n
             for n in report.get("nodes") or []]
    status_lines = []
    for x in report.get("status_lines") or []:
        if x.get("node_id") in hidden_nodes or x.get("node_id") not in {n["node_id"] for n in nodes}:
            st = STATUS_KO.get(x.get("status"), x.get("status") or "-")
            x = {**x, "text": f"{st}: ({x.get('node_id')})"}
        status_lines.append(x)
    bounds, nb = _public_bounds(report.get("bounds") or {})
    out = {**report, "sentences": sents, "evidence": kept_ev, "compare_tables": tables, "nodes": nodes}
    if "status_lines" in report:
        out["status_lines"] = status_lines
    if "bounds" in report:
        out["bounds"] = bounds
    removed = {"sentences": len(report.get("sentences") or []) - len(sents), "evidence": len(ev) - len(kept_ev),
               "tables": len(report.get("compare_tables") or []) - len(tables), "questions": len(hidden_nodes),
               "bounds": nb}
    return out, removed


def _question(n: dict[str, Any], public_only: bool) -> str:
    if public_only and _is_internal(n):
        return f"({n['node_id']})"
    return n.get("question") or ""


def _status_text(n: dict[str, Any]) -> str:
    st = STATUS_KO.get(n.get("status"), n.get("status") or "-")
    r = n.get("status_reason")
    if r and r != "claims":
        st += f"({REASON_KO.get(r, r)})"
    return st + basis_note(n)


def _evidence_lines(e: dict[str, Any]) -> list[str]:
    """근거 한 줄과 종류별 항목(02의 `evidence`)."""
    head = f"- {e['claim_id']} [{TAG_KO.get(e.get('kind'), e.get('kind'))}] 발행 {e.get('published_date') or '-'}"
    out = [head]
    k = e.get("kind")
    if k == "fact":
        out.append(f"  - 인용: \"{e.get('quote')}\" ({e.get('loc')})")
        meta = [f"문서 {e['doc_title']}" if e.get("doc_title") else None,
                f"작성 {e['author_role']}" if e.get("author_role") else None,
                f"검토 {e['assurance']}" if e.get("assurance") else None]
        if any(meta):
            out.append("  - " + ", ".join(m for m in meta if m))
        if e.get("url"):
            # 웹 사본은 인용 문구와 주소, 받은 시각만 낸다(미정: U11)
            out.append(f"  - 주소: {e['url']} (받은 시각 {e.get('fetched_at') or '-'})")
    elif k == "calc":
        res = e.get("result") or {}
        ins = ", ".join(f"{a}={c}" for a, c in sorted((e.get("inputs") or {}).items()))
        out.append(f"  - 산식: {e.get('expr')} / 입력: {ins or '-'} / 결과: {res.get('value')} {res.get('unit') or ''}"
                   .rstrip())
    elif k == "estimate":
        prem = "; ".join(str(p) for p in e.get("premises") or []) or "-"
        out.append(f"  - 전제: {prem}")
        out.append(f"  - 틀렸다고 볼 조건: {e.get('falsifier') or '-'}")
        out.append(f"  - 반증 탐색 범위: {e.get('counter_scope') or '-'}")
    elif k == "absence":
        out.append(f"  - 범위: {e.get('scope_text') or '-'}")
    elif k == "proposal":
        out.append(f"  - 확인하지 못한 것: {'; '.join(e.get('unverified') or []) or '-'}")
    if e.get("conflicts_with"):
        out.append(f"  - 불일치 상대: {', '.join(e['conflicts_with'])}")
    for note in e.get("notes") or []:
        out.append(f"  - {note}")
    return out


def _bounds_head(b: dict[str, Any], public_only: bool, removed: dict[str, int],
                 root: dict[str, Any] | None = None) -> list[str]:
    kind = b.get("stop_kind")
    lines = [f"# 멈춤: {kind or '-'} ({stop_kind_text(kind, root) if kind else '-'})", ""]
    if kind == "bounded":
        lines.append(BOUNDED_HEADER)
    bl = b.get("baseline") or {}
    hide_bl = public_only and _is_internal(bl) and bl.get("status") == "set"
    if hide_bl:
        lines.append("기준선: 내부 자료라 뺐다")
    elif bl.get("status") == "set":
        src = ", ".join(f"{k}={v}" for k, v in sorted((bl.get("sources") or {}).items())) or "-"
        line = (f"기준선: 판단 주체 {bl.get('decision_entity') or '-'}, 기준치 {bl.get('base') or '-'}"
                f"({bl.get('base_item') or '-'}"
                + (f", 인용 \"{bl['base_quote']}\"" if bl.get("base_quote") else "")
                + (f", 발행 {bl['base_published']}" if bl.get("base_published") else "")
                + f"), M {bl.get('M')}, PM {bl.get('PM')}, CT {bl.get('CT')}, 출처 등급 {src}")
        if bl.get("fallback"):
            line += ", 대체 기준(자산)"
        lines.append(line)
    else:
        lines.append(NO_BASELINE)
    res = b.get("residual") or {}
    if hide_bl:
        lines.append(f"남은 영향: 내부 자료라 뺐다. {MAY_CHANGE}")
    elif res.get("R") is not None:
        lines.append(f"남은 영향 R: {res['R']}" + (f". {MAY_CHANGE}" if res.get("may_change") else ""))
    else:
        lines.append(f"남은 영향 R: 판정 불가({res.get('undetermined_because') or '-'})"
                     + (f". {MAY_CHANGE}" if res.get("may_change", True) else ""))
    if kind == "budget" and MAY_CHANGE not in lines[-1]:
        lines.append(MAY_CHANGE)
    for note in b.get("notes") or []:
        if note not in (NO_CALIBRATION, NO_BASELINE):
            lines.append(note)
    if b.get("defaults_only", True):
        lines.append(NO_CALIBRATION)
    return lines


def _bounds_tables(b: dict[str, Any], public_only: bool, removed: dict[str, int]) -> list[str]:
    hide_values = public_only and _is_internal(b.get("baseline") or {}) and (b.get("baseline") or {}).get("status") == "set"
    lines: list[str] = []
    rounds = b.get("rounds") or []
    if rounds:
        lines += ["", "## 라운드 (직접 효과 / 파급 효과)", ""]
        lines += _table(["라운드", "효과", "마디 수", "노출 합"],
                        [[r.get("round"), "직접 효과" if not r.get("round") else "파급 효과", r.get("nodes"),
                          MASKED if hide_values else r.get("exposure_sum")] for r in rounds])
    rows = []
    for r in b.get("boundary") or []:
        if public_only and r.get("label") == INTERNAL:
            continue
        where = r.get("node_id") if not r.get("cut") else r["cut"]
        if r.get("entity"):
            where = r["entity"]
        value = r.get("exposure") if r.get("exposure") is not None else r.get("share") or r.get("value")
        lines_basis = r.get("basis") or r.get("ratios") or []
        rows.append([where, r.get("rule"), MASKED if hide_values and value not in (None, "unknown") else value,
                     r.get("threshold"), lines_basis])
    lines += ["", "## 경계", ""]
    lines += _table(["마디 또는 cut_id", "규칙", "값", "문턱", "근거 주장"], rows) if rows else ["(경계 없음)"]
    held = [c for c in b.get("held_out") or []]
    labels_by_cut = {r.get("cut"): r.get("label") for r in b.get("boundary") or [] if r.get("cut")}
    if public_only:
        held = [c for c in held if labels_by_cut.get(c) != INTERNAL]
    lines += ["", "## 보류된 확장 후보", ""]
    lines += [f"- {c} (tele agenda add --cut {c})" for c in held] or ["(없음)"]
    lines += ["", "## 크기 미측정 마디", "", (", ".join(b.get("unmeasured") or []) or "(없음)")]
    leak = b.get("leakage")
    lines += ["", "## 누출 몫", ""]
    if leak:
        lines += _table(["범위 밖 비율 합", "근거 주장"],
                        [[MASKED if hide_values else leak.get("out_of_scope_share"), leak.get("claims") or []]])
    else:
        lines.append("(없음)")
    return lines


def _graph_parts(b: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    g = b.get("graph") or {}
    ents = g.get("entities") if "entities" in g else g.get("nodes")
    rels = g.get("relations") if "relations" in g else g.get("edges")
    return list(ents or []), list(rels or [])


def _edge_boundary(rel: dict[str, Any], b: dict[str, Any]) -> str | None:
    if rel.get("boundary"):
        return rel["boundary"]
    for r in b.get("boundary") or []:
        if r.get("entity") == rel.get("dst") and r.get("rule") in EDGE_BOUNDARY:
            return r["rule"]
    return None


def _ratio(rel: dict[str, Any]) -> str:
    v = rel.get("ratio_value") if "ratio_value" in rel else rel.get("ratio")
    return "?" if v in (None, "unmeasured", "unknown") else str(v)


def _q(text: str) -> str:
    return str(text).replace('"', "'").replace("\n", " ")


def graph_mermaid(b: dict[str, Any], public_only: bool = False) -> list[str]:
    """관계망 그림(Mermaid). 개체는 라운드별 층(subgraph), 선에는 종류와 전달 비율(측정 안 된 것은 ?)과 근거 주장
    번호를 단다. 경계 규칙이 걸린 선은 점선과 규칙 이름으로 그린다. 결정적이다(번호 순으로 그린다)."""
    ents, rels = _graph_parts(b)
    if not ents and not rels:
        return ["(관계 노트에 이 아젠다에서 닿는 관계가 없다)"]
    hidden = {e["entity_id"] for e in ents if public_only and _is_internal(e)}
    layers: dict[str, list[dict[str, Any]]] = {}
    for e in sorted(ents, key=lambda x: x["entity_id"]):
        r = e.get("round")
        layers.setdefault("?" if r is None else str(r), []).append(e)
    out = ["```mermaid", "graph LR"]
    for r in sorted(layers, key=lambda k: (k == "?", int(k) if k != "?" else 0)):
        out.append(f'  subgraph R{r if r != "?" else "x"}["라운드 {r}"]')
        for e in layers[r]:
            name = MASKED if e["entity_id"] in hidden else _q(e.get("name") or "")
            out.append(f'    {e["entity_id"]}["{e["entity_id"]} {name}"]')
        out.append("  end")
    for rel in sorted(rels, key=lambda x: (x.get("rel_id") or "", x.get("src") or "", x.get("dst") or "")):
        if public_only and _is_internal(rel):
            out.append(f'  {rel["src"]} -.-|"{MASKED}"| {rel["dst"]}')
            continue
        rule = _edge_boundary(rel, b)
        label = f"{rel.get('type')} {_ratio(rel)} [{', '.join(rel.get('claims') or []) or '-'}]"
        if rule:
            out.append(f'  {rel["src"]} -.->|"{_q(label)} {rule}"| {rel["dst"]}')
        else:
            out.append(f'  {rel["src"]} -->|"{_q(label)}"| {rel["dst"]}')
    out.append("```")
    return out


def graph_text(b: dict[str, Any]) -> list[str]:
    """터미널용 글자 그림: 라운드별 층으로 개체를 늘어놓고, 관계마다 한 줄(종류, 비율, 근거, 경계 규칙)."""
    ents, rels = _graph_parts(b)
    if not ents and not rels:
        return ["(관계 없음)"]
    lines = []
    layers: dict[str, list[str]] = {}
    for e in sorted(ents, key=lambda x: x["entity_id"]):
        r = e.get("round")
        tag = " [internal]" if _is_internal(e) else ""
        layers.setdefault("?" if r is None else str(r), []).append(f"{e['entity_id']} {e.get('name')}{tag}")
    for r in sorted(layers, key=lambda k: (k == "?", int(k) if k != "?" else 0)):
        lines.append(f"라운드 {r}: " + " | ".join(layers[r]))
    for rel in sorted(rels, key=lambda x: (x.get("rel_id") or "", x.get("src") or "")):
        rule = _edge_boundary(rel, b)
        arrow = "-.->" if rule else "--->"
        lines.append(f"  {rel['src']} {arrow} {rel['dst']}  {rel.get('type')} {_ratio(rel)} "
                     f"[{', '.join(rel.get('claims') or []) or '-'}]" + (f"  경계 {rule}" if rule else ""))
    return lines


def render_markdown(report: dict[str, Any], public_only: bool = False) -> str:
    """02의 보고 모양 하나를 Markdown으로. 모델을 부르지 않고 문장을 새로 쓰지 않는다. 같은 입력 → 같은 글."""
    rep = report
    removed: dict[str, int] = {"sentences": 0, "evidence": 0, "tables": 0, "questions": 0, "bounds": 0}
    if public_only:
        rep, r = public_filter(report)
        removed.update(r)
    b = rep.get("bounds") or {}
    lines = _bounds_head(b, public_only, removed, _root_node(rep))
    models = ", ".join(f"{k}={v}" for k, v in sorted((rep.get("models") or {}).items())) or "-"
    hashes = ", ".join(f"{k}={v}" for k, v in sorted((rep.get("prompt_hashes") or {}).items())) or "-"
    lines += ["", f"- 보고: {rep.get('report_id') or '-'} (실행 {rep.get('run_id') or '-'})",
              f"- 기준 시점: {rep.get('as_of')}", f"- 만든 시각: {rep.get('generated_at') or '-'}",
              f"- 모델 별칭: {models}", f"- 프롬프트 해시: {hashes}",
              f"- 내부 자료 포함: {'예' if rep.get('contains_internal') else '아니오'}"
              + (" (공개본: internal 항목을 뺐다)" if public_only else "")]
    ev = {e["claim_id"]: e for e in rep.get("evidence") or []}
    by_node: dict[str, list[dict[str, Any]]] = {}
    for s in rep.get("sentences") or []:
        by_node.setdefault(s.get("node_id") or "", []).append(s)
    tables = {t["node_id"]: t for t in rep.get("compare_tables") or []}
    lines += ["", "## 아젠다와 문장", ""]
    shown_at: dict[str, str] = {}
    for n in rep.get("nodes") or []:
        indent = "  " * int(n.get("depth") or 0)
        lines.append(f"{indent}- **[{n['node_id']}] {n.get('kind')} | {_status_text(n)}** {_question(n, public_only)}")
        for s in by_node.get(n["node_id"], []):
            tag = TAG_KO.get(s.get("tag"), s.get("tag"))
            dates = sorted({ev[c].get("published_date") for c in s.get("claims") or [] if c in ev
                            and ev[c].get("published_date")})
            when = f" (기준일 {', '.join(dates)})" if dates else ""
            lines.append(f"{indent}  - {s.get('text')} [{', '.join(s.get('claims') or [])}] <{tag}>{when}")
            for cid in s.get("claims") or []:
                e = ev.get(cid)
                if e and e.get("kind") == "fact" and s.get("template") is not None:
                    if cid in shown_at:
                        lines.append(f"{indent}    - 인용: \"{e.get('quote')}\" (위 [{shown_at[cid]}]의 같은 근거)")
                        continue
                    shown_at[cid] = n["node_id"]
                    lines.append(f"{indent}    - 인용: \"{e.get('quote')}\" ({e.get('loc')})")
        t = tables.get(n["node_id"])
        if t:
            for tl in t.get("lines") or []:
                lines.append(f"{indent}  - {tl} <코드>")
    lines += ["", "## 근거", ""]
    for cid in sorted(ev):
        lines += _evidence_lines(ev[cid])
    if not ev:
        lines.append("(근거 없음)")
    nodes = {n["node_id"]: n for n in rep.get("nodes") or []}
    lines += ["", "## 답하지 못한 질문", ""]
    un = rep.get("unanswered") or []
    lines += [f"- [{i}] {_status_text(nodes.get(i, {}))} {_question(nodes.get(i, {'node_id': i}), public_only)}"
              for i in un] or ["(없음)"]
    lines += _bounds_tables(b, public_only, removed)
    lines += ["", "## 관계망", ""]
    graph = graph_mermaid(b, public_only)
    lines += graph
    c = rep.get("counts") or {}
    lines += ["", "## 집계", "",
              f"- 걸음 {c.get('steps', 0)}, 걸음 실패 {c.get('steps_failed', 0)}, 대조 탈락 {c.get('rejected', 0)}, "
              f"버린 문장 {c.get('sentences_dropped', 0)}, 한도에 닿은 마디 {c.get('nodes_limit', 0)}"
              + (f", 문장에 쓰지 않은 주장 {c['uncited_claims']}" if c.get("uncited_claims") else "")]
    if c.get("sentences_stale"):
        lines.append(f"- 버린 문장 가운데 내보내기 전 다시 본 규칙 1로 뺀 문장 {c['sentences_stale']}")
    if public_only:
        lines.append(f"- 공개본에서 뺀 것: 문장 {removed['sentences']}, 근거 {removed['evidence']}, "
                     f"비교 표 {removed['tables']}, 가린 질문 {removed['questions']}, 멈춤 기준의 값과 줄 {removed['bounds']}")
    return "\n".join(lines) + "\n"


__all__ = ["BOUNDED_HEADER", "graph_mermaid", "graph_text", "public_filter", "render_markdown", "to_json",
           "to_terminal"]
