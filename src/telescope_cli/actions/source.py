"""밖으로 나가는 행동: find_source, fetch, 그리고 코드의 조회 lookup(식별자 찾기. 모델이 고르는 행동이 아니다).

- 연결 장치의 이름이나 식별자 형식으로 가르지 않는다. 등록된 연결 장치에 `can_find`, `accepts`, `lookup`을 물을 뿐이다.
- 밖으로 나가는 인자의 표시는 `llm.gate.check_label`로 본다. `internal`이거나 전송 모드가 `local`이면 권한 수준과
  관계없이 승인 대기(`external_query`)로 간다. 승인 없이 내보내기 직전에 `tele.toml`의 `mode`를 한 번 더 읽는다.
- 이 모듈은 `ops`를 불러오지 않는다. 받은 뒤의 비교는 `ledger.conflict.compare_new_doc`이 한다.
- 행동 함수는 `calls.jsonl`, `pending.jsonl`, `agenda.jsonl`에 쓰지 않고 요청만 돌려준다. 다만 식별자 찾기(`lookup_entity`)와
  사용자가 직접 시킨 받기(`load`)는 루프 밖에서도 불리는 코드의 조회라 스스로 기록한다.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import jsonl, labels
from ..connectors import base as cbase
from ..connectors import registered
from ..connectors.base import Candidate, ConnectorError, FindQuery
from ..ingest import IngestError
from ..ingest import store as ingest_store
from ..ledger import conflict
from ..llm.gate import check_label
from ..notes import resolve
from ..notes import store as notes_store
from ..search import catalog
from ..workspace import Workspace
from .registry import ActionCtx, ActionResult, ActionSpec, Note, allowed, log_call, register

RESULTS_MAX = 50


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FindArgs(_Args):
    connector: str
    entity: str | None = None       # 검색어로 찾는 장치(`free_text`)는 개체 없이 찾는다
    period: str | None = None
    queries: list[str] = Field(default_factory=list)
    purpose: Literal["find", "counter"] = "find"

    @field_validator("queries")
    @classmethod
    def _q(cls, v: list[str]) -> list[str]:
        out = list(dict.fromkeys(q.strip() for q in v if isinstance(q, str) and q.strip()))
        if len(out) > 5:
            raise ValueError("검색어는 5개까지다")
        return out


class FetchArgs(_Args):
    connector: str
    kind: str
    ref: str
    title: str | None = None
    published_date: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- 표시와 권한


def _conn(name: str) -> Any:
    c = cbase.by_name(name)
    if c is None:
        raise ConnectorError(f"등록되지 않은 연결 장치다: {name}")
    return c


def entity_label(ent: dict[str, Any]) -> str:
    """개체의 이름과 외부 식별자를 밖으로 보낼 때의 표시. 식별자만 보내도 개체의 `label`을 함께 합친다."""
    return labels.merge([ent["label"], *(notes_store.code_label(ent, k) for k in ent.get("codes") or {})])


def outgoing_label(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> str:
    """`find_source`가 밖으로 낼 인자(식별자, 기간, 검색어)의 표시. 연결 장치가 무엇을 실제로 보내는지 모르므로
    검색어도 나가는 것으로 본다."""
    parts = []
    if args.get("entity") is not None:
        ent = notes_store.get_entity(ws, args["entity"])
        parts.append(entity_label(ent) if ent else labels.INTERNAL)
    if args.get("queries") or not parts:
        parts.append(ctx.query_label or ctx.step_label or node.label)
    return labels.merge(parts)


def hold_reason(ws: Workspace, label: str, ctx: ActionCtx) -> str | None:
    """승인 없이 내보내지 못하는 사유(`label`, `local`, `permission`) 또는 None."""
    if ctx.approved:
        return None
    if check_label(label, True) is not None:
        return "label"
    if (ctx.mode or ws.settings.mode) == "local":
        return "local"
    if not allowed("collect", ctx.level):
        return "permission"
    # 승인 없이 내보내기 직전에 tele.toml의 모드를 한 번 더 본다(01의 "마디 주기")
    if ws.settings.mode == "local":
        return "local"
    return None


def _hold(node: Any) -> dict[str, Any]:
    return {"op": "status", "node_id": node.node_id, "status": "hold", "status_reason": "pending"}


# ---------------------------------------------------------------- find_source


def query_text(ws: Workspace, args: dict[str, Any]) -> str:
    """승인 대기에 보일 나갈 인자의 원문: 연결 장치, 검색어(그대로, `/`로 나눔), 식별자, 기간을 사람이 읽는 한 줄로."""
    ent = (notes_store.get_entity(ws, args["entity"]) if args.get("entity") else None) or {}
    parts = [f"{args['connector']}: " + (" / ".join(args.get("queries") or []) or "(검색어 없음)")]
    codes = ent.get("codes") or {}
    if codes:
        parts.append("식별자 " + ", ".join(f"{k}={v}" for k, v in sorted(codes.items())))
    if args.get("period"):
        parts.append(f"기간 {args['period']}")
    return " | ".join(parts)


def with_subject(ws: Workspace, node: Any, args: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """검색어로 찾는 장치(`free_text`)에 개체 없이 나가는 검색어에 마디 대상 개체의 이름을 재료로 더한다.
    이름이나 별칭을 이미 담은 검색어는 그대로 둔다. 더한 이름의 표시(없으면 None)."""
    conn = cbase.by_name(args.get("connector") or "")
    qs = list(args.get("queries") or [])
    if conn is None or not conn.free_text or args.get("entity") is not None or not qs:
        return args, None
    eid = getattr(getattr(node, "target", None), "entity", None)
    ent = notes_store.get_entity(ws, eid) if eid else None
    if not ent:
        return args, None
    names = [ent["name"], *(a for a, v in notes_store.load_aliases(ws).items() if v.get("entity_id") == eid)]
    has = [any(n and n in q for n in names) for q in qs]
    if all(has):
        return args, None
    # 검색어 하나가 검색 한 번이다. 이름이 없는 검색어마다 이름을 앞에 붙인다
    new = list(dict.fromkeys(q if h else f"{ent['name']} {q}" for q, h in zip(qs, has)))[:5]
    return {**args, "queries": new}, entity_label(ent)


def _pre_find(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    if args is None:
        return None
    ent = notes_store.get_entity(ws, args["entity"]) if args.get("entity") is not None else None
    conn = cbase.by_name(args["connector"])
    if conn is None or (ent is None and (args.get("entity") is not None or not conn.free_text)):
        return "없는 개체나 연결 장치다"
    with cbase.using(ws, ctx.config):
        ok = conn.can_find(ent, node.scope)
    if not ok:
        return "이 개체와 범위로는 목록을 찾을 수 없다"
    return None


def run_find_source(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    args, subj_label = with_subject(ws, node, args)
    lab = outgoing_label(ws, node, args, ctx)
    if subj_label is not None:
        lab = labels.merge([lab, subj_label])
    why = hold_reason(ws, lab, ctx)
    if why is not None:
        pend = {"kind": "external_query", "label": lab, "node_id": node.node_id, "status": "pending",
                "detail": {"query": query_text(ws, args), "action": "find_source", "args": args, "why": why}}
        return ActionResult(pending=pend, node_requests=[_hold(node)], data={"deferred": True},
                            note=Note("find_source: 나갈 인자를 승인 대기에 올렸다", labels.PUBLIC, "pending"))
    ent = (notes_store.get_entity(ws, args["entity"]) if args.get("entity") is not None else None) or {}
    conn = _conn(args["connector"])
    q = FindQuery(period_from=args.get("period"), period_to=args.get("period"), queries=tuple(args.get("queries") or ()),
                  codes=tuple(sorted((ent.get("codes") or {}).items())), as_of=ws.settings.as_of)
    call: dict[str, Any] = {"args": args, "purpose": args["purpose"], "external": True, "query_label": lab,
                            "approved": "user" if ctx.approved else "auto"}
    try:
        with cbase.using(ws, ctx.config):
            cands = conn.find(q)
    except ConnectorError as e:
        call.update(ok=False, error=str(e)[:300])
        return ActionResult(call=call, note=Note("find_source: 실패", labels.PUBLIC, "error"))
    res = [candidate_dict(c) for c in cands
           if not (c.published_date and ws.settings.as_of and c.published_date > ws.settings.as_of)]
    res = res[:RESULTS_MAX]
    call.update(hits=[{"query": "|".join(args.get("queries") or []), "count": len(res)}], results=res)
    return ActionResult(call=call, note=Note(f"find_source: 수집 후보 {len(res)}건", labels.PUBLIC),
                        data={"candidates": res})


def candidate_dict(c: Candidate) -> dict[str, Any]:
    return {"connector": c.connector, "kind": c.kind, "ref": c.ref, "title": c.title,
            "published_date": c.published_date, "params": dict(c.params)}


def candidate_key(c: dict[str, Any]) -> tuple[str, str, str]:
    return (c.get("connector") or "", c.get("kind") or "", c.get("ref") or "")


def loaded_keys(calls: list[dict[str, Any]]) -> set[tuple[str, str, str]]:
    """이미 받은 후보(성공한 `fetch` 호출의 인자)."""
    return {candidate_key(c.get("args") or {}) for c in calls if c.get("action") == "fetch" and c.get("ok")}


def node_candidates_labelled(calls: list[dict[str, Any]], node_id: str) -> list[tuple[dict[str, Any], str]]:
    """이 마디의 `find_source`가 낸 수집 후보 가운데 아직 받지 않은 것과 그 표시(순서 고정, 중복 없음).

    후보의 표시는 그 후보를 낸 호출마다의 `query_label`을 합친 값이다. 결과 제목은 검색어를 되풀이하곤 하므로
    internal 검색어로 찾은 후보의 제목은 internal로 다룬다(01의 "행동 결과 한 줄의 표시")."""
    done = loaded_keys(calls)
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    labs: dict[tuple[str, str, str], list[str]] = {}
    for c in calls:
        if c.get("node_id") == node_id and c.get("action") == "find_source" and c.get("ok"):
            for r in c.get("results") or []:
                if isinstance(r, dict) and candidate_key(r) not in done and not (r.get("params") or {}).get("loaded"):
                    k = candidate_key(r)
                    out.setdefault(k, r)
                    labs.setdefault(k, []).append(c.get("query_label") or labels.INTERNAL)
    return [(r, labels.merge(labs[k])) for k, r in out.items()]


def node_candidates(calls: list[dict[str, Any]], node_id: str) -> list[dict[str, Any]]:
    """이 마디의 `find_source`가 낸 수집 후보 가운데 아직 받지 않은 것(순서 고정, 중복 없음)."""
    return [r for r, _ in node_candidates_labelled(calls, node_id)]


# ---------------------------------------------------------------- fetch


def _rollback(ws: Workspace, doc_ids: list[str]) -> None:
    for d in doc_ids:
        shutil.rmtree(ws.doc_dir(d), ignore_errors=True)
        for p in ws.raw_dir.glob(f"{d}.*"):
            p.unlink(missing_ok=True)


def load(ws: Workspace, cand: Candidate, config: Any = None) -> dict[str, Any]:
    """후보 하나를 받아 적재하고 문서마다 비교 알림을 모은다. 하나라도 실패하면 이번에 만든 문서를 모두 치운다.

    같은 원본은 다시 적재하지 않는다(`new`에 세지 않는다). `new`는 수집 건수다: 새 문서가 하나라도 있으면 1.
    """
    conn = _conn(cand.connector)
    with cbase.using(ws, config):
        fetched = conn.fetch(cand)
    created: list[str] = []
    docs: list[dict[str, Any]] = []
    try:
        for f in fetched:
            r = ingest_store.ingest(
                ws, f.data, connector=cand.connector, fmt=f.fmt, ext=f.ext, title=f.title, label=f.label,
                published_date=f.published_date, entity=f.entity, entity_code=f.entity_code, period=f.period,
                attrs=f.attrs, ref=f.ref, url=f.url, fetched_at=f.fetched_at, parse_data=f.parse_data,
                charset=f.charset)
            if not r.duplicate:
                created.append(r.doc_id)
            docs.append({**dataclasses.asdict(r), "date_source": f.date_source, "url": f.url,
                         "fetched_at": f.fetched_at, "published_date": r.stored_published_date or f.published_date})
    except IngestError as e:
        _rollback(ws, created)
        raise ConnectorError(f"적재하지 못했다: {e}") from None
    notices: list[dict[str, Any]] = []
    for d in created:
        notices.extend(conflict.compare_new_doc(ws, d))
    # `corpus_changed`는 알림에만 둔다. 마디를 다시 열지 않는다(T10 요구 15). 정정(`amended`)만 다시 확인한다
    marked = [n["claim_id"] for n in notices if n.get("kind") == "amended" and n.get("claim_id")]
    if marked:
        from ..agenda import close as agenda_close
        for n in agenda_close.reopen_affected(ws, marked):
            notices.append({"kind": "reopened", "node_id": n.node_id, "text": f"마디 {n.node_id}를 다시 열었다"})
    entity_id = None
    for f in fetched:
        if f.entity or f.entity_code:
            codes = {(f.code_key or "entity_code"): f.entity_code} if f.entity_code else None
            try:
                entity_id = resolve.ensure(ws, f.entity or f.entity_code, "company", codes, f.label)
            except ValueError:
                pass
            break
    return {"docs": docs, "created": created, "new": 1 if created else 0, "notices": notices, "entity_id": entity_id,
            "after_as_of": [d["doc_id"] for d in docs if d.get("after_as_of")]}


def summary_lines(out: dict[str, Any]) -> list[str]:
    lines = []
    for d in out["docs"]:
        tag = "이미 있음" if d.get("duplicate") else "적재"
        lines.append(f"{tag}: {d['doc_id']}  구역 {d.get('sections', 0)}  표 {d.get('tables', 0)}  {d.get('title') or ''}")
        if d.get("url"):
            lines.append(f"  주소 {d['url']}  받은 시각 {d.get('fetched_at') or '-'}")
        if d.get("date_source"):
            src = {"user": "--date", "document": "문서 안의 발행일 표기", "search": "검색 결과의 발행일",
                   "fetched": "받은 날짜"}.get(
                d["date_source"], d["date_source"])
            lines.append(f"  발행일 {d.get('published_date')}: {src}에서 얻었다")
        if d.get("fact_eligible") is False:
            lines.append(f"  사실의 근거로 쓰지 못한다: {d.get('ineligible_reason')}")
        if d.get("after_as_of"):
            lines.append(f"  {d['doc_id']}는 기준 시점 이후의 문서다. 근거로 쓰지 못한다")
    return lines


def _cand(args: dict[str, Any]) -> Candidate:
    return Candidate(connector=args["connector"], kind=args["kind"], ref=args["ref"], title=args.get("title"),
                     published_date=args.get("published_date"), params=dict(args.get("params") or {}))


def _pre_fetch(ws: Workspace, node: Any, args: dict[str, Any] | None, ctx: ActionCtx) -> str | None:
    if args is None:
        return None
    if cbase.by_name(args["connector"]) is None:
        return "등록되지 않은 연결 장치다"
    return None


def run_fetch(ws: Workspace, node: Any, args: dict[str, Any], ctx: ActionCtx) -> ActionResult:
    # 이미 받은 후보는 다시 받지 않는다(밖으로 나가지 않고 수집 건수에 세지 않는다)
    key = candidate_key(args)
    prev = [c for c in jsonl.read(ws.calls_file)
            if c.get("action") == "fetch" and c.get("ok") and candidate_key(c.get("args") or {}) == key]
    if prev:
        call = {"external": False, "query_label": labels.PUBLIC, "approved": "user" if ctx.approved else "n/a",
                "results": list(prev[-1].get("results") or []), "corpus_rev": catalog.corpus_rev(ws)}
        return ActionResult(call=call, note=Note(f"fetch: 이미 받은 후보다({prev[-1]['call_id']})", labels.PUBLIC),
                            data={"fetched": 0})
    if not ctx.approved and not allowed("collect", ctx.level):
        detail = {"connector": args["connector"], "title": args.get("title"), "ref": args["ref"],
                  "entity": (args.get("params") or {}).get("entity"), "kind": args["kind"], "action": "fetch",
                  "args": args}
        pend = {"kind": "fetch", "label": labels.PUBLIC, "node_id": node.node_id, "status": "pending", "detail": detail}
        return ActionResult(pending=pend, node_requests=[_hold(node)], data={"deferred": True},
                            note=Note("fetch: 받기를 승인 대기에 올렸다", labels.PUBLIC, "pending"))
    call: dict[str, Any] = {"external": True, "query_label": labels.PUBLIC, "approved": "user" if ctx.approved else "auto"}
    try:
        out = load(ws, _cand(args), ctx.config)
    except ConnectorError as e:
        call.update(ok=False, error=str(e)[:300])
        return ActionResult(call=call, note=Note("fetch: 실패", labels.PUBLIC, "error"), data={"fetched": 0})
    call.update(results=[d["doc_id"] for d in out["docs"]], corpus_rev=catalog.corpus_rev(ws))
    note = Note(f"fetch: 문서 {len(out['docs'])}건(새 {len(out['created'])})", labels.PUBLIC)
    return ActionResult(call=call, note=note, data={"fetched": out["new"], "load": out})


register(ActionSpec(name="find_source", args=FindArgs, run=run_find_source, needs="collect", approvable=True,
                    precondition=_pre_find))
register(ActionSpec(name="fetch", args=FetchArgs, run=run_fetch, needs="collect", approvable=True,
                    precondition=_pre_fetch))


# ---------------------------------------------------------------- 식별자 찾기(lookup)


def _sig(entity_id: str, connector: str) -> str:
    raw = json.dumps({"action": "lookup", "entity": entity_id, "connector": connector}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:8]


def looked_up(ws: Workspace, entity_id: str) -> bool:
    """그 개체를 인자로 한 `lookup` 호출 기록이 있는가.

    연결 장치가 개체의 종류 때문에 아무 것도 하지 않은 조회는 세지 않는다. 종류를 적지 않은 옛 줄(`args.type` 없음)
    가운데 결과 0건이고 밖으로 나가지 않았으며 그 개체의 종류가 `other`인 것이 그렇다(예전에는 `other`를 찾지 않았다).
    """
    ent = notes_store.get_entity(ws, entity_id) or {}
    for c in jsonl.read(ws.calls_file):
        args = c.get("args") or {}
        if c.get("action") != "lookup" or args.get("entity") != entity_id:
            continue
        if ("type" not in args and ent.get("type") == "other" and c.get("ok") and not c.get("results")
                and not c.get("external")):
            continue
        return True
    return False


def _names(ws: Workspace, ent: dict[str, Any]) -> dict[str, list[str]]:
    """정규화한 이름 → 그 이름의 표시들(개체 이름과 별칭)."""
    out: dict[str, list[str]] = {}
    out.setdefault(resolve.normalize_name(ent["name"]), []).append(ent["label"])
    for alias, lab in notes_store.aliases_of(ws, ent["entity_id"]):
        out.setdefault(resolve.normalize_name(alias), []).append(lab)
    out.pop("", None)
    return out


def lookup_entity(ws: Workspace, entity_id: str, *, level: str, mode: str, config: Any = None,
                  run_id: str | None = None, approved: bool = False, node_id: str | None = None) -> dict[str, Any]:
    """식별자 찾기 하나(01의 "뿌리 마디와 집합 마디"). 모델을 부르지 않는다.

    돌려주는 `status`: `confirmed`(코드가 확정), `pending`(사용자가 고를 `code` 대기를 올림), `candidates`(같은 후보 없음),
    `need_list`(목록을 받으려면 승인이 필요), `skipped`(local이거나 외부 전송을 막았고 캐시가 없음), `failed`, `none`.
    """
    ent = notes_store.get_entity(ws, entity_id)
    if ent is None:
        raise ValueError(f"없는 개체다: {entity_id}")
    out: dict[str, Any] = {"entity": entity_id, "status": "none", "call_ids": []}
    for conn in [c for c in registered() if cbase.can_lookup(c)]:
        types = getattr(conn, "lookup_types", None)
        if types is not None and ent["type"] not in types:
            continue                                # 이 종류는 찾지 않는 장치다. 조회한 것으로 남기지 않는다
        external = False
        started = time.monotonic()
        try:
            with cbase.using(ws, config):
                cands = conn.lookup(ent["name"], ent["type"], offline=True)
                if cands is None:
                    if mode == "local" or not ws.settings.allow_external:
                        out["status"] = "skipped"
                        continue
                    if not approved and not allowed("collect", level):
                        out["status"] = "need_list"
                        continue
                    cands = conn.lookup(ent["name"], ent["type"], offline=False)
                    external = True
            ok, err = True, None
        except ConnectorError as e:
            cands, ok, err = [], False, str(e)[:300]
        call_id = log_call(ws, {
            "action": "lookup", "purpose": None, "signature": _sig(entity_id, conn.name),
            "args": {"entity": entity_id, "connector": conn.name, "type": ent["type"]}, "hits": [],
            "results": [dataclasses.asdict(c) for c in cands or []], "read": None, "follow": None,
            "external": external, "query_label": labels.PUBLIC,
            "approved": ("user" if approved else "auto") if external else "n/a",
            "corpus_rev": catalog.corpus_rev(ws), "ok": ok, "error": err, "seconds": time.monotonic() - started,
            "node_id": node_id, "run_id": run_id, "step_id": None})
        out["call_ids"].append(call_id)
        if not ok:
            out["status"] = "failed"
            continue
        out.update(apply_candidates(ws, entity_id, list(cands or []), call_id, run_id=run_id))
    return out


def apply_candidates(ws: Workspace, entity_id: str, cands: list[Any], call_id: str, *,
                     run_id: str | None = None) -> dict[str, Any]:
    """후보를 개체의 새 줄에 적고, 같은 이름의 후보가 정확히 하나이고 그 이름의 개체가 하나뿐이면 확정한다."""
    ent = notes_store.get_entity(ws, entity_id)
    existing = list(ent.get("code_candidates") or [])
    seen = {(c["key"], c["value"]) for c in existing}
    for c in cands:
        if (c.key, c.value) not in seen:
            existing.append({"key": c.key, "value": c.value, "name": c.name, "call_id": call_id, "status": "candidate"})
            seen.add((c.key, c.value))
    if existing != ent.get("code_candidates"):
        ent = notes_store.update_entity(ws, entity_id, code_candidates=existing, run_id=run_id)
    names = _names(ws, ent)
    exact = [c for c in cands if resolve.normalize_name(c.name) in names]
    norm = resolve.normalize_name(ent["name"])
    same = sum(1 for e in notes_store.current_entities(ws) if resolve.normalize_name(e["name"]) == norm)
    if len(exact) == 1 and same == 1:
        c = exact[0]
        lab = labels.merge([labels.PUBLIC, ent["label"], *names[resolve.normalize_name(c.name)]])
        confirm(ws, entity_id, c.key, c.value, lab, extra=c.extra, run_id=run_id)
        return {"status": "confirmed", "code": {c.key: c.value}}
    if exact:
        from ..loop import permissions   # noqa: PLC0415 - 대기열 쓰기는 permissions 하나다
        # 같은 이름이 여럿이면 종목 코드가 하나뿐이어도 확정하지 않고 묻는다. 종목 코드가 있는 후보를 앞에 둔다
        exact = sorted(exact, key=lambda c: not (c.extra or {}).get("stock_code"))
        detail = {"entity": entity_id,
                  "candidates": [{"key": c.key, "value": c.value, "name": c.name, "extra": dict(c.extra),
                                  "call_id": call_id} for c in exact]}
        req = permissions.enqueue(ws, {"kind": "code", "detail": detail, "label": labels.merge([labels.PUBLIC,
                                       ent["label"]]), "node_id": None, "run_id": run_id})
        return {"status": "pending", "req_id": req}
    return {"status": "candidates"}


def confirm(ws: Workspace, entity_id: str, key: str, value: str, label: str, *, extra: dict[str, str] | None = None,
            run_id: str | None = None) -> dict[str, Any]:
    """확정: `codes`에 넣고 같은 키의 나머지 후보는 `rejected`. 함께 온 식별자(종목 코드 등)도 같은 표시로 넣는다.

    종류를 모르던 개체(`other`)는 후보를 낸 장치의 종류(`company`)로 정한다. 후보에 없는 값의 확정은 종류를 바꾸지 않는다.
    """
    ent = notes_store.add_code(ws, entity_id, key, value, label, run_id=run_id)
    if ent["type"] == "other" and any(c["key"] == key and c["value"] == value and c.get("call_id")
                                      for c in ent.get("code_candidates") or []):
        ent = notes_store.update_entity(ws, entity_id, type="company", run_id=run_id)
    for k, v in (extra or {}).items():
        if v and k not in ent["codes"]:
            ent = notes_store.add_code(ws, entity_id, k, v, label, run_id=run_id)
    return ent


def reject_all(ws: Workspace, entity_id: str, values: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    ent = notes_store.get_entity(ws, entity_id)
    cands = []
    for c in ent.get("code_candidates") or []:
        if c["status"] == "candidate" and (values is None or (c["key"], c["value"]) in values):
            c = {**c, "status": "rejected"}
        cands.append(c)
    return notes_store.update_entity(ws, entity_id, code_candidates=cands)


def set_code(ws: Workspace, entity_id: str, key: str, value: str, label: str) -> dict[str, Any]:
    """사용자가 준 값으로 확정한다. 같은 키의 이전 값은 후보에 `rejected`로 남는다."""
    ent = notes_store.get_entity(ws, entity_id)
    if ent is None:
        raise ValueError(f"없는 개체다: {entity_id}")
    old = ent["codes"].get(key)
    if old is None or old == value:
        return notes_store.add_code(ws, entity_id, key, value, label)
    codes = {**ent["codes"], key: value}
    code_labels = {**(ent.get("code_labels") or {}), key: label}
    cands = []
    for c in ent.get("code_candidates") or []:
        if c["key"] == key:
            c = {**c, "status": "confirmed" if c["value"] == value else "rejected"}
        cands.append(c)
    if not any(c["key"] == key and c["value"] == old for c in cands):
        cands.append({"key": key, "value": old, "name": None, "call_id": None, "status": "rejected"})
    return notes_store.update_entity(ws, entity_id, codes=codes, code_labels=code_labels, code_candidates=cands)


__all__ = ["FetchArgs", "FindArgs", "apply_candidates", "candidate_dict", "candidate_key", "confirm", "entity_label",
           "hold_reason", "load", "loaded_keys", "lookup_entity", "looked_up", "node_candidates", "node_candidates_labelled", "outgoing_label",
           "query_text", "reject_all", "with_subject", "run_fetch", "run_find_source", "set_code", "summary_lines"]
