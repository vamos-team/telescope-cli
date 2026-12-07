"""보고 조립(02의 "보고"). 아젠다 나무 순서로 마디마다 문장을 모으고, 근거와 집계를 붙여 새 번호의 파일로 쓴다.

모델을 부르지 않는다. 모델이 쓴 문장 후보(`drafts`)는 종합 단계(`loop.machine`)가 넘기고, 여기서 `check_sentence`로
다시 검사한다. 부재 문장, 마디 상태 줄, 답하지 못한 질문, 집계, 틀 문장, 이후 자료 확인 문구는 코드가 쓴다.
`report`는 `loop`를 부르지 않는다. 경계 표는 아젠다와 실행 기록의 `cut` 사건에서 만든다.
"""

from __future__ import annotations

import json
import os
from typing import Any

from .. import ids, jsonl, labels, runlog
from ..agenda import expand
from ..agenda import store as agenda_store
from ..agenda.schema import NEEDS_INFO
from ..ingest import shape
from ..ledger import store as ledger_store
from ..notes import store as notes_store
from ..workspace import Workspace
from . import check

STATUS_KO = {"open": "열림", "answered": "답함", "not_found": "이 범위에서 찾지 못함", "hold": "보류", "limit": "한도 도달"}
REASON_KO = {NEEDS_INFO: "추가 정보 필요", "pending": "승인 대기", "ask_user": "사용자 답 대기", "user_hold": "사용자 보류",
             "user_drop": "사용자가 뺌"}


def freshness(ws: Workspace, run_id: str | None, claim: dict[str, Any], calls: list[dict[str, Any]] | None = None) -> bool:
    """01의 규칙 9. 이번 실행의 주장이면 참. 앞선 실행의 주장이면 이번 실행에 그 주장의 `subject`를 범위로 하고
    기간이 발행일 이후를 덮는 `find_source`나 `search`가 있을 때만 참이다."""
    if claim.get("run_id") == run_id and run_id is not None:
        return True
    subj = claim.get("subject")
    pub = claim.get("published_date") or ""
    if not subj or not run_id:
        return False
    calls = calls if calls is not None else jsonl.read(ws.calls_file)
    for c in calls:
        if c.get("run_id") != run_id or not c.get("ok") or c.get("action") not in ("search", "find_source"):
            continue
        scope = (c.get("args") or {}).get("scope") or c.get("args") or {}
        if scope.get("entity") != subj:
            continue
        to = scope.get("period_to")
        if to is None or str(to) >= pub[:len(str(to))]:
            return True
    return False


def stale_note(claim: dict[str, Any]) -> str:
    # 발행일이 없는 주장(부재 등)은 그 주장을 적은 날을 기준으로 보인다. "None 기준"이 새지 않게 한다.
    day = claim.get("published_date") or (str(claim.get("at") or "")[:10] or "발행일 없음")
    return f"{day} 기준. 이후 자료는 확인하지 않았다"


def _evidence(ws: Workspace, view: Any, cid: str, run_id: str | None, calls: list[dict[str, Any]]) -> dict[str, Any]:
    c = view.get(cid) or {}
    ev: dict[str, Any] = {"claim_id": cid, "kind": c.get("kind"), "label": c.get("label"),
                          "published_date": c.get("published_date"), "deps": list(c.get("deps") or []),
                          "freshness_checked": freshness(ws, run_id, c, calls), "notes": [],
                          "item": c.get("item"), "period": c.get("period")}
    if c.get("kind") == "fact":
        meta = {}
        try:
            meta = shape.load_meta(ws, c["loc"].split("#")[0])
        except (shape.LocError, KeyError):
            pass
        ev.update(quote=c.get("quote"), loc=c.get("loc"), doc_title=meta.get("title"),
                  author_role=(meta.get("attrs") or {}).get("author_role"),
                  assurance=(meta.get("attrs") or {}).get("assurance"), url=meta.get("url"),
                  fetched_at=meta.get("fetched_at"))
        num = c.get("num")
        if isinstance(num, dict):
            ev["num"] = {k: num.get(k) for k in ("raw", "value", "unit", "scale", "currency", "basis", "period")}
        if isinstance(num, dict) and num.get("restated") == "not_marked":
            ev["notes"].append("재작성 표기 없음")
    elif c.get("kind") == "calc":
        ev.update(expr=c.get("expr"), inputs=c.get("inputs"), result=c.get("result"))
    elif c.get("kind") == "estimate":
        ev.update(premises=c.get("premises"), falsifier=c.get("falsifier"),
                  counter_scope=(c.get("counter") or {}).get("scope_text"))
    elif c.get("kind") == "absence":
        ev.update(scope_text=c.get("scope_text"))
    elif c.get("kind") == "proposal":
        ev.update(unverified=list(c.get("unverified") or []))
        if not c.get("unverified"):
            ev["notes"].append("확인하지 못한 것을 적지 않았다")
    if not ev["freshness_checked"]:
        ev["notes"].append(stale_note(c))
    return ev


