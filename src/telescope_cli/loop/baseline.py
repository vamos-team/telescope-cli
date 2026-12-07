"""중요성 기준선(T09 요구 22~28). 판단 주체, 기준치, M·PM·CT, 관측 노출, 약화 표시. 순수 판정 함수다.

모델과 네트워크를 쓰지 않는다. 모델이 쓴 산식(`calc.expr`)과 `size.ratio`는 노출에 쓰지 않는다. 장부에는 쓰지 않는다.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .. import labels
from ..ledger import quantity
from ..ledger import store as ledger_store
from ..ledger.schema import ClaimKind, LedgerView
from ..workspace import Bounds, Workspace

VOCAB_PATH = Path(__file__).resolve().parent.parent / "bounds_vocab.yaml"
SIZE_KINDS = frozenset({"value", "estimate"})
DEFAULTS = Bounds()


def norm_item(text: str | None) -> str:
    """02의 `item` 정규화(괄호 안 글 제거, 공백 제거, 소문자)."""
    t = re.sub(r"\([^)]*\)", "", text or "")
    return re.sub(r"\s+", "", t).lower()


@lru_cache(maxsize=1)
def vocab() -> dict[str, frozenset[str]]:
    data = yaml.safe_load(VOCAB_PATH.read_text(encoding="utf-8")) or {}
    return {k: frozenset(norm_item(x) for x in v or []) for k, v in data.items()}


def account_of(item: str | None) -> str | None:
    """행 이름이나 `item`이 동의어와 정확히 일치하는 계정.  # 미정: U52"""
    n = norm_item(item)
    if not n:
        return None
    for key, words in vocab().items():
        if n in words:
            return key
    return None


@dataclass
class Baseline:
    status: str                               # set | not_applicable | unresolved | off
    decision_entity: str | None = None
    base: str | None = None                   # 기준치 주장 번호
    account: str | None = None
    base_value: Decimal | None = None         # |기준치| (배수를 곱한 값). 세전이익이면 3기 평균
    M: Decimal | None = None
    PM: Decimal | None = None
    CT: Decimal | None = None
    fallback: bool = False
    assumed: bool = False
    label: str = labels.PUBLIC
    sources: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    base_item: str | None = None              # 기준치 주장의 항목, 인용, 발행일(보고의 기준선 줄)
    base_quote: str | None = None
    base_published: str | None = None

    def event(self) -> dict[str, Any]:
        """02의 `bound` 사건의 필드."""
        def s(x: Decimal | None) -> str | None:
            return None if x is None else format(x.normalize(), "f")
        return {"status": self.status, "decision_entity": self.decision_entity, "base": self.base,
                "account": self.account, "M": s(self.M), "PM": s(self.PM), "CT": s(self.CT),
                "fallback": self.fallback, "assumed": self.assumed, "sources": dict(self.sources),
                "label": self.label}

    def block(self) -> dict[str, Any]:
        out = self.event()
        out.update(base_item=self.base_item, base_quote=self.base_quote, base_published=self.base_published)
        out["calibrated"] = False
        return out


def _entity_of(ws: Workspace, root: Any) -> tuple[str | None, str | None]:
    """(판단 주체, 표시). 설정 하나가 출처다. 비면 뿌리 대상이 `company` 개체 하나일 때만.  # 미정: U55"""
    from ..notes import store as notes_store
    b = ws.settings.bounds
    ref = (b.decision_entity or "").strip()
    ents = {e["entity_id"]: e for e in notes_store.current_entities(ws)}
    if ref:
        if ref in ents:
            return ref, ents[ref].get("label")
        hits = [e for e in ents.values() if norm_item(e.get("name")) == norm_item(ref)]
        return (hits[0]["entity_id"], hits[0].get("label")) if hits else (None, None)
    if root is None or root.target.set is not None:
        return None, None
    ent = root.target.entity
    if ent is None or (ents.get(ent) or {}).get("type") != "company":
        return None, None
    return ent, ents[ent].get("label")


def fiscal_year(as_of: str) -> int:
    """`as_of` 직전 회계연도.  # 미정: 회계연도 말이 12월이 아닌 대상"""
    return dt.date.fromisoformat(as_of).year - 1


