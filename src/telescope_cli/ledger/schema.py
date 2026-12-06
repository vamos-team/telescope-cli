"""주장 장부의 모양(02의 "주장 장부", "marks.jsonl", "rejected.jsonl").

- 요청 모양(`*Request`)과 저장 모양(`*Claim`)을 나눈다. 요청은 코드가 채우는 값(`claim_id`, `label`, `assumed`,
  `deps`, `published_date`, `at`)을 갖지 않는다. 사실 요청의 `quote`와 `num`은 원문과 견줄 기대값일 뿐이고,
  저장되는 글자와 수는 코드가 원문에서 자른다.
- 목록의 이름(종류, 말한 주체, 성격, 표시 줄, 탈락 사유 등)은 여기의 열거형으로만 쓴다.
- 모양이 틀린 요청은 `ValueError`(pydantic의 `ValidationError`도 `ValueError`다)다. 호출한 코드의 오류이고
  탈락 기록에 쓰지 않는다.

파일을 읽거나 쓰지 않는다. `LedgerView`는 이미 읽은 줄을 접어 보는 순수한 도구다.
"""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Any, Iterable, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, TypeAdapter, field_validator, model_validator

from .. import jsonl
from ..ingest import IngestError
from ..ingest.store import check_period
from ..labels import LABELS

ITEM_MAX = 40
UNKNOWN = "unknown"


# ---------------------------------------------------------------- 열거형


class ClaimKind(StrEnum):
    FACT = "fact"
    MATCH = "match"
    ABSENCE = "absence"
    CALC = "calc"
    ESTIMATE = "estimate"
    PROPOSAL = "proposal"
    PREMISE = "premise"


class Speaker(StrEnum):
    PARTY = "party"
    AUDITOR = "auditor"
    REGULATOR = "regulator"
    THIRD_PARTY = "third_party"


class Nature(StrEnum):
    ACTUAL = "actual"
    TERM = "term"
    PLAN = "plan"
    OUTLOOK = "outlook"
    REPORT = "report"


#: 계산에 넣으면 결과가 가정 포함이 되는 사실의 성격(02의 "표시의 전파").
STATED_NATURES = frozenset({Nature.PLAN, Nature.OUTLOOK, Nature.REPORT})


class Restated(StrEnum):
    YES = "yes"
    NOT_MARKED = "not_marked"
    UNKNOWN = "unknown"


class Basis(StrEnum):
    CONSOLIDATED = "consolidated"
    SEPARATE = "separate"


class CriterionName(StrEnum):
    AMOUNT = "amount"
    PERIOD = "period"
    COUNTERPARTY = "counterparty"
    NAME = "name"


class CriterionResult(StrEnum):
    MATCH = "match"
    MISMATCH = "mismatch"
    NA = "na"


class Decision(StrEnum):
    CONFIRMED = "confirmed"
    AMBIGUOUS = "ambiguous"


class AbsenceType(StrEnum):
    NOT_FOUND = "not_found"
    NOT_SEPARABLE = "not_separable"


class CalcOp(StrEnum):
    LE = "<="
    GE = ">="
    LT = "<"
    GT = ">"


class MarkKind(StrEnum):
    REVIEW_NEEDED = "review_needed"
    REVIEWED = "reviewed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    WATCH = "watch"
    UNWATCH = "unwatch"
    LINK = "link"


#: 같은 대상의 같은 묶음에서는 마지막 줄이 현재다. `link`는 묶음이 없고 쌓인다.
MARK_GROUPS: dict[str, tuple[MarkKind, ...]] = {
    "review": (MarkKind.REVIEW_NEEDED, MarkKind.REVIEWED),
    "judgment": (MarkKind.ACCEPTED, MarkKind.REJECTED),
    "watch": (MarkKind.WATCH, MarkKind.UNWATCH),
}


class MarkBy(StrEnum):
    CODE = "code"
    USER = "user"


class ReviewReason(StrEnum):
    SUPERSEDED = "superseded"
    CORPUS_CHANGED = "corpus_changed"
    PREMISE_CHANGED = "premise_changed"
    AMENDED = "amended"
    REINGESTED = "reingested"   # 예약값. 첫 버전은 다시 적재하지 않는다