def _compare_tables(ws: Workspace, order: list[Any], view: Any, entities: dict[str, Any]) -> list[dict[str, Any]]:
    """집합 마디마다 코드가 모은 비교 표(01의 `compare`). 빈 칸은 하위 마디의 상태와 이유로 적는다."""
    out = []
    for n in order:
        if n.target.set is None:
            continue
        try:
            t = expand.collect(ws, n.node_id)
        except ValueError:
            continue
        labs = [n.label]
        for r in t.rows:
            labs.append((entities.get(r.get("entity_id")) or {}).get("label") or labels.INTERNAL)
            for cell in r["cells"]:
                if cell and cell.get("claim_id"):
                    labs.append((view.get(cell["claim_id"]) or {}).get("label") or labels.INTERNAL)
        out.append({"node_id": n.node_id, "columns": t.columns, "rows": t.rows,
                    "lines": expand.table_sentences(t), "by": "code", "label": labels.merge(labs)})
    return out


def _basis(tree: Any, n: Any, view: Any) -> dict[str, Any]:
    """마디의 답이 무엇에 기댔는지(보이기만 한다. 닫는 규칙은 01 그대로다).

    `basis`: 답한 마디 밑(자기 포함)에 부재 말고 현재 판 주장이 하나도 없으면 `absence_only`, 아니면 None.
    `child_status`: 자식 마디의 상태별 수(자식이 없으면 None)."""
    kids = [k for k in tree.nodes.values() if k.parent == n.node_id]
    child_status: dict[str, int] | None = None
    if kids:
        child_status = {}
        for k in kids:
            st = getattr(k.status, "value", k.status)
            child_status[st] = child_status.get(st, 0) + 1
    basis = None
    if n.status == "answered":
        ids = {n.node_id, *(d.node_id for d in tree.descendants(n.node_id))}
        attached = {c for x in [n, *tree.descendants(n.node_id)] for c in (x.attached or [])}
        substance = any(c.get("kind") != "absence" and (c.get("node_id") in ids or c["claim_id"] in attached)
                        for c in view.current())
        if not substance:
            basis = "absence_only"
    return {"basis": basis, "child_status": child_status}


def _closure(view: Any, cids: list[str]) -> list[str]:
    out: list[str] = []
    stack = list(cids)
    while stack:
        cid = stack.pop(0)
        if cid in out:
            continue
        out.append(cid)
        c = view.get(cid) or {}
        stack.extend(d for d in c.get("deps") or [] if d not in out)
    return out