def _sources(b: Bounds) -> dict[str, str]:
    """03의 A30 등급. 사용자가 `tele.toml`에 적은 값은 `user`, 아니면 `default`."""
    out = {}
    for k in ("pct", "pm_ratio", "ct_ratio"):
        out[k] = "user" if k in b.model_fields_set and getattr(b, k) != getattr(DEFAULTS, k) else "default"
    return out


def _facts_of(view: LedgerView, entity: str) -> list[dict[str, Any]]:
    return [c for c in view.current() if c.get("kind") == ClaimKind.FACT and c.get("subject") == entity
            and c.get("num") and not view.is_rejected(c["claim_id"])]


def _account_claim(c: dict[str, Any]) -> str | None:
    return account_of(c.get("item"))


def _pretax(facts: list[dict[str, Any]], fy: int) -> tuple[dict[str, Any] | None, Decimal | None, str | None]:
    """세전이익: 최근 3기 평균. 부호가 바뀌었거나 |당기| < 0.5×|평균|이면 건너뛴다(사유)."""
    by_year: dict[int, dict[str, Any]] = {}
    for c in facts:
        p = str((c.get("num") or {}).get("period") or c.get("period") or "")
        if re.fullmatch(r"\d{4}", p) and fy - 2 <= int(p) <= fy and quantity.usable(c):
            by_year.setdefault(int(p), c)
    cur = by_year.get(fy)
    if cur is None:
        return None, None, None
    vals = [quantity.base_value(by_year[y]) for y in sorted(by_year)]
    if any(v > 0 for v in vals) and any(v < 0 for v in vals):
        return None, None, "pretax_income: 부호가 바뀌었다"
    avg = sum(vals, Decimal(0)) / len(vals)
    if abs(quantity.base_value(cur)) < Decimal("0.5") * abs(avg) or avg == 0:
        return None, None, "pretax_income: 당기가 평균의 절반보다 작다"
    return cur, abs(avg), None


def baseline(ws: Workspace, root: Any, view: LedgerView | None = None) -> Baseline:
    b = ws.settings.bounds
    src = _sources(b)
    if not b.enabled:
        return Baseline("off", sources=src)
    entity, elab = _entity_of(ws, root)
    if entity is None:
        return Baseline("not_applicable", sources=src)
    view = view or ledger_store.view(ws)
    lab = [elab or labels.INTERNAL]
    out = Baseline("unresolved", decision_entity=entity, label=labels.merge(lab), sources=src)
    chosen: tuple[dict[str, Any], str, Decimal] | None = None
    if b.base_claim:
        c = view.get(b.base_claim)
        if c is not None and view.is_current(b.base_claim) and quantity.usable(c):
            acct = _account_claim(c) or b.base_order[0]
            chosen = (c, acct, abs(quantity.base_value(c)))
            src = {**src, "base": "user"}
    if chosen is None:
        facts = _facts_of(view, entity)
        fy = fiscal_year(ws.settings.as_of)
        for acct in b.base_order:
            mine = [c for c in facts if _account_claim(c) == acct]
            if acct == "pretax_income":
                c, v, why = _pretax(mine, fy)
                if why:
                    out.skipped.append(why)
                if c is not None and v is not None:
                    chosen = (c, acct, v)
                    break
                continue
            for c in mine:
                p = str((c.get("num") or {}).get("period") or c.get("period") or "")
                if p == str(fy) and quantity.usable(c):
                    chosen = (c, acct, abs(quantity.base_value(c)))
                    break
            if chosen is not None:
                break
    if chosen is None:
        return out
    c, acct, v = chosen
    pct = Decimal(b.pct.get(acct) or b.pct.get(b.base_order[0]) or "0.01")
    M = pct * v
    out.status = "set"
    out.base, out.account, out.base_value = c["claim_id"], acct, v
    out.base_item, out.base_quote, out.base_published = c.get("item"), c.get("quote"), c.get("published_date")
    out.M, out.PM, out.CT = M, M * Decimal(b.pm_ratio), M * Decimal(b.ct_ratio)
    out.fallback = acct == b.base_order[-1]
    out.assumed = bool(c.get("assumed")) or c.get("kind") == ClaimKind.PREMISE
    out.label = labels.merge([*lab, c.get("label") or labels.INTERNAL])
    out.sources = src
    return out


