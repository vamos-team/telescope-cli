"""자료 조작: add, fetch, docs, show, search. 적재 뒤에는 기존 장부와 견준다(`ledger.conflict.compare_new_doc`).

함수는 출력하지 않고 결과를 dict로 돌려준다. 연결 장치의 이름과 식별자 형식으로 가르지 않는다.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from .. import labels
from ..connectors import ConnectorError, registered
from ..ids import format_loc, parse_loc
from ..ingest import IngestError, shape, store
from ..notes import resolve
from ..search import catalog, rg
from ..workspace import Workspace


def add(
    ws: Workspace,
    file: Path | str,
    *,
    date: str,
    label: str,
    entity: str | None = None,
    entity_code: str | None = None,
    period: str | None = None,
    title: str | None = None,
    fmt: str | None = None,
) -> dict[str, Any]:
    """파일 하나를 받아 적재한다. `--label`과 `--date`는 기본값이 없다. 형식은 연결 장치가 확장자와 파일 머리로 정한다."""
    store.check_date(date)
    store.check_period(period)
    if fmt is not None and fmt not in store.FORMATS:
        raise IngestError(f"모르는 형식이다: {fmt!r}. 형식: {', '.join(store.FORMATS)}")
    if entity or entity_code:
        # 적재한 뒤에 개체 줄에서 실패하지 않게 이름을 먼저 본다
        try:
            resolve.check_name(entity or entity_code, {"entity_code": entity_code} if entity_code else None)
        except ValueError as e:
            raise IngestError(str(e)) from None
    ref = str(file)
    for conn in registered():
        cand = conn.accepts(ref, "file")
        if cand is not None:
            break
    else:
        raise ConnectorError(f"파일을 찾지 못했다: {ref}")
    user = {"label": label, "published_date": date, "entity": entity, "entity_code": entity_code,
            "period": period, "title": title, "fmt": fmt}
    cand = dataclasses.replace(cand, params={**cand.params, **{k: v for k, v in user.items() if v is not None}})
    docs = []
    for f in conn.fetch(cand):
        r = store.ingest(
            ws, f.data, connector=cand.connector, fmt=f.fmt, ext=f.ext, title=f.title, label=f.label,
            published_date=f.published_date, entity=f.entity, entity_code=f.entity_code, period=f.period,
            attrs=f.attrs, ref=f.ref, url=f.url, fetched_at=f.fetched_at, parse_data=f.parse_data,
            charset=f.charset,
        )
        if r.duplicate and r.stored_label != f.label:
            raise IngestError(
                f"이미 {r.stored_label}로 적재한 원본이다: {r.doc_id}. 요청한 표시는 {f.label}다. "
                "아무것도 바꾸지 않았다. 적재한 문서의 표시는 고치지 않는다"
            )
        docs.append(dataclasses.asdict(r))
    entity_id = None
    if entity or entity_code:
        # 개체 줄. 이름과 식별자는 사용자가 이 문서와 함께 친 글이므로 표시는 문서의 표시와 입력한 때의 모드의 표시를
        # 합친 값이다(02의 `code_labels`). 어느 한쪽이라도 internal이면 internal이다.
        codes = {"entity_code": entity_code} if entity_code else None
        given = labels.merge([label, labels.for_input(ws.settings.mode)])
        entity_id = resolve.ensure(ws, entity or entity_code, "company", codes, given)
    notices = compare(ws, [d["doc_id"] for d in docs if not d.get("duplicate")])
    return {"docs": docs, "entity_id": entity_id, "as_of": ws.settings.as_of, "corpus_rev": catalog.corpus_rev(ws),
            "notices": notices}


def compare(ws: Workspace, doc_ids: list[str]) -> list[dict[str, Any]]:
    """새로 적재한 문서와 기존 장부를 견준다(T10). 재검토가 붙은 주장으로 닫힌 마디는 다시 확인한다."""
    from ..agenda import close
    from ..ledger import conflict
    notices: list[dict[str, Any]] = []
    for d in doc_ids:
        notices.extend(conflict.compare_new_doc(ws, d))
    # `corpus_changed`는 알림에만 둔다. 마디를 다시 열지 않는다(T10 요구 15). 정정(`amended`)만 다시 확인한다
    marked = [n["claim_id"] for n in notices if n.get("kind") == "amended" and n.get("claim_id")]
    if marked:
        reopened = close.reopen_affected(ws, marked)
        for n in reopened:
            notices.append({"kind": "reopened", "node_id": n.node_id, "text": f"마디 {n.node_id}를 다시 열었다"})
    return notices


def fetch(ws: Workspace, ref: str, *, kind: str | None = None, date: str | None = None,
          config: Any = None) -> dict[str, Any]:
    """`tele fetch`: 사용자가 직접 시킨 받기. 등록된 연결 장치에 차례로 `accepts`를 물어 처음 받는 것으로 보낸다.

    승인 대기를 거치지 않고 `approved: user`로 기록한다. `allow_external`과는 무관하다(모델 호출이 아니다).
    """
    import time

    from ..actions import registry
    from ..actions import source
    from ..config import load_config
    config = config if config is not None else load_config()
    for conn in registered():
        cand = conn.accepts(ref, kind) if kind != SEARCH_KIND else None
        if cand is not None:
            break
    else:
        # 검색은 `--kind search`로만 한다. 잘못 친 파일 이름이 검색어로 밖에 나가지 않게 한다
        if kind == SEARCH_KIND:
            out = search_sources(ws, ref, config=config)
            if out is not None:
                return out
            raise ConnectorError("검색어로 찾는 연결 장치가 설정되지 않았다. 사용자 설정의 [connectors.<이름>]에 "
                                 "search = \"<공급자>\"와 키 환경 변수 이름을 적는다")
        raise ConnectorError(f"받을 수 있는 연결 장치가 없다: {ref}. 검색어로 찾으려면 --kind search를 붙인다")
    if date is not None:
        # 사용자가 준 발행일. 연결 장치는 이 값이 있으면 따른다(`USER_PARAMS`)
        store.check_date(date, "--date")
        cand = dataclasses.replace(cand, params={**cand.params, "published_date": date})
    if cand.kind == "financials":
        base = [m for m in catalog.list_docs(ws) if m.get("ref") == cand.ref and m.get("connector") == cand.connector
                and m.get("period")]
        if not base:
            raise ConnectorError(f"{cand.ref}로 적재한 원문이 없다. 먼저 tele fetch {cand.ref}로 원문을 받는다")
        m = base[0]
        codes: dict[str, str] = {}
        eid = resolve.resolve(ws, m.get("entity"), None, {"entity_code": m["entity_code"]} if m.get("entity_code") else None)
        if eid is not None:
            from ..notes import store as notes_store
            codes = dict((notes_store.get_entity(ws, eid) or {}).get("codes") or {})
        cand = dataclasses.replace(cand, params={**cand.params, "entity_code": m.get("entity_code"), "codes": codes,
                                                 "period": m["period"], "entity": m.get("entity")})
    args = source.candidate_dict(cand)
    rec = {"action": "fetch", "purpose": None, "signature": registry.signature("-", "fetch", args), "args": args,
           "hits": [], "results": [], "read": None, "follow": None, "external": True, "query_label": labels.PUBLIC,
           "approved": "user", "corpus_rev": catalog.corpus_rev(ws), "ok": True, "error": None, "seconds": 0.0,
           "node_id": None, "run_id": None, "step_id": None}
    started = time.monotonic()
    try:
        out = source.load(ws, cand, config)
    except ConnectorError as e:
        rec.update(ok=False, error=str(e)[:300], seconds=time.monotonic() - started)
        registry.log_call(ws, rec)
        raise
    rec.update(results=[d["doc_id"] for d in out["docs"]], corpus_rev=catalog.corpus_rev(ws),
               seconds=time.monotonic() - started)
    out["call_id"] = registry.log_call(ws, rec)
    out["lines"] = source.summary_lines(out)
    out["as_of"] = ws.settings.as_of
    return out


SEARCH_KIND = "search"


def search_sources(ws: Workspace, text: str, *, config: Any = None) -> dict[str, Any] | None:
    """`tele fetch "<검색어>" --kind search`: 검색어로 찾는 연결 장치(`free_text`)에 그 글을 검색어로 보낸다.

    받지 않고 수집 후보(주소, 제목, 낸 곳, 발행일)만 보인다. 받으려면 `tele fetch <주소>`를 쓴다.
    사용자가 명령에 직접 쓴 글이 그대로 나가므로 승인은 이 명령이다(`approved: user`). 다만 전송 모드가 `local`이면
    검색어가 `internal`이므로 보내지 않는다. 설정된 장치가 없으면 None.
    """
    import time

    from ..actions import registry
    from ..connectors import base as cbase
    from ..llm.gate import check_label
    finders = []
    with cbase.using(ws, config):
        finders = [c for c in registered() if c.free_text and c.can_find(None, None)]
    if not finders:
        return None
    text = (text or "").strip()
    if not text:
        raise ConnectorError("검색어가 비었다")
    lab = labels.for_input(ws.settings.mode)
    if ws.settings.mode == "local" or check_label(lab, True) is not None:
        raise ConnectorError("local 모드에서 친 검색어는 internal이라 밖으로 보내지 않는다. "
                             "tele switch external로 바꾼 뒤 다시 친다")
    lines: list[str] = []
    found: list[dict[str, Any]] = []
    call_ids: list[str] = []
    for conn in finders:
        args = {"connector": conn.name, "entity": None, "period": None, "queries": [text], "purpose": "find"}
        rec = {"action": "find_source", "purpose": "find", "signature": registry.signature("-", "find_source", args),
               "args": args, "hits": [], "results": [], "read": None, "follow": None, "external": True,
               "query_label": lab, "approved": "user", "corpus_rev": catalog.corpus_rev(ws), "ok": True,
               "error": None, "seconds": 0.0, "node_id": None, "run_id": None, "step_id": None}
        started = time.monotonic()
        q = cbase.FindQuery(queries=(text,), as_of=ws.settings.as_of)
        try:
            with cbase.using(ws, config):
                cands = conn.find(q)
        except ConnectorError as e:
            rec.update(ok=False, error=str(e)[:300], seconds=time.monotonic() - started)
            registry.log_call(ws, rec)
            raise
        from ..actions.source import RESULTS_MAX, candidate_dict
        res = [candidate_dict(c) for c in cands][:RESULTS_MAX]
        rec.update(hits=[{"query": text, "count": len(res)}], results=res, seconds=time.monotonic() - started)
        call_ids.append(registry.log_call(ws, rec))
        found.extend(res)
        lines.append(f"{conn.name}: 검색어 \"{text}\"로 수집 후보 {len(res)}건(기준 시점 {ws.settings.as_of} 이후 결과는 뺐다)")
        for i, c in enumerate(res, 1):
            pub = (c.get("params") or {}).get("publisher") or "-"
            lines.append(f"  F{i}  {c.get('published_date') or '발행일 모름'}  {pub}  {c.get('title') or ''}")
            lines.append(f"      {c['ref']}")
    lines.append("받으려면 tele fetch <주소>를 쓴다")
    return {"search": text, "candidates": found, "call_ids": call_ids, "docs": [], "created": [], "notices": [],
            "lines": lines, "as_of": ws.settings.as_of}


def docs(ws: Workspace) -> dict[str, Any]:
    as_of = ws.settings.as_of
    out = []
    for m in catalog.list_docs(ws):
        sections = shape.list_sections(ws, m["doc_id"])
        out.append({
            "doc_id": m["doc_id"], "title": m.get("title"), "label": m.get("label"),
            "connector": m.get("connector"), "format": m.get("format"),
            "published_date": m.get("published_date"), "period": m.get("period"), "entity": m.get("entity"),
            "after_as_of": (m.get("published_date") or "") > as_of, "fact_eligible": m.get("fact_eligible"),
            "ineligible_reason": m.get("ineligible_reason"), "url": m.get("url"), "fetched_at": m.get("fetched_at"),
            "sections": len(sections), "tables": sum(1 for s in sections if s.get("kind") == "table"),
        })
    return {"docs": out, "as_of": ws.settings.as_of, "corpus_rev": catalog.corpus_rev(ws)}


def show(ws: Workspace, loc: str, around: int = 2) -> dict[str, Any]:
    """위치의 원문과 주변. 문서를 가리키면 문서 정보와 구역 목록을 준다."""
    parsed = parse_loc(loc)
    out = shape.context(ws, parsed, around=around)
    if parsed.kind == "doc":
        out["meta"] = shape.load_meta(ws, parsed.doc_id)
        out["sections"] = shape.list_sections(ws, parsed.doc_id)
    out["loc"] = format_loc(parsed)
    return out


def search(
    ws: Workspace,
    queries: list[str],
    *,
    doc: list[str] | None = None,
    source: list[str] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    if date_from:
        store.check_date(date_from, "--from")
    if date_to:
        store.check_date(date_to, "--to")
    scope = rg.Scope(
        doc_ids=tuple(doc) if doc else None,
        connectors=tuple(source) if source else None,
        published_from=date_from,
        published_to=date_to,
    )
    result = rg.search(ws, queries, scope)
    out = result.as_dict()
    out["corpus_rev"] = catalog.corpus_rev(ws)
    return out


# ---------------------------------------------------------------- 지식 묶음(T12)


def pack_list(ws: Workspace) -> dict[str, Any]:
    from .. import packs
    used = list(ws.settings.packs)
    files = sorted(p.stem for p in ws.packs_dir.glob("*.yaml")) if ws.packs_dir.exists() else []
    out = []
    for name in files:
        try:
            p = packs.read_pack(ws.pack_file(name))
            out.append({"name": name, "label": p.label, "slots": len(p.slots), "used": name in used, "error": None})
        except packs.PackError as e:
            out.append({"name": name, "label": None, "slots": 0, "used": name in used, "error": str(e)})
    return {"packs": out, "used": used}


def pack_show(ws: Workspace, name: str) -> dict[str, Any]:
    from .. import packs
    p = packs.read_pack(ws.pack_file(name))
    return {"pack": p.model_dump(mode="json")}


def pack_add(ws: Workspace, path: Any, *, use: bool = False) -> dict[str, Any]:
    """묶음 파일을 검사한 뒤 워크스페이스의 `packs/`로 복사한다. 틀리면 복사하지 않는다."""
    import shutil
    from pathlib import Path
    from .. import packs
    from ..config import bundled_packs_dir
    src = Path(path)
    if not src.exists() and (bundled_packs_dir() / f"{path}.yaml").is_file():
        src = bundled_packs_dir() / f"{path}.yaml"     # 함께 설치된 예시 묶음의 이름(T14)
    p = packs.read_pack(src)
    ws.packs_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, ws.pack_file(p.name))
    if use:
        pack_use(ws, p.name)
    return {"name": p.name, "label": p.label, "used": p.name in ws.settings.packs}


def pack_use(ws: Workspace, name: str, *, on: bool = True) -> dict[str, Any]:
    from .. import packs
    if on:
        packs.read_pack(ws.pack_file(name))
    s = ws.settings
    cur = [x for x in s.packs if x != name] + ([name] if on else [])
    ws.save_settings(s.model_copy(update={"packs": cur}))
    return {"used": cur}
