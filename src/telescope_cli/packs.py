"""지식 묶음 읽기(02의 "지식 묶음", 03의 A27). 없어도 루프는 같은 방식으로 돈다.

묶음은 자리(`slots`), 출처 우선순위, 부재 조건, 멈춤 기준(`bounds`)만 바꾼다. 걸음, 행동, 주장의 종류를 더하는 키는
없고, 있으면 설정 오류다. 묶음은 탐색을 좁히지 못한다(부재 조건은 엄격하게만, 멈춤 기준은 넓히는 쪽으로만).
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from . import labels
from .agenda.schema import NodeKind
from .notes.store import EntityType
from .workspace import Absence, Bounds, Workspace

TOPICS = ("figure", "event", "contract", "regulation", "plan")
PRIORITY_ATTRS = ("assurance", "primary", "published_date", "author_role")
#: 묶음의 `bounds`가 바꿀 수 있는 방향(02의 표). `lower`는 낮추기만, `raise`는 높이기만 받는다.
BOUNDS_LOWER = ("pct", "pm_ratio", "ct_ratio", "round_theta")
BOUNDS_RAISE = ("max_rounds", "max_unknown_hops", "forward_quarters", "independent_sources", "measure_steps")


class PackError(ValueError):
    """묶음 파일이 틀렸다(설정 오류)."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Slot(_Strict):
    id: str
    applies_to: EntityType
    kind: NodeKind
    question: str
    attrs: list[str] = Field(default_factory=list)
    relation_types: list[str] = Field(default_factory=list)
    section_hints: list[str] = Field(default_factory=list)
    min_count: int = Field(default=0, ge=0)

    @field_validator("question")
    @classmethod
    def _q(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("자리의 질문이 비었다")
        return v.strip()


class PackAbsence(_Strict):
    min_queries: int | None = Field(default=None, ge=1)
    min_read_hits: int | None = Field(default=None, ge=1)


class Pack(_Strict):
    name: str
    version: int = 1
    label: Literal["public", "internal"]           # 필수. 기본값이 없다(# 미정: U47)
    slots: list[Slot] = Field(default_factory=list)
    source_priority: dict[str, list[str]] = Field(default_factory=dict)
    relation_types: list[str] = Field(default_factory=list)
    absence: PackAbsence | None = None
    bounds: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_priority")
    @classmethod
    def _prio(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        for topic, order in v.items():
            if topic not in TOPICS:
                raise ValueError(f"모르는 주제다: {topic}. 주제: {', '.join(TOPICS)}")
            bad = [a for a in order if a not in PRIORITY_ATTRS]
            if bad:
                raise ValueError(f"출처 속성이 아니다: {bad}")
        return v

    @field_validator("bounds")
    @classmethod
    def _bounds(cls, v: dict[str, Any]) -> dict[str, Any]:
        bad = sorted(set(v) - set(BOUNDS_LOWER) - set(BOUNDS_RAISE) - {"vocab"} - set(Bounds.model_fields)
                     - {"independent_sources"})
        if bad:
            raise ValueError(f"bounds에 모르는 키가 있다: {bad}")
        return v


@dataclass
class Packs:
    items: list[Pack] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.items)

    @property
    def relation_types(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(t for p in self.items for t in p.relation_types))


def parse_pack(data: Any, source: str = "묶음") -> Pack:
    if not isinstance(data, dict):
        raise PackError(f"{source}: 묶음은 YAML 객체다")
    if "label" not in data:
        raise PackError(f"{source}: label(public|internal)이 없다. 묶음에 적은 글의 표시를 적는다")
    try:
        return Pack.model_validate(data)
    except ValidationError as e:
        err = e.errors()[0]
        raise PackError(f"{source}: {'.'.join(str(x) for x in err.get('loc', ()))} {err.get('msg')}") from None


def read_pack(path: Path) -> Pack:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise PackError(f"{path}: 읽지 못했다: {e}") from None
    return parse_pack(data, str(path))


def load_packs(ws: Workspace) -> Packs:
    """`tele.toml`의 `packs`에 적힌 이름을 읽어 검사한다. 목록이 비면 빈 묶음. 틀린 묶음은 `PackError`."""
    names = ws.settings.packs
    out = Packs()
    for name in names:
        path = ws.pack_file(name)
        if not path.exists():
            raise PackError(f"묶음 파일이 없다: packs/{name}.yaml")
        out.items.append(read_pack(path))
    return out


def try_load(ws: Workspace) -> Packs:
    """루프가 쓰는 읽기. 묶음이 틀리면 묶음 없이 돌고 경고를 남긴다(묶음은 선택 자료다)."""
    try:
        return load_packs(ws)
    except PackError as e:
        return Packs(warnings=[str(e)])


# ---------------------------------------------------------------- 자리


@dataclass(frozen=True)
class SlotItem:
    pack: str
    slot: Slot
    label: str


def slots_for(packs: Packs, entity_type: str | None) -> list[SlotItem]:
    """그 개체 종류에 맞는 자리. `entity_type`이 None이면 모든 자리다."""
    out = []
    for p in packs.items:
        for s in p.slots:
            if entity_type is None or s.applies_to == entity_type:
                out.append(SlotItem(p.name, s, p.label))
    return out


def slot_attrs(packs: Packs, entity_type: str | None) -> list[tuple[str, str]]:
    """`relate`에 넣을 속성 이름과 그 묶음의 표시(이름이 겹치면 표시를 합친다)."""
    seen: dict[str, str] = {}
    for si in slots_for(packs, entity_type):
        for a in si.slot.attrs:
            seen[a] = labels.merge([seen.get(a, si.label), si.label]) if a in seen else si.label
    return list(seen.items())


def slot_of(packs: Packs, question: str | None) -> SlotItem | None:
    """질문 글이 자리의 질문과 같은 자리."""
    q = (question or "").strip()
    for si in slots_for(packs, None):
        if si.slot.question == q:
            return si
    return None


def hints_for(packs: Packs, node: Any) -> tuple[list[str], str]:
    """마디에 맞는 자리의 `section_hints`와 그 표시(`absence.baseline_queries`의 `hints`)."""
    si = slot_of(packs, getattr(node, "question", None))
    if si is None:
        return [], labels.PUBLIC
    return list(si.slot.section_hints), si.label


def close_extra(packs: Packs, node: Any) -> int:
    """자리의 `min_count`를 닫는 조건에 더한다(0 이상. 조건을 느슨하게 만들지 못한다)."""
    si = slot_of(packs, getattr(node, "question", None))
    return si.slot.min_count if si is not None else 0


def absence_conditions(ws: Workspace, packs: Packs) -> tuple[Absence, list[str]]:
    """`[absence]`와 묶음 값 가운데 큰 쪽. 묶음 값이 더 작으면 무시하고 경고."""
    base = ws.settings.absence
    mq, mr = base.min_queries, base.min_read_hits
    warns: list[str] = []
    for p in packs.items:
        if p.absence is None:
            continue
        for key, cur in (("min_queries", mq), ("min_read_hits", mr)):
            v = getattr(p.absence, key)
            if v is None:
                continue
            if v < cur:
                warns.append(f"묶음 {p.name}의 absence.{key}={v}는 [absence]보다 느슨해 무시했다")
                continue
            if key == "min_queries":
                mq = v
            else:
                mr = v
    for w in warns:
        warnings.warn(w, stacklevel=2)
    return Absence(min_queries=mq, min_read_hits=mr), warns


# ---------------------------------------------------------------- 출처 우선순위


def topic_of(claim: dict[str, Any]) -> str:
    """주장의 주제. 코드가 `nature`와 `speaker`에서 정한다.  # 미정: U31"""
    if claim.get("speaker") == "regulator":
        return "regulation"
    nature = claim.get("nature")
    if nature == "term":
        return "contract"
    if nature in ("plan", "outlook"):
        return "plan"
    if nature == "report":
        return "event"
    return "figure"


def priority_order(packs: Packs, topic: str) -> list[str]:
    """`source_priority`의 순서. 묶음이 없거나 그 주제가 없으면 발행일 순이다."""
    for p in packs.items:
        if topic in p.source_priority:
            return list(p.source_priority[topic])
    return ["published_date"]


# ---------------------------------------------------------------- 멈춤 기준(bounds)


def _dec(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def bounds_overrides(ws: Workspace, packs: Packs) -> tuple[dict[str, Any], list[str], dict[str, list[str]]]:
    """(받은 값, 경고, 더할 동의어). 넓히는 쪽의 값만 받는다: `BOUNDS_LOWER`는 낮춤, `BOUNDS_RAISE`는 높임.
    반대 방향의 값과 바꿀 수 없는 키는 무시하고 경고한다."""
    cur = ws.settings.bounds
    suff = ws.settings.sufficiency
    got: dict[str, Any] = {}
    warns: list[str] = []
    vocab: dict[str, list[str]] = {}
    for p in packs.items:
        for key, v in (p.bounds or {}).items():
            if key == "vocab":
                if isinstance(v, dict):
                    for acct, words in v.items():
                        vocab.setdefault(str(acct), []).extend(str(w) for w in (words or []))
                continue
            if key == "pct" and isinstance(v, dict):
                base = dict(got.get("pct") or cur.pct)
                for acct, x in v.items():
                    nv, ov = _dec(x), _dec(base.get(acct))
                    if nv is not None and ov is not None and nv < ov:
                        base[acct] = str(nv)
                    else:
                        warns.append(f"묶음 {p.name}의 bounds.pct.{acct}는 낮추는 값만 받는다")
                got["pct"] = base
                continue
            if key in BOUNDS_LOWER:
                nv, ov = _dec(v), _dec(got.get(key, getattr(cur, key)))
                if nv is not None and ov is not None and nv < ov:
                    got[key] = str(nv)
                else:
                    warns.append(f"묶음 {p.name}의 bounds.{key}={v}는 탐색을 좁혀 무시했다")
            elif key in BOUNDS_RAISE:
                old = suff.independent_sources if key == "independent_sources" else getattr(cur, key)
                old = got.get(key, old)
                if isinstance(v, int) and v > old:
                    got[key] = v
                else:
                    warns.append(f"묶음 {p.name}의 bounds.{key}={v}는 탐색을 좁혀 무시했다")
            else:
                warns.append(f"묶음 {p.name}의 bounds.{key}는 묶음이 바꿀 수 없다")
    for w in warns:
        warnings.warn(w, stacklevel=2)
    return got, warns, vocab


def effective_bounds(ws: Workspace, packs: Packs | None = None) -> tuple[Bounds, dict[str, str]]:
    """묶음을 반영한 `[bounds]`와 값마다의 출처(`pack`이면 묶음이 넓힌 값)."""
    packs = packs if packs is not None else try_load(ws)
    b = ws.settings.bounds
    if not packs:
        return b, {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        got, _, _ = bounds_overrides(ws, packs)
    upd = {k: v for k, v in got.items() if k in Bounds.model_fields}
    return b.model_copy(update=upd), {k: "pack" for k in got}


def pack_vocab(packs: Packs) -> dict[str, list[str]]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out: dict[str, list[str]] = {}
        for p in packs.items:
            v = (p.bounds or {}).get("vocab")
            if isinstance(v, dict):
                for acct, words in v.items():
                    out.setdefault(str(acct), []).extend(str(w) for w in (words or []))
        return out


__all__ = [
    "BOUNDS_LOWER", "BOUNDS_RAISE", "Pack", "PackError", "Packs", "Slot", "SlotItem", "absence_conditions",
    "bounds_overrides", "close_extra", "effective_bounds", "hints_for", "load_packs", "pack_vocab", "parse_pack",
    "priority_order", "read_pack", "slot_attrs", "slot_of", "slots_for", "topic_of", "try_load",
]
