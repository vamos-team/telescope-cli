"""아젠다 마디의 모양(02의 "아젠다"). 파일을 읽거나 쓰지 않는다."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from ..labels import LABELS
from ..ledger.schema import (
    CLAIM_ID_RE,
    ENTITY_ID_RE,
    NODE_ID_RE,
    RUN_ID_RE,
    _id,
    decimal_str,
    period_bounds,
    period_str,
)

SLOT = "{대상}"


class NodeKind(StrEnum):
    LOCATE = "locate"
    VALUE = "value"
    MATCH = "match"
    CRITERION = "criterion"
    COMPARE = "compare"
    ESTIMATE = "estimate"
    OPTIONS = "options"


class Status(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    NOT_FOUND = "not_found"
    HOLD = "hold"
    LIMIT = "limit"


class Origin(StrEnum):
    USER = "user"
    MODEL = "model"
    PACK = "pack"
    CODE = "code"


class TriggerType(StrEnum):
    QUESTION = "question"
    EVENT = "event"
    ENTITY = "entity"
    DOCUMENT = "document"


#: 02의 `status_reason` 표. `open`은 사유가 없다.
REASONS: dict[str, frozenset[str]] = {
    Status.OPEN: frozenset(),
    Status.ANSWERED: frozenset({"claims"}),
    Status.NOT_FOUND: frozenset({"absence"}),
    Status.HOLD: frozenset({"user_hold", "user_drop", "pending", "ask_user", "needs_info"}),
    Status.LIMIT: frozenset({"node_steps", "no_new_claims", "step_failures", "no_options", "blocked_label",
                             # 멈춤 기준(02의 status_reason). T07에서는 생기지 않고 읽기만 한다
                             "saturated", "below_trivial", "faded_out", "ratio_unknown", "unmeasured", "no_signal",
                             "budget_share", "material_unresolved"}),
}

#: 사용자가 손으로 둔 보류. `reopen`이 함께 연다.
USER_HOLD_REASONS = frozenset({"user_hold", "user_drop"})
#: 추가 정보 필요(03의 D22). 자식이 모두 보류나 한도라 근거가 없는 마디. 코드만 매기고 코드만 푼다.
NEEDS_INFO = "needs_info"


def check_status(status: str, reason: str | None) -> tuple[str, str | None]:
    """`status`와 `status_reason`의 짝을 확인한다. 틀리면 ValueError."""
    st = Status(status)
    allowed = REASONS[st]
    if st == Status.OPEN:
        if reason is not None:
            raise ValueError(f"open 마디의 status_reason은 null이다: {reason!r}")
    elif reason not in allowed:
        raise ValueError(f"{st.value} 마디의 status_reason은 {', '.join(sorted(allowed))} 가운데 하나다: {reason!r}")
    return st.value, reason


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


def _entity(v: str) -> str:
    if not isinstance(v, str) or not ENTITY_ID_RE.fullmatch(v) or v == "e000000":
        raise ValueError(f"개체 번호 형식이 아니다: {v!r}")
    return v


class SetTarget(_Model):
    name: str
    members: list[str]

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("집합의 이름이 비었다")
        return v

    @field_validator("members")
    @classmethod
    def _members(cls, v: list[str]) -> list[str]:
        for m in v:
            _entity(m)
        if not v:
            raise ValueError("집합의 대상이 하나도 없다")
        if len(set(v)) != len(v):
            raise ValueError("집합에 같은 개체가 두 번 있다")
        return v


class Target(_Model):
    entities: list[str] = Field(default_factory=list)
    set: SetTarget | None = None

    @model_validator(mode="after")
    def _one(self) -> "Target":
        for e in self.entities:
            _entity(e)
        if len(self.entities) > 1:
            raise ValueError("마디의 대상 개체는 하나다. 여럿이면 집합(set)으로 둔다")
        if self.entities and self.set is not None:
            raise ValueError("대상은 개체 하나이거나 집합이다. 둘 다 둘 수 없다")
        return self

    @property
    def entity(self) -> str | None:
        return self.entities[0] if self.entities else None


class Scope(_Model):
    sources: list[str] = Field(default_factory=list)
    period_from: str | None = None
    period_to: str | None = None

    @model_validator(mode="after")
    def _periods(self) -> "Scope":
        for p in (self.period_from, self.period_to):
            if p is not None:
                period_str(p)
        if self.period_from and self.period_to:
            if period_bounds(self.period_to)[1] < period_bounds(self.period_from)[0]:
                raise ValueError(f"범위의 끝({self.period_to})이 시작({self.period_from})보다 앞이다")
        for s in self.sources:
            if not isinstance(s, str) or not s.strip():
                raise ValueError(f"출처 이름이 비었다: {s!r}")
        return self


class Size(_Model):
    claim_id: str
    ratio: str

    @field_validator("claim_id")
    @classmethod
    def _cid(cls, v: str) -> str:
        return _id(v, CLAIM_ID_RE, "크기 주장")

    @field_validator("ratio")
    @classmethod
    def _ratio(cls, v: Any) -> str:
        return decimal_str(v)


class Counters(_Model):
    steps: StrictInt = Field(default=0, ge=0)
    idle: StrictInt = Field(default=0, ge=0)
    failures: StrictInt = Field(default=0, ge=0)


class Trigger(_Model):
    type: TriggerType
    text: str | None = None
    doc_id: str | None = None


class Template(_Model):
    kind: NodeKind
    question: str

    @field_validator("question")
    @classmethod
    def _slot(cls, v: str) -> str:
        if SLOT not in v:
            raise ValueError(f"틀의 질문에는 대상 자리 {SLOT}가 있다: {v!r}")
        return v


class Node(_Model):
    node_id: str
    parent: str | None
    root: str
    kind: NodeKind
    question: str
    target: Target = Field(default_factory=Target)
    status: Status = Status.OPEN
    status_reason: str | None = None
    closed_by: list[str] = Field(default_factory=list)
    stamped_from: str | None = None
    stamp_slot: StrictInt | None = None
    templates: list[Template] | None = None
    origin: Origin
    basis_claims: list[str] = Field(default_factory=list)
    attached: list[str] = Field(default_factory=list)  # 다른 마디에 이미 적힌 같은 위치의 사실(다시 적지 않고 이 마디에 센다)
    approved: bool
    scope: Scope = Field(default_factory=Scope)
    size: Size | None = None
    order: StrictInt = Field(ge=1)
    depth: StrictInt = Field(ge=0)
    label: str
    counters: Counters = Field(default_factory=Counters)
    round: StrictInt = Field(default=0, ge=0)        # 01의 "라운드". 이전 줄에 없으면 0
    bound: dict[str, Any] | None = None              # 멈춤 기준의 마디 측정값(T09, T12가 채운다)
    trigger: Trigger | None = None
    run_id: str | None = None
    at: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> "Node":
        for v, what in ((self.node_id, "마디 번호"), (self.root, "뿌리 마디"), (self.parent, "부모 마디"),
                        (self.stamped_from, "집합 마디")):
            _id(v, NODE_ID_RE, what)
        _id(self.run_id, RUN_ID_RE, "실행 번호")
        for c in (*self.closed_by, *self.basis_claims, *self.attached):
            _id(c, CLAIM_ID_RE, "주장 번호")
        if not self.question.strip():
            raise ValueError("마디의 질문이 비었다")
        if self.label not in LABELS:
            raise ValueError(f"표시는 public 또는 internal이다: {self.label!r}")
        check_status(self.status, self.status_reason)
        if self.status == Status.OPEN and self.closed_by:
            raise ValueError("열린 마디는 closed_by가 비어 있다")
        if self.parent is None:
            if self.root != self.node_id or self.depth != 0:
                raise ValueError("뿌리 마디는 root가 자기 번호이고 depth가 0이다")
        else:
            if self.depth == 0 or self.parent == self.node_id:
                raise ValueError("뿌리가 아닌 마디는 depth가 1 이상이고 부모가 자기가 아니다")
            if self.trigger is not None:
                raise ValueError("뿌리 마디만 trigger를 가진다")
        if (self.stamped_from is None) != (self.stamp_slot is None):
            raise ValueError("stamped_from과 stamp_slot은 함께 있거나 함께 null이다")
        if self.stamp_slot is not None and self.stamp_slot < 1:
            raise ValueError("stamp_slot은 1부터다")
        if self.templates is not None and self.target.set is None:
            raise ValueError("templates는 대상이 집합인 마디만 가진다")
        return self

    def to_record(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def parse_node(data: dict[str, Any]) -> Node:
    return Node.model_validate(data)


__all__ = [
    "Counters", "Node", "NodeKind", "Origin", "REASONS", "SLOT", "Scope", "SetTarget", "Size", "Status",
    "Target", "Template", "Trigger", "TriggerType", "NEEDS_INFO", "USER_HOLD_REASONS", "check_status", "parse_node",
]
