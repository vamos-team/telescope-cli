"""보고 문장 규칙(01의 "보고 문장 규칙"). T06이 2와 3(`check_text`)을, T07이 1, 4, 8과 채우기(`check_sentence`)를 더한다.

- 규칙 2: 수치와 날짜는 자리표시(`{C3.value}`, `{C3.period}`)로만 쓴다. 자리표시 밖에 숫자가 남으면 버린다.
- 규칙 3: 개체 이름은 `{E2}`로 쓴다. 자리표시 밖의 고유명사는 허용된 글(가리킨 주장의 인용, `item`, 행 이름과
  머리 칸, 개체 이름) 가운데 있어야 한다.

자리표시의 번호는 그 호출의 번호표에서 푼다. 저장할 때는 `to_real`로 실제 식별자(`{c000030.value}`)로 바꾼다.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from .. import labels
from ..search.tokenize import proper_nouns

PLACEHOLDER_RE = re.compile(r"\{(?P<h>[CE][1-9]\d*)(?:\.(?P<f>[a-z_]+))?\}")
REAL_RE = re.compile(r"\{(?P<h>[ce]\d{6})(?:\.(?P<f>[a-z_]+))?\}")
#: 주장 자리표시가 가리킬 수 있는 필드.
FIELDS = frozenset({"value", "period", "low", "high", "unit", "item", "published_date", "target_time"})
_DIGIT_RE = re.compile(r"\d")


def placeholders(text: str) -> list[tuple[str, str | None]]:
    return [(m.group("h"), m.group("f")) for m in PLACEHOLDER_RE.finditer(text or "")]


def _resolve(handles, h: str) -> str | None:
    if handles is None:
        return None
    return handles.resolve(h)


def check_text(text: str, handles, allowed: Iterable[str] = ()) -> str | None:
    """통과하면 None, 아니면 걸음의 `fail_reason` 이름(`bad_handle`, `bad_text`)."""
    if not isinstance(text, str) or not text.strip():
        return "bad_text"
    for h, f in placeholders(text):
        if _resolve(handles, h) is None:
            return "bad_handle"
        if h.startswith("E") and f is not None:
            return "bad_text"
        if h.startswith("C") and f is not None and f not in FIELDS:
            return "bad_text"
    rest = PLACEHOLDER_RE.sub(" ", text)
    if "{" in rest or "}" in rest:
        return "bad_text"          # 모양이 틀린 자리표시
    if _DIGIT_RE.search(rest):
        return "bad_text"          # 규칙 2
    pool = [a for a in allowed if a]
    for name in proper_nouns(rest):
        if not any(name in a for a in pool):
            return "bad_text"      # 규칙 3
    return None


def allowed_from(claims_by_handle: dict, names: Iterable[str], refs: Iterable[str]) -> list[str]:
    """규칙 3의 허용 글: 가리킨 주장(번호)의 인용과 항목, 묶음의 개체 이름과 별칭."""
    pool: list[str] = []
    for h in refs:
        c = claims_by_handle.get(h)
        if c:
            pool += [c.get("quote") or "", c.get("item") or ""]
    pool += list(names)
    return [p for p in pool if p]


def check_step_text(text: str, handles, extra: dict, refs: Iterable[str] = ()) -> str | None:
    """걸음의 뜻 검사에서 쓰는 규칙 2와 3. `extra`는 걸음이 묶음에 남긴 `claims`(번호 → 주장)와 `names`다."""
    used = [h for h, _ in placeholders(text or "") if h.startswith("C")]
    allowed = allowed_from(extra.get("claims") or {}, extra.get("names") or [], [*refs, *used])
    return check_text(text, handles, allowed)


def to_real(text: str, handles) -> str:
    """자리표시의 번호를 실제 식별자로 바꾼다. `check_text`를 통과한 글에만 부른다."""
    def sub(m: re.Match[str]) -> str:
        real = handles.resolve(m.group("h"))
        if real is None:
            raise ValueError(f"번호표에 없는 자리표시다: {m.group(0)}")
        return "{" + real + (f".{m.group('f')}" if m.group("f") else "") + "}"
    return PLACEHOLDER_RE.sub(sub, text)



# ---------------------------------------------------------------- T07: 문장 하나의 검사와 채우기

#: 01의 규칙 4의 세 묶음.
GROUP_FACT, GROUP_ASSUMED, GROUP_PROPOSAL = 1, 2, 3
STATED = {"plan": "계획", "outlook": "전망", "report": "보도"}
SPEAKER_KO = {"party": "당사자", "auditor": "감사인", "regulator": "규제 기관", "third_party": "제3자"}


class _Map:
    """번호 → 실제 식별자의 표(문장 하나의 것)."""

    def __init__(self, mapping: dict[str, str]):
        self._m = dict(mapping or {})

    def resolve(self, h: str) -> str | None:
        return self._m.get(h)


def group_of(claim: dict) -> int:
    kind = claim.get("kind")
    if kind == "proposal":
        return GROUP_PROPOSAL
    if kind in ("estimate", "premise") or (kind == "calc" and claim.get("assumed")):
        return GROUP_ASSUMED
    return GROUP_FACT


def tag_of(claims: list[dict]) -> str:
    """종류 표시는 코드가 주장의 종류와 `assumed`로 정한다(모델의 값을 쓰지 않는다)."""
    kinds = [c.get("kind") for c in claims]
    g = group_of(claims[0])
    if g == GROUP_PROPOSAL:
        return "proposal"
    if g == GROUP_ASSUMED:
        if "estimate" in kinds:
            return "estimate"
        if "calc" in kinds:
            return "calc_assumed"
        return "premise"
    if any(c.get("kind") == "fact" and c.get("nature") in STATED for c in claims):
        return "fact_stated"
    for k in ("calc", "match", "absence"):
        if k in kinds:
            return k
    return "fact"


#: 계산 결과의 배수 낱말. 배수를 빼고 값과 단위만 보이면 "5000원"처럼 배수만큼 틀린 수가 된다
_SCALE_WORDS = {"1000": "천", "1000000": "백만", "100000000": "억", "1000000000000": "조"}


def scale_word(scale: Any) -> str:
    """배수(십진수 글자)를 값 뒤에 붙일 낱말로. 1이거나 없거나 `unknown`이면 빈 글."""
    if scale is None or str(scale) in ("", "1", "unknown"):
        return ""
    try:
        d = Decimal(str(scale))
    except InvalidOperation:
        return f"(×{scale})"
    key = str(int(d)) if d == d.to_integral_value() else str(scale)
    if key == "1":
        return ""
    return _SCALE_WORDS.get(key, f"(×{scale})")


def num_text(num: dict) -> str:
    """수치 사실(전제)의 값: 원문 표기에 배수 낱말과 단위를 붙인다(계산 값과 같은 모양, 예: 40%, 5,000백만원).
    원문 표기가 이미 단위로 끝나거나 단위나 배수가 `unknown`이면 붙이지 않는다(배수만큼 틀린 수를 보이지 않는다)."""
    raw = str(num.get("raw"))
    unit = num.get("unit")
    if unit in (None, "", "unknown") or num.get("scale") == "unknown":
        return raw
    unit = str(unit)
    sw = scale_word(num.get("scale"))
    if raw.endswith(unit) or (sw and raw.endswith(sw)):
        return raw
    return f"{raw}{sw}{unit}"


def claim_field(claim: dict, field: str | None) -> str:
    """자리표시를 채울 값. 값이 없으면 "미확인"."""
    kind = claim.get("kind")
    if field in (None, "value"):
        if kind == "fact":
            num = claim.get("num")
            if isinstance(num, dict) and num.get("raw"):
                return num_text(num) if field else (claim.get("item") or num_text(num))
            return claim.get("quote") or "미확인" if field else (claim.get("item") or claim.get("quote") or "미확인")
        if kind == "calc":
            r = claim.get("result") or {}
            return f"{r.get('value')}{scale_word(r.get('scale'))}{r.get('unit') or ''}"
        if kind == "estimate":
            v = claim.get("value") or {}
            # `like`에서 복사한 배수와 단위를 붙인다. 모르면(`unknown`) 값만 보인다
            unit = claim.get("unit")
            tail = "" if unit in (None, "unknown") else f"{scale_word(claim.get('scale'))}{unit}"
            if v.get("num") is not None:
                return f"{v['num']}{tail}"
            if v.get("low") is not None:
                return f"{v['low']}~{v['high']}{tail}"
            return str(v.get("label") or "미확인")
        if kind == "premise":
            num = claim.get("num")
            return num_text(num) if isinstance(num, dict) and num.get("raw") else (claim.get("text") or "미확인")
        return claim.get("item") or claim.get("text") or claim.get("scope_text") or "미확인"
    if field == "period":
        return claim.get("period") or (claim.get("target_time") if kind == "estimate" else None) or "기간 미확인"
    if field in ("low", "high"):
        return str((claim.get("value") or {}).get(field) or "미확인")
    if field == "unit":
        num = claim.get("num") or claim.get("result") or {}
        return str(num.get("unit") or claim.get("unit") or "미확인")
    v = claim.get(field)
    return str(v) if v is not None else "미확인"


def fill(text: str, mapping: dict[str, str], ledger, entities: dict) -> str:
    def sub(m: re.Match[str]) -> str:
        real = mapping[m.group("h")]
        if real.startswith("e"):
            return (entities.get(real) or {}).get("name") or real
        return claim_field(ledger.get(real) or {}, m.group("f"))
    return PLACEHOLDER_RE.sub(sub, text)


#: 자리표시 뒤에 이것만 남으면 문장의 끝이다.
_SENTENCE_TAIL = " \t.。!?\"'”’)」』"


def _quote_value_inside(text: str, mapping: dict[str, str], ledger) -> str | None:
    """수치가 아닌 사실의 `{C.value}`는 인용 문장 전체로 채워진다. 그 자리표시가 문장 끝이 아니면 인용 문장 뒤에
    글이 이어져 문장이 둘 겹친다("…이다.이다."). 그런 문장은 버린다(`value_not_numeric`). 문장 끝에 둔 것은 받는다."""
    for m in PLACEHOLDER_RE.finditer(text or ""):
        if m.group("f") != "value":
            continue
        real = mapping.get(m.group("h")) or ""
        c = ledger.get(real) if real.startswith("c") else None
        if not c or c.get("kind") != "fact":
            continue
        num = c.get("num")
        if isinstance(num, dict) and num.get("raw"):
            continue
        if text[m.end():].strip(_SENTENCE_TAIL):
            return "value_not_numeric"
    return None


def check_sentence(sentence: dict, ledger, entities: dict) -> tuple[dict | None, str | None]:
    """(통과한 문장 | None, 사유). `sentence`는 `text`(번호 자리표시의 틀), `claims`(실제 주장 번호),
    `handles`(번호 → 실제 식별자), `by`를 가진다. 01의 규칙 1~4와 8을 순서대로 본다."""
    text = sentence.get("text") or ""
    mapping = dict(sentence.get("handles") or {})
    refs = list(dict.fromkeys(sentence.get("claims") or []))
    for h, _ in placeholders(text):
        real = mapping.get(h)
        if real is None:
            return None, "bad_handle"
        if real.startswith("c") and real not in refs:
            refs.append(real)
    if not refs:
        return None, "no_claims"
    # 규칙 1
    claims = []
    for cid in refs:
        c = ledger.get(cid)
        if c is None:
            return None, "claim_missing"
        if not ledger.is_current(cid):
            return None, "not_current"
        st = ledger.marks_of(cid)
        if st.review_needed:
            return None, "review_needed"
        if st.rejected:
            return None, "rejected"
        if c.get("kind") == "proposal" and any(ledger.is_rejected(b) for b in c.get("based_on") or []):
            return None, "rejected_basis"
        claims.append(c)
    # 규칙 2와 3(T06의 check_text)
    pool: list[str] = []
    for c in claims:
        pool += [c.get("quote") or "", c.get("item") or ""]
    for real in mapping.values():
        if real.startswith("e") and real in entities:
            pool.append(entities[real].get("name") or "")
    for c in claims:
        e = entities.get(c.get("subject") or "")
        if e:
            pool.append(e.get("name") or "")
    why = check_text(text, _Map(mapping), pool)
    if why is not None:
        return None, why
    # 규칙 4
    if len({group_of(c) for c in claims}) > 1:
        return None, "mixed_kinds"
    tag = tag_of(claims)
    filled = fill(text, mapping, ledger, entities)
    # 규칙 8
    if tag == "fact_stated":
        facts = [c for c in claims if c.get("kind") == "fact"]
        if any(c.get("nature") not in STATED for c in facts):
            return None, "mixed_stated"
        c0 = next(c for c in facts if c.get("nature") in STATED)
        prefix = (f"{SPEAKER_KO.get(c0.get('speaker'), c0.get('speaker') or '말한 주체')}가 "
                  f"{c0.get('published_date')}에 밝힌 {STATED[c0['nature']]}: ")
        filled = prefix + filled
    why = _quote_value_inside(text, mapping, ledger)
    if why is not None:
        return None, why
    return {"text": filled, "template": text, "claims": refs, "tag": tag, "by": sentence.get("by") or "model",
            "node_id": sentence.get("node_id"), "label": sentence_label(sentence, claims, mapping, entities)}, None


def sentence_label(sentence: dict, claims: list[dict], mapping: dict[str, str], entities: dict) -> str:
    """문장의 표시(02의 "표시의 전파"): 모델이 쓴 문장은 그 걸음 묶음의 표시(`label`, 없으면 internal), 가리킨
    주장마다의 표시, `{E}` 자리표시로 채운 개체마다의 표시를 합친다. 모르는 표시는 internal이다."""
    labs: list[str] = []
    if (sentence.get("by") or "model") == "model" or sentence.get("label") is not None:
        labs.append(sentence.get("label") or labels.INTERNAL)
    labs += [c.get("label") or labels.INTERNAL for c in claims]
    for real in mapping.values():
        if isinstance(real, str) and real.startswith("e"):
            labs.append((entities.get(real) or {}).get("label") or labels.INTERNAL)
    return labels.merge(labs) if labs else labels.INTERNAL


def template_for(claim: dict, entity_id: str | None) -> dict:
    """마디를 닫은 주장 가운데 쓰이지 않은 것의 틀 문장(항목, 값, 주장 번호). 규칙 2, 3, 8을 거친다."""
    mapping = {"C1": claim["claim_id"]}
    head = ""
    if entity_id:
        mapping["E1"] = entity_id
        head = "{E1} | "
    body = "{C1.item}: {C1.value}" if claim.get("item") else "{C1.value}"
    return {"text": head + body, "claims": [claim["claim_id"]], "handles": mapping, "by": "code",
            "node_id": claim.get("node_id")}


__all__ = ["allowed_from", "check_step_text", "FIELDS", "PLACEHOLDER_RE", "REAL_RE", "check_text", "placeholders",
           "to_real", "check_sentence", "sentence_label", "claim_field", "num_text", "fill", "group_of", "tag_of", "template_for"]
