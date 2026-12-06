"""`propose` 걸음: 제안 하나(01의 "걸음 종류").

기각되지 않은 추정과 반대 근거를 넣는다. `based_on`과 `counter`의 주장은 번호표에서만 받는다. `counter.calls`는 코드가
기댄 추정들의 `counter.calls`와 이 마디의 반증 탐색 기록을 합쳐 채운다. `text`에는 보고 문장 규칙 2와 3을 적용한다.
이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import labels
from ..report.check import check_step_text, to_real
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, add_claim, add_entity, add_node_full, ws_view, public_aliases

ESTIMATES_MAX = 15


class ProposeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    based_on: list[str] = Field(min_length=1)
    counter: list[str] = Field(default_factory=list)
    unverified: list[str] = Field(default_factory=list)
    text: str


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    est = ctx.extra.get("estimates") or set()
    for h in item.get("based_on") or []:
        if handles.resolve(h) is not None and h not in est:
            return "out_of_list"        # 기댈 수 있는 것은 묶음의 추정뿐이다
    return check_step_text(item.get("text") or "", handles, ctx.extra, item.get("based_on") or [])


SPEC = StepSpec(type="propose", role="synthesize", schema=ProposeOut, check=_check,
                handle_fields=("based_on", "counter"))


def build(ws: Workspace, node: Any, follow: dict[str, Any], *, wv: WsView | None = None) -> Bundle:
    """마디 카드, 기각되지 않은 추정(최대 15)과 그것이 기댄 주장, 반대 근거. 가림 카드를 넘기지 않는다."""
    wv = wv or ws_view(ws)
    b = Bundle()
    add_node_full(b, node, wv, focus=True, with_cards=False)
    claims: dict[str, dict[str, Any]] = {}
    est_handles: set[str] = set()
    for cid in follow.get("estimates", [])[:ESTIMATES_MAX]:
        c = wv.view.get(cid)
        if c is None:
            continue
        h = add_claim(b, c, state=wv.view.marks_of(cid), with_cards=False)
        claims[h] = c
        est_handles.add(h)
        for dep in c.get("deps") or []:
            d = wv.view.get(dep)
            if d is not None and dep not in {x["claim_id"] for x in claims.values()}:
                claims[add_claim(b, d, state=wv.view.marks_of(dep), with_cards=False)] = d
        for cc in (c.get("counter") or {}).get("claims") or []:
            d = wv.view.get(cc)
            if d is not None:
                claims[add_claim(b, d, state=wv.view.marks_of(cc), with_cards=False)] = d
    names = []
    for eid in dict.fromkeys([*node.target.entities, *(c.get("subject") for c in claims.values())]):
        e = wv.entities.get(eid or "")
        if e is not None:
            add_entity(b, e, aliases=public_aliases(wv.aliases), with_cards=False)
            names.append(e["name"])
    b.add("수치와 날짜는 {C1.value}처럼 자리표시로만 쓰고 개체 이름은 {E1}로 쓴다. 확인하지 못한 것은 unverified에 적는다",
          labels.PUBLIC)
    calls = list(follow.get("counter_calls", []))
    for c in claims.values():
        if c["kind"] == "estimate":
            calls += (c.get("counter") or {}).get("calls") or []
    b.meta.update(claims=claims, names=names, estimates=est_handles, counter_calls=list(dict.fromkeys(calls)),
)
    return b


def to_requests(result: StepResult, bundle: Bundle, node: Any) -> dict[str, Any] | None:
    """제안 요청 하나. 실패면 None. 장부의 `Ctx.bundle_label`에는 `result.record["label"]`을 넣는다(호출자)."""
    if result.outcome == "failed" or not result.items:
        return None
    item = result.items[0]
    raw = result.output or {}
    return {
        "kind": "proposal", "subject": node.target.entity, "text": to_real(raw.get("text") or "", bundle.handles),
        "based_on": list(item["based_on"]),
        "counter": {"calls": list(bundle.meta.get("counter_calls", [])), "claims": list(item.get("counter") or [])},
        "unverified": [u for u in item.get("unverified") or [] if isinstance(u, str) and u.strip()],
    }


__all__ = ["ProposeOut", "SPEC", "build", "to_requests"]
