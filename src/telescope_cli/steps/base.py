"""걸음 실행기(01의 "걸음의 공통 처리").

순서: `gate.route`로 별칭과 가림 보기 여부 정하기 → 관문 → 호출 → `extract_json` → 스키마 검사 → 뜻 검사 →
항목 단위 수용 → 한 번 재시도 → 결과. 이 모듈은 파일을 쓰지 않는다. 실행 기록 한 줄(`record`)은 호출자가
`runlog.write_step`으로 쓴다. 실패를 빈 성공으로 바꾸지 않는다.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
import typing
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from .. import jsonl, labels
from ..config import Config, ConfigError, prompt_bundle_dir, prompts_root
from ..llm import gate
from ..llm.base import LLM, LLMError, Reply, make
from ..llm.json_repair import extract_json
from ..workspace import Settings, Workspace
from .bundle import Bundle, Handles, budget

#: 프롬프트 묶음의 뿌리. `config.data_dir()/prompts`다. 테스트는 `StepCtx.prompts_root`로 바꾼다.
PROMPTS_ROOT = prompts_root()
#: 재시도 사유가 될 수 있는 실패. 전송 오류와 관문 차단은 다시 부르지 않는다.
RETRYABLE = ("empty", "not_json", "schema", "bad_handle", "out_of_list", "bad_text", "repeat")
OUTCOMES = ("ok", "partial", "failed", "aborted")


@dataclass(frozen=True)
class StepSpec:
    """걸음 종류 하나. `check(item, handles, ctx) -> fail_reason | None`은 공통 검사 뒤의 뜻 검사다.

    - `schema`: 출력 전체의 pydantic 모델. `list_field`가 있으면 그 필드는 `list[항목 모델]`이다.
    - `handle_fields`: 항목(목록이 없으면 출력 전체)에서 번호표의 번호여야 하는 필드. 값이 목록이면 모두 본다.
      `None` 값은 보지 않는다. 받은 항목에서는 실제 식별자로 바꾼다.
    - `choices`: 닫힌 목록인 필드와 허용 값.
    - `list_max`: 목록의 길이 상한. 넘으면 앞에서부터 상한까지만 본다.
    - `handle_values`: 번호 대신 허용하는 낱말(예: `none`, `new`, `unsure`).
    - `gate_type`: 관문이 볼 걸음 종류. 없으면 `type`이다. 프롬프트 파일 이름이 걸음 종류와 다른 시험용 대역만 쓴다.
    """

    type: str
    role: str
    schema: type[BaseModel]
    list_field: str | None = None
    check: Callable[[dict[str, Any], Handles, "StepCtx"], str | None] | None = None
    handle_fields: tuple[str, ...] = ()
    choices: dict[str, tuple[str, ...]] = field(default_factory=dict)
    list_max: int | None = None
    handle_values: tuple[str, ...] = ()
    gate_type: str | None = None

    def __post_init__(self) -> None:
        if (self.gate_type or self.type) not in gate.STEP_TYPES:
            raise ValueError(f"모르는 걸음 종류다: {self.gate_type or self.type!r}")
        if self.list_field is not None:
            if self.list_field not in self.schema.model_fields:
                raise ValueError(f"{self.schema.__name__}에 목록 필드 {self.list_field}가 없다")
            self.item_model()

    @property
    def step_type(self) -> str:
        return self.gate_type or self.type

    def item_model(self) -> type[BaseModel] | None:
        if self.list_field is None:
            return None
        ann = self.schema.model_fields[self.list_field].annotation
        args = typing.get_args(ann)
        model = args[0] if args else None
        if not (isinstance(model, type) and issubclass(model, BaseModel)):
            raise ValueError(f"{self.schema.__name__}.{self.list_field}는 list[pydantic 모델]이어야 한다")
        return model


@dataclass
class StepCtx:
    """걸음을 부르는 쪽이 주는 것. `mode`와 `settings`는 그 주기를 시작할 때 읽은 값이다."""

    ws: Workspace
    config: Config
    settings: Settings
    mode: str
    run_id: str | None = None
    step_id: str | None = None
    node_id: str | None = None
    make_llm: Callable[[str], LLM] | None = None
    prompts_root: Path | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    #: 이 걸음이 쓸 수 있는 모델 호출 수(실행 한도의 남은 수). 다시 시키기 전에 본다. None이면 보지 않는다.
    calls_left: int | None = None

    def llm(self, alias: str) -> LLM:
        return self.make_llm(alias) if self.make_llm is not None else make(alias, self.config)


@dataclass
class StepResult:
    outcome: str
    fail_reason: str | None
    items: list[dict[str, Any]]
    dropped: list[tuple[dict[str, Any], str]]
    calls: int
    model: str | None
    prompt_hash: str | None
    record: dict[str, Any]
    output: dict[str, Any] | None = None
    # 통과한 항목의 번호를 풀기 전 모양. `items`와 순서가 같다(번호로 다시 풀어야 하는 걸음이 쓴다)
    raw_items: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------- 프롬프트


def load_prompt(alias: str, type_: str, config: Config, root: Path | None = None) -> tuple[str, str]:
    """`prompts/<묶음>/<type>.md`. 묶음이 절대 경로면 그 폴더다. 해시는 파일 sha256의 앞 6자리다(02)."""
    bundle_name = config.model(alias).prompts
    path = prompt_bundle_dir(bundle_name, root or PROMPTS_ROOT) / f"{type_}.md"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise ConfigError(f"프롬프트 파일이 없다: {bundle_name}/{type_}.md (별칭 {alias})") from None
    return raw.decode("utf-8"), hashlib.sha256(raw).hexdigest()[:6]


def _schema_text(spec: StepSpec) -> str:
    return json.dumps(spec.schema.model_json_schema(), ensure_ascii=False, sort_keys=True)


def _system(prompt: str, spec: StepSpec, notes: str | None) -> str:
    parts = [prompt.rstrip(), "출력은 아래 JSON 스키마를 따르는 JSON 객체 하나다.\n" + _schema_text(spec)]
    if notes:
        parts.append(notes.rstrip())
    return "\n\n".join(parts)


def _notes(ws: Workspace) -> str | None:
    try:
        text = ws.notes_md.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return text if text.strip() else None


def _run_steps(ws: Workspace, run_id: str | None) -> list[dict[str, Any]]:
    if not run_id or not ws.run_file(run_id).exists():
        return []
    return [r for r in jsonl.read(ws.run_file(run_id)) if r.get("event") == "step"]


# ---------------------------------------------------------------- 검사


class _Invalid(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _resolve_handles(obj: dict[str, Any], spec: StepSpec, handles: Handles) -> dict[str, Any]:
    """공통 뜻 검사. 번호는 번호표에, 닫힌 목록의 값은 목록 안에. 통과하면 번호를 실제 식별자로 바꾼 사본."""
    out = dict(obj)
    for name in spec.handle_fields:
        if name not in out or out[name] is None:
            continue
        value = out[name]
        values = value if isinstance(value, list) else [value]
        real = []
        for v in values:
            if isinstance(v, str) and v in spec.handle_values:
                real.append(v)
                continue
            r = handles.resolve(v) if isinstance(v, str) else None
            if r is None:
                raise _Invalid("bad_handle")
            real.append(r)
        out[name] = real if isinstance(value, list) else real[0]
    for name, allowed in spec.choices.items():
        if name not in out or out[name] is None:
            continue
        value = out[name]
        for v in value if isinstance(value, list) else [value]:
            if v not in allowed:
                raise _Invalid("out_of_list")
    return out


def _check_one(obj: dict[str, Any], spec: StepSpec, handles: Handles, ctx: StepCtx) -> dict[str, Any]:
    resolved = _resolve_handles(obj, spec, handles)
    if spec.check is not None:
        reason = spec.check(obj, handles, ctx)
        if reason is not None:
            if reason not in RETRYABLE:
                raise ValueError(f"뜻 검사가 모르는 사유를 냈다: {reason!r}")
            raise _Invalid(reason)
    return resolved


@dataclass
class _Parsed:
    output: dict[str, Any] | None
    items: list[dict[str, Any]]
    dropped: list[tuple[dict[str, Any], str]]
    fail_reason: str | None
    item_reasons: list[tuple[int, str]]
    raw_items: list[dict[str, Any]] = field(default_factory=list)


def _evaluate(text: str, spec: StepSpec, handles: Handles, ctx: StepCtx) -> _Parsed:
    if not text or not text.strip():
        return _Parsed(None, [], [], "empty", [])
    data = extract_json(text)
    if data is None:
        return _Parsed(None, [], [], "not_json", [])
    item_model = spec.item_model()
    if item_model is None:
        try:
            model = spec.schema.model_validate(data)
        except ValidationError:
            return _Parsed(data, [], [], "schema", [])
        obj = model.model_dump(mode="json")
        try:
            return _Parsed(data, [_check_one(obj, spec, handles, ctx)], [], None, [], [obj])
        except _Invalid as e:
            return _Parsed(data, [], [(obj, e.reason)], e.reason, [])
    raw_list = data.get(spec.list_field)
    if not isinstance(raw_list, list):
        return _Parsed(data, [], [], "schema", [])
    if spec.list_max is not None:
        raw_list = raw_list[:spec.list_max]
    valid_raw: list[tuple[int, dict[str, Any]]] = []      # (출력에서의 순번, 항목)
    dropped: list[tuple[dict[str, Any], str]] = []
    reasons: list[tuple[int, str]] = []
    for idx, raw in enumerate(raw_list, 1):
        try:
            item = item_model.model_validate(raw).model_dump(mode="json")
        except ValidationError:
            dropped.append((raw if isinstance(raw, dict) else {"value": raw}, "schema"))
            reasons.append((idx, "schema"))
            continue
        valid_raw.append((idx, item))
    try:
        spec.schema.model_validate({**data, spec.list_field: [it for _, it in valid_raw]})
    except ValidationError:
        return _Parsed(data, [], dropped, "schema", reasons)
    accepted = []
    accepted_raw = []
    for idx, item in valid_raw:
        try:
            accepted.append(_check_one(item, spec, handles, ctx))
            accepted_raw.append(item)
        except _Invalid as e:
            dropped.append((item, e.reason))
            reasons.append((idx, e.reason))
    if raw_list and not accepted:
        # 전체가 무효다. 가장 많이 나온 사유(같으면 먼저 나온 것)로 다시 시킨다
        common = Counter(r for _, r in reasons).most_common()
        top = max(c for _, c in common)
        first = next(r for _, r in reasons if dict(common)[r] == top)
        return _Parsed(data, [], dropped, first, reasons)
    return _Parsed(data, accepted, dropped, None, reasons, accepted_raw)


def _retry_note(parsed: _Parsed) -> str:
    """다시 시킬 때 붙이는 글. 사유의 이름과 항목 순번뿐이다(뜻 검사의 detail, 식별자, 위치 문자열은 넣지 않는다)."""
    lines = [f"앞의 출력은 거부되었다. 사유: {parsed.fail_reason}"]
    if parsed.item_reasons:
        lines.append("항목별 사유: " + ", ".join(f"{i}번 {r}" for i, r in parsed.item_reasons))
    lines.append("스키마와 번호표를 지켜 JSON 객체 하나만 다시 낸다.")
    return "\n".join(lines)


# ---------------------------------------------------------------- 실행


def _record(spec: StepSpec, ctx: StepCtx, **fields: Any) -> dict[str, Any]:
    rec = {
        "event": "step", "step_id": ctx.step_id, "type": spec.step_type, "role": spec.role, "node_id": ctx.node_id,
        "model": None, "external": False, "prompt_hash": None, "label": None, "mode": ctx.mode, "masked": False,
        "masked_count": 0, "options_blocked": None, "options_cut": None, "handles": {}, "messages": [], "output": None,
        "tokens_in": None, "tokens_out": None, "seconds": 0.0, "retried": False, "outcome": "failed",
        "fail_reason": None,
    }
    rec.update(fields)
    return rec


def _add(a: int | None, b: int | None) -> int | None:
    if a is None and b is None:
        return None
    return (a or 0) + (b or 0)


def run_step(spec: StepSpec, bundle: Bundle, ctx: StepCtx) -> StepResult:
    started = time.monotonic()
    handles = bundle.handles
    if bundle.meta:
        # 걸음 모듈이 묶음에 남긴 뜻 검사의 재료. 부르는 쪽이 준 extra가 앞선다
        ctx = dataclasses.replace(ctx, extra={**bundle.meta, **ctx.extra})

    # 1. 갈 곳. 막히면 모델을 부르지 않는다
    try:
        rt = gate.route(spec.step_type, spec.role, bundle, ctx.mode, ctx.settings, ctx.config)
    except gate.GateBlocked as e:
        rec = _record(spec, ctx, outcome="failed", fail_reason=e.reason, handles=handles.as_dict(),
                      label=bundle.label, seconds=time.monotonic() - started)
        return StepResult("failed", e.reason, [], [], 0, None, None, rec)
    conf = ctx.config.model(rt.alias)
    # 뜻 검사가 가림 보기 여부를 알게 한다(가림 보기에서 보이지 않던 선택지를 고르면 out_of_list)
    ctx = dataclasses.replace(ctx, extra={**ctx.extra, "masked": rt.masked})
    view = bundle.masked_view() if rt.masked else bundle
    prompt, prompt_hash = load_prompt(rt.alias, spec.type, ctx.config, ctx.prompts_root)
    # 미정: U41 — 외부 전송 별칭으로 가는 호출에는 NOTES.md를 붙이지 않는다
    notes = None if conf.external else _notes(ctx.ws)
    # 25%는 프롬프트와 스키마만 본다(실행 전의 설정 검사). NOTES.md까지 든 전체 크기는 관문의 over_budget이 본다
    budget(conf, _system(prompt, spec, None))
    system = _system(prompt, spec, notes)
    sent_label = labels.merge([view.label, labels.NOTES]) if notes else view.label
    schema_json = spec.schema.model_json_schema()
    user = view.text()
    run_steps = _run_steps(ctx.ws, ctx.run_id)
    llm = ctx.llm(rt.alias)
    base_fields = dict(model=rt.alias, external=bool(conf.external), prompt_hash=prompt_hash, label=sent_label,
                       masked=rt.masked, masked_count=view.masked_count if rt.masked else 0)

    calls = 0
    tokens_in = tokens_out = None
    parsed: _Parsed | None = None
    messages: list[dict[str, str]] = []
    for attempt in (1, 2):
        if attempt == 2 and ctx.calls_left is not None and calls >= ctx.calls_left:
            break       # 모델 호출 한도: 다시 시키지 않는다
        content = user if attempt == 1 or parsed is None else user + "\n\n" + _retry_note(parsed)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
        try:
            sent = gate.send(view, rt.alias, ctx.ws, ctx.config, llm, messages=messages, schema=schema_json,
                             mode=ctx.mode, settings=ctx.settings, label=sent_label, run_steps=run_steps)
            reply: Reply = sent.reply
        except gate.GateBlocked as e:
            # 관문 차단은 다시 부르지 않는다
            rec = _record(spec, ctx, outcome="failed", fail_reason=e.reason, handles=handles.as_dict(),
                          messages=messages, tokens_in=tokens_in, tokens_out=tokens_out, retried=attempt == 2,
                          seconds=time.monotonic() - started, **base_fields)
            return StepResult("failed", e.reason, [], parsed.dropped if parsed else [], calls, rt.alias,
                              prompt_hash, rec)
        except LLMError as e:
            calls += 1
            if e.kind == "transport":
                rec = _record(spec, ctx, outcome="failed", fail_reason="transport", handles=handles.as_dict(),
                              messages=messages, tokens_in=tokens_in, tokens_out=tokens_out, retried=attempt == 2,
                              seconds=time.monotonic() - started, **base_fields)
                return StepResult("failed", "transport", [], [], calls, rt.alias, prompt_hash, rec)
            reply = Reply(text="")
        else:
            calls += 1
        tokens_in = _add(tokens_in, reply.tokens_in)
        tokens_out = _add(tokens_out, reply.tokens_out)
        text = reply.text or ""
        parsed = _evaluate(text, spec, handles, ctx)
        if parsed.fail_reason is None:
            outcome = "partial" if parsed.dropped else "ok"
            rec = _record(spec, ctx, outcome=outcome, fail_reason=None, handles=handles.as_dict(),
                          messages=messages, output=parsed.output, tokens_in=tokens_in, tokens_out=tokens_out,
                          retried=attempt == 2, seconds=time.monotonic() - started, **base_fields)
            return StepResult(outcome, None, parsed.items, parsed.dropped, calls, rt.alias, prompt_hash, rec,
                              output=parsed.output, raw_items=parsed.raw_items)
    assert parsed is not None
    rec = _record(spec, ctx, outcome="failed", fail_reason=parsed.fail_reason, handles=handles.as_dict(),
                  messages=messages, output=parsed.output, tokens_in=tokens_in, tokens_out=tokens_out,
                  retried=calls >= 2,
                  seconds=time.monotonic() - started, **base_fields)
    return StepResult("failed", parsed.fail_reason, [], parsed.dropped, calls, rt.alias, prompt_hash, rec,
                      output=parsed.output)


__all__ = ["OUTCOMES", "PROMPTS_ROOT", "RETRYABLE", "StepCtx", "StepResult", "StepSpec", "load_prompt", "run_step"]
