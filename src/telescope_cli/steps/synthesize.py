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
          wv: WsView | None = None, claims: list[dict[str, Any]] | None = None) -> Bundle:
    """`child_sentences`는 하위 마디의 통과한 문장과 그 표시의 목록이다.

    `claims`를 주면 그 주장만 넣는다(표시로 나눠 부를 때). 없으면 마디에 붙은 현재 판 주장 모두다."""
    wv = wv or ws_view(ws)
    b = Bundle()
    add_node_full(b, node, wv, focus=True, with_cards=False)
    if claims is None:
        claims = own_claims(wv.claims, node)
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


def own_claims(current: list[dict[str, Any]], node: Any) -> list[dict[str, Any]]:
    """마디의 현재 판 주장: 그 마디에서 적힌 것과, 다른 마디에서 적혀 이 마디에 붙은 것(`attached`)."""
    attached = set(getattr(node, "attached", None) or [])
    return [c for c in current if c.get("node_id") == node.node_id or c["claim_id"] in attached]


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


def split(node: Any, claims: list[dict[str, Any]], kids: list[tuple[str, str]]
          ) -> list[tuple[list[dict[str, Any]], list[tuple[str, str]], bool]]:
    """종합 호출의 나눔: (넣을 주장, 넣을 하위 문장, internal 주장을 가리키는 문장만 받는가)의 목록.

    마디 줄이 public이고 public 재료와 internal 재료가 섞여 있으면 두 번 부른다. 첫 호출은 public 재료만 넣어
    걸음 표시가 public이 되게 하고(02: 문장 표시 = 가리킨 주장 + 걸음 표시), 둘째 호출은 internal 재료(주장과
    하위 문장)만 넣고 internal 주장을 하나 이상 가리키는 문장만 받는다. 둘째 호출에 public 주장을 넣으면 문장
    자리(최대 6)를 public 주장에 쓰고 그 문장이 버려져 internal 주장이 보고에서 빠진다. internal 주장이 없으면
    둘째 호출은 없다(문장은 주장을 하나 이상 가리켜야 한다). 섞이지 않았으면 한 번이다."""
    pub_c = [c for c in claims if c.get("label") == labels.PUBLIC]
    pub_k = [k for k in kids if k[1] == labels.PUBLIC]
    mixed = len(pub_c) < len(claims) or len(pub_k) < len(kids)
    if node.label != labels.PUBLIC or not mixed or not (pub_c or pub_k):
        return [(claims, kids, False)]
    int_c = [c for c in claims if c.get("label") != labels.PUBLIC]
    int_k = [k for k in kids if k[1] != labels.PUBLIC]
    parts = [(pub_c, pub_k, False)]
    if int_c:
        parts.append((int_c, int_k, True))
    return parts


__all__ = ["SPEC", "Sentence", "SynthOut", "TAGS", "build", "own_claims", "split", "to_requests"]
