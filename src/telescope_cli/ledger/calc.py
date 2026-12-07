"""산식 평가(T09). 허용 목록 AST와 Decimal만 쓴다. `eval`과 `exec`를 쓰지 않는다.

허용: `inputs`에 있는 이름, 상수 0·1·100(미정: U15), `+ - * /`, 괄호, 위치 인자만 받는 `min`·`max`·`sum`·`abs`.
결과 속성은 코드가 정한다(T09 요구 16). 맞지 않는 입력은 `not_aligned`, 허용 밖의 산식과 0으로 나누기는 `bad_expr`다.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, DivisionByZero, InvalidOperation, localcontext
from typing import Any

from .. import jsonl
from . import quantity
from .schema import numeric_attrs

CONSTANTS = (0, 1, 100)
FUNCS = ("min", "max", "sum", "abs")
PREC = 34
PLACES = Decimal("0.000001")
DIMLESS = ("배", "%")


class CalcError(ValueError):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def parse(expr: str, names: Any) -> ast.Expression:
    """허용 목록만 통과시킨다. 아니면 CalcError(`bad_expr`)."""
    names = set(names)
    if not isinstance(expr, str) or not expr.strip():
        raise CalcError("bad_expr", "산식이 비었다")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise CalcError("bad_expr", f"산식을 읽지 못했다: {e.msg}") from None

    def walk(n: ast.AST) -> None:
        if isinstance(n, ast.Expression):
            return walk(n.body)
        if isinstance(n, ast.BinOp):
            if not isinstance(n.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                raise CalcError("bad_expr", f"허용하지 않는 연산이다: {type(n.op).__name__}")
            walk(n.left)
            walk(n.right)
            return
        if isinstance(n, ast.Name):
            if n.id not in names:
                raise CalcError("bad_expr", f"inputs에 없는 이름이다: {n.id}")
            return
        if isinstance(n, ast.Constant):
            v = n.value
            if isinstance(v, bool) or not isinstance(v, int) or v not in CONSTANTS:
                raise CalcError("bad_expr", f"상수는 0, 1, 100만 쓴다: {v!r}")
            return
        if isinstance(n, ast.Call):
            if not isinstance(n.func, ast.Name) or n.func.id not in FUNCS:
                raise CalcError("bad_expr", "함수는 min, max, sum, abs만 쓴다")
            if n.keywords or any(isinstance(a, ast.Starred) for a in n.args) or not n.args:
                raise CalcError("bad_expr", f"{n.func.id}는 위치 인자만 받는다")
            if n.func.id == "abs" and len(n.args) != 1:
                raise CalcError("bad_expr", "abs는 인자 하나다")
            for a in n.args:
                walk(a)
            return
        raise CalcError("bad_expr", f"허용하지 않는 산식 마디다: {type(n).__name__}")

    walk(tree)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in FUNCS}
    unused = names - used
    if unused:
        raise CalcError("bad_expr", f"산식에 쓰지 않은 입력이 있다: {', '.join(sorted(unused))}")
    return tree


@dataclass
class Q:
    """값(배수를 곱한 값)과 속성. 상수는 `unit`이 None이다."""

    v: Decimal
    unit: str | None
    currency: str | None = None
    basis: str | None = None
    period: str | None = None
    const: bool = False
    scales: tuple[Decimal, ...] = ()
    #: 단위가 있는 값에 곱한 상수 100의 수. 같은 단위끼리 나눌 때 분자와 분모의 차가 1이면 결과가 %다
    #: (`(a - b) * 100 / b`, `100 * a / b`도 `(a - b) / b * 100`과 같게 읽는다).
    pct: int = 0


def _same(a: Any, b: Any) -> Any:
    return a if a == b else None


def _addlike(items: list[Q], op: str) -> list[Q]:
    real = [q for q in items if not q.const]
    if not real:
        return items
    first = real[0]
    for q in real[1:]:
        for k in ("unit", "currency", "basis"):
            if getattr(q, k) != getattr(first, k):
                raise CalcError("not_aligned", f"{op}의 입력은 {k}가 같아야 한다: {getattr(first, k)} / {getattr(q, k)}")
        if not quantity.same_period(first.period, q.period, op):
            raise CalcError("not_aligned", f"{op}의 입력은 기간이 같아야 한다: {first.period} / {q.period}")
    return real


def _same_pct(real: list[Q], op: str) -> int:
    pcts = {q.pct for q in real}
    if len(pcts) != 1:
        raise CalcError("not_aligned", f"{op}의 입력은 100을 곱한 횟수가 같아야 한다")
    return pcts.pop()


def _ev(n: ast.AST, env: dict[str, Q]) -> Q:
    if isinstance(n, ast.Expression):
        return _ev(n.body, env)
    if isinstance(n, ast.Name):
        return env[n.id]
    if isinstance(n, ast.Constant):
        return Q(Decimal(n.value), None, const=True)
    if isinstance(n, ast.Call):
        args = [_ev(a, env) for a in n.args]
        name = n.func.id
        if name == "abs":
            q = args[0]
            return Q(abs(q.v), q.unit, q.currency, q.basis, q.period, q.const, q.scales, q.pct)
        real = _addlike(args, name)
        vals = [q.v for q in args]
        v = sum(vals, Decimal(0)) if name == "sum" else (min(vals) if name == "min" else max(vals))
        f = real[0]
        return Q(v, f.unit, f.currency, f.basis, f.period, all(q.const for q in args),
                 tuple(s for q in real for s in q.scales), _same_pct(real, name))
    assert isinstance(n, ast.BinOp)
    a, b = _ev(n.left, env), _ev(n.right, env)
    if isinstance(n.op, (ast.Add, ast.Sub)):
        op = "add" if isinstance(n.op, ast.Add) else "sub"
        real = _addlike([a, b], op)
        v = a.v + b.v if op == "add" else a.v - b.v
        if len(real) == 2:
            period = a.period if a.period == b.period else None
            f = real[0]
            return Q(v, f.unit, f.currency, f.basis, period, False, a.scales + b.scales, _same_pct(real, op))
        f = real[0]
        return Q(v, f.unit, f.currency, f.basis, f.period, f.const, f.scales, f.pct)
    if isinstance(n.op, ast.Mult):
        if a.const and b.const:
            return Q(a.v * b.v, None, const=True)
        if a.const or b.const:
            c, q = (a, b) if a.const else (b, a)
            unit = "%" if (q.unit == "배" and c.v == 100) else q.unit
            pct = q.pct + 1 if (c.v == 100 and unit not in DIMLESS) else q.pct
            return Q(c.v * q.v, unit, q.currency, q.basis, q.period, False, q.scales, pct)
        if a.unit in DIMLESS or b.unit in DIMLESS:
            d, q = (a, b) if a.unit in DIMLESS else (b, a)
            factor = d.v / 100 if d.unit == "%" else d.v
            return Q(q.v * factor, q.unit, q.currency, q.basis,
                     q.period if q.period == d.period or d.period is None else None, False, q.scales, q.pct)
        raise CalcError("not_aligned", f"곱하기는 한쪽이 배나 %일 때만 받는다: {a.unit} × {b.unit}")
    # 나누기
    if b.v == 0:
        raise CalcError("bad_expr", "0으로 나눈다")
    with localcontext() as ctx:
        ctx.prec = PREC
        v = a.v / b.v
    if b.const:
        pct = a.pct - 1 if (b.v == 100 and a.pct > 0) else a.pct
        unit = "배" if (a.unit == "%" and b.v == 100) else a.unit
        return Q(v, unit, a.currency, a.basis, a.period, a.const, a.scales, pct)
    if a.const:
        return Q(v, f"1/{b.unit}", None, None, b.period)
    if a.unit == b.unit:
        net = a.pct - b.pct
        if net not in (0, 1):
            raise CalcError("not_aligned", "같은 단위끼리 나눈 값에 100을 두 번 이상 곱했거나 분모에 곱했다")
        unit = "%" if net == 1 else "배"
    elif a.pct or b.pct:
        raise CalcError("not_aligned", "단위가 다른 값끼리 나누는 식에 100을 곱했다")
    else:
        unit = f"{a.unit}/{b.unit}"
    return Q(v, unit, _same(a.currency, b.currency) if a.unit != b.unit else None, _same(a.basis, b.basis),
             _same(a.period, b.period))


def round_value(v: Decimal) -> str:
    with localcontext() as ctx:
        ctx.prec = PREC
        q = v.quantize(PLACES, rounding=ROUND_HALF_EVEN)
    return jsonl.num_str(q)


@dataclass
class Outcome:
    result: dict[str, Any]
    value: Decimal       # 배수를 곱한 값(반올림 전)


def evaluate(tree: ast.Expression, inputs: dict[str, dict[str, Any]]) -> Outcome:
    """입력 주장(이름 → 주장)으로 계산한다. 결과의 배수는 결과 단위와 같은 입력의 가장 작은 배수다."""
    env: dict[str, Q] = {}
    for name, c in inputs.items():
        if not quantity.usable(c):
            raise CalcError("attr_unknown", f"{name}({c.get('claim_id')})의 속성에 unknown이 있다")
        a = numeric_attrs(c)
        scale = Decimal(a["scale"])
        env[name] = Q(Decimal(quantity.value_of(c)) * scale, a["unit"], a["currency"], a["basis"], a["period"],
                      scales=(scale,))
    with localcontext() as ctx:
        ctx.prec = PREC
        ctx.traps[DivisionByZero] = True
        ctx.traps[InvalidOperation] = True
        try:
            q = _ev(tree, env)
        except (DivisionByZero, InvalidOperation):
            raise CalcError("bad_expr", "0으로 나눈다") from None
        if q.const or q.unit is None:
            raise CalcError("bad_expr", "입력이 없는 산식이다")
        scale = min(q.scales) if (q.scales and q.unit not in DIMLESS and "/" not in q.unit) else Decimal(1)
        shown = q.v / scale
    if q.unit in DIMLESS or "/" in q.unit:
        currency = None if q.unit in DIMLESS else q.currency
    else:
        currency = q.currency
    result = {"value": round_value(shown), "unit": q.unit, "scale": jsonl.num_str(scale), "currency": currency,
              "basis": q.basis, "period": q.period}
    return Outcome(result, q.v)


def apply_test(outcome: Outcome, op: str, threshold: dict[str, Any]) -> dict[str, Any]:
    """기준 적용. 결과와 기준값을 맞춘 뒤 `satisfied`와 `headroom`을 계산한다."""
    if not quantity.usable(threshold):
        raise CalcError("attr_unknown", f"기준값 {threshold.get('claim_id')}의 속성에 unknown이 있다")
    ta = numeric_attrs(threshold)
    r = outcome.result
    if ta["unit"] != r["unit"]:
        raise CalcError("not_aligned", f"기준값과 결과의 unit가 다르다: {r['unit']} / {ta['unit']}")
    for k in ("currency", "basis"):
        # 비율 기준값(%, 배)은 통화와 연결 여부가 null이다. 둘 다 있을 때만 견준다
        if ta[k] is not None and r[k] is not None and ta[k] != r[k]:
            raise CalcError("not_aligned", f"기준값과 결과의 {k}가 다르다: {r[k]} / {ta[k]}")
    with localcontext() as ctx:
        ctx.prec = PREC
        x = outcome.value
        t = quantity.base_value(threshold)
        sat = {"<=": x <= t, "<": x < t, ">=": x >= t, ">": x > t}[op]
        if t == 0:
            head = None
        elif op in ("<=", "<"):
            head = round_value((t - x) / abs(t))
        else:
            head = round_value((x - t) / abs(t))
    return {"op": op, "threshold": threshold["claim_id"], "satisfied": bool(sat), "headroom": head}


__all__ = ["CONSTANTS", "CalcError", "FUNCS", "Outcome", "apply_test", "evaluate", "parse", "round_value"]
