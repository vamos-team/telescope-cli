"""전송 관문. 모델을 부르는 길은 `send` 하나다(01의 "모델을 부르는 길").

- `route`: 01의 "전송 모드와 가림 보기" 표를 옮긴 순수 함수. 파일을 읽지 않고 모드를 인자로 받는다.
- `check_label`: 표시와 나가는 곳만 보는 순수 함수. `actions.source`(T08)도 같은 함수로 검색어를 본다.
- `send`: 호출 직전에 세 검사(외부 전송 허용, 표시, 크기)를 하고, 외부 전송이면 `tele.toml`의 모드를 한 번 더 본다.
  막히면 어댑터를 부르지 않고 `GateBlocked`를 낸다. 다시 돌리는 것은 없다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Iterable

from .. import labels
from ..config import Config
from ..workspace import ROLES, Settings, Workspace
from .base import LLM, Reply

if TYPE_CHECKING:
    from ..steps.bundle import Bundle

#: 걸음 종류 13개(01). 걸음 종류의 목록은 이 모듈 한 곳에만 둔다.
STEP_TYPES = (
    "interpret", "plan", "choose", "extract", "pick_cells", "read_attrs", "resolve",
    "match", "calc", "estimate", "propose", "relate", "synthesize",
)
#: 가림 보기로 외부 모델에 보낼 수 있는 걸음(진행을 정하는 걸음).
MASKABLE = ("interpret", "plan", "choose")
#: 걸음의 대상 마디가 internal이면 가리지 않고 internal_model로 보내는 걸음(03의 U45).
FOCUS_STEPS = ("plan", "choose")

BLOCK_REASONS = ("external_not_allowed", "blocked_label", "over_budget")


class GateBlocked(Exception):
    """관문이 막았다. 어댑터는 불리지 않았다. `reason`은 02의 `fail_reason` 이름이다."""

    def __init__(self, reason: str, message: str = ""):
        if reason not in BLOCK_REASONS:
            raise ValueError(f"관문의 사유가 아니다: {reason!r}")
        super().__init__(message or reason)
        self.reason = reason


@dataclass(frozen=True)
class Route:
    alias: str
    masked: bool


@dataclass(frozen=True)
class Sent:
    """`send`가 실제로 한 일. 실행 기록의 `step` 줄에 들어간다."""

    reply: Reply
    alias: str
    external: bool
    masked: bool
    masked_count: int
    mode: str
    tokens_estimated: int


def check_label(label: str, external: bool) -> str | None:
    """표시가 internal이고 나가는 곳이 외부이면 `blocked_label`. 그 밖에는 None."""
    labels.check(label)
    if label == labels.INTERNAL and external:
        return "blocked_label"
    return None


def _internal(settings: Settings, why: str) -> Route:
    if not settings.internal_model:
        raise GateBlocked("blocked_label", f"{why}. internal_model이 없어 보낼 곳이 없다")
    return Route(settings.internal_model, False)


def route(step_type: str, role: str, bundle: "Bundle", mode: str, settings: Settings, config: Config) -> Route:
    """갈 별칭과 가림 보기 여부. 01의 표 여섯 줄을 그대로 옮긴다. 파일을 읽지 않는다."""
    if step_type not in STEP_TYPES:
        raise ValueError(f"모르는 걸음 종류다: {step_type!r}")
    if role not in ROLES:
        raise ValueError(f"모르는 역할이다: {role!r}")
    if mode == "local":
        # 표 1줄: local에서는 모든 걸음이 internal_model로 간다
        return _internal(settings, "local 모드다")
    if mode != "external":
        raise ValueError(f"전송 모드는 external 또는 local이다: {mode!r}")
    alias = settings.model_for(role)
    if not config.model(alias).external:
        return Route(alias, False)                      # 표 3줄: 역할의 별칭이 외부 전송이 아니다
    if bundle.label == labels.PUBLIC:
        return Route(alias, False)                      # 표 2줄: 묶음이 public이다
    focus = bundle.focus_label
    if step_type in FOCUS_STEPS and focus == labels.INTERNAL:
        # 표 4줄: 대상 마디가 internal이면 가리지 않고 internal_model. 없으면 모델을 부르지 않는다
        # 미정: U45
        return _internal(settings, f"{step_type}의 대상이 internal이다")
    if step_type in MASKABLE and focus == labels.PUBLIC:
        return Route(alias, True)                       # 표 5줄: 대상은 public, 주변만 internal → 가림 보기
    # 표 6줄: 그 밖의 걸음(또는 대상의 표시를 모르는 걸음)의 internal 묶음
    return _internal(settings, f"{step_type}의 묶음이 internal이다")


# ---------------------------------------------------------------- 크기


def _message_chars(messages: Iterable[dict[str, Any]]) -> int:
    return sum(len(str(m.get("content", ""))) for m in messages)


def estimate_tokens(text: str, alias: str, config: Config, run_steps: Iterable[dict[str, Any]] | None = None) -> int:
    """글자 수 ÷ 비율. 같은 실행의 `step` 사건에 실제 `tokens_in`이 있으면 그 비율의 평균을 쓴다."""
    ratio = float(config.model(alias).chars_per_token)
    seen = []
    for rec in run_steps or ():
        if rec.get("event") != "step" or rec.get("model") != alias:
            continue
        t = rec.get("tokens_in")
        msgs = rec.get("messages")
        if not isinstance(t, int) or isinstance(t, bool) or t <= 0 or not isinstance(msgs, list):
            continue
        # 재시도한 걸음의 tokens_in은 두 호출의 합이라 메시지 한 벌과 짝이 맞지 않는다
        if rec.get("retried"):
            continue
        chars = _message_chars(m for m in msgs if isinstance(m, dict))
        if chars > 0:
            seen.append(chars / t)
    if seen:
        ratio = sum(seen) / len(seen)
    return int(math.ceil(len(text) / ratio)) if text else 0


def send(bundle: "Bundle", alias: str, ws: Workspace, config: Config, llm: LLM, *, messages: list[dict[str, str]],
         schema: dict[str, Any], mode: str, settings: Settings, label: str | None = None,
         run_steps: Iterable[dict[str, Any]] | None = None) -> Sent:
    """`bundle`은 실제로 보낼 묶음(가림 보기면 그 보기)이고 `messages`는 그것으로 만든 메시지다.

    `label`은 묶음 밖에서 붙인 글의 표시다(`NOTES.md`를 붙였으면 internal). 묶음의 표시와 합친다.
    `mode`와 `settings`는 그 주기를 시작할 때 읽은 값(`ctx.mode`)이다.
    """
    conf = config.model(alias)
    if getattr(llm, "alias", alias) != alias:
        raise ValueError(f"어댑터의 별칭({getattr(llm, 'alias', None)})이 정한 별칭({alias})과 다르다")
    external = bool(conf.external)
    if label is not None:
        labels.check(label)
    # 부르는 쪽의 표시는 묶음의 표시를 올릴 수만 있다(NOTES.md). 낮추지 못한다
    sent_label = labels.merge([bundle.label, label]) if label is not None else bundle.label
    # 1. 외부 전송 허용
    if external and (not settings.allow_external or mode == "local"):
        raise GateBlocked("external_not_allowed", f"{alias}는 외부 전송 별칭인데 외부 전송이 막혀 있다")
    # 2. 표시
    if bundle.is_masked and bundle.label != labels.PUBLIC:
        raise GateBlocked("blocked_label", "가림 보기의 표시가 public이 아니다")
    reason = check_label(sent_label, external)
    if reason:
        raise GateBlocked(reason, f"internal 글을 외부 전송 별칭 {alias}로 보내지 않는다")
    # 3. 크기
    text = "\n".join(str(m.get("content", "")) for m in messages)
    tokens = estimate_tokens(text, alias, config, run_steps)
    if tokens > conf.max_input_tokens:
        raise GateBlocked("over_budget", f"추정 토큰 {tokens}가 {alias}의 입력 상한 {conf.max_input_tokens}를 넘는다")
    # 외부로 나가기 직전에 tele.toml의 모드를 한 번 더 본다. 막는 데만 쓰고 별칭을 다시 정하지 않는다.
    if external:
        now = ws.settings
        if now.mode == "local" or not now.allow_external:
            raise GateBlocked("external_not_allowed", "tele.toml의 전송 모드가 local로 바뀌었다")
    reply = llm.complete(messages, schema)
    return Sent(reply=reply, alias=alias, external=external, masked=bundle.is_masked,
                masked_count=bundle.masked_count, mode=mode, tokens_estimated=tokens)


__all__ = [
    "BLOCK_REASONS", "FOCUS_STEPS", "GateBlocked", "MASKABLE", "Route", "STEP_TYPES", "Sent", "check_label",
    "estimate_tokens", "route", "send",
]
