"""개체와 별칭의 저장(02의 "관계 노트"). 관계(`relations.jsonl`)는 T12다.

개체 줄은 추가만 한다. 개체를 고칠 때는 같은 `entity_id`로 새 줄을 쓰고 마지막 줄이 현재다(03의 D21).
마디와 주장이 개체 번호를 가리키므로 번호를 바꾸지 않는다. 별칭은 `aliases.json` 하나를 임시 파일에 쓴 뒤 이름을 바꿔 넣는다.
개체 번호를 새로 만드는 길은 `notes.resolve.ensure` 하나다(이 모듈의 `add_entity`는 그 안에서만 부른다).
"""

from __future__ import annotations

import json
import os
import tempfile
import warnings
from contextlib import contextmanager
from enum import StrEnum
from typing import Any, Iterator

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .. import jsonl, labels
from ..ledger.schema import CALL_ID_RE, CLAIM_ID_RE, ENTITY_ID_RE, RUN_ID_RE, _id
from ..workspace import Workspace


class EntityType(StrEnum):
    COMPANY = "company"
    BUSINESS = "business"
    ORG = "org"
    PERSON = "person"
    MARKET = "market"
    OTHER = "other"


class CandidateStatus(StrEnum):
    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class CodeCandidate(BaseModel):
    """식별자 찾기(01)가 낸 후보 하나. `call_id`는 그 후보를 낸 `calls.jsonl`의 줄이다."""

    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    key: str
    value: str
    name: str | None = None
    call_id: str | None = None
    status: CandidateStatus = CandidateStatus.CANDIDATE

    @model_validator(mode="after")
    def _shape(self) -> "CodeCandidate":
        if not self.key.strip() or not self.value.strip():
            raise ValueError(f"식별자 후보는 비지 않은 이름과 값이다: {self.key!r}={self.value!r}")
        _id(self.call_id, CALL_ID_RE, "조회 번호")
        return self


#: `update_entity`로 고칠 수 있는 필드(02). 이름, 종류, 표시는 바꾸지 않는다.
EDITABLE = frozenset({"codes", "code_labels", "code_candidates", "attrs", "first_claim"})


