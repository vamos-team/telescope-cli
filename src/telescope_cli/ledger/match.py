"""대응의 기준별 계산과 판정(01의 "대응 찾기", 02의 `match`). 모델과 네트워크를 쓰지 않는다.

- `criteria(ws, left, cand)`: 코드가 세 기준(`amount`, `period`, `counterparty`)을 계산한다.
- `code_name(left, cand)`: `item`을 `conflict.normalize_item`으로 정규화해 같으면 `match`, 아니면 None(모델 판정).
- `passes(criteria)`: 통과 후보의 정의(이 한 곳에만 둔다).
- `decide(...)`: 통과 후보 수와 모델의 `pick`으로 결과를 정한다(T10 요구 5의 표).
- `recompute(...)`: 대응 주장의 확인(`verify`)이 쓴다.

모델의 판단만으로 대응을 확정하지 않는다. 금액의 근사 일치를 넓히지 않는다(배수가 다를 때 큰 쪽 배수로 반올림만 한다).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from ..workspace import Workspace
from . import conflict, quantity
from .schema import ClaimKind, LedgerView, numeric_attrs

CODE_CRITERIA = ("amount", "period", "counterparty")
MODEL_NAME = "모델 판정"
MAX_CANDIDATES = 6


def _crit(name: str, result: str, detail: str = "") -> dict[str, Any]:
    return {"name": name, "result": result, "detail": detail}


def _amount(left: dict[str, Any], cand: dict[str, Any]) -> dict[str, Any]:
    if not (quantity.usable(left) and quantity.usable(cand)):
        return _crit("amount", "na", "수치가 아니거나 unknown 속성이 있다")
    la, ca = numeric_attrs(left), numeric_attrs(cand)
    if la["unit"] != ca["unit"] or la["currency"] != ca["currency"]:
        return _crit("amount", "mismatch", f"단위가 다르다: {la['unit']}/{la['currency']} · {ca['unit']}/{ca['currency']}")
    sl, sc = Decimal(la["scale"]), Decimal(ca["scale"])
    vl, vc = Decimal(quantity.value_of(left)) * sl, Decimal(quantity.value_of(cand)) * sc
    if sl != sc:
        big = max(sl, sc)
        vl = (vl / big).quantize(Decimal(1), ROUND_HALF_UP) * big
        vc = (vc / big).quantize(Decimal(1), ROUND_HALF_UP) * big
    d = abs(vl - vc)
    return _crit("amount", "match" if d == 0 else "mismatch", f"차이 {format(d.normalize(), 'f')}")


def _period(left: dict[str, Any], cand: dict[str, Any]) -> dict[str, Any]:
    a, b = left.get("period"), cand.get("period")
    if not a or not b:
        return _crit("period", "na", "")
    return _crit("period", "match" if a == b else "mismatch", a if a == b else f"{a} / {b}")


def _text(ws: Workspace, c: dict[str, Any]) -> str:
    out = c.get("quote") or ""
    loc = str(c.get("loc") or "")
    if ".r" in loc.split("#")[-1]:
        try:
            from ..ingest import shape
            from .. import ids
            out += " " + str(shape.context(ws, ids.parse_loc(loc)).get("row_label") or "")
        except Exception:  # noqa: BLE001 - 행 이름이 없으면 인용만 본다
            pass
    return out


def entity_names(ws: Workspace) -> list[tuple[str, list[str]]]:
    from ..notes import store as notes_store
    aliases: dict[str, list[str]] = {}
    for a, v in notes_store.load_aliases(ws).items():
        aliases.setdefault(v.get("entity_id"), []).append(a)
    return [(e["entity_id"], [e["name"], *aliases.get(e["entity_id"], [])])
            for e in notes_store.current_entities(ws)]


def _found(text: str, ents: list[tuple[str, list[str]]], skip: set[str]) -> set[str]:
    return {eid for eid, names in ents if eid not in skip and any(n and n in text for n in names)}


def _counterparty(ws: Workspace, left: dict[str, Any], cand: dict[str, Any],
                  ents: list[tuple[str, list[str]]]) -> dict[str, Any]:
    skip = {x for x in (left.get("subject"), cand.get("subject")) if x}
    a, b = _found(_text(ws, left), ents, skip), _found(_text(ws, cand), ents, skip)
    if not a or not b:
        return _crit("counterparty", "na", "")
    if a & b:
        return _crit("counterparty", "match", ",".join(sorted(a & b)))
    return _crit("counterparty", "mismatch", f"{','.join(sorted(a))} / {','.join(sorted(b))}")


def criteria(ws: Workspace, left: dict[str, Any], cand: dict[str, Any],
             ents: list[tuple[str, list[str]]] | None = None) -> list[dict[str, Any]]:
    """코드가 계산하는 세 기준."""
    ents = ents if ents is not None else entity_names(ws)
    return [_amount(left, cand), _period(left, cand), _counterparty(ws, left, cand, ents)]


def code_name(left: dict[str, Any], cand: dict[str, Any]) -> dict[str, Any] | None:
    """`name` 기준: 정규화한 `item`이 같으면 코드가 `match`. 아니면 None(모델이 판정한다)."""
    a, b = conflict.normalize_item(left.get("item")), conflict.normalize_item(cand.get("item"))
    if a and a == b:
        return _crit("name", "match", "정규화한 항목 이름이 같다")
    return None


def passes(crits: list[dict[str, Any]]) -> bool:
    """통과 후보: 코드의 세 기준에 `mismatch`가 없고 `match`가 하나 이상이며 `name`이 `mismatch`가 아니다."""
    code = [c for c in crits if c["name"] in CODE_CRITERIA]
    if any(c["result"] == "mismatch" for c in code) or not any(c["result"] == "match" for c in code):
        return False
    return all(c["result"] != "mismatch" for c in crits if c["name"] == "name")


def failed(crits: list[dict[str, Any]]) -> list[str]:
    out = [c["name"] for c in crits if c["result"] == "mismatch"]
    if not out and not passes(crits):
        out = [c["name"] for c in crits if c["name"] in CODE_CRITERIA and c["result"] == "na"]
    return out


@dataclass
class Evaluation:
    left: str
    cands: list[str]
    crits: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    undecided: list[str] = field(default_factory=list)      # name을 코드가 가르지 못한 후보

    @property
    def needs_model(self) -> bool:
        return bool(self.undecided)


def evaluate(ws: Workspace, view: LedgerView, left: str, cands: list[str]) -> Evaluation:
    lc = view.get(left)
    ents = entity_names(ws)
    ev = Evaluation(left, list(cands))
    for cid in cands:
        c = view.get(cid)
        crits = criteria(ws, lc, c, ents)
        nm = code_name(lc, c)
        if nm is None:
            ev.undecided.append(cid)
            nm = _crit("name", "na", "")
        ev.crits[cid] = [*crits, nm]
    return ev


@dataclass
class Outcome:
    """`claim`(대응 요청), `reject`(탈락: 사유와 설명), 둘 다 None이면 주장 없음."""

    claim: dict[str, Any] | None = None
    reject: tuple[str, str] | None = None


def decide(view: LedgerView, ev: Evaluation, pick: str | None, *, model: bool) -> Outcome:
    """`pick`은 모델이 고른 후보의 주장 번호 또는 None(`none`). 모델을 부르지 않았으면 `model=False`이고 코드가 고른다."""
    crits = {k: [dict(x) for x in v] for k, v in ev.crits.items()}
    if model and pick is not None and pick in ev.undecided:
        for x in crits[pick]:
            if x["name"] == "name":
                x.update(result="match", detail=MODEL_NAME)
    passing = [c for c in ev.cands if passes(crits[c])]
    if not model:
        pick = passing[0] if passing else None
    if pick is None:
        return Outcome()
    if pick not in ev.cands:
        return Outcome(reject=("ambiguous_match", f"후보가 아닌 {pick}를 골랐다"))
    if pick not in passing:
        if not passing:
            return Outcome(reject=("ambiguous_match", f"{pick}는 기준을 통과하지 못했다: {', '.join(failed(crits[pick]))}"))
        return Outcome(reject=("ambiguous_match", f"통과 후보는 {', '.join(passing)}다. {pick}를 골랐다"))
    rejected = []
    for c in ev.cands:
        if c == pick:
            continue
        rejected.append({"claim_id": c, "failed": [] if c in passing else failed(crits[c])})
    lc = view.get(ev.left)
    return Outcome(claim={"kind": "match", "left": ev.left, "right": pick, "criteria": crits[pick],
                          "rejected_candidates": rejected, "subject": lc.get("subject"), "item": lc.get("item"),
                          "period": lc.get("period")})


def recompute(ws: Workspace, view: LedgerView, left: str, right: str, given: list[dict[str, Any]],
              rejected: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str, list[dict[str, Any]]] | str:
    """(오른쪽의 기준, decision, 탈락 후보) 또는 실패 사유 글. 모델 판정인 `name`은 받은 값을 쓴다."""
    lc, rc = view.get(left), view.get(right)
    ents = entity_names(ws)
    nm_given = next((g for g in given if g.get("name") == "name"), None)
    nm = code_name(lc, rc)
    if nm is None:
        if nm_given is not None and nm_given.get("detail") == MODEL_NAME and nm_given.get("result") == "match":
            nm = dict(nm_given)
        else:
            nm = _crit("name", "na", "")
    crits = [*criteria(ws, lc, rc, ents), nm]
    if not passes(crits):
        return f"{right}는 기준을 통과하지 못했다: {', '.join(failed(crits)) or '일치한 기준이 없다'}"
    others = []
    any_pass = False
    for r in rejected:
        c = view.get(r["claim_id"])
        cc = [*criteria(ws, lc, c, ents), code_name(lc, c) or _crit("name", "na", "")]
        ok = passes(cc)
        any_pass = any_pass or ok
        others.append({"claim_id": r["claim_id"], "failed": [] if ok else failed(cc)})
    return crits, ("ambiguous" if any_pass else "confirmed"), others


def is_fact(c: dict[str, Any] | None) -> bool:
    return bool(c) and c.get("kind") == ClaimKind.FACT


__all__ = ["CODE_CRITERIA", "Evaluation", "MAX_CANDIDATES", "MODEL_NAME", "Outcome", "code_name", "criteria",
           "decide", "entity_names", "evaluate", "failed", "passes", "recompute"]
