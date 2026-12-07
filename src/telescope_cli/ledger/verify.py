"""종류별 확인(01의 "원칙" 1, 2). 파일을 쓰지 않는다. 모델과 네트워크를 쓰지 않는다.

`check`는 요청 하나를 받아 통과(`Passed`, 코드가 원문에서 자른 글자와 수를 채운 내용)나 탈락(`Failed`, 사유와
설명)을 돌려준다. 탈락한 요청을 다른 종류로 바꾸지 않는다. 대응, 계산, 부재는 확인이 아직 없어 받지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .. import ids, jsonl
from ..ingest import shape
from ..ingest.shape import LocError
from ..workspace import Workspace
from . import absence, quantity
from . import calc as calc_mod
from .schema import (
    beyond_horizon,
    horizon_end,
    read_claims,
    read_marks,
    UNKNOWN,
    CallPurpose,
    ClaimKind,
    Ctx,
    LedgerView,
    Num,
    NumSrc,
    RejectReason,
    is_claim_id,
    extract_deps,
    is_period,
    numeric_attrs,
    parse_request,
)

#: 사실의 근거가 될 수 있는 위치의 종류.
FACT_LOC_KINDS = ("unit", "unit_range", "number", "cell")


@dataclass
class Passed:
    """통과한 요청. `fields`는 저장할 내용(공통 필드 가운데 `subject`, `item`, `period`, `supersedes`와 종류별 필드)."""

    kind: str
    fields: dict[str, Any]
    meta: dict[str, Any] | None = None          # 사실의 근거 문서 정보
    user_text: bool = False                     # 손으로 적은 사실의 item이 사용자가 쓴 글인가

    @property
    def ok(self) -> bool:
        return True


@dataclass
class Failed:
    reason: RejectReason
    detail: str = ""

    @property
    def ok(self) -> bool:
        return False


@dataclass
class Refs:
    """확인에 쓰는 장부와 호출 기록. 다시 확인할 때는 그 줄을 쓰기 직전의 장부를 준다."""

    view: LedgerView
    calls: dict[str, dict[str, Any]] = field(default_factory=dict)


def load_calls(ws: Workspace) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for c in jsonl.read(ws.calls_file):
        cid = c.get("call_id")
        if isinstance(cid, str) and cid not in out:
            out[cid] = c
    return out


def load_refs(ws: Workspace) -> Refs:
    return Refs(LedgerView(read_claims(ws.claims_file), read_marks(ws.marks_file)), load_calls(ws))


def check(ws: Workspace, request: Any, ctx: Ctx | None = None, refs: Refs | None = None, *,
          recheck: bool = False) -> Passed | Failed:
    """요청을 확인한다. `refs`가 없으면 지금의 장부를 읽는다.

    `recheck`는 이미 적힌 줄을 다시 확인할 때다. 이때 `refs`는 그 줄을 쓰기 직전의 장부이고, 대체 대상이
    현재 판인지는 보지 않는다(그 줄이 바로 대상을 대체했기 때문이다).
    """
    req = parse_request(request)
    ctx = ctx or Ctx()
    refs = refs or load_refs(ws)
    kind = ClaimKind(req.kind)
    if kind == ClaimKind.FACT:
        result = _fact(ws, req, ctx)
    elif kind == ClaimKind.PREMISE:
        result = _premise(req, refs, ctx)
    elif kind == ClaimKind.ESTIMATE:
        result = _estimate(req, refs)
        if isinstance(result, Passed):
            # 시계(01): target_time이 as_of + forward_quarters분기를 넘으면 탈락. tele.toml로 직접 판정한다
            st = ws.settings
            q = st.bounds.forward_quarters
            if beyond_horizon(req.target_time, st.as_of, q):
                result = Failed(RejectReason.OUT_OF_HORIZON,
                                f"target_time {req.target_time}이 시계의 끝 {horizon_end(st.as_of, q)}보다 뒤다")
    elif kind == ClaimKind.PROPOSAL:
        result = _proposal(req, refs)
    elif kind == ClaimKind.CALC:
        result = _calc(req, refs)
    elif kind == ClaimKind.MATCH:
        result = _match(ws, req, refs)
    else:
        result = _absence(ws, req, refs, ctx, recheck)
    if isinstance(result, Failed):
        return result
    if kind in (ClaimKind.ESTIMATE, ClaimKind.PROPOSAL):
        # 범위 문장은 코드가 호출 기록에서 만든다(T06의 absence.scope_text). 모델의 글을 받지 않는다
        counter = result.fields["counter"]
        counter["scope_text"] = absence.scope_text(ws, counter["calls"], all_calls=list(refs.calls.values()))
    if req.supersedes is not None:
        bad = _supersedes(req.supersedes, kind, refs.view, recheck)
        if bad is not None:
            return bad
        if req.supersedes in extract_deps(kind, result.fields):
            return Failed(RejectReason.REF_NOT_CURRENT,
                          f"{req.supersedes}를 대체하면서 근거로 쓸 수 없다. 대체되면 현재 판이 아니다")
    return result


def _common(req: Any) -> dict[str, Any]:
    return {"subject": req.subject, "item": req.item, "period": req.period, "supersedes": req.supersedes}


def _supersedes(old: str, kind: ClaimKind, view: LedgerView, recheck: bool) -> Failed | None:
    target = view.get(old)
    if target is None:
        return Failed(RejectReason.REF_MISSING, f"대체할 주장 {old}가 없다")
    if target.get("kind") != kind:
        raise ValueError(f"대체할 주장 {old}는 {target.get('kind')}다. 같은 종류만 대체한다({kind})")
    if not recheck and not view.is_current(old):
        by = ", ".join(view.superseded_by.get(old, []))
        return Failed(RejectReason.REF_NOT_CURRENT, f"{old}는 현재 판이 아니다. {by}가 대체했다")
    return None


# ---------------------------------------------------------------- 사실


def _range(items: list[str]) -> str:
    return f"{items[0]}~{items[-1]}" if items else "없음"


def _where_not_found(ws: Workspace, loc: ids.Loc) -> str:
    """위치가 없을 때 그 구역에 실제로 있는 범위를 적는다."""
    try:
        meta = shape.load_meta(ws, loc.doc_id)
    except LocError:
        return f"문서 {loc.doc_id}가 없다"
    del meta
    sections = shape.list_sections(ws, loc.doc_id)
    sec = next((s for s in sections if s.get("section_id") == loc.section), None)
    if sec is None:
        return f"{loc.doc_id}에는 구역 {_range([s['section_id'] for s in sections])}이 있다"
    sid = loc.section
    if loc.kind in ("unit", "unit_range", "number"):
        units = shape.load_units(ws, loc.doc_id, sid)
        uids = [u["unit_id"] for u in units]
        missing = [u for u in (loc.unit, loc.unit_end) if u is not None and u not in uids]
        if missing or not uids:
            extra = " (표 구역의 문장 단위는 표 설명과 주석뿐이다)" if sec.get("kind") == "table" else ""
            return f"{sid}에는 문장 단위 {_range(uids)}가 있다{extra}"
        unit = next(u for u in units if u["unit_id"] == loc.unit)
        nums = [n["n"] for n in unit.get("numbers", [])]
        return f"{sid}.{loc.unit}에는 수치 토큰 {_range(nums)}이 있다"
    if sec.get("kind") != "table":
        return f"{sid}은 글 구역이다. 칸은 표 구역에만 있다"
    tbl = shape.load_table(ws, loc.doc_id, sid) or {"table": {}, "rows": []}
    rids = [r["r"] for r in tbl["rows"]]
    if loc.row not in rids:
        return f"{sid}에는 행 {_range(rids)}이 있다"
    n_cols = (tbl.get("table") or {}).get("n_cols") or 0
    return f"{sid}에는 열 {_range([f'c{i:02d}' for i in range(1, n_cols + 1)])}이 있다"


def _fact(ws: Workspace, req: Any, ctx: Ctx) -> Passed | Failed:
    # 1. 위치
    try:
        loc = ids.parse_loc(req.loc)
    except ValueError as e:
        return Failed(RejectReason.LOC_NOT_FOUND, f"위치 문자열을 풀지 못했다: {e}")
    if loc.kind not in FACT_LOC_KINDS:
        return Failed(RejectReason.LOC_NOT_FOUND,
                      f"사실의 근거는 문장, 문장 범위, 수치 토큰, 표의 칸 가운데 하나다. 받은 위치는 {loc.kind}다")
    if not shape.exists(ws, loc):
        return Failed(RejectReason.LOC_NOT_FOUND, _where_not_found(ws, loc))
    meta = shape.load_meta(ws, loc.doc_id)

    # 2. 문서
    if meta.get("fact_eligible") is not True:
        why = meta.get("ineligible_reason") or "사실의 근거로 쓸 수 없는 문서"
        return Failed(RejectReason.NOT_FACT_ELIGIBLE, f"{loc.doc_id}: {why}")
    as_of = ws.settings.as_of
    published = meta.get("published_date") or ""
    if not published or published > as_of:
        return Failed(RejectReason.AFTER_AS_OF, f"{loc.doc_id}의 발행일 {published or '없음'}이 기준 시점 {as_of} 뒤다")

    # 3. 인용
    quote = shape.text_at(ws, loc)
    if req.quote is not None and req.quote != quote:
        return Failed(RejectReason.QUOTE_MISMATCH, f"원문은 {quote!r}다. 요청은 {req.quote!r}다")
    if not quote.strip():
        return Failed(RejectReason.QUOTE_MISMATCH, "그 위치의 원문이 비었다")

    # 4. 수치
    num = None
    value = shape.value_at(ws, loc) if loc.kind in ("number", "cell") else None
    if value is not None:
        raw = quote
        expected = req.num
        if expected is not None:
            if expected.raw is not None and expected.raw != raw:
                return Failed(RejectReason.VALUE_MISMATCH, f"원문 표기는 {raw!r}다. 요청은 {expected.raw!r}다")
            if expected.value is not None and jsonl.to_decimal(expected.value) != jsonl.to_decimal(value):
                return Failed(RejectReason.VALUE_MISMATCH, f"원문의 값은 {value}다. 요청은 {expected.value}다")
        num = _num_attrs(ws, loc, raw, value, expected)
        if isinstance(num, Failed):
            return num
    elif req.num is not None:
        what = "수로 읽히지 않는 칸" if loc.kind == "cell" else "수치 토큰이 아닌 위치"
        return Failed(RejectReason.VALUE_MISMATCH, f"{what}에 수치를 요청했다. 수치는 수치 토큰이나 칸을 가리킨다")

    # 5. 말한 주체와 성격
    if req.speaker is None or req.nature is None:
        missing = [n for n, v in (("speaker", req.speaker), ("nature", req.nature)) if v is None]
        return Failed(RejectReason.REQUIRED_EMPTY, f"{', '.join(missing)}가 없다")

    fields = _common(req)
    user_text = fields["item"] is not None and ctx.step_id is None
    if fields["item"] is None and loc.kind == "cell":
        label = shape.context(ws, loc).get("row_label")
        if isinstance(label, str) and label.strip():
            fields["item"] = label.strip()[:40]
    if fields["period"] is None:
        np_ = (num or {}).get("period")
        fields["period"] = np_ if np_ not in (None, UNKNOWN) else meta.get("period")
    fields.update({"loc": ids.format_loc(loc), "quote": quote, "speaker": req.speaker, "nature": req.nature, "num": num})
    return Passed(ClaimKind.FACT, fields, meta, user_text=user_text)


_GIVEN = ("unit", "scale", "currency", "basis", "period", "restated")


def _num_attrs(ws: Workspace, loc: ids.Loc, raw: str, value: str, expected: Any) -> dict[str, Any] | Failed:
    """수치 사실의 속성. 요청이 준 속성은 `src` 위치에 그 표기가 있어야 받고, 주지 않은 속성은 규칙으로 찾는다."""
    found = quantity.find_attrs(ws, loc)
    vals = dict(found.values)
    src = dict(found.src)
    if expected is not None:
        given = expected.model_fields_set & set(_GIVEN)
        esrc = expected.src or {}
        for k in given:
            vals[k] = getattr(expected, k)
            if k != "scale":
                src[k] = esrc.get(k)
        if "unit" in given and "scale" not in given:
            vals["scale"] = UNKNOWN if vals["unit"] == UNKNOWN else vals["scale"]
    if vals.get("restated") is None:
        vals["restated"] = "not_marked"
    candidate = {"value": value, **vals, "src": src}
    if expected is not None and expected.model_fields_set & set(_GIVEN):
        bad = quantity.check_num(ws, loc, candidate)
        if bad is not None:
            return Failed(RejectReason(bad[0]), bad[1])
    try:
        return Num(raw=raw, value=value, unit=vals["unit"], scale=vals["scale"], currency=vals["currency"],
                   basis=vals["basis"], period=vals["period"], restated=vals["restated"],
                   src=NumSrc(**src)).model_dump(mode="json")
    except ValueError as e:
        return Failed(RejectReason.VALUE_MISMATCH, f"수치 속성의 모양이 틀렸다: {str(e).splitlines()[0]}")


# ---------------------------------------------------------------- 계산


def _calc(req: Any, refs: Refs) -> Passed | Failed:
    view = refs.view
    names = dict(req.inputs)
    if not names:
        return Failed(RejectReason.REQUIRED_EMPTY, "inputs가 비었다")
    ref_ids = list(names.values()) + ([req.test.threshold] if req.test else [])
    bad = _refs_present(ref_ids, view, "계산의 입력")
    if bad:
        return bad
    bad = _refs_current(ref_ids, view, "계산의 입력")
    if bad:
        return bad
    try:
        tree = calc_mod.parse(req.expr, names.keys())
        for name, cid in names.items():
            if not quantity.usable(view.get(cid)):
                return Failed(RejectReason.ATTR_UNKNOWN, f"{name}({cid})는 속성에 unknown이 없는 수치 주장이 아니다")
        out = calc_mod.evaluate(tree, {n: view.get(c) for n, c in names.items()})
        test = None
        if req.test is not None:
            test = calc_mod.apply_test(out, req.test.op, view.get(req.test.threshold))
    except calc_mod.CalcError as e:
        return Failed(RejectReason(e.reason), e.detail)
    if req.as_size and out.result["unit"] not in ("배", "%"):
        return Failed(RejectReason.NOT_ALIGNED, f"크기 재기의 결과는 배나 %다. 결과 단위는 {out.result['unit']}다")
    if req.expect_value is not None and jsonl.to_decimal(req.expect_value) != jsonl.to_decimal(out.result["value"]):
        return Failed(RejectReason.RECOMPUTE_MISMATCH,
                      f"다시 계산한 값은 {out.result['value']}다. 적힌 값은 {req.expect_value}다")
    fields = _common(req)
    if fields["subject"] is None:
        subs = {view.get(c).get("subject") for c in names.values()}
        if len(subs) == 1:
            fields["subject"] = subs.pop()
    if fields["period"] is None:
        fields["period"] = out.result["period"]
    fields.update({"expr": req.expr, "inputs": names, "result": out.result, "test": test, "aligned": True})
    return Passed(ClaimKind.CALC, fields)


# ---------------------------------------------------------------- 사용자 전제


def _premise(req: Any, refs: Refs, ctx: Ctx) -> Passed | Failed:
    if not req.text.strip():
        return Failed(RejectReason.REQUIRED_EMPTY, "전제의 글이 비었다")
    if ctx.mode is None:
        raise ValueError("사용자 전제는 적은 때의 전송 모드(ctx.mode)가 있어야 표시를 정한다")
    if req.about is not None and not refs.view.exists(req.about):
        return Failed(RejectReason.REF_MISSING, f"about이 가리키는 주장 {req.about}가 없다")
    num = None
    if req.num is not None:
        n = req.num
        attrs = {"unit": n.unit, "scale": n.scale, "currency": n.currency, "basis": n.basis, "period": n.period}
        if req.like is not None:
            like = refs.view.get(req.like)
            if like is None:
                return Failed(RejectReason.REF_MISSING, f"like의 {req.like}가 없다")
            if not refs.view.is_current(req.like):
                return Failed(RejectReason.REF_NOT_CURRENT, f"like의 {req.like}는 현재 판이 아니다")
            got = numeric_attrs(like)
            if got is None:
                return Failed(RejectReason.REF_MISSING, f"like의 {req.like}는 수치 주장이 아니다")
            attrs = {k: (got[k] if got[k] is not None or k in ("currency", "basis") else UNKNOWN) for k in attrs}
        # 미정: U28. 사용자가 준 속성(또는 like에서 복사한 속성)만 쓰고 주지 않은 것은 unknown이다.
        # 원문이 없으므로 src는 모두 null이고, 재작성 표기는 해당이 없어 null이다.
        num = Num(raw=n.value, value=n.value, restated=None, src=NumSrc(), **attrs).model_dump(mode="json")
    fields = _common(req)
    if fields["period"] is None and num is not None and num["period"] != UNKNOWN:
        fields["period"] = num["period"]
    fields.update({"text": req.text, "num": num, "about": req.about, "like": req.like, "given_by": "user"})
    return Passed(ClaimKind.PREMISE, fields)


# ---------------------------------------------------------------- 추정과 제안


def _refs_present(ids_: list[str], view: LedgerView, what: str) -> Failed | None:
    for cid in ids_:
        if not view.exists(cid):
            return Failed(RejectReason.REF_MISSING, f"{what}의 {cid}가 없다")
    return None


def _refs_current(ids_: list[str], view: LedgerView, what: str) -> Failed | None:
    for cid in ids_:
        if not view.is_current(cid):
            by = ", ".join(view.superseded_by.get(cid, []))
            return Failed(RejectReason.REF_NOT_CURRENT, f"{what}의 {cid}는 현재 판이 아니다. {by}가 대체했다")
    return None


def _counter_calls(calls: list[str], refs: Refs, what: str) -> Failed | None:
    for k in calls:
        rec = refs.calls.get(k)
        if rec is None:
            return Failed(RejectReason.REF_MISSING, f"{what}.counter.calls의 {k}가 호출 기록에 없다")
        if rec.get("purpose") != CallPurpose.COUNTER:
            return Failed(RejectReason.REF_MISSING, f"{what}.counter.calls의 {k}는 반증 탐색(purpose: counter)이 아니다")
    return None


def _estimate(req: Any, refs: Refs) -> Passed | Failed:
    view = refs.view
    if not req.based_on:
        return Failed(RejectReason.REQUIRED_EMPTY, "based_on이 비었다. 기댄 주장이 1개 이상 있어야 한다")
    empty = [name for name, v in (
        ("premises", [p for p in req.premises if p.strip()]),
        ("target_time", (req.target_time or "").strip()),
        ("falsifier", req.falsifier.strip()),
        ("counter.calls", req.counter.calls),
    ) if not v]
    if empty:
        return Failed(RejectReason.REQUIRED_EMPTY, f"{', '.join(empty)}가 비었다")
    filled = req.value.filled()
    if len(filled) != 1:
        return Failed(RejectReason.REQUIRED_EMPTY,
                      "value는 num, low·high, label 가운데 하나만 채운다" + (f". 채운 것: {', '.join(filled)}" if filled else ""))
    if filled == ["range"] and (req.value.low is None or req.value.high is None):
        return Failed(RejectReason.REQUIRED_EMPTY, "value의 범위는 low와 high를 모두 채운다")
    if not is_period(req.target_time):
        return Failed(RejectReason.REQUIRED_EMPTY, f"target_time이 기간 형식이 아니다: {req.target_time!r}")

    premise_ids = [p for p in req.premises if is_claim_id(p)]
    ref_ids = [*req.based_on, *premise_ids, *req.counter.claims]
    for what, group in (("based_on", req.based_on), ("premises", premise_ids), ("counter.claims", req.counter.claims)):
        bad = _refs_present(group, view, what)
        if bad:
            return bad
    bad = _counter_calls(req.counter.calls, refs, "추정")
    if bad:
        return bad
    bad = _refs_current(ref_ids, view, "기댄 주장")
    if bad:
        return bad

    attrs = {"unit": UNKNOWN, "scale": UNKNOWN, "currency": UNKNOWN, "basis": UNKNOWN}
    if req.like is not None:
        like = view.get(req.like)
        if like is None:
            return Failed(RejectReason.REF_MISSING, f"like의 {req.like}가 없다")
        if not view.is_current(req.like):
            return Failed(RejectReason.REF_NOT_CURRENT, f"like의 {req.like}는 현재 판이 아니다")
        got = numeric_attrs(like)
        if got is None:
            return Failed(RejectReason.REF_MISSING, f"like의 {req.like}는 수치 주장이 아니다")
        attrs = {k: got[k] for k in attrs}

    fields = _common(req)
    fields["period"] = req.target_time
    fields.update({
        "text": req.text, "based_on": list(req.based_on), "premises": list(req.premises),
        "value": req.value.model_dump(mode="json"), "like": req.like, **attrs,
        "target_time": req.target_time, "falsifier": req.falsifier,
        "counter": {"calls": list(req.counter.calls), "claims": list(req.counter.claims), "scope_text": None},
        "scenario": req.scenario.model_dump(mode="json") if req.scenario else None,
    })
    return Passed(ClaimKind.ESTIMATE, fields)


def _proposal(req: Any, refs: Refs) -> Passed | Failed:
    view = refs.view
    if not req.based_on:
        return Failed(RejectReason.REQUIRED_EMPTY, "based_on이 비었다. 기댄 추정이 1개 이상 있어야 한다")
    if not req.counter.calls:
        return Failed(RejectReason.REQUIRED_EMPTY, "counter.calls가 비었다")
    for cid in req.based_on:
        claim = view.get(cid)
        if claim is None:
            return Failed(RejectReason.REF_MISSING, f"based_on의 {cid}가 없다")
        if claim.get("kind") != ClaimKind.ESTIMATE:
            return Failed(RejectReason.REF_MISSING, f"based_on의 {cid}는 추정이 아니다({claim.get('kind')})")
    bad = _refs_present(req.counter.claims, view, "counter.claims")
    if bad:
        return bad
    bad = _counter_calls(req.counter.calls, refs, "제안")
    if bad:
        return bad
    bad = _refs_current([*req.based_on, *req.counter.claims], view, "기댄 주장")
    if bad:
        return bad
    for cid in req.based_on:
        if view.is_rejected(cid):
            return Failed(RejectReason.REF_NOT_CURRENT, f"based_on의 {cid}는 기각된 추정이다")
    fields = _common(req)
    fields.update({
        "text": req.text, "based_on": list(req.based_on),
        "counter": {"calls": list(req.counter.calls), "claims": list(req.counter.claims), "scope_text": None},
        "unverified": list(req.unverified),
    })
    return Passed(ClaimKind.PROPOSAL, fields)


# ---------------------------------------------------------------- 대응과 부재(T10)


def _match(ws: Workspace, req: Any, refs: Refs) -> Passed | Failed:
    from . import match as match_mod
    view = refs.view
    cands = [r.claim_id for r in req.rejected_candidates]
    ids_ = [req.left, req.right, *cands]
    bad = _refs_present(ids_, view, "대응")
    if bad:
        return bad
    bad = _refs_current(ids_, view, "대응")
    if bad:
        return bad
    for cid in ids_:
        if view.get(cid).get("kind") != ClaimKind.FACT:
            return Failed(RejectReason.REF_MISSING, f"대응의 {cid}는 사실이 아니다")
    if len(set(ids_)) != len(ids_) or len(cands) > match_mod.MAX_CANDIDATES:
        return Failed(RejectReason.REQUIRED_EMPTY, "왼쪽, 오른쪽, 후보가 겹치거나 후보가 6개를 넘는다")
    out = match_mod.recompute(ws, view, req.left, req.right, [c.model_dump(mode="json") for c in req.criteria],
                              [r.model_dump(mode="json") for r in req.rejected_candidates])
    if isinstance(out, str):
        return Failed(RejectReason.AMBIGUOUS_MATCH, out)
    crits, decision, others = out
    given = {c.name.value if hasattr(c.name, "value") else c.name: c.result for c in req.criteria}
    for c in crits:
        if c["name"] in given and str(given[c["name"]]) != c["result"]:
            return Failed(RejectReason.RECOMPUTE_MISMATCH,
                          f"{c['name']}을 다시 계산하면 {c['result']}다. 요청은 {given[c['name']]}다")
    fields = _common(req)
    lc = view.get(req.left)
    for k in ("subject", "item", "period"):
        if fields[k] is None:
            fields[k] = lc.get(k)
    fields.update({"left": req.left, "right": req.right, "decision": decision, "criteria": crits,
                   "rejected_candidates": others})
    return Passed(ClaimKind.MATCH, fields)


def _absence(ws: Workspace, req: Any, refs: Refs, ctx: Ctx, recheck: bool) -> Passed | Failed:
    from ..search import catalog
    if not req.calls:
        return Failed(RejectReason.REQUIRED_EMPTY, "calls가 비었다")
    for k in req.calls:
        if k not in refs.calls:
            return Failed(RejectReason.REF_MISSING, f"calls의 {k}가 호출 기록에 없다")
    node_id = ctx.node_id or next((refs.calls[k].get("node_id") for k in req.calls if refs.calls[k].get("node_id")), None)
    if node_id is None:
        return Failed(RejectReason.REQUIRED_EMPTY, "부재는 마디에 붙는다")
    if any(refs.calls[k].get("node_id") != node_id for k in req.calls):
        return Failed(RejectReason.REF_MISSING, "calls는 그 마디의 호출이어야 한다")
    basis = list(req.structural_basis or [])
    if req.type == "not_separable":
        if not basis:
            return Failed(RejectReason.REQUIRED_EMPTY, "not_separable에는 구조 근거(structural_basis)가 있어야 한다")
        bad = _refs_present(basis, refs.view, "structural_basis") or _refs_current(basis, refs.view, "structural_basis")
        if bad:
            return bad
        info = absence.node_info(ws, node_id)
        for cid in basis:
            c = refs.view.get(cid)
            if c.get("kind") != ClaimKind.FACT:
                return Failed(RejectReason.REF_MISSING, f"structural_basis의 {cid}는 사실이 아니다")
            doc = str(c.get("loc") or "").split("#")[0]
            if info["sources"] and doc.split("-", 1)[0] not in info["sources"]:
                return Failed(RejectReason.REF_MISSING, f"structural_basis의 {cid}는 마디 범위 밖의 문서다")
    elif basis:
        return Failed(RejectReason.REQUIRED_EMPTY, "not_found에는 구조 근거를 적지 않는다")
    records = [refs.calls[k] for k in req.calls]
    # 부재의 `corpus_rev`는 근거 탐색의 것이다. 탐색이 서로 다른 문서 묶음에서 돌았거나, 적는 지금의 문서 묶음과
    # 다르면 최소 탐색 조건을 채우지 못한 것으로 본다(다시 찾게 한다). 다시 확인할 때는 적힌 값과 탐색의 값을 견준다
    revs = {c.get("corpus_rev") for c in absence.find_calls(records, node_id)}
    if len(revs) > 1:
        return Failed(RejectReason.MIN_SEARCH_UNMET, f"근거 탐색의 문서 묶음이 서로 다르다({', '.join(sorted(map(str, revs)))})")
    rev = next(iter(revs), None)
    if absence.empty_corpus(rev):
        return Failed(RejectReason.MIN_SEARCH_UNMET, "문서가 없는 워크스페이스에서는 부재를 적지 않는다")
    if not recheck and revs and rev != catalog.corpus_rev(ws):
        return Failed(RejectReason.MIN_SEARCH_UNMET,
                      f"탐색 뒤 문서가 바뀌었다(탐색 {rev}, 지금 {catalog.corpus_rev(ws)}). 지금 문서로 다시 찾아야 한다")
    missing = absence.check(ws, node_id, records)
    if missing:
        return Failed(RejectReason.MIN_SEARCH_UNMET, "; ".join(missing))
    fields = _common(req)
    fields.update({"type": req.type, "calls": list(req.calls), "structural_basis": basis or None,
                   "scope_text": absence.scope_text(ws, req.calls, all_calls=records), "corpus_rev": rev})
    return Passed(ClaimKind.ABSENCE, fields)


# ---------------------------------------------------------------- 다시 확인


#: 저장된 줄에서 요청을 다시 만들 때 남기는 필드.
_REQUEST_FIELDS = {
    ClaimKind.FACT: ("loc", "speaker", "nature", "quote"),
    ClaimKind.PREMISE: ("text", "about", "like"),
    ClaimKind.ESTIMATE: ("text", "based_on", "premises", "like", "target_time", "falsifier", "scenario"),
    ClaimKind.PROPOSAL: ("text", "based_on", "unverified"),
}


def request_from_claim(claim: dict[str, Any]) -> dict[str, Any]:
    """저장된 줄을 같은 요청으로 되돌린다. 인용과 수는 기대값으로 넣어 원문과 다시 견주게 한다."""
    kind = ClaimKind(claim["kind"])
    if kind == ClaimKind.MATCH:
        return {"kind": "match", "subject": claim.get("subject"), "item": claim.get("item"),
                "period": claim.get("period"), "supersedes": claim.get("supersedes"), "left": claim["left"],
                "right": claim["right"], "criteria": claim.get("criteria") or [],
                "rejected_candidates": [{"claim_id": r["claim_id"], "failed": r.get("failed") or []}
                                        for r in claim.get("rejected_candidates") or []]}
    if kind == ClaimKind.ABSENCE:
        return {"kind": "absence", "subject": claim.get("subject"), "item": claim.get("item"),
                "period": claim.get("period"), "supersedes": claim.get("supersedes"), "type": claim["type"],
                "calls": claim.get("calls") or [], "structural_basis": claim.get("structural_basis")}
    req: dict[str, Any] = {"kind": kind.value, "subject": claim.get("subject"), "supersedes": claim.get("supersedes")}
    if kind == ClaimKind.CALC:
        t = claim.get("test")
        req.update({"item": claim.get("item"), "period": claim.get("period"), "expr": claim.get("expr"),
                    "inputs": claim.get("inputs") or {},
                    "test": {"op": t["op"], "threshold": t["threshold"]} if t else None,
                    "expect_value": (claim.get("result") or {}).get("value")})
        return req
    for name in _REQUEST_FIELDS[kind]:
        req[name] = claim.get(name)
    if kind == ClaimKind.FACT:
        req["item"] = claim.get("item")
        req["period"] = claim.get("period")
        if claim.get("num"):
            n = claim["num"]
            req["num"] = {k: n.get(k) for k in ("raw", "value", *_GIVEN)}
            req["num"]["src"] = n.get("src") or {}
    elif kind == ClaimKind.PREMISE:
        req["item"] = claim.get("item")
        req["period"] = claim.get("period")
        n = claim.get("num")
        if n:
            keys = ("value",) if claim.get("like") else ("value", "unit", "scale", "currency", "basis", "period")
            req["num"] = {k: n.get(k) for k in keys}
    else:
        req["item"] = claim.get("item")
        if kind == ClaimKind.PROPOSAL:
            req["period"] = claim.get("period")
        req["counter"] = {k: (claim.get("counter") or {}).get(k, []) for k in ("calls", "claims")}
        if kind == ClaimKind.ESTIMATE:
            req["value"] = claim.get("value") or {}
    return req