def relative_to_base(expr: str, inputs: dict[str, str], base: str | None) -> bool:
    """크기 재기의 산식이 기준치에 대비한 크기인가: `x / B`, `x / B * 100`(상수 곱은 어느 쪽이든)이고 분모가
    기준치 주장 하나이며 분자에 기준치가 없다. 기준치가 분자인 비율(`B / x`)이나 증감률(`(x - B) / B`)은 아니다."""
    import ast
    if not base:
        return False
    try:
        tree = ast.parse(expr or "", mode="eval").body
    except SyntaxError:
        return False

    def strip(t: ast.AST) -> ast.AST:
        while isinstance(t, ast.BinOp) and isinstance(t.op, ast.Mult):
            if isinstance(t.right, ast.Constant):
                t = t.left
            elif isinstance(t.left, ast.Constant):
                t = t.right
            else:
                break
        return t

    t = strip(tree)
    if not (isinstance(t, ast.BinOp) and isinstance(t.op, ast.Div)):
        return False
    den = strip(t.right)
    if not (isinstance(den, ast.Name) and inputs.get(den.id) == base):
        return False
    num_names = {x.id for x in ast.walk(t.left) if isinstance(x, ast.Name)}
    return bool(num_names) and all(inputs.get(x) != base for x in num_names)


# ---------------------------------------------------------------- 관측 노출과 약화 표시


@dataclass
class Exposure:
    value: Decimal | None          # None이면 unknown
    claim: str | None
    flags: list[str]
    label: str

    def record(self) -> dict[str, Any]:
        return {"exposure": "unknown" if self.value is None else format(self.value.normalize(), "f"),
                "exposure_claim": self.claim, "flags": list(self.flags), "label": self.label}


def _aligned_abs(base: dict[str, Any], c: dict[str, Any]) -> Decimal | None:
    """기준치와 단위·통화·연결 여부가 맞는 값의 |값|(배수를 곱한 값). 기간은 보지 않는다."""
    al = quantity.align([base, c], "sub")
    if isinstance(al, str):
        return None
    return abs(al.values[1] * al.scale)


def flags(ws: Workspace, node: Any, bl: Baseline, view: LedgerView, watched: set[str] | None = None) -> list[str]:
    """f1(지켜보기), f3(`test.headroom` ≤ `pm_ratio × pct`), f5(같은 대상·항목 값의 부호가 기간 사이에 바뀜)."""
    out: list[str] = []
    if watched and (node.node_id in watched or (node.target.entity or "") in watched):
        out.append("f1")
    b = ws.settings.bounds
    pct = Decimal(b.pct.get(bl.account or "", None) or b.pct.get(b.base_order[0]) or "0.01")
    limit = Decimal(b.pm_ratio) * pct
    for c in view.current():
        if c.get("node_id") != node.node_id or c.get("kind") != ClaimKind.CALC:
            continue
        h = (c.get("test") or {}).get("headroom")
        if h is not None and Decimal(h) <= limit:
            out.append("f3")
            break
    ent = node.target.entity
    if ent is not None:
        signs: dict[str, set[int]] = {}
        for c in _facts_of(view, ent):
            v = quantity.value_of(c)
            if v is None or Decimal(v) == 0:
                continue
            signs.setdefault(norm_item(c.get("item")), set()).add(1 if Decimal(v) > 0 else -1)
        if any(len(s) > 1 for s in signs.values()):
            out.append("f5")
    return out


def exposure(ws: Workspace, node: Any, bl: Baseline, view: LedgerView | None = None,
             watched: set[str] | None = None) -> Exposure:
    """마디 대상의 사실 가운데 `assumed = false`, 성격이 `actual`·`term`이고 기준치와 정렬되는 것의 |값| 최대."""
    view = view or ledger_store.view(ws)
    fl = flags(ws, node, bl, view, watched)
    base = view.get(bl.base) if bl.base else None
    ent = node.target.entity
    best: tuple[Decimal, dict[str, Any]] | None = None
    if base is not None and ent is not None:
        for c in _facts_of(view, ent):
            if c.get("assumed") or c.get("nature") not in ("actual", "term") or c["claim_id"] == bl.base:
                continue
            v = _aligned_abs(base, c)
            if v is not None and (best is None or v > best[0]):
                best = (v, c)
    labs = [bl.label] + ([best[1].get("label") or labels.INTERNAL] if best else [])
    return Exposure(best[0] if best else None, best[1]["claim_id"] if best else None, fl, labels.merge(labs))


