"""`choose` 걸음: 코드가 늘어놓은 선택지(`O1`…)에서 다음 행동 하나를 고른다(01의 "걸음 종류").

선택지는 `loop.policy.options`가 만든다(이 모듈은 그 모양만 본다). 모델은 번호를 고르고 빈칸(`queries`, `text`,
`kind`, `refs`)만 채운다. 뜻 검사: 목록 안의 선택지인가(`out_of_list`), `refs`가 번호표에 있는가(`bad_handle`),
`kind`가 그 선택지의 값 목록 안인가, 빈칸을 채운 뒤의 서명이 이미 실행한 것인가(`repeat`).
이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import jsonl, labels
from ..ingest import shape
from ..ledger import store as ledger_store
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, add_claim, add_doc, add_entity, add_node_full, add_section, ws_view

RECENT = 3
QUERIES_MAX = 5


class ChooseOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    option: str
    queries: list[str] = Field(default_factory=list)
    text: str | None = None
    kind: str | None = None
    refs: list[str] = Field(default_factory=list)
    reason: str = ""


def _clean_queries(qs: list[str]) -> list[str]:
    return list(dict.fromkeys(q.strip() for q in qs if isinstance(q, str) and q.strip() and "\n" not in q))


def fill(opt: Any, item: dict[str, Any], handles: Handles) -> dict[str, Any] | str:
    """선택지의 고정 인자에 빈칸을 채운 인자. 틀리면 걸음의 실패 사유 이름."""
    args = dict(opt.args)
    if "queries" in opt.blanks:
        qs = _clean_queries(item.get("queries") or [])
        if not qs or len(qs) > QUERIES_MAX:
            return "schema"
        args["queries"] = qs
    if "text" in opt.blanks:
        text = (item.get("text") or "").strip()
        if not text:
            return "schema"
        args["text"] = text
    if "kind" in opt.blanks:
        if item.get("kind") not in opt.kinds:
            return "out_of_list"
        args["kind"] = item["kind"]
    if "refs" in opt.blanks:
        refs = item.get("refs") or []
        real = [handles.resolve(r) if isinstance(r, str) else None for r in refs]
        if any(r is None or not r.startswith("c") for r in real):
            return "bad_handle"
        if not real:
            return "schema"
        args["refs"] = real
    return args


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    opts = ctx.extra.get("options") or {}
    opt = opts.get((item.get("option") or "").strip())
    if opt is None:
        return "out_of_list"
    if ctx.extra.get("masked") and _hidden(opt):
        return "out_of_list"    # 가림 보기에서 보이지 않던 선택지는 목록 밖이다(T07에서 정함)
    args = fill(opt, item, handles)
    if isinstance(args, str):
        return args
    if opt.sign(args) in (ctx.extra.get("executed") or ()):
        return "repeat"
    return None


def _hidden(opt: Any) -> bool:
    return opt.target_label == labels.INTERNAL and bool(set(opt.blanks) & {"queries", "text"})


SPEC = StepSpec(type="choose", role="investigate", schema=ChooseOut, check=_check, handle_fields=("refs",))


# ---------------------------------------------------------------- build


def _target(b: Bundle, ws: Workspace, wv: WsView, target: tuple[str, str] | None,
            label: str = labels.PUBLIC) -> str | None:
    """대상의 카드를 자기 표시로 넣고 번호를 돌려준다."""
    if target is None:
        return None
    kind, real = target
    if kind == "section":
        doc, _, sec_id = real.partition("#")
        meta = shape.load_meta(ws, doc)
        sec = next(s for s in shape.list_sections(ws, doc) if s["section_id"] == sec_id)
        return add_section(b, ws, meta, sec)
    if kind == "doc":
        return add_doc(b, ws, shape.load_meta(ws, real))
    if kind == "claim":
        c = wv.view.get(real)
        return add_claim(b, c, state=wv.view.marks_of(real)) if c else None
    if kind == "entity":
        e = wv.entities.get(real)
        return add_entity(b, e, aliases=wv.aliases, claims=wv.claims) if e else None
    if kind == "node":
        return b.handles.issue("A", real)
    if kind == "candidate":
        # 수집 후보(F). 제목과 날짜는 선택지 설명에 있다. 실제 식별자는 메시지에 넣지 않는다
        h = b.handles.issue("F", real)
        b.add(f"[{h}] 수집 후보", label, handle=h, masked_text=f"[{h}] 수집 후보")
        return h
    return None


def _call_line(ws: Workspace, c: dict[str, Any], claims: list[dict[str, Any]],
               rejected: list[dict[str, Any]]) -> tuple[str, str, str]:
    """(보일 줄, 표시, 건수만 담은 가림 줄). 실패한 행동은 성공 여부만 넣고 오류 글은 넣지 않는다."""
    ok = bool(c.get("ok"))
    n = len(c.get("results") or [])
    added = sum(1 for x in claims if x.get("call_id") == c.get("call_id"))
    dropped = sum(1 for r in rejected if r.get("step_id") and r.get("step_id") == c.get("step_id")
                  and r.get("node_id") == c.get("node_id"))
    masked = f"최근 행동 {c.get('action')}: {'성공' if ok else '실패'}, 결과 {n}건, 추가된 주장 {added}건, 탈락 {dropped}건"
    parts = [c.get("query_label") or labels.INTERNAL]
    for r in c.get("results") or []:
        if isinstance(r, str) and "#" in r:
            try:
                parts.append(shape.load_meta(ws, r.split("#")[0])["label"])
            except shape.LocError:
                parts.append(labels.INTERNAL)
    target = (c.get("args") or {}).get("target") or (c.get("args") or {}).get("doc")
    if isinstance(target, str):
        try:
            parts.append(shape.load_meta(ws, target.split("#")[0])["label"])
        except (shape.LocError, ValueError):
            parts.append(labels.INTERNAL)
    if not ok:
        return masked, labels.PUBLIC, masked
    hits = ", ".join(f"{h.get('query')} {h.get('count')}건" for h in c.get("hits") or [])
    line = masked + (f" | 검색어별: {hits}" if hits else "")
    return line, labels.merge(parts), masked


def _used_queries(calls: list[dict[str, Any]], opt: Any) -> tuple[list[list[str]], str]:
    """`queries` 빈칸 선택지와 같은 행동·목적으로 이 마디에서 이미 실행한 검색어 묶음과 그 표시."""
    if "queries" not in opt.blanks:
        return [], labels.PUBLIC
    purpose = (opt.args or {}).get("purpose")
    used: list[list[str]] = []
    labs: list[str] = []
    for c in calls:
        if c.get("action") != opt.action or not c.get("ok") or (c.get("purpose") or None) != (purpose or None):
            continue
        qs = sorted({q for q in (c.get("args") or {}).get("queries") or [] if isinstance(q, str)})
        if qs and qs not in used:
            used.append(qs)
            labs.append(c.get("query_label") or labels.INTERNAL)
    return used, labels.merge(labs) if labs else labels.PUBLIC


def build(ws: Workspace, node: Any, options: list[Any], *, wv: WsView | None = None, last_note: Any = None,
          remaining: dict[str, int] | None = None, steps_left: int | None = None) -> Bundle:
    """마디 카드, 선택지, 최근 행동 3건의 결과, 직전 거부 사유, 남은 한도."""
    wv = wv or ws_view(ws)
    b = Bundle()
    add_node_full(b, node, wv, focus=True, steps_left=steps_left)
    by_handle: dict[str, Any] = {}
    node_calls = [c for c in jsonl.read(ws.calls_file) if c.get("node_id") == node.node_id]
    for i, opt in enumerate(options, 1):
        oh = b.handles.issue("O", f"option:{i}")
        th = _target(b, ws, wv, opt.target, opt.target_label)
        line = f"[{oh}] {opt.action}" + (f" | 대상 {th}" if th else "") + (f" | {opt.desc}" if opt.desc else "")
        if opt.blanks:
            line += f" | 빈칸: {', '.join(opt.blanks)}" + (f" ({'|'.join(opt.kinds)})" if opt.kinds else "")
        masked: str | None = f"[{oh}] {opt.action}" + (f" | 대상 {th}" if th else "")
        if opt.queries:
            masked += f" | 검색어 {len(opt.queries)}개"
        if opt.blanks:
            masked += f" | 빈칸: {', '.join(opt.blanks)}" + (f" ({'|'.join(opt.kinds)})" if opt.kinds else "")
        if opt.target_label == labels.INTERNAL and set(opt.blanks) & {"queries", "text"}:
            masked = None       # 가린 choose에서는 대상이 internal인 빈칸 선택지를 뺀다
        b.add(line, opt.label, handle=oh, masked_text=masked)
        by_handle[oh] = opt
        used, ulab = _used_queries(node_calls, opt)
        if used:
            # 이미 쓴 검색어를 다시 내면 같은 서명이라 거부된다(repeat). 가림 보기에서는 개수만 보인다
            b.add(f"  {oh}에 이미 쓴 검색어: " + " / ".join(", ".join(q) for q in used), ulab,
                  masked_text=f"  {oh}에 이미 쓴 검색어 묶음 {len(used)}개")
    if any("refs" in o.blanks for o in options):
        # refs 빈칸이 고를 주장(이 마디에 붙은 현재 판, 최근 것부터 최대 15). internal이면 가림 카드다(T07)
        mine = [c for c in wv.claims if c.get("node_id") == node.node_id][-15:]
        for c in mine:
            add_claim(b, c, state=wv.view.marks_of(c["claim_id"]))
    calls = [c for c in jsonl.read(ws.calls_file) if c.get("node_id") == node.node_id][-RECENT:]
    if calls:
        claims = ledger_store.load(ws)
        rejected = jsonl.read(ws.rejected_file)
        for c in calls:
            line, lab, masked = _call_line(ws, c, claims, rejected)
            b.add(line, lab, masked_text=masked)
    if last_note is not None:
        # 사유가 있는 줄만 거부다. 성공한 행동의 요약 줄을 거부로 보이면 모델이 잘 된 선택을 피한다
        reason = getattr(last_note, "reason", None)
        if reason:
            b.add(f"직전 거부: {last_note.text}", last_note.label, masked_text=f"직전 거부: {reason}")
        else:
            b.add(f"직전 행동: {last_note.text}", last_note.label, masked_text="직전 행동")
    if remaining:
        b.add("남은 한도: " + ", ".join(f"{k} {v}" for k, v in sorted(remaining.items())), labels.PUBLIC)
    b.meta.update(options=by_handle, executed=frozenset(getattr(options, "executed", ()) or ()))
    return b


def to_requests(result: StepResult, bundle: Bundle) -> Any | None:
    """인자가 채워진 선택지 하나. 실패면 None(호출자가 `policy.default_choice`를 쓴다).

    모델이 쓴 검색어와 글의 표시는 실제로 보낸 묶음의 표시(`record.label`)다.
    """
    if result.outcome == "failed" or not result.items:
        return None
    item = result.output or {}
    opt = bundle.meta["options"].get((item.get("option") or "").strip())
    if opt is None:
        return None
    if result.record.get("masked") and opt.target_label == labels.INTERNAL and set(opt.blanks) & {"queries", "text"}:
        return None             # 가림 보기에서 보이지 않던 선택지
    args = fill(opt, item, bundle.handles)
    if isinstance(args, str):
        return None
    step_label = result.record["label"]
    ql = step_label if "queries" in opt.blanks else opt.query_label
    return dataclasses.replace(opt, args=args, blanks=(), query_label=ql, step_label=step_label)


__all__ = ["ChooseOut", "SPEC", "build", "fill", "to_requests"]
