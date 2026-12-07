"""`match` 걸음: 코드가 가르지 못한 기준(`name`) 판정(01의 "걸음 종류", T10).

묶음에는 왼쪽 항목, 후보(최대 6), 코드가 계산한 기준별 결과를 넣는다. 모델은 `pick`(후보 번호 또는 `none`)과
`rejected`(후보 번호와 사유)만 낸다. 판정(`confirmed`·`ambiguous`·탈락)은 `ledger.match.decide`가 한다.
`rejected.reason`은 실행 기록에만 남고 판정에 쓰지 않는다. 가림 카드를 넘기지 않는다(internal 항목이 든 묶음은
관문이 `internal_model`로 보내거나 `blocked_label`로 막는다). 이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import labels
from ..ledger import match as match_mod
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, add_claim, ws_view


class Rejected(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cand: str
    reason: str = ""


class MatchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pick: str
    rejected: list[Rejected] = Field(default_factory=list)


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    cands = set(ctx.extra.get("cand_handles") or ())
    pick = (item.get("pick") or "").strip()
    if pick != "none" and pick not in cands:
        return "bad_handle" if handles.resolve(pick) is None else "out_of_list"
    for r in item.get("rejected") or []:
        if r.get("cand") not in cands:
            return "bad_handle"
    return None


SPEC = StepSpec(type="match", role="investigate", schema=MatchOut, check=_check)


def build(ws: Workspace, node: Any, follow: dict[str, Any], *, wv: WsView | None = None) -> Bundle:
    wv = wv or ws_view(ws)
    ev: match_mod.Evaluation = follow["evaluation"]
    b = Bundle(focus_label=node.label)
    b.add(f"질문: {node.question}", node.label)
    left = wv.view.get(ev.left)
    b.add("왼쪽 항목:", labels.PUBLIC)
    add_claim(b, left, with_cards=False)
    b.add("후보와 코드가 계산한 기준(amount, period, counterparty, name):", labels.PUBLIC)
    hs = []
    for cid in ev.cands:
        c = wv.view.get(cid)
        h = add_claim(b, c, with_cards=False)
        hs.append(h)
        crit = " | ".join(f"{x['name']} {x['result']}" for x in ev.crits[cid])
        b.add(f"  {h}: {crit}", c["label"])
    b.add("pick: 왼쪽과 같은 것을 가리키는 후보 번호 하나, 없으면 none", labels.PUBLIC)
    b.meta.update(cand_handles=hs)
    return b


def pick_of(result: StepResult, bundle: Bundle) -> str | None | bool:
    """모델이 고른 후보의 주장 번호, `none`이면 None. 걸음이 실패했으면 False."""
    if result.outcome == "failed" or result.output is None:
        return False
    p = (result.output.get("pick") or "").strip()
    if p == "none":
        return None
    return bundle.handles.resolve(p)


__all__ = ["MatchOut", "SPEC", "build", "pick_of"]
