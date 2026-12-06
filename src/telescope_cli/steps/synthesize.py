"""`synthesize` 걸음: 마디 하나의 보고 문장 후보(01의 "걸음 종류").

마디 카드, 그 마디의 현재 판 주장(잎), 하위 마디의 통과한 문장(위쪽)을 넣는다. 결과는 문장 후보
(`text`, `claims`, `tag`)의 목록이다. 문장 검사는 T07(`report.check`)이 한다. 이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import labels
from ..workspace import Workspace
from .base import StepResult, StepSpec
from .bundle import Bundle, WsView, add_claim, add_entity, add_node_full, ws_view, public_aliases

SENTENCES_MAX = 6
TAGS = ("fact", "fact_stated", "match", "absence", "calc", "calc_assumed", "estimate", "proposal", "premise")


class Sentence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    claims: list[str] = Field(min_length=1)
    tag: str


class SynthOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sentences: list[Sentence] = Field(default_factory=list)


SPEC = StepSpec(type="synthesize", role="synthesize", schema=SynthOut, list_field="sentences",
                handle_fields=("claims",), choices={"tag": TAGS}, list_max=SENTENCES_MAX)


def build(ws: Workspace, node: Any, *, child_sentences: list[tuple[str, str]] = (),
          wv: WsView | None = None) -> Bundle:
    """`child_sentences`는 하위 마디의 통과한 문장과 그 표시의 목록이다."""
    wv = wv or ws_view(ws)
    b = Bundle()
    add_node_full(b, node, wv, focus=True, with_cards=False)
    claims = [c for c in wv.claims if c.get("node_id") == node.node_id]
    claim_handles = {}
    for c in claims:
        claim_handles[add_claim(b, c, state=wv.view.marks_of(c["claim_id"]), with_cards=False)] = c
    for eid in dict.fromkeys(c.get("subject") for c in claims):
        e = wv.entities.get(eid or "")
        if e is not None:
            add_entity(b, e, aliases=public_aliases(wv.aliases), with_cards=False)
    for text, lab in child_sentences:
        b.add(f"하위 마디의 문장: {text}", lab)
    b.add("수치와 날짜는 {C1.value}, {C1.period}처럼 자리표시로만 쓰고 개체 이름은 {E1}로 쓴다", labels.PUBLIC)
    b.meta.update(claims=claim_handles)
    return b


def to_requests(result: StepResult, bundle: Bundle) -> list[dict[str, Any]]:
    """문장 후보. 자리표시는 아직 번호 그대로다(검사와 채우기는 T07). `handles`로 되돌릴 수 있게 함께 낸다."""
    if result.outcome == "failed":
        return []
    out = []
    # run_step이 통과시킨 항목만 쓴다(번호를 풀기 전 모양). 탈락한 문장은 되살리지 않는다
    for s in result.raw_items[:SENTENCES_MAX]:
        real = [bundle.handles.resolve(h) for h in s.get("claims") or []]
        if None in real:
            continue
        out.append({"text": s.get("text") or "", "claims": real, "tag": s.get("tag"), "handles": s.get("claims")})
    return out


__all__ = ["SPEC", "Sentence", "SynthOut", "TAGS", "build", "to_requests"]