def thresholds(bl: Baseline, fl: list[str], factor: str) -> tuple[Decimal | None, Decimal | None, bool]:
    """(PM, CT, 잘라내기 켬). 약화 표시 1개면 `flag_factor`를 곱하고, 2개 이상이면 잘라내기를 끈다."""
    if bl.status != "set" or bl.PM is None or bl.CT is None:
        return None, None, False
    n = len(set(fl))
    if n >= 2:
        return bl.PM, bl.CT, False
    if n == 1:
        f = Decimal(factor)
        return bl.PM * f, bl.CT * f, True
    return bl.PM, bl.CT, True


def size_rule(ws: Workspace, node: Any, bl: Baseline, view: LedgerView | None = None,
              watched: set[str] | None = None) -> tuple[str | None, Exposure]:
    """열린 크기 규칙 대상 마디의 판정: `below_trivial`(노출 < CT), `below_materiality`(CT ≤ 노출 < PM), None.
    노출이 unknown이면 자르지 않는다. `criterion`은 f3만 붙고 잘리지 않는다."""
    ex = exposure(ws, node, bl, view, watched)
    if node.kind not in SIZE_KINDS or ex.value is None or getattr(node, "bound_override", None):
        return None, ex
    if (node.bound or {}).get("override") == "user_off":
        return None, ex
    pm, ct, on = thresholds(bl, ex.flags, ws.settings.bounds.flag_factor)
    if not on or pm is None or ct is None:
        return None, ex
    if ex.value < ct:
        return "below_trivial", ex
    if ex.value < pm:
        return "below_materiality", ex
    return None, ex


def basis_cut(ws: Workspace, bl: Baseline, basis: list[str], view: LedgerView | None = None) -> tuple[str | None, Decimal | None]:
    """근거 주장이 있는 가지 제안: 근거 노출(정렬된 |값| 최대)이 CT 미만이면 `below_trivial`. 정렬되지 않으면 자르지 않는다."""
    if bl.status != "set" or bl.CT is None or not basis:
        return None, None
    view = view or ledger_store.view(ws)
    base = view.get(bl.base) if bl.base else None
    if base is None:
        return None, None
    vals = [v for v in (_aligned_abs(base, view.get(c) or {}) if view.get(c) and view.get(c).get("num") else None
                        for c in basis) if v is not None]
    if not vals:
        return None, None
    e = max(vals)
    return ("below_trivial" if e < bl.CT else None), e


def whatif(ws: Workspace, root: Any, changes: dict[str, str]) -> dict[str, Any]:
    """`tele.toml`을 고치지 않고 바꾼 설정의 문턱을 보인다(기록하지 않는다)."""
    b = ws.settings.bounds.model_dump()
    for k, v in changes.items():
        if k.startswith("pct."):
            b["pct"] = {**b["pct"], k[4:]: v}
        elif k in ("pm_ratio", "ct_ratio", "flag_factor", "event_ratio", "base_claim", "decision_entity"):
            b[k] = v
        else:
            raise ValueError(f"바꿀 수 없는 키: {k}")
    s = ws.settings.model_copy(update={"bounds": Bounds(**b)})
    tmp = _SettingsView(ws, s)
    return baseline(tmp, root).event()  # type: ignore[arg-type]


class _SettingsView:
    """설정만 바꿔 보는 워크스페이스(파일을 쓰지 않는다)."""

    def __init__(self, ws: Workspace, settings: Any):
        self._ws, self.settings = ws, settings

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ws, name)


__all__ = ["Baseline", "Exposure", "SIZE_KINDS", "account_of", "basis_cut", "baseline", "exposure", "fiscal_year",
           "flags", "norm_item", "size_rule", "thresholds", "vocab", "whatif"]
