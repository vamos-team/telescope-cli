"""`relate` 걸음: 사실 하나에서 관계와 성격을 고른다(01의 "걸음 종류", T12).

묶음: 사실 1개의 인용(명사 토큰에 번호 `t1`…), 인용과 문서에서 코드가 푼 개체의 번호표, 관계 종류 목록(기본 + 묶음),
지식 묶음 자리의 속성 목록(번호). 모델은 번호만 낸다. `type_label`은 코드가 인용에서 자른 글자다.
`none`은 실패가 아니라 "관계 없음"이다. 가림 카드를 넘기지 않는다. 이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .. import labels
from ..notes import store as notes_store
from ..search.tokenize import tokens as noun_tokens
from ..workspace import Workspace
from .base import StepCtx, StepResult, StepSpec
from .bundle import Bundle, Handles, add_claim, add_entity

ATTRS_MAX = 3
_TOKEN = re.compile(r"t([1-9]\d*)(?:-t([1-9]\d*))?")
#: 아직 개체 줄이 없는 이름의 임시 식별자(관계가 받아들여질 때만 개체를 만든다).
NEW_PREFIX = "new:"


class AttrOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    claim: str


class RelateOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str
    type_label: str | None = None
    src: str | None = None
    dst: str | None = None
    attrs: list[AttrOut] = Field(default_factory=list)


def _token_text(quote: str, spans: list[tuple[int, int]], ref: str | None) -> str | None:
    m = _TOKEN.fullmatch((ref or "").strip())
    if not m:
        return None
    a = int(m.group(1))
    b = int(m.group(2) or a)
    if not 1 <= a <= b <= len(spans):
        return None
    return quote[spans[a - 1][0]:spans[b - 1][1]]


def _check(item: dict[str, Any], handles: Handles, ctx: StepCtx) -> str | None:
    t = item.get("type")
    if t == "none":
        return None
    src, dst = (item.get("src") or "").strip(), (item.get("dst") or "").strip()
    if not src or not dst:
        return "schema"
    ents = ctx.extra.get("entity_handles") or {}
    for h in (src, dst):
        if h not in ents:
            return "bad_handle"
    if src == dst:
        return "bad_handle"
    quote = ctx.extra.get("quote") or ""
    subject = ctx.extra.get("doc_subject")
    for h in (src, dst):
        real = ents[h]
        if real == subject:
            continue
        names = ctx.extra.get("names", {}).get(real) or []
        if not any(n and n in quote for n in names):
            return "bad_text"
    if t == "other" and _token_text(quote, ctx.extra.get("spans") or [], item.get("type_label")) is None:
        return "bad_text"
    claim_hs = set(ctx.extra.get("claim_handles") or ())
    n_attrs = len(ctx.extra.get("attr_names") or [])
    if n_attrs:
        for a in (item.get("attrs") or [])[:ATTRS_MAX]:
            if a.get("claim") not in claim_hs:
                return "bad_handle"
            if not str(a.get("name") or "").isdigit() or not 1 <= int(a["name"]) <= n_attrs:
                return "out_of_list"
    return None


def spec(types: tuple[str, ...]) -> StepSpec:
    return StepSpec(type="relate", role="extract", schema=RelateOut, check=_check,
                    choices={"type": (*types, "other", "none") if "other" not in types else (*types, "none")})


SPEC = spec(notes_store.RELATION_TYPES)


def build(ws: Workspace, claim: dict[str, Any], entities: list[dict[str, Any]], *,
          rel_types: tuple[str, ...] = notes_store.RELATION_TYPES, attrs: list[tuple[str, str]] | None = None,
          doc_subject: str | None = None) -> Bundle:
    """`entities`: `{"entity_id", "name", "type", "label"}`. 아직 줄이 없는 이름은 `entity_id`가 `new:<이름>`이다.
    개체 번호표에는 인용과 문서에서 풀린 개체만 오른다(부르는 쪽이 고른다)."""
    b = Bundle(focus_label=claim["label"])
    ch = add_claim(b, claim, with_cards=False)
    quote = claim.get("quote") or ""
    toks = noun_tokens(quote)
    spans = [(t.start, t.end) for t in toks]
    if toks:
        b.add("  명사 토큰: " + " | ".join(f"t{i}: {t.form}" for i, t in enumerate(toks, 1)), claim["label"])
    aliases = notes_store.load_aliases(ws)
    ent_handles: dict[str, str] = {}
    names: dict[str, list[str]] = {}
    for e in entities:
        eid = e["entity_id"]
        if eid.startswith(NEW_PREFIX):
            h = b.handles.issue("E", eid)
            b.add(f"[{h}] 개체 | {e['name']} | 새 이름", e["label"], handle=h)
            names[eid] = [e["name"]]
        else:
            cur = notes_store.get_entity(ws, eid)
            if cur is None:
                continue
            h = add_entity(b, cur, aliases=aliases, with_cards=False)
            names[eid] = [cur["name"], *(a for a, v in aliases.items() if v.get("entity_id") == eid)]
        ent_handles[h] = eid
    if doc_subject is not None:
        for h, eid in ent_handles.items():
            if eid == doc_subject:
                b.add(f"  {h}는 문서의 주체다", labels.PUBLIC)
    b.add("관계 종류: " + ", ".join([*rel_types, "other", "none"]), labels.PUBLIC)
    attr_names = [a for a, _ in attrs or []]
    for i, (a, lab) in enumerate(attrs or [], 1):
        b.add(f"속성 {i}: {a}", lab)
    if not attrs:
        b.add("속성 목록이 없다. attrs는 빈 목록이다", labels.PUBLIC)
    b.meta.update(entity_handles=ent_handles, names=names, quote=quote, spans=spans, doc_subject=doc_subject,
                  claim_handles=[ch], attr_names=attr_names, claim_id=claim["claim_id"],
                  num_raw=(claim.get("num") or {}).get("raw") if isinstance(claim.get("num"), dict) else None)
    return b


def to_request(result: StepResult, bundle: Bundle) -> dict[str, Any] | None:
    """관계 노트 요청 하나 또는 None(관계 없음, 걸음 실패). `src`·`dst`는 실제 식별자이거나 `new:<이름>`이다."""
    if result.outcome == "failed" or not result.items:
        return None
    item = result.items[0]
    if item.get("type") == "none":
        return None
    m = bundle.meta
    ents = m["entity_handles"]
    req: dict[str, Any] = {"type": item["type"], "type_label": None, "src": ents[item["src"].strip()],
                           "dst": ents[item["dst"].strip()], "attrs": {}, "claims": [m["claim_id"]]}
    if item["type"] == "other":
        req["type_label"] = _token_text(m["quote"], m["spans"], item.get("type_label"))
    names = m.get("attr_names") or []
    if names:
        for a in (item.get("attrs") or [])[:ATTRS_MAX]:
            cid = bundle.handles.resolve(a["claim"])
            # 인용 문구는 관계 노트에 옮기지 않는다. 수치 사실이면 원문 표기(`num.raw`)만, 아니면 null이다
            req["attrs"][names[int(a["name"]) - 1]] = {"value": m.get("num_raw") if cid == m["claim_id"] else None,
                                                       "claim_id": cid}
    return req


__all__ = ["ATTRS_MAX", "NEW_PREFIX", "RelateOut", "SPEC", "build", "spec", "to_request"]