def _next_report_id(ws: Workspace) -> str:
    ws.reports_dir.mkdir(parents=True, exist_ok=True)
    while True:
        best = None
        best_n = 0
        for p in ws.reports_dir.glob("rp*.json"):
            try:
                n = ids.id_number("report", p.stem)
            except ValueError:
                continue
            if n > best_n:
                best_n, best = n, p.stem
        rid = ids.next_id("report", best)
        try:
            fd = os.open(ws.report_file(rid), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            continue
        os.close(fd)
        return rid


def build(ws: Workspace, run_id: str | None, root: str, node: str | None = None, *,
          drafts: dict[str, list[dict[str, Any]]] | None = None, stop_reason: str | None = None,
          bounds: dict[str, Any] | None = None, write: bool = True,
          pre_dropped: dict[str, int] | None = None, basis_run: str | None = None) -> dict[str, Any]:
    """보고 하나. `drafts`는 마디 → 모델이 쓴 문장 후보(번호 자리표시의 틀, `handles`)다.

    `bounds`는 부르는 쪽(`loop`, `ops`)이 `loop.bounds.bounds_block`으로 만든 블록이다(`report`는 `loop`를 부르지 않는다).
    `pre_dropped`는 종합 단계가 검사 전에 버린 문장 후보의 사유별 수다(버린 문장 수에 더한다).
    `basis_run`은 끝난 조사 실행을 보고만 새 실행(`run_id`)에서 다시 할 때의 그 조사 실행이다. 이후 자료 확인(규칙 9)은
    그 실행을 "이번 실행"으로 보고, 걸음 수와 대조 탈락은 그 실행의 것(종합 걸음 제외)에 이번 종합 걸음을 더한다.
    """
    fresh_run = basis_run or run_id
    drafts = drafts or {}
    tree = agenda_store.load(ws)
    top = tree.need(node or root)
    order = [top, *tree.descendants(top.node_id)]
    view = ledger_store.view(ws)
    entities = {e["entity_id"]: e for e in notes_store.current_entities(ws)}
    calls = jsonl.read(ws.calls_file)
    sentences: list[dict[str, Any]] = []
    dropped = 0
    drop_reasons: dict[str, int] = {}
    unanswered: list[str] = []
    status_lines: list[dict[str, Any]] = []

    def note_drop(why: str | None, k: int = 1) -> None:
        nonlocal dropped
        dropped += k
        drop_reasons[why or "?"] = drop_reasons.get(why or "?", 0) + k

    for why, k in (pre_dropped or {}).items():
        if k:
            note_drop(why, k)
    uncited: list[str] = []

    # 모델 문장을 먼저 모두 검사한다. 위 마디는 아래 마디보다 먼저 돌므로, 자식의 주장으로 닫힌 위 마디가
    # 자식에서 이미 쓰인 주장에 틀 문장을 다시 붙이지 않게 통과한 문장의 주장을 미리 안다(규칙 6)
    checked: dict[str, list[dict[str, Any]]] = {}
    for n in order:
        for d in drafts.get(n.node_id, []):
            ok, why = check.check_sentence({**d, "node_id": n.node_id}, view, entities)
            if ok is None:
                note_drop(why)
            else:
                checked.setdefault(n.node_id, []).append(ok)
    passed_claims = {c for ss in checked.values() for s in ss for c in s["claims"]}

    for n in order:
        node_sents: list[dict[str, Any]] = list(checked.get(n.node_id, []))
        used = passed_claims | {c for s in sentences + node_sents for c in s["claims"]}
        # 부재 문장(코드)
        for c in view.current():
            if c.get("node_id") == n.node_id and c.get("kind") == "absence" and c["claim_id"] not in used:
                st = view.marks_of(c["claim_id"])
                if st.review_needed or st.rejected:
                    # 규칙 1: 재검토·기각 표시가 붙은 부재는 문장으로 내지 않고 버린 문장으로 센다(내보내기와 같다)
                    note_drop("rule1")
                    if c["claim_id"] not in uncited:
                        uncited.append(c["claim_id"])
                    used.add(c["claim_id"])
                    continue
                node_sents.append({"text": c.get("scope_text") or "", "template": None, "claims": [c["claim_id"]],
                                   "tag": "absence", "by": "code", "node_id": n.node_id,
                                   "label": c.get("label") or labels.INTERNAL})
                used.add(c["claim_id"])
        # 닫은 주장 가운데 쓰이지 않은 것의 틀 문장
        below = {c for d in tree.descendants(n.node_id) for c in d.closed_by}
        for cid in n.closed_by:
            if cid in used or cid in below:
                continue        # 아래 마디도 이 주장으로 닫혔으면 틀 문장은 그 마디에 한 번만 붙인다
            c = view.get(cid)
            if c is None:
                continue
            subj = c.get("subject") if c.get("subject") in entities else None
            ok, why = check.check_sentence({**check.template_for(c, subj), "node_id": n.node_id}, view, entities)
            if ok is None:
                note_drop(why)
            else:
                node_sents.append(ok)
                used.add(cid)
        # 마디의 현재 판 주장(붙은 것 포함) 가운데 통과한 문장이 하나도 가리키지 않은 것: 틀 문장(규칙 6의 모양).
        # 재검토·기각 표시가 있거나 틀 문장을 쓸 수 없는 종류(추정, 제안: 글이 모델의 것이다)는 쓰지 않은 주장으로 센다
        attached = set(n.attached or [])
        for c in view.current():
            cid = c["claim_id"]
            if (c.get("node_id") != n.node_id and cid not in attached) or cid in used or c.get("kind") == "absence":
                continue
            st = view.marks_of(cid)
            if st.review_needed or st.rejected or c.get("kind") in ("estimate", "proposal"):
                if cid not in uncited:
                    uncited.append(cid)
                continue
            subj = c.get("subject") if c.get("subject") in entities else None
            ok, why = check.check_sentence({**check.template_for(c, subj), "node_id": n.node_id}, view, entities)
            if ok is None:
                note_drop(why)
                if cid not in uncited:
                    uncited.append(cid)
            else:
                node_sents.append(ok)
                used.add(cid)
        # 이후 자료 확인(규칙 9)
        extra = []
        for s in node_sents:
            for cid in s["claims"]:
                c = view.get(cid) or {}
                if not freshness(ws, fresh_run, c, calls):
                    extra.append({"text": stale_note(c), "template": None, "claims": [cid], "tag": s["tag"],
                                  "by": "code", "node_id": n.node_id, "label": c.get("label") or labels.INTERNAL})
        sentences += node_sents + extra
        if n.status != "answered":
            unanswered.append(n.node_id)
            reason = REASON_KO.get(n.status_reason or "", n.status_reason)
            status_lines.append({"node_id": n.node_id, "status": n.status, "status_reason": n.status_reason,
                                 "text": f"{STATUS_KO.get(n.status, n.status)}" + (f"({reason})" if reason else "")
                                         + f": {n.question}", "by": "code"})

    claim_ids = list(dict.fromkeys(c for s in sentences for c in s["claims"]))
    closure = _closure(view, claim_ids)
    # 불일치(`conflicts`)는 양쪽을 모두 보인다(00의 "출처의 속성과 충돌"). 상대 주장을 근거에 더하고 발행일 순으로 둔다
    pairs: dict[str, list[str]] = {}
    for m in view.marks:
        if m.get("mark") == "link" and m.get("relation") == "conflicts":
            pairs.setdefault(m["target"], []).append(m.get("link_to"))
            pairs.setdefault(m.get("link_to"), []).append(m["target"])
    for cid in list(closure):
        for other in pairs.get(cid, []):
            if other and other not in closure and view.get(other) is not None:
                closure.append(other)
    evidence = [_evidence(ws, view, cid, fresh_run, calls) for cid in closure]
    for ev in evidence:
        others = [o for o in pairs.get(ev["claim_id"], []) if o]
        if others:
            ev["conflicts_with"] = sorted(set(others), key=lambda o: ((view.get(o) or {}).get("published_date") or "", o))
    compare_tables = _compare_tables(ws, order, view, entities)
    start = (runlog.events(ws, run_id, "run_start") or [{}])[0] if run_id else {}
    steps = [r for r in runlog.events(ws, run_id, "step")] if run_id else []
    cuts = runlog.events(ws, run_id, "cut") if run_id else []
    if basis_run:
        steps = [r for r in runlog.events(ws, basis_run, "step") if r.get("type") != "synthesize"] + steps
        cuts = runlog.events(ws, basis_run, "cut") + cuts
    if stop_reason is None and run_id:
        ends = runlog.events(ws, run_id, "run_end")
        stop_reason = ends[-1]["stop_reason"] if ends else None
    rejected = [r for r in jsonl.read(ws.rejected_file) if run_id and r.get("run_id") in (run_id, basis_run)]
    models = dict(start.get("roles") or {})
    # 표시나 전송 모드로 `internal_model`에 간 걸음이 있으면 그 별칭도 보인다(역할 표에 없는 별칭)
    im = ws.settings.internal_model
    if im and im not in models.values() and any(st.get("model") == im for st in steps):
        models["internal_model"] = im
    report = {
        "report_id": None, "run_id": run_id, "root": root, "as_of": ws.settings.as_of,
        "generated_at": jsonl.now_utc(), "models": models, "prompt_hashes": start.get("prompt_hashes") or {},
        "mode": ws.settings.mode, "stop_reason": stop_reason,
        "contains_internal": any((s.get("label") or labels.INTERNAL) == labels.INTERNAL for s in sentences)
                             or any(labels.INTERNAL == (view.get(c) or {}).get("label") for c in claim_ids)
                             or any(labels.INTERNAL == (view.get(c) or {}).get("label") for c in closure)
                             or any(t.get("label") == labels.INTERNAL for t in compare_tables)
                             or any(n.label == labels.INTERNAL for n in order),
        "nodes": [{"node_id": n.node_id, "parent": n.parent, "kind": n.kind, "question": n.question,
                   "status": n.status, "status_reason": n.status_reason, "depth": n.depth, "label": n.label,
                   **_basis(tree, n, view)}
                  for n in order],
        "sentences": sentences,
        "status_lines": status_lines,
        "evidence": evidence,
        "compare_tables": compare_tables,
        "unanswered": unanswered,
        "counts": {"steps": len(steps), "steps_failed": sum(1 for s in steps if s.get("outcome") in ("failed", "aborted")),
                   "rejected": len(rejected), "sentences_dropped": dropped,
                   "nodes_limit": sum(1 for n in order if n.status == "limit"),
                   "uncited_claims": len(uncited)},
        "uncited_claims": uncited,
        "dropped_reasons": drop_reasons,
        "bounds": bounds if bounds is not None else {"stop_kind": None, "cuts": len(cuts)},
    }
    if write:
        rid = _next_report_id(ws)
        report["report_id"] = rid
        ws.report_file(rid).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


__all__ = ["build", "freshness", "stale_note"]