class Entity(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    entity_id: str
    type: EntityType
    name: str
    codes: dict[str, str] = Field(default_factory=dict)
    code_labels: dict[str, str] = Field(default_factory=dict)
    code_candidates: list[CodeCandidate] = Field(default_factory=list)
    attrs: dict[str, Any] = Field(default_factory=dict)
    label: str
    first_claim: str | None = None
    run_id: str | None = None
    at: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> "Entity":
        _id(self.entity_id, ENTITY_ID_RE, "개체 번호")
        _id(self.first_claim, CLAIM_ID_RE, "첫 주장")
        _id(self.run_id, RUN_ID_RE, "실행 번호")
        if not self.name.strip():
            raise ValueError("개체 이름이 비었다")
        labels.check(self.label)
        for k, v in self.codes.items():
            if not k.strip() or not isinstance(v, str) or not v.strip():
                raise ValueError(f"외부 식별자는 비지 않은 이름과 값이다: {k!r}={v!r}")
        for k, v in self.code_labels.items():
            if k not in self.codes:
                raise ValueError(f"code_labels의 키 {k!r}가 codes에 없다")
            labels.check(v)
        seen = set()
        for c in self.code_candidates:
            if (c.key, c.value) in seen:
                raise ValueError(f"같은 식별자 후보가 두 번 있다: {c.key}={c.value}")
            seen.add((c.key, c.value))
            if c.status == CandidateStatus.CONFIRMED and self.codes.get(c.key) != c.value:
                raise ValueError(f"확정된 후보 {c.key}={c.value}가 codes와 다르다")
        return self


@contextmanager
def notes_lock(ws: Workspace) -> Iterator[None]:
    """개체 번호 발급과 별칭 파일 쓰기를 하나씩 한다. `resolve.ensure`의 찾기와 만들기도 이 안에서 한다."""
    with jsonl.dir_lock(ws.notes_dir / ".notes.lock"):
        yield


def add_entity(
    ws: Workspace,
    *,
    type: str,  # noqa: A002 - 02의 필드 이름
    name: str,
    codes: dict[str, str] | None = None,
    label: str,
    first_claim: str | None = None,
    run_id: str | None = None,
) -> str:
    """개체 줄 하나를 추가하고 번호를 돌려준다. 같은 이름이 있는지는 보지 않는다(`resolve.ensure`가 본다)."""
    if label is None:
        raise ValueError("개체의 표시(label)가 없다")
    rec = Entity(entity_id="e000001", type=type, name=name.strip(), codes=dict(codes or {}), label=label,
                 first_claim=first_claim, run_id=run_id).model_dump(mode="json", exclude={"entity_id", "at"})
    with notes_lock(ws):
        return jsonl.append_new(ws.entities_file, "entity_id", "entity", rec)


def _valid(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in records:
        try:
            out.append(Entity.model_validate(r).model_dump(mode="json"))
        except ValueError:
            continue
    return out


def all_entities(ws: Workspace) -> list[dict[str, Any]]:
    """모든 개체 줄(고치기 전의 줄 포함). 모양이 틀린 줄은 건너뛴다."""
    return _valid(jsonl.read(ws.entities_file))


def current_entities(ws: Workspace) -> list[dict[str, Any]]:
    """개체마다 같은 `entity_id`의 마지막 줄. 번호 순."""
    return sorted(jsonl.fold_last(all_entities(ws), "entity_id").values(), key=lambda e: e["entity_id"])


def get_entity(ws: Workspace, entity_id: str) -> dict[str, Any] | None:
    """현재 판의 개체(같은 번호의 마지막 줄). 없으면 None."""
    found = None
    for r in all_entities(ws):
        if r["entity_id"] == entity_id:
            found = r
    return found


def code_label(entity: dict[str, Any], key: str) -> str:
    """식별자 하나의 표시. `code_labels`에 없는 키는 개체의 표시로 본다(02)."""
    return (entity.get("code_labels") or {}).get(key) or entity["label"]


def update_entity(ws: Workspace, entity_id: str, *, run_id: str | None = None, **changes: Any) -> dict[str, Any]:
    """바뀐 값을 넣은 개체 전체를 같은 번호의 새 줄로 추가하고 새 줄을 돌려준다.

    고칠 수 있는 필드는 `EDITABLE`뿐이다. 이름, 종류, 표시나 모르는 필드를 바꾸려 하면 ValueError다.
    """
    bad = sorted(set(changes) - EDITABLE)
    if bad:
        raise ValueError(f"개체에서 고칠 수 없는 필드다: {', '.join(bad)}")
    with notes_lock(ws):
        cur = get_entity(ws, entity_id)
        if cur is None:
            raise ValueError(f"없는 개체다: {entity_id}")
        return _write_update(ws, cur, changes, run_id)


def _write_update(ws: Workspace, cur: dict[str, Any], changes: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    rec = {k: v for k, v in cur.items() if k != "at"}
    rec.update(changes)
    if run_id is not None:
        rec["run_id"] = run_id
    rec = Entity.model_validate(rec).model_dump(mode="json", exclude={"at"})
    return jsonl.append(ws.entities_file, rec)


def add_code(ws: Workspace, entity_id: str, key: str, value: str, label: str | None, *,
             run_id: str | None = None) -> dict[str, Any]:
    """확정된 외부 식별자 하나를 같은 번호로 더한다. 같은 키의 다른 후보는 `rejected`가 된다.

    `label`은 그 값을 준 쪽의 표시다(`code_labels`). 같은 키에 다른 값이 이미 있거나, 같은 식별자가
    다른 개체에 확정되어 있으면 ValueError다. 같은 값을 다시 더하면 표시만 합친다.
    """
    if label is None:
        raise ValueError("식별자의 표시(label)가 없다. 식별자를 준 쪽의 표시를 적는다")
    labels.check(label)
    key = key.strip() if isinstance(key, str) else key
    value = value.strip() if isinstance(value, str) else value
    if not key or not value or not isinstance(key, str) or not isinstance(value, str):
        raise ValueError(f"식별자는 비지 않은 이름과 값이다: {key!r}={value!r}")
    with notes_lock(ws):
        cur = get_entity(ws, entity_id)
        if cur is None:
            raise ValueError(f"없는 개체다: {entity_id}")
        old = cur["codes"].get(key)
        if old is not None and old != value:
            raise ValueError(f"{entity_id}의 {key}는 이미 {old}다")
        for e in current_entities(ws):
            if e["entity_id"] != entity_id and e["codes"].get(key) == value:
                raise ValueError(f"{key}={value}는 이미 {e['entity_id']}의 식별자다")
        codes = {**cur["codes"], key: value}
        code_labels = {**cur.get("code_labels", {}), key: labels.merge([label, code_label(cur, key)]) if old else label}
        cands = []
        for c in cur.get("code_candidates", []):
            if c["key"] == key:
                c = {**c, "status": CandidateStatus.CONFIRMED.value if c["value"] == value
                     else CandidateStatus.REJECTED.value}
            cands.append(c)
        return _write_update(ws, cur, {"codes": codes, "code_labels": code_labels, "code_candidates": cands}, run_id)


# ---------------------------------------------------------------- 별칭


def _raw_aliases(ws: Workspace) -> dict[str, Any]:
    path = ws.aliases_file
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: 별칭 파일은 객체다")
    return data


def load_aliases(ws: Workspace) -> dict[str, dict[str, str]]:
    """모양이 맞는 별칭만. 틀린 것은 경고하고 건너뛴다(파일에서는 지우지 않는다)."""
    path = ws.aliases_file
    data = _raw_aliases(ws)
    out: dict[str, dict[str, str]] = {}
    for alias, v in data.items():
        if (isinstance(v, dict) and isinstance(v.get("entity_id"), str) and ENTITY_ID_RE.fullmatch(v["entity_id"])
                and v.get("label") in (labels.PUBLIC, labels.INTERNAL)):
            out[alias] = v
        else:
            # 모양이 틀린 줄은 풀이에 쓰지 않는다. 표시를 모르는 별칭을 public으로 짐작하지 않는다
            warnings.warn(f"{path}: 모양이 틀린 별칭을 건너뛰었다({alias!r})", stacklevel=2)
    return out


def _write_aliases(ws: Workspace, data: dict[str, dict[str, str]]) -> None:
    ws.notes_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ws.notes_dir, prefix=".aliases.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ws.aliases_file)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def set_alias(ws: Workspace, alias: str, entity_id: str, label: str | None) -> dict[str, str]:
    """별칭 하나를 적는다. 표시가 없거나, 개체가 없거나, 이미 다른 개체를 가리키는 별칭이면 ValueError.

    같은 개체에 같은 별칭을 다시 적으면 표시를 합친다. 한번 `internal`인 별칭은 계속 `internal`이다(03의 U44).
    """
    if label is None:
        raise ValueError("별칭의 표시(label)가 없다. 별칭을 준 쪽의 표시를 적는다")
    labels.check(label)
    alias = alias.strip() if isinstance(alias, str) else alias
    if not alias:
        raise ValueError("별칭이 비었다")
    with notes_lock(ws):
        if get_entity(ws, entity_id) is None:
            raise ValueError(f"없는 개체다: {entity_id}")
        data = _raw_aliases(ws)                  # 모양이 틀린 다른 별칭도 그대로 다시 쓴다
        old = load_aliases(ws).get(alias)
        if old is None and alias in data:
            raise ValueError(f"별칭 {alias!r}의 줄이 모양이 틀렸다. aliases.json을 먼저 고친다")
        if old is not None and old.get("entity_id") != entity_id:
            raise ValueError(f"별칭 {alias!r}는 이미 {old.get('entity_id')}를 가리킨다")
        merged = labels.merge([label, old["label"]]) if old else label
        data[alias] = {"entity_id": entity_id, "label": merged}
        _write_aliases(ws, data)
        return data[alias]


def aliases_of(ws: Workspace, entity_id: str) -> list[tuple[str, str]]:
    """그 개체의 별칭과 별칭마다의 표시. 별칭 이름 순."""
    return sorted((a, v["label"]) for a, v in load_aliases(ws).items() if v.get("entity_id") == entity_id)


__all__ = [
    "EDITABLE", "CandidateStatus", "CodeCandidate", "Entity", "EntityType", "add_code", "add_entity", "aliases_of",
    "all_entities", "code_label", "current_entities", "get_entity", "load_aliases", "notes_lock", "set_alias",
    "update_entity",
]
