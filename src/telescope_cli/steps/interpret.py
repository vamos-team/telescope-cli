"""`interpret` 걸음: 자연어 입력 하나를 조작 하나로 해석한다(01의 "걸음 종류", T13).

묶음: 입력 글(걸음의 대상. 표시는 입력한 때의 모드), 조작 목록, 초점 마디(마디 줄, 조상 질문, 대상 개체를 따로),
최근 보인 마디·주장·개체의 번호표. 가림 카드를 함께 넣으므로 `external`에서 internal 항목은 가림 보기로 나간다.

출력의 `op`은 조작 목록 안, `target`은 번호표의 번호 또는 `none`이다. `text`와 `value`는 입력 글의 연속된 부분
문자열이어야 한다(앞뒤 공백만 뗀다). 어긋나면 `bad_text`다. 모델이 지어낸 글과 수가 사용자의 전제, 질문, 기각 이유로
적히지 않게 한다. 이 모듈은 파일을 쓰지 않는다. 조작의 실행은 `ops.session.say`가 한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from .. import labels
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, add_claim, add_entity, add_node, add_node_full, ws_view


@dataclass(frozen=True)
class Op:
    """조작 하나. `target`은 받을 수 있는 번호의 머리글자(빈 것이면 받지 않는다), `need`는 반드시 채울 필드."""

    desc: str
    read: bool
    target: str = ""
    need: tuple[str, ...] = ()


#: 01의 조작 표에 대응하는 `ops` 함수. `read`인 것(보기, 찾기, 상태)만 `--yes`로 바로 실행된다.
OPS: dict[str, Op] = {
    "chat": Op("인사, 이 도구의 사용법이나 할 수 있는 일을 묻는 말. 회사·사업·수치를 묻는 질문은 ask다", True),
    "status": Op("현재 모드, 단계, 멈춘 이유, 마디 상태별 수를 본다", True),
    "agenda_show": Op("아젠다 나무를 본다(target: 마디, 없으면 전체)", True, "A"),
    "pending": Op("승인 대기를 본다", True),
    "claim_show": Op("주장의 인용, 산식, 기댄 주장의 사슬을 본다(target: 주장)", True, "C", ("target",)),
    "search": Op("워크스페이스에서 찾는다(text: 검색어)", True, "", ("text",)),
    "docs": Op("문서 목록을 본다", True),
    "notes": Op("관계 노트의 이웃을 본다(target: 개체, 없으면 전체)", True, "E"),
    "ask": Op("새 질문으로 조사를 연다(text: 질문)", False, "", ("text",)),
    "agenda_add": Op("마디를 더한다(target: 부모 마디, text: 질문)", False, "A", ("text",)),
    "agenda_edit": Op("마디의 질문을 고친다(target: 마디, text: 새 질문)", False, "A", ("target", "text")),
    "agenda_hold": Op("마디를 보류한다(target: 마디)", False, "A", ("target",)),
    "agenda_drop": Op("마디를 뺀다. 지우지 않고 보류로 둔다(target: 마디)", False, "A", ("target",)),
    "agenda_reopen": Op("마디를 다시 연다(target: 마디)", False, "A", ("target",)),
    "watch": Op("지켜볼 대상으로 표시한다(target: 마디나 개체)", False, "AE", ("target",)),
    "premise": Op("사용자 전제를 적는다(text: 전제 글, target: 반박하는 주장)", False, "C", ("text",)),
    "set": Op("전제나 추정의 값을 바꾼다(target: 주장, value: 새 값)", False, "C", ("target", "value")),
    "accept": Op("추정이나 제안을 받아들인다(target: 주장, text: 이유)", False, "C", ("target",)),
    "reject": Op("추정이나 제안을 기각한다(target: 주장, text: 이유)", False, "C", ("target", "text")),
    "approve": Op("승인 대기를 승인한다(value: 요청 번호)", False, "", ("value",)),
    "deny": Op("승인 대기를 거절한다(value: 요청 번호)", False, "", ("value",)),
    "run": Op("멈춘 조사를 이어 간다", False),
    "stop": Op("진행 중인 조사를 멈춘다", False),
    "switch": Op("전송 모드를 바꾼다(value: external 또는 local)", False, "", ("value",)),
    "level": Op("권한 수준을 바꾼다(value: ask, collect, auto)", False, "", ("value",)),
    "report": Op("현재 상태로 보고를 만든다", False),
    "export": Op("마지막 보고를 Markdown으로 내보낸다", False),
}
OP_NAMES = tuple(OPS)
NONE = "none"
RECENT_NODES = 30
RECENT_CLAIMS = 10
RECENT_ENTITIES = 10


class InterpretOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str
    target: str | None = None
    text: str | None = None
    value: str | None = None


def _sub(piece: Any, source: str) -> bool:
    return isinstance(piece, str) and bool(piece.strip()) and piece.strip() in source


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    op = OPS.get(item.get("op") or "")
    if op is None:
        return "out_of_list"
    source = ctx.extra.get("input_text") or ""
    t = item.get("target")
    has_target = isinstance(t, str) and t.strip() not in ("", NONE)
    if has_target and (not op.target or t.strip()[0] not in op.target):
        return "bad_handle"
    for name in ("text", "value"):
        v = item.get(name)
        if v is not None and v.strip() and not _sub(v, source):
            return "bad_text"
    for name in op.need:
        if name == "target" and not has_target:
            return "schema"
        if name in ("text", "value") and not (item.get(name) or "").strip():
            return "schema"
    return None


SPEC = StepSpec(type="interpret", role="agenda", schema=InterpretOut, check=_check, handle_fields=("target",),
                handle_values=(NONE,), choices={"op": OP_NAMES})


def build(ws: Workspace, text: str, mode: str, *, focus: str | None = None,
          recent_claims: list[str] | None = None, recent_entities: list[str] | None = None,
          wv: WsView | None = None) -> Bundle:
    """입력 글의 표시는 `labels.for_input(mode)`다. `mode`는 `say`가 한 번 읽은 값이다."""
    wv = wv or ws_view(ws)
    b = Bundle()
    in_label = labels.for_input(mode)
    b.add(f"입력 글: {text}", in_label)
    b.add("조작 목록:\n" + "\n".join(f"- {name}: {op.desc}" for name, op in OPS.items()), labels.PUBLIC)
    fnode = wv.tree.get(focus) if focus else None
    if fnode is not None:
        b.add("초점 마디:", labels.PUBLIC)
        add_node_full(b, fnode, wv)
    nodes = [n for n in wv.tree.walk()][:RECENT_NODES]
    if nodes:
        b.add("마디:", labels.PUBLIC)
    for n in nodes:
        h = b.handles.issue("A", n.node_id)
        if not b.has(h):
            add_node(b, n, claims=wv.claims)
    claims = wv.claims
    if recent_claims is None:
        picked = sorted(claims, key=lambda c: c.get("at") or "", reverse=True)[:RECENT_CLAIMS]
    else:
        want = set(recent_claims)
        picked = [c for c in claims if c["claim_id"] in want]
    if picked:
        b.add("최근 주장:", labels.PUBLIC)
    for c in sorted(picked, key=lambda c: c["claim_id"]):
        add_claim(b, c, state=wv.view.marks_of(c["claim_id"]))
    if recent_entities is None:
        ents: list[str] = []
        for n in nodes:
            for e in [*n.target.entities, *(n.target.set.members if n.target.set else [])]:
                if e not in ents:
                    ents.append(e)
        ents = ents[:RECENT_ENTITIES]
    else:
        ents = list(recent_entities)
    for eid in ents:
        e = wv.entities.get(eid)
        if e is not None:
            add_entity(b, e, aliases=wv.aliases, claims=claims)
    b.focus_label = in_label           # 걸음의 대상은 입력 글이다
    b.meta.update(input_text=text)
    return b


def to_op(result: StepResult) -> dict[str, Any] | None:
    """해석한 조작 하나(`target`은 실제 식별자). 걸음이 실패했으면 None."""
    if result.outcome == "failed" or not result.items:
        return None
    it = result.items[0]
    t = it.get("target")
    return {"op": it["op"], "target": None if t in (None, "", NONE) else t,
            "text": (it.get("text") or "").strip() or None, "value": (it.get("value") or "").strip() or None,
            "read": OPS[it["op"]].read}


__all__ = ["InterpretOut", "NONE", "OP_NAMES", "OPS", "Op", "SPEC", "build", "to_op"]
