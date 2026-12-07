"""`estimate` 걸음: 추정 하나(01의 "걸음 종류").

`based_on`, `premises`의 주장, `counter`의 주장, `like`는 번호표에서만 받는다. 모델이 쓰는 수는 `value` 또는
`low`·`high`뿐이고 단위·배수·통화·기준은 받지 않는다(장부가 `like`에서 복사한다). `counter.calls`는 코드가 이 마디의
반증 탐색 기록으로 채운다(`scope_text`는 장부가 `absence.scope_text`로 만든다). `text`에는 보고 문장 규칙 2와 3을
적용하고, 통과하면 자리표시의 번호를 실제 식별자로 바꾼다. 이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import labels
from ..ledger.schema import is_period
from ..report.check import check_step_text, to_real
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, WsView, add_claim, add_entity, add_node_full, ws_view, public_aliases

BASIS_MAX = 15
_C_RE = re.compile(r"C[1-9]\d*")


class ScenarioOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    variable: str
    branch: str


class EstimateOut(BaseModel):
    # 단위, 배수, 통화, 기준은 받지 않는다. 모델이 내도 버린다(장부가 like에서 복사한다)
    model_config = ConfigDict(extra="ignore")
    based_on: list[str] = Field(min_length=1)
    premises: list[str] = Field(min_length=1)
    value: str | None = None
    low: str | None = None
    high: str | None = None
    label: str | None = None
    like: str | None = None
    target_time: str
    falsifier: str
    counter: list[str] = Field(default_factory=list)
    scenario: ScenarioOut | None = None
    text: str


def check_refs(item: dict[str, Any], handles: Handles, ctx: StepCtx, fields: tuple[str, ...]) -> str | None:
    """글과 번호가 섞인 목록(`premises`)의 번호와, `text`의 보고 문장 규칙 2와 3."""
    for name in fields:
        for v in item.get(name) or []:
            if _C_RE.fullmatch(str(v).strip()) and handles.resolve(str(v).strip()) is None:
                return "bad_handle"
    return check_step_text(item.get("text") or "", handles, ctx.extra, item.get("based_on") or [])


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    filled = [k for k in ("value", "range", "label")
              if (k == "value" and item.get("value")) or (k == "label" and item.get("label"))
              or (k == "range" and (item.get("low") or item.get("high")))]
    if len(filled) != 1 or (filled == ["range"] and not (item.get("low") and item.get("high"))):
        return "schema"
    for k in ("value", "low", "high"):
        v = item.get(k)
        if v is not None and not re.fullmatch(r"-?\d+(?:\.\d+)?", str(v).replace(",", "")):
            return "schema"
    if not is_period(item.get("target_time")):
        return "schema"
    if not (item.get("falsifier") or "").strip():
        return "schema"
    return check_refs(item, handles, ctx, ("premises",))


SPEC = StepSpec(type="estimate", role="synthesize", schema=EstimateOut, check=_check,
                handle_fields=("based_on", "like", "counter"))


def build(ws: Workspace, node: Any, follow: dict[str, Any], *, wv: WsView | None = None) -> Bundle:
    """마디 카드, 기댈 주장(최대 15), 반증 탐색 결과, 사용자 전제. 가림 카드를 넘기지 않는다."""
    wv = wv or ws_view(ws)
    b = Bundle()
    add_node_full(b, node, wv, focus=True, with_cards=False)
    claims: dict[str, dict[str, Any]] = {}
    basis = [wv.view.get(c) for c in follow.get("basis", [])][:BASIS_MAX]
    premises = [c for c in wv.claims if c["kind"] == "premise" and (c.get("node_id") == node.node_id
                                                                     or c.get("about") in follow.get("basis", []))]
    for c in [*basis, *premises]:
        if c is None or c["claim_id"] in {x["claim_id"] for x in claims.values()}:
            continue
        h = add_claim(b, c, state=wv.view.marks_of(c["claim_id"]), with_cards=False)
        claims[h] = c
    from .. import jsonl
    calls = {c["call_id"]: c for c in jsonl.read(ws.calls_file) if c.get("call_id")}
    for k in follow.get("counter_calls", []):
        c = calls.get(k)
        if c:
            hits = ", ".join(f"{h.get('query')} {h.get('count')}건" for h in c.get("hits") or [])
            b.add(f"반증 탐색: {hits} | 결과 구역 {len(c.get('results') or [])}개", c.get("query_label") or labels.INTERNAL)
    names = []
    for eid in dict.fromkeys([*node.target.entities, *(c.get("subject") for c in claims.values())]):
        e = wv.entities.get(eid or "")
        if e is not None:
            add_entity(b, e, aliases=public_aliases(wv.aliases), with_cards=False)
            names.append(e["name"])
            names += [a for a, v in wv.aliases.items() if v.get("entity_id") == eid]
    b.add("수치와 날짜는 {C1.value}, {C1.period}처럼 자리표시로만 쓰고 개체 이름은 {E1}로 쓴다", labels.PUBLIC)
    b.meta.update(claims=claims, names=names, counter_calls=list(follow.get("counter_calls", [])))
    return b


def to_requests(result: StepResult, bundle: Bundle, node: Any) -> dict[str, Any] | None:
    """추정 요청 하나. 실패면 None. 장부의 `Ctx.bundle_label`에는 `result.record["label"]`을 넣는다(호출자)."""
    if result.outcome == "failed" or not result.items:
        return None
    item = result.items[0]
    raw = result.output or {}
    h = bundle.handles
    premises = [h.resolve(p.strip()) if _C_RE.fullmatch(p.strip()) else p for p in raw.get("premises") or []]
    value: dict[str, Any] = {"num": None, "low": None, "high": None, "label": None}
    if item.get("value"):
        value["num"] = str(item["value"]).replace(",", "")
    elif item.get("low"):
        value["low"], value["high"] = str(item["low"]).replace(",", ""), str(item["high"]).replace(",", "")
    else:
        value["label"] = item.get("label")
    subject = node.target.entity
    return {
        "kind": "estimate", "subject": subject, "text": to_real(raw.get("text") or "", h),
        "based_on": list(item["based_on"]), "premises": premises, "value": value, "like": item.get("like"),
        "target_time": item["target_time"], "falsifier": item["falsifier"],
        "counter": {"calls": list(bundle.meta.get("counter_calls", [])), "claims": list(item.get("counter") or [])},
        "scenario": item.get("scenario"),
    }


__all__ = ["EstimateOut", "SPEC", "build", "check_refs", "to_requests"]
