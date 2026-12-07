"""이름 → 개체. 규칙만 쓴다. 모델을 부르지 않고, 이름이 비슷하다는 이유로 합치지 않는다."""

from __future__ import annotations

import re
import unicodedata

from ..workspace import Workspace
from . import store

# 법인 표기. NFKC를 거치면 ㈜는 (주)가 된다.
_KO_CORP = re.compile(r"\((?:주|유|사|재)\)|주식회사|유한회사|유한책임회사|합자회사|합명회사|사단법인|재단법인")
# 영문 법인 표기는 이름 끝에서, 앞에 공백이나 쉼표가 있을 때만 뗀다("Costco"의 co는 떼지 않는다).
_EN_CORP = re.compile(
    r"[\s,]+(?:co\.?\s*,?\s*ltd\.?|inc\.?|corp\.?|corporation|llc|l\.l\.c\.|ltd\.?|limited|plc|co\.?|company)$"
)


def normalize_name(name: str) -> str:
    """전각 → 반각(NFKC), 영문 소문자, 법인 표기 제거, 공백 제거."""
    text = unicodedata.normalize("NFKC", name or "").lower().strip()
    text = _KO_CORP.sub(" ", text)
    while True:
        cut = _EN_CORP.sub("", text.rstrip())
        if cut == text.rstrip():
            break
        text = cut
    return re.sub(r"\s+", "", text)


def resolve(ws: Workspace, name: str | None, type: str | None = None,  # noqa: A002 - 02의 필드 이름
            codes: dict[str, str] | None = None) -> str | None:
    """① 키와 관계없이 외부 식별자 값이 같은 개체 ② 별칭 ③ 정규화한 이름이 같은 개체 ④ 없으면 None.

    같은 단계에서 여럿이 걸리면 번호가 앞선 개체다.
    """
    return _resolve(ws, name, type, codes)[0]


def _resolve(ws: Workspace, name: str | None, type: str | None,  # noqa: A002
             codes: dict[str, str] | None) -> tuple[str | None, str | None]:
    """(개체 번호, 찾은 단계 `code`|`alias`|`name`). 못 찾으면 (None, None)."""
    entities = store.current_entities(ws)
    values = {v for v in (codes or {}).values() if isinstance(v, str) and v.strip()}
    if values:
        for e in entities:
            if values & set(e.get("codes", {}).values()):
                return e["entity_id"], "code"
    if not name or not name.strip():
        return None, None
    aliases = store.load_aliases(ws)
    hit = aliases.get(name.strip())
    if hit is None:
        key = normalize_name(name)
        for alias in sorted(aliases):
            if key and normalize_name(alias) == key:
                hit = aliases[alias]
                break
    if hit is not None:
        ent = store.get_entity(ws, hit["entity_id"])
        if ent is not None:
            return ent["entity_id"], "alias"
    key = normalize_name(name)
    if not key:
        return None, None
    for e in entities:
        if normalize_name(e["name"]) == key and (type is None or e["type"] == type):
            return e["entity_id"], "name"
    return None, None


def check_name(name: str | None, codes: dict[str, str] | None = None) -> None:
    """새 개체 줄의 이름으로 쓸 수 있는지 본다. 파일을 쓰기 전에 부르는 쪽이 미리 부를 수 있다.

    법인 표기만 있는 이름은 정규화하면 비어 규칙으로 다시 풀 수 없다. 부를 때마다 개체가 늘지 않게 받지 않는다.
    외부 식별자가 있으면 식별자로 풀리므로 받는다.
    """
    has_code = any(isinstance(v, str) and v.strip() for v in (codes or {}).values())
    if not normalize_name(name or "") and not has_code:
        raise ValueError(f"개체 이름이 비었다(법인 표기를 빼면 남는 글자가 없다): {name!r}")


def ensure(ws: Workspace, name: str, type: str, codes: dict[str, str] | None,  # noqa: A002
           label: str, *, run_id: str | None = None) -> str:
    """풀리면 그 개체, 아니면 새 개체 줄. 개체 번호를 만드는 길은 이 함수 하나다.

    식별자와 함께 별칭이나 이름으로 기존 개체를 찾았으면(03의 D21): 그 개체에 없는 키는 같은 번호로 더하고
    (`code_labels`는 `label`), 같은 키에 다른 값이 있으면 이름만 같은 다른 대상으로 보고 새 개체를 만든다.
    """
    check_name(name, codes)
    given = {k.strip(): v.strip() for k, v in (codes or {}).items()
             if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()}
    with store.notes_lock(ws):
        found, how = _resolve(ws, name, type, given)
        if found is None:
            return store.add_entity(ws, type=type, name=name, codes=given or None, label=label, run_id=run_id)
        if how == "code" or not given:
            return found
        cur = store.get_entity(ws, found)
        if any(k in cur["codes"] and cur["codes"][k] != v for k, v in given.items()):
            return store.add_entity(ws, type=type, name=name, codes=given, label=label, run_id=run_id)
        for k, v in given.items():
            if k not in cur["codes"]:
                store.add_code(ws, found, k, v, label, run_id=run_id)
        return found


# ---------------------------------------------------------------- 후보와 문서 주체(T12)

CANDIDATES_MAX = 8
#: 문서의 주체를 가리키는 말. 그 문서의 `meta.entity_code`를 가진 개체로 푼다.
SELF_WORDS = frozenset({"당사", "동사", "회사"})


def candidates(ws: Workspace, name: str | None, type: str | None = None) -> list[str]:  # noqa: A002
    """정규화한 이름이 서로 포함 관계인 개체(최대 8, 번호 순). 자동으로 합치지 않는다. 같은 이름도 든다."""
    key = normalize_name(name or "")
    if not key:
        return []
    out = []
    for e in store.current_entities(ws):
        n = normalize_name(e["name"])
        if n and (key in n or n in key) and (type is None or e["type"] == type):
            out.append(e["entity_id"])
    return out[:CANDIDATES_MAX]


def doc_subject(ws: Workspace, doc_id: str | None) -> str | None:
    """문서의 주체 개체: `meta.entity_code`를 식별자로 가진 개체. 없으면 None."""
    if not doc_id:
        return None
    from ..ingest import shape
    try:
        meta = shape.load_meta(ws, doc_id)
    except Exception:  # noqa: BLE001 - 없는 문서는 주체가 없다
        return None
    code = meta.get("entity_code")
    if code:
        for e in store.current_entities(ws):
            if code in (e.get("codes") or {}).values():
                return e["entity_id"]
        return None
    # 미정: 식별자가 없는 문서(사용자가 넣은 자료)는 문서 정보의 대상 이름을 규칙으로 푼다
    return resolve(ws, meta.get("entity")) if meta.get("entity") else None


def resolve_in_doc(ws: Workspace, name: str | None, doc_id: str | None) -> str | None:
    """문서 안의 이름 풀기: 주체를 가리키는 말이면 문서 주체, 아니면 `resolve`의 규칙."""
    if (name or "").strip() in SELF_WORDS:
        return doc_subject(ws, doc_id)
    return resolve(ws, name)


__all__ = ["CANDIDATES_MAX", "SELF_WORDS", "candidates", "check_name", "doc_subject", "ensure", "normalize_name",
           "resolve", "resolve_in_doc"]