class Relation(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    CONFLICTS = "conflicts"
    CHANGES = "changes"
    BASIS_DIFFERS = "basis_differs"
    AMENDS = "amends"


class RejectReason(StrEnum):
    BAD_HANDLE = "bad_handle"
    LOC_NOT_FOUND = "loc_not_found"
    QUOTE_MISMATCH = "quote_mismatch"
    VALUE_MISMATCH = "value_mismatch"
    NOT_FACT_ELIGIBLE = "not_fact_eligible"
    AFTER_AS_OF = "after_as_of"
    ATTR_UNKNOWN = "attr_unknown"
    NOT_ALIGNED = "not_aligned"
    RECOMPUTE_MISMATCH = "recompute_mismatch"
    REF_MISSING = "ref_missing"
    REF_NOT_CURRENT = "ref_not_current"
    REQUIRED_EMPTY = "required_empty"
    MIN_SEARCH_UNMET = "min_search_unmet"
    AMBIGUOUS_MATCH = "ambiguous_match"
    BAD_EXPR = "bad_expr"
    OUT_OF_HORIZON = "out_of_horizon"
    # 걸음이 항목 단위로 뺀 것(T05의 dropped). T07이 `reject_item`으로 남긴다
    SCHEMA = "schema"
    OUT_OF_LIST = "out_of_list"
    BAD_TEXT = "bad_text"
    REPEAT = "repeat"


class CallPurpose(StrEnum):
    FIND = "find"
    COUNTER = "counter"


# ---------------------------------------------------------------- 식별자와 값의 검사

CLAIM_ID_RE = re.compile(r"c\d{6}", re.ASCII)
NODE_ID_RE = re.compile(r"a\d{4}", re.ASCII)
ENTITY_ID_RE = re.compile(r"e\d{6}", re.ASCII)
CALL_ID_RE = re.compile(r"k\d{6}", re.ASCII)
RUN_ID_RE = re.compile(r"r-\d{4}", re.ASCII)
STEP_ID_RE = re.compile(r"r-\d{4}:\d{4}", re.ASCII)
PROMPT_HASH_RE = re.compile(r"[0-9a-f]{6}")
CURRENCY_RE = re.compile(r"[A-Z]{3}")
MARK_ID_RE = re.compile(r"m\d{6}", re.ASCII)


def _id(value: str | None, pattern: re.Pattern[str], what: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not pattern.fullmatch(value) or int(re.sub(r"\D", "", value) or 0) == 0:
        raise ValueError(f"{what} 형식이 아니다: {value!r}")
    return value


def is_claim_id(value: Any) -> bool:
    return isinstance(value, str) and bool(CLAIM_ID_RE.fullmatch(value)) and value != "c000000"


def claim_id(value: str | None) -> str | None:
    return _id(value, CLAIM_ID_RE, "주장 번호")


_DECIMAL_RE = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


def decimal_str(value: Any) -> str:
    """십진수 문자열만 받고 한 가지 표기로 바꿔 돌려준다(`1.50` → `1.5`, `-0` → `0`).

    공백, 밑줄, 지수, `+` 부호, 쉼표는 받지 않는다. 쉼표가 든 원문 표기는 `raw`에만 둔다.
    """
    if not isinstance(value, str) or not _DECIMAL_RE.fullmatch(value):
        raise ValueError(f"수는 십진수 문자열(예: 1234.5, -45)로 적는다: {value!r}")
    return jsonl.num_str(value)


def period_str(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError(f"기간은 문자열이다: {value!r}")
    try:
        check_period(value)
    except IngestError as e:
        raise ValueError(str(e)) from None
    return value


def period_bounds(value: str) -> tuple[str, str]:
    """기간의 첫날과 끝날(`YYYY-MM-DD`). 범위 비교에 쓴다. 형식이 아니면 ValueError."""
    period_str(value)
    if "/" in value:
        a, b = value.split("/")
        return a, b
    if "-" in value:
        return value, value
    year = int(value[:4])
    if len(value) == 4:
        return f"{year:04d}-01-01", f"{year:04d}-12-31"
    n = int(value[5])
    first, last = ((1, 6) if n == 1 else (7, 12)) if value[4] == "H" else (3 * n - 2, 3 * n)
    end_day = {3: 31, 6: 30, 9: 30, 12: 31}[last]
    return f"{year:04d}-{first:02d}-01", f"{year:04d}-{last:02d}-{end_day:02d}"


def period_within(value: str, start: str | None, end: str | None) -> bool:
    """`value` 기간 전체가 [`start`의 첫날, `end`의 끝날] 안에 드는가. 한쪽이 None이면 그쪽은 열려 있다."""
    lo, hi = period_bounds(value)
    if start is not None and lo < period_bounds(start)[0]:
        return False
    if end is not None and hi > period_bounds(end)[1]:
        return False
    return True


FORWARD_QUARTERS = 8   # 02의 `[bounds].forward_quarters` 기본값


def horizon_end(as_of: str, quarters: int = FORWARD_QUARTERS) -> str:
    """앞쪽 시계의 끝: `as_of`에서 `quarters`분기 뒤의 날짜(01의 "시계")."""
    import datetime as _dt
    d = _dt.date.fromisoformat(as_of)
    month = d.month - 1 + 3 * quarters
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, 28)
    return _dt.date(year, month, day).isoformat()


def beyond_horizon(period: str | None, as_of: str, quarters: int = FORWARD_QUARTERS) -> bool:
    """기간의 첫날이 시계의 끝보다 뒤면 참. 과거 쪽은 제한하지 않는다. 형식이 아니면 거짓."""
    if not period:
        return False
    try:
        lo, _ = period_bounds(period)
    except ValueError:
        return False
    return lo > horizon_end(as_of, quarters)


def is_period(value: Any) -> bool:
    try:
        period_str(value)
    except ValueError:
        return False
    return True


def _ids(values: list[str], check, what: str) -> list[str]:
    for v in values:
        check(v)
    if len(set(values)) != len(values):
        raise ValueError(f"{what}에 같은 번호가 두 번 있다")
    return values


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


# ---------------------------------------------------------------- 수치 속성


class NumSrc(_Model):
    """속성마다 그 값이 적힌 위치(같은 문서 안의 짧은 위치). 확인하지 못했으면 null."""

    unit: str | None = None
    currency: str | None = None
    basis: str | None = None
    period: str | None = None
    restated: str | None = None


def _unit(v: Any) -> str:
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"단위는 비지 않은 글이다: {v!r}")
    return v


def _scale(v: Any) -> str:
    if v == UNKNOWN:
        return v
    canon = decimal_str(v)
    if jsonl.to_decimal(canon) <= 0:
        raise ValueError(f"배수는 양수다: {v!r}")
    return canon


def _currency(v: Any) -> str | None:
    if v is None or v == UNKNOWN:
        return v
    if not isinstance(v, str) or not CURRENCY_RE.fullmatch(v):
        raise ValueError(f"통화는 대문자 세 글자 코드, null(금액이 아님), unknown 가운데 하나다: {v!r}")
    return v


def _basis(v: Any) -> str | None:
    if v is None or v == UNKNOWN:
        return v
    if v not in tuple(Basis):
        raise ValueError(f"연결 여부는 consolidated, separate, null, unknown 가운데 하나다: {v!r}")
    return v


def _num_period(v: Any) -> str:
    if v == UNKNOWN:
        return v
    return period_str(v)


class Num(_Model):
    """수치인 사실과 수치 전제의 `num`. 확인하지 못한 속성은 `unknown`이다."""

    raw: str
    value: str
    unit: str = UNKNOWN
    scale: str = UNKNOWN
    currency: str | None = UNKNOWN
    basis: str | None = UNKNOWN
    period: str = UNKNOWN
    restated: Restated | None = Restated.UNKNOWN
    src: NumSrc = Field(default_factory=NumSrc)

    _v_value = field_validator("value")(lambda cls, v: decimal_str(v))
    _v_unit = field_validator("unit")(lambda cls, v: _unit(v))
    _v_scale = field_validator("scale")(lambda cls, v: _scale(v))
    _v_currency = field_validator("currency")(lambda cls, v: _currency(v))
    _v_basis = field_validator("basis")(lambda cls, v: _basis(v))
    _v_period = field_validator("period")(lambda cls, v: _num_period(v))


# ---------------------------------------------------------------- 요청


class _RequestBase(_Model):
    subject: str | None = None
    item: str | None = None
    period: str | None = None
    supersedes: str | None = None

    @field_validator("subject")
    @classmethod
    def _subject(cls, v: str | None) -> str | None:
        return _id(v, ENTITY_ID_RE, "개체 번호")

    @field_validator("item")
    @classmethod
    def _item(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not v.strip():
            raise ValueError("item이 비었다. 없으면 null로 둔다")
        if len(v) > ITEM_MAX:
            raise ValueError(f"item은 {ITEM_MAX}자 이하다: {len(v)}자")
        return v

    @field_validator("period")
    @classmethod
    def _period(cls, v: str | None) -> str | None:
        return None if v is None else period_str(v)

    @field_validator("supersedes")
    @classmethod
    def _supersedes(cls, v: str | None) -> str | None:
        return claim_id(v)


class FactNumIn(_Model):
    """사실 요청에 붙는 기대값. 속성을 주면 코드가 `src` 위치에 그 표기가 있는지 본다(`quantity.check_num`).

    주지 않은 속성은 코드가 규칙으로 찾는다(`quantity.find_attrs`). 저장되는 `num`의 모양은 02 그대로다.
    """

    raw: str | None = None
    value: str | None = None
    unit: str | None = None
    scale: str | None = None
    currency: str | None = None
    basis: str | None = None
    period: str | None = None
    restated: str | None = None
    src: dict[str, str | None] | None = None

    @field_validator("value")
    @classmethod
    def _value(cls, v: str | None) -> str | None:
        return None if v is None else decimal_str(v)


class FactRequest(_RequestBase):
    kind: Literal["fact"] = "fact"
    loc: str
    speaker: Speaker | None = None
    nature: Nature | None = None
    quote: str | None = None          # 기대값. 저장되는 인용은 코드가 원문에서 자른다
    num: FactNumIn | None = None      # 기대값. 저장되는 수는 코드가 원문에서 자른다

    @field_validator("loc")
    @classmethod
    def _loc(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("loc이 비었다")
        return v


class Criterion(_Model):
    name: CriterionName
    result: CriterionResult
    detail: str = ""


class RejectedCandidate(_Model):
    claim_id: str
    failed: list[CriterionName]

    _v_id = field_validator("claim_id")(lambda cls, v: claim_id(v))


class MatchRequest(_RequestBase):
    """확인은 T10이 채운다. 그때까지 `verify.check`는 받지 않는다."""

    kind: Literal["match"] = "match"
    left: str
    right: str
    criteria: list[Criterion] = Field(default_factory=list)
    rejected_candidates: list[RejectedCandidate] = Field(default_factory=list)

    _v_left = field_validator("left", "right")(lambda cls, v: claim_id(v))


class AbsenceRequest(_RequestBase):
    """확인은 T10이 채운다. `scope_text`와 `corpus_rev`는 코드가 만든다."""

    kind: Literal["absence"] = "absence"
    type: AbsenceType
    calls: list[str]
    structural_basis: list[str] | None = None

    @field_validator("calls")
    @classmethod
    def _calls(cls, v: list[str]) -> list[str]:
        return _ids(v, lambda x: _id(x, CALL_ID_RE, "호출 번호"), "calls")

    @field_validator("structural_basis")
    @classmethod
    def _basis(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else _ids(v, claim_id, "structural_basis")


class CalcTestIn(_Model):
    op: CalcOp
    threshold: str

    _v_t = field_validator("threshold")(lambda cls, v: claim_id(v))


class CalcRequest(_RequestBase):
    """확인과 결과 계산은 T09가 채운다."""

    kind: Literal["calc"] = "calc"
    expr: str
    inputs: dict[str, str]
    test: CalcTestIn | None = None
    expect_value: str | None = None      # 다시 확인할 때만: 저장된 result.value(다르면 recompute_mismatch)
    as_size: bool = False                # 크기 재기. 저장하지 않는다(결과 단위가 배나 %여야 한다)

    @field_validator("inputs")
    @classmethod
    def _inputs(cls, v: dict[str, str]) -> dict[str, str]:
        for name, ref in v.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise ValueError(f"입력 이름이 틀렸다: {name!r}")
            claim_id(ref)
        return v


class Counter(_Model):
    calls: list[str] = Field(default_factory=list)
    claims: list[str] = Field(default_factory=list)

    @field_validator("calls")
    @classmethod
    def _calls(cls, v: list[str]) -> list[str]:
        return _ids(v, lambda x: _id(x, CALL_ID_RE, "호출 번호"), "counter.calls")

    @field_validator("claims")
    @classmethod
    def _claims(cls, v: list[str]) -> list[str]:
        return _ids(v, claim_id, "counter.claims")


class EstimateValue(_Model):
    num: str | None = None
    low: str | None = None
    high: str | None = None
    label: str | None = None

    @field_validator("num", "low", "high")
    @classmethod
    def _dec(cls, v: str | None) -> str | None:
        return None if v is None else decimal_str(v)

    @model_validator(mode="after")
    def _range(self) -> "EstimateValue":
        if self.low is not None and self.high is not None:
            if jsonl.to_decimal(self.low) > jsonl.to_decimal(self.high):
                raise ValueError("value.low가 value.high보다 크다")
        return self

    def filled(self) -> list[str]:
        """채워진 갈래: num, range, label. 하나만 차야 한다(검사는 verify)."""
        out = []
        if self.num is not None:
            out.append("num")
        if self.low is not None or self.high is not None:
            out.append("range")
        if self.label is not None and self.label.strip():
            out.append("label")
        return out


class Scenario(_Model):
    variable: str
    branch: str


class EstimateRequest(_RequestBase):
    kind: Literal["estimate"] = "estimate"
    text: str = ""
    based_on: list[str] = Field(default_factory=list)
    premises: list[str] = Field(default_factory=list)   # 주장 번호이거나 글
    value: EstimateValue = Field(default_factory=EstimateValue)
    like: str | None = None
    target_time: str | None = None                       # 형식 검사는 verify(required_empty)
    falsifier: str = ""
    counter: Counter = Field(default_factory=Counter)
    scenario: Scenario | None = None

    @field_validator("based_on")
    @classmethod
    def _based_on(cls, v: list[str]) -> list[str]:
        return _ids(v, claim_id, "based_on")

    @field_validator("like")
    @classmethod
    def _like(cls, v: str | None) -> str | None:
        return claim_id(v)

    @field_validator("premises")
    @classmethod
    def _premises(cls, v: list[str]) -> list[str]:
        for p in v:
            if not isinstance(p, str):
                raise ValueError("premises의 항목은 주장 번호이거나 글이다")
        return v


class ProposalRequest(_RequestBase):
    kind: Literal["proposal"] = "proposal"
    text: str = ""
    based_on: list[str] = Field(default_factory=list)
    counter: Counter = Field(default_factory=Counter)
    unverified: list[str]   # 필드는 있어야 한다. 빈 목록은 받는다

    @field_validator("based_on")
    @classmethod
    def _based_on(cls, v: list[str]) -> list[str]:
        return _ids(v, claim_id, "based_on")


class PremiseNumIn(_Model):
    """수치 전제. 주지 않은 속성은 unknown이다(미정: U28). `src`는 모두 null이다."""

    value: str
    unit: str = UNKNOWN
    scale: str = UNKNOWN
    currency: str | None = UNKNOWN
    basis: str | None = UNKNOWN
    period: str = UNKNOWN

    _v_value = field_validator("value")(lambda cls, v: decimal_str(v))
    _v_unit = field_validator("unit")(lambda cls, v: _unit(v))
    _v_scale = field_validator("scale")(lambda cls, v: _scale(v))
    _v_currency = field_validator("currency")(lambda cls, v: _currency(v))
    _v_basis = field_validator("basis")(lambda cls, v: _basis(v))
    _v_period = field_validator("period")(lambda cls, v: _num_period(v))


class PremiseRequest(_RequestBase):
    """`like`를 주면 수치 속성은 코드가 그 주장에서 복사한다(속성 인자와 함께 주지 않는다)."""

    kind: Literal["premise"] = "premise"
    text: str
    num: PremiseNumIn | None = None
    about: str | None = None
    like: str | None = None

    _v_about = field_validator("about", "like")(lambda cls, v: claim_id(v))

    @model_validator(mode="after")
    def _like(self) -> "PremiseRequest":
        if self.like is not None:
            if self.num is None:
                raise ValueError("like는 수치 전제(num)에만 준다")
            given = [k for k in ("unit", "scale", "currency", "basis", "period")
                     if k in self.num.model_fields_set and getattr(self.num, k) != UNKNOWN]
            if given:
                raise ValueError(f"like와 속성({', '.join(given)})은 함께 주지 않는다")
        return self


ClaimRequest = Annotated[
    Union[FactRequest, MatchRequest, AbsenceRequest, CalcRequest, EstimateRequest, ProposalRequest, PremiseRequest],
    Field(discriminator="kind"),
]
_REQUEST = TypeAdapter(ClaimRequest)

#: 확인이 아직 없는 종류. `verify.check`는 이 종류를 받지 않는다(T09, T10).
UNVERIFIED_KINDS = frozenset({ClaimKind.MATCH, ClaimKind.ABSENCE})


def parse_request(data: Any) -> Any:
    """요청 dict 또는 모델을 요청 모델로 바꾼다. 모양이 틀리면 ValueError."""
    if isinstance(data, BaseModel):
        data = data.model_dump(mode="json", exclude_unset=True)
    if not isinstance(data, dict):
        raise ValueError("주장 요청은 객체다")
    return _REQUEST.validate_python(data)


# ---------------------------------------------------------------- 문맥


class Ctx(_Model):
    """요청을 낳은 걸음의 정보. 손으로 적은 주장은 모두 null이다.

    `bundle_label`은 실제로 보낸 묶음의 표시(실행 기록의 `step.label`)다. `mode`는 사용자 전제를 적은 때의 전송 모드다.
    """

    node_id: str | None = None
    run_id: str | None = None
    step_id: str | None = None
    call_id: str | None = None
    model: str | None = None
    prompt_hash: str | None = None
    bundle_label: str | None = None
    mode: Literal["external", "local"] | None = None

    _v_node = field_validator("node_id")(lambda cls, v: _id(v, NODE_ID_RE, "마디 번호"))
    _v_run = field_validator("run_id")(lambda cls, v: _id(v, RUN_ID_RE, "실행 번호"))
    _v_call = field_validator("call_id")(lambda cls, v: _id(v, CALL_ID_RE, "호출 번호"))

    @field_validator("step_id")
    @classmethod
    def _step(cls, v: str | None) -> str | None:
        if v is not None and not STEP_ID_RE.fullmatch(v):
            raise ValueError(f"걸음 번호 형식이 아니다: {v!r}")
        return v

    @field_validator("prompt_hash")
    @classmethod
    def _hash(cls, v: str | None) -> str | None:
        if v is not None and not PROMPT_HASH_RE.fullmatch(v):
            raise ValueError(f"프롬프트 해시는 16진수 6자리다: {v!r}")
        return v

    @field_validator("bundle_label")
    @classmethod
    def _label(cls, v: str | None) -> str | None:
        if v is not None and v not in LABELS:
            raise ValueError(f"표시는 public 또는 internal이다: {v!r}")
        return v

    @model_validator(mode="after")
    def _pairs(self) -> "Ctx":
        if self.step_id is not None:
            if self.run_id is None or not self.step_id.startswith(self.run_id + ":"):
                raise ValueError("step_id는 run_id의 걸음이어야 한다")
            if self.bundle_label is None:
                raise ValueError("걸음이 낳은 요청은 bundle_label(실행 기록의 step.label)을 가진다")
        if (self.model is None) != (self.prompt_hash is None):
            raise ValueError("model과 prompt_hash는 함께 있거나 함께 null이다")
        if self.model is not None and self.step_id is None:
            raise ValueError("모델이 관여한 요청은 step_id를 가진다")
        return self


# ---------------------------------------------------------------- 저장 모양


class _ClaimBase(_Model):
    claim_id: str
    kind: ClaimKind
    node_id: str | None
    subject: str | None
    item: str | None
    period: str | None
    published_date: str | None
    label: Literal["public", "internal"]
    assumed: StrictBool
    deps: list[str]
    supersedes: str | None
    call_id: str | None
    run_id: str | None
    step_id: str | None
    model: str | None
    prompt_hash: str | None
    at: str | None = None

    @model_validator(mode="after")
    def _ids(self) -> "_ClaimBase":
        # 저장된 줄을 다시 읽을 때도 식별자의 모양을 본다(`tele verify`가 손으로 고친 줄을 짚는다)
        if _id(self.claim_id, CLAIM_ID_RE, "주장 번호") is None:
            raise ValueError("claim_id가 없다")
        _id(self.node_id, NODE_ID_RE, "마디 번호")
        _id(self.supersedes, CLAIM_ID_RE, "대체 대상")
        for d in self.deps:
            _id(d, CLAIM_ID_RE, "deps의 주장 번호")
        _id(self.call_id, CALL_ID_RE, "도구 호출 번호")
        _id(self.run_id, RUN_ID_RE, "실행 번호")
        _id(self.step_id, STEP_ID_RE, "걸음 번호")
        if self.prompt_hash is not None and not PROMPT_HASH_RE.fullmatch(self.prompt_hash):
            raise ValueError(f"프롬프트 해시 형식이 아니다: {self.prompt_hash!r}")
        # Ctx와 같은 짝: 걸음은 실행 안에 있고, 모델이 관여한 줄은 걸음과 프롬프트 해시를 가진다
        if self.step_id is not None and (self.run_id is None or not self.step_id.startswith(self.run_id + ":")):
            raise ValueError("step_id는 run_id의 걸음이어야 한다")
        if (self.model is None) != (self.prompt_hash is None):
            raise ValueError("model과 prompt_hash는 함께 있거나 함께 null이다")
        if self.model is not None and self.step_id is None:
            raise ValueError("모델이 관여한 줄은 step_id를 가진다")
        return self


class FactClaim(_ClaimBase):
    kind: Literal["fact"]
    loc: str
    quote: str
    speaker: Speaker
    nature: Nature
    num: Num | None


class MatchClaim(_ClaimBase):
    kind: Literal["match"]
    left: str
    right: str
    decision: Decision
    criteria: list[Criterion]
    rejected_candidates: list[RejectedCandidate]


class AbsenceClaim(_ClaimBase):
    kind: Literal["absence"]
    type: AbsenceType
    calls: list[str]
    structural_basis: list[str] | None
    scope_text: str
    corpus_rev: str


class CalcResult(_Model):
    value: str
    unit: str
    scale: str
    currency: str | None
    basis: str | None
    period: str | None


class CalcTest(_Model):
    op: CalcOp
    threshold: str
    satisfied: bool
    headroom: str | None       # 기준값이 0이면 null


class CalcClaim(_ClaimBase):
    kind: Literal["calc"]
    expr: str
    inputs: dict[str, str]
    result: CalcResult
    test: CalcTest | None
    aligned: bool


class CounterFull(_Model):
    calls: list[str]
    claims: list[str]
    scope_text: str | None   # 코드가 만든다(T06의 absence.scope_text). 그 전에는 null


class EstimateClaim(_ClaimBase):
    kind: Literal["estimate"]
    text: str
    based_on: list[str]
    premises: list[str]
    value: EstimateValue
    like: str | None
    unit: str
    scale: str
    currency: str | None
    basis: str | None
    target_time: str
    falsifier: str
    counter: CounterFull
    scenario: Scenario | None


class ProposalClaim(_ClaimBase):
    kind: Literal["proposal"]
    text: str
    based_on: list[str]
    counter: CounterFull
    unverified: list[str]


class PremiseClaim(_ClaimBase):
    kind: Literal["premise"]
    text: str
    num: Num | None
    about: str | None
    like: str | None = None
    given_by: Literal["user"] = "user"


Claim = Annotated[
    Union[FactClaim, MatchClaim, AbsenceClaim, CalcClaim, EstimateClaim, ProposalClaim, PremiseClaim],
    Field(discriminator="kind"),
]
_CLAIM = TypeAdapter(Claim)


def parse_claim(data: dict[str, Any]) -> Any:
    return _CLAIM.validate_python(data)


def _first_line(e: BaseException) -> str:
    return (str(e).strip().splitlines() or [""])[0]


def split_valid(records: list[Any], model: Any, *, normalize: bool = False
                ) -> tuple[list[dict[str, Any]], list[tuple[int, Any, str]]]:
    """모양을 통과한 줄과 통과하지 못한 줄((순번, 줄, 사유))로 나눈다. `model`은 `parse_claim` 또는 `Mark`.

    `normalize`면 통과한 줄을 모델에서 다시 꺼낸 모양(빠진 필드는 기본값)으로 돌려준다. 점검은 원래 줄을 본다.
    """
    check = model if callable(model) and not isinstance(model, type) else model.model_validate
    good: list[dict[str, Any]] = []
    bad: list[tuple[int, Any, str]] = []
    for i, r in enumerate(records):
        try:
            if not isinstance(r, dict):
                raise ValueError("객체가 아니다")
            m = check(r)
        except ValueError as e:
            bad.append((i, r, _first_line(e)))
            continue
        good.append(m.model_dump(mode="json") if normalize else r)
    return good, bad


def read_claims(path: Any) -> list[dict[str, Any]]:
    """`claims.jsonl`에서 모양을 통과한 줄만 읽는다. 나머지는 경고만 내고 건너뛴다(`tele verify`가 짚는다)."""
    good, bad = split_valid(jsonl.read(path), parse_claim, normalize=True)
    for i, r, why in bad:
        warnings.warn(f"{path}: 모양이 틀린 주장 줄을 건너뛰었다({r.get('claim_id') if isinstance(r, dict) else i}: {why})",
                      stacklevel=2)
    return good


def read_marks(path: Any) -> list[dict[str, Any]]:
    """`marks.jsonl`에서 모양을 통과한 줄만 읽는다."""
    good, bad = split_valid(jsonl.read(path), Mark, normalize=True)
    for i, r, why in bad:
        warnings.warn(f"{path}: 모양이 틀린 표시 줄을 건너뛰었다({r.get('mark_id') if isinstance(r, dict) else i}: {why})",
                      stacklevel=2)
    return good


class Mark(_Model):
    mark_id: str
    target: str
    mark: MarkKind
    by: MarkBy
    reason: str | None = None
    cause: str | None = None
    link_to: str | None = None
    relation: Relation | None = None
    at: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> "Mark":
        _id(self.mark_id, MARK_ID_RE, "표시 번호")
        t = self.target
        if not (isinstance(t, str) and (CLAIM_ID_RE.fullmatch(t) or ENTITY_ID_RE.fullmatch(t) or NODE_ID_RE.fullmatch(t))):
            raise ValueError(f"표시의 대상은 주장, 개체, 마디의 번호다: {t!r}")
        _id(self.cause, CLAIM_ID_RE, "원인 주장")
        claim_marks = {MarkKind.LINK, MarkKind.ACCEPTED, MarkKind.REJECTED, MarkKind.REVIEW_NEEDED, MarkKind.REVIEWED}
        if self.mark in claim_marks and not CLAIM_ID_RE.fullmatch(t):
            raise ValueError(f"{self.mark} 표시의 대상은 주장이다: {t!r}")
        if self.mark not in claim_marks and CLAIM_ID_RE.fullmatch(t):
            raise ValueError(f"{self.mark} 표시의 대상은 개체나 마디다: {t!r}")
        if self.mark == MarkKind.LINK:
            if self.relation is None or _id(self.link_to, CLAIM_ID_RE, "연결의 상대") is None:
                raise ValueError("연결 줄에는 link_to와 relation이 있다")
        elif self.link_to is not None or self.relation is not None:
            raise ValueError("연결이 아닌 줄에는 link_to와 relation을 적지 않는다")
        return self


class Rejection(_Model):
    request: dict[str, Any]
    reason: RejectReason
    detail: str
    node_id: str | None = None
    run_id: str | None = None
    step_id: str | None = None
    model: str | None = None
    prompt_hash: str | None = None
    at: str | None = None


# ---------------------------------------------------------------- 기댄 주장


def extract_deps(kind: str, fields: dict[str, Any]) -> list[str]:
    """종류별 필드에서 기댄 주장의 번호를 뽑는다(순서를 지키고 겹친 것은 뺀다).

    사실은 빈 목록이다. 사용자 전제는 속성을 물려받은 `like`만 든다(`about`은 반박하는 대상이라 들지 않는다).
    """
    kind = ClaimKind(kind)
    if kind == ClaimKind.MATCH:
        out = [fields.get("left"), fields.get("right")]
    elif kind == ClaimKind.ABSENCE:
        out = list(fields.get("structural_basis") or [])
    elif kind == ClaimKind.CALC:
        out = list((fields.get("inputs") or {}).values())
        out.append((fields.get("test") or {}).get("threshold"))
    elif kind == ClaimKind.ESTIMATE:
        out = [*(fields.get("based_on") or []), *[p for p in fields.get("premises") or [] if is_claim_id(p)],
               *((fields.get("counter") or {}).get("claims") or []), fields.get("like")]
    elif kind == ClaimKind.PROPOSAL:
        out = [*(fields.get("based_on") or []), *((fields.get("counter") or {}).get("claims") or [])]
    elif kind == ClaimKind.PREMISE:
        out = [fields.get("like")]
    else:
        out = []
    seen: set[str] = set()
    uniq = []
    for x in out:
        if isinstance(x, str) and x and x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq


# ---------------------------------------------------------------- 수치 주장의 속성


def numeric_attrs(claim: dict[str, Any]) -> dict[str, Any] | None:
    """수치 주장의 단위, 배수, 통화, 연결 여부, 기간. 수치 주장이 아니면 None.

    수치 주장: `num`이 있는 사실과 전제, `value.num`과 `like`가 있는 추정, 계산.
    """
    kind = claim.get("kind")
    if kind in (ClaimKind.FACT, ClaimKind.PREMISE):
        num = claim.get("num")
        if not num:
            return None
        return {k: num.get(k, UNKNOWN) for k in ("unit", "scale", "currency", "basis", "period")}
    if kind == ClaimKind.ESTIMATE:
        if (claim.get("value") or {}).get("num") is None or not claim.get("like"):
            return None
        out = {k: claim.get(k, UNKNOWN) for k in ("unit", "scale", "currency", "basis")}
        out["period"] = claim.get("target_time") or UNKNOWN
        return out
    if kind == ClaimKind.CALC:
        res = claim.get("result") or {}
        return {k: res.get(k) for k in ("unit", "scale", "currency", "basis", "period")}
    return None


# ---------------------------------------------------------------- 장부 보기


@dataclass
class MarkState:
    """대상 하나의 현재 표시. 묶음마다 마지막 줄, `link`는 모두."""

    review: dict[str, Any] | None = None
    judgment: dict[str, Any] | None = None
    watch: dict[str, Any] | None = None
    links: list[dict[str, Any]] = field(default_factory=list)

    @property
    def review_needed(self) -> bool:
        return bool(self.review) and self.review.get("mark") == MarkKind.REVIEW_NEEDED

    @property
    def rejected(self) -> bool:
        return bool(self.judgment) and self.judgment.get("mark") == MarkKind.REJECTED

    @property
    def accepted(self) -> bool:
        return bool(self.judgment) and self.judgment.get("mark") == MarkKind.ACCEPTED

    @property
    def watched(self) -> bool:
        return bool(self.watch) and self.watch.get("mark") == MarkKind.WATCH

    def as_dict(self) -> dict[str, Any]:
        return {"review": self.review, "judgment": self.judgment, "watch": self.watch, "links": self.links}


def fold_marks(marks: Iterable[dict[str, Any]], target: str) -> MarkState:
    state = MarkState()
    group_of = {m: g for g, ms in MARK_GROUPS.items() for m in ms}
    for m in marks:
        kind = m.get("mark")
        if kind == MarkKind.LINK:
            if m.get("target") == target or m.get("link_to") == target:
                state.links.append(m)
            continue
        if m.get("target") != target or kind not in group_of:
            continue
        setattr(state, group_of[kind], m)
    return state


class LedgerView:
    """읽은 주장 줄과 표시 줄을 접어 본다. 파일을 읽지 않는다."""

    def __init__(self, claims: list[dict[str, Any]], marks: list[dict[str, Any]] | None = None):
        self.claims = list(claims)
        self.marks = list(marks or [])
        self._by_id: dict[str, dict[str, Any]] = {}
        self.superseded_by: dict[str, list[str]] = {}
        for c in self.claims:
            cid = c.get("claim_id")
            if isinstance(cid, str) and cid not in self._by_id:
                self._by_id[cid] = c
            old = c.get("supersedes")
            if old:
                self.superseded_by.setdefault(old, []).append(cid)

    def get(self, cid: str) -> dict[str, Any] | None:
        return self._by_id.get(cid)

    def exists(self, cid: str) -> bool:
        return cid in self._by_id

    def is_current(self, cid: str) -> bool:
        return cid in self._by_id and cid not in self.superseded_by

    def current(self) -> list[dict[str, Any]]:
        return [c for c in self.claims if self.is_current(c.get("claim_id"))]

    def marks_of(self, target: str) -> MarkState:
        return fold_marks(self.marks, target)

    def is_rejected(self, cid: str) -> bool:
        return self.marks_of(cid).rejected

    def prefix(self, index: int) -> "LedgerView":
        """`index`번째 줄을 쓰기 직전의 장부. 표시 줄은 그 줄보다 먼저 쓴 시각의 것만 남긴다.

        장부의 쓰기(주장과 표시)는 한 잠금 안에서 차례로 하고, 시각은 마이크로초까지 늘기만 한다(`jsonl.now_utc`).
        그래서 시각의 앞뒤가 쓴 순서다.
        """
        at = self.claims[index].get("at") or ""
        return LedgerView(self.claims[:index], [m for m in self.marks if (m.get("at") or "") < at])
