"""`calc` 걸음: 산식 쓰기(01의 "걸음 종류", T09).

모델은 `expr`, `inputs`(이름 → 주장 번호), `test`(연산자와 기준값 주장의 번호)만 낸다. 숫자와 결과 단위는 내지 않는다.
결과는 장부가 계산한다. `item`은 코드가 마디 질문의 명사를 이어 만든다. 가림 카드를 넘기지 않는다.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import labels
from ..ledger import calc as calc_mod
from ..ledger.schema import ITEM_MAX, CalcOp, numeric_attrs
from ..search.tokenize import nouns
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, claim_value, ws_view

OPS = tuple(o.value for o in CalcOp)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class TestOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str
    threshold: str


class CalcOut(BaseModel):
    model_config = ConfigDict(extra="ignore")       # 결과 숫자나 단위를 내도 버린다
    expr: str
    inputs: dict[str, str] = Field(min_length=1)
    test: TestOut | None = None


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    allowed = set((ctx.extra or {}).get("claim_handles") or [])
    for name, h in (item.get("inputs") or {}).items():
        if not _NAME.fullmatch(str(name)):
            return "schema"
        if h not in allowed:
            return "bad_handle"
    t = item.get("test")
    if t:
        if t.get("op") not in OPS:
            return "out_of_list"
        if t.get("threshold") not in allowed:
            return "bad_handle"
    try:
        calc_mod.parse(item.get("expr") or "", (item.get("inputs") or {}).keys())
    except calc_mod.CalcError:
        return "schema"
    return None


SPEC = StepSpec(type="calc", role="investigate", schema=CalcOut, check=_check)


def build(ws: Workspace, node: Any, follow: dict[str, Any], *, wv: WsView | None = None) -> Bundle:
    """마디 질문, 쓸 수 있는 수치 주장 번호표(값, 단위, 기간, 연결 여부, 종류), 허용 연산."""
    wv = wv or ws_view(ws)
    b = Bundle(focus_label=node.label)
    b.add(f"질문: {node.question}", node.label)
    hs = []
    for cid in follow.get("claims") or []:
        c = wv.view.get(cid)
        if c is None:
            continue
        a = numeric_attrs(c) or {}
        h = b.handles.issue("C", cid)
        hs.append(h)
        b.add(f"[{h}] {c['kind']} | 항목 {c.get('item') or '-'} | 값 {claim_value(c)} | 단위 {a.get('unit')} "
              f"| 배수 {a.get('scale')} | 기간 {a.get('period')} | 연결 {a.get('basis')}", c["label"], handle=h)
    if follow.get("excluded"):
        b.add(f"속성이 확인되지 않아 뺀 수치 주장: {follow['excluded']}개", labels.PUBLIC)
    if follow.get("as_size"):
        b.add("크기 재기: 결과가 배나 %가 되는 산식을 쓴다", labels.PUBLIC)
    b.add("허용: 입력 이름, 상수 0·1·100, + - * /, 괄호, min max sum abs. 기준 적용은 test(op: <=, >=, <, >)", labels.PUBLIC)
    b.meta.update(claim_handles=hs, as_size=bool(follow.get("as_size")))
    return b


def item_of(node: Any) -> str | None:
    words = nouns(node.question or "")
    text = " ".join(words).strip()
    return text[:ITEM_MAX].strip() or None


def to_requests(result: StepResult, bundle: Bundle, node: Any) -> dict[str, Any] | None:
    if result.outcome == "failed" or not result.items:
        return None
    raw = result.output or {}
    h = bundle.handles
    inputs = {n: h.resolve(x) for n, x in (raw.get("inputs") or {}).items()}
    if any(v is None for v in inputs.values()):
        return None
    t = raw.get("test")
    test = {"op": t["op"], "threshold": h.resolve(t["threshold"])} if t else None
    return {"kind": "calc", "expr": raw["expr"], "inputs": inputs, "test": test, "item": item_of(node),
            "subject": node.target.entity, "as_size": bool(bundle.meta.get("as_size"))}


__all__ = ["CalcOut", "OPS", "SPEC", "build", "item_of", "to_requests"]
