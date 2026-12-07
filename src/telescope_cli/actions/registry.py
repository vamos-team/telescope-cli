"""닫힌 행동 목록(01의 "행동"). 이름 → 인자 검사 → 서명 반복 → 전제 조건 → 권한 순으로 본다.

- 행동은 모델과 어댑터를 부르지 않는다. 모델 판단이 더 필요하면 뒤따를 걸음 종류(`Follow`)를 돌려준다.
- 행동은 `claims.jsonl`, `rejected.jsonl`, `agenda.jsonl`, `pending.jsonl`에 쓰지 않는다. 요청만 돌려준다.
- `log/calls.jsonl`에 쓰는 함수는 `log_call` 하나다. `run`은 부르지 않는다. 호출자가 뒤따른 걸음이 끝난 뒤
  `follow`와 `read`의 `chunks_failed`, `chunks_skipped`, `redo`를 채워 한 번 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from .. import jsonl, labels
from ..search import catalog
from ..workspace import Workspace

LEVELS = ("ask", "collect", "auto")
NEEDS = (None, "collect", "auto")
BLANKS = ("queries", "text", "kind", "refs")
SKIPS = ("repeat", "precondition", "permission", "limit")
#: 다시 연 마디에서 `corpus_rev`가 바뀌면 같은 서명이라도 다시 돌릴 수 있는 행동(01의 "다시 찾기").
CORPUS_SENSITIVE = ("search", "read")


class UnknownAction(KeyError):
    """등록되지 않은 행동 이름."""


class ActionArgError(ValueError):
    """인자가 그 행동의 모양에 맞지 않는다."""


@dataclass(frozen=True)
class Follow:
    """뒤따를 걸음 종류와 그 입력."""

    step: str
    inputs: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Note:
    """다음 묶음에 넣을 한 줄. `label`은 거기 든 검색어, 구역, 마디 질문의 표시를 합친 값이다.

    `reason`은 거부 사유의 이름이다(가림 카드에는 이것만 들어간다).
    """

    text: str
    label: str
    reason: str | None = None


@dataclass
class ActionCtx:
    """행동을 부르는 쪽이 주는 것.

    - `step_label`: 빈칸을 채운 `choose` 걸음의 `record.label`. 모델이 쓴 검색어의 표시다.
    - `query_label`: 코드가 채운 검색어의 표시(재료의 표시를 합친 값). 있으면 `step_label`보다 앞선다.
    - `revisited`: 이번 실행에서 다시 연 마디인가(01의 "다시 찾기").
    - `chunk_chars`: `read`가 조각을 나눌 본문 글자 수(뒤따를 걸음의 예산에서 부르는 쪽이 정한다).
    """

    level: str = "ask"
    run_id: str | None = None
    step_id: str | None = None
    step_label: str | None = None
    query_label: str | None = None
    revisited: bool = False
    chunk_chars: int = 3000
    config: Any = None            # 사용자 설정(연결 장치의 키 환경 변수 이름)
    mode: str | None = None       # 그 주기를 시작할 때 읽은 전송 모드(`ctx.mode`)
    approved: bool = False        # 사용자가 승인한 요청을 실행한다
    counter_req: dict[str, Any] | None = None   # 반증 탐색의 범위(`loop.bounds.counter_requirement`, T10)


@dataclass
class ActionResult:
    call: dict[str, Any] | None = None
    follow: Follow | None = None
    claim_requests: list[dict[str, Any]] = field(default_factory=list)
    node_requests: list[dict[str, Any]] = field(default_factory=list)
    pending: dict[str, Any] | None = None
    skipped: str | None = None
    note: Note | None = None
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.skipped is None and (self.call is None or bool(self.call.get("ok")))


Precondition = Callable[[Workspace, Any, "dict[str, Any] | None", ActionCtx], "str | None"]


@dataclass(frozen=True)
class ActionSpec:
    """행동 하나.

    - `precondition(ws, node, args, ctx) -> 사유 | None`: `args`가 None이면 선택지를 늘어놓을 때다(인자와 무관한 것만 본다).
    - `run(ws, node, args, ctx) -> ActionResult`: `call`에는 행동별 필드(`hits`, `results`, `read`, `purpose`,
      `query_label`)만 채운다. 공통 필드는 `execute`가 채운다.
    - `signature_inputs(ws, node) -> 집합`: 인자가 없는 행동이 서명에 넣을 입력.
    - `sig_exclude`: 서명에서 뺄 인자(`ask_user`의 `text`).
    - `approvable`: 권한이 모자라도 실행하고 승인 요청을 돌려주는 행동(`propose_branch`).
    """

    name: str
    args: type[BaseModel]
    run: Callable[..., ActionResult]
    blanks: tuple[str, ...] = ()
    needs: str | None = None
    precondition: Precondition | None = None
    signature_inputs: Callable[[Workspace, Any], Any] | None = None
    sig_exclude: tuple[str, ...] = ()
    approvable: bool = False
    follows: str | None = None

    def __post_init__(self) -> None:
        if self.needs not in NEEDS:
            raise ValueError(f"권한 수준이 아니다: {self.needs!r}")
        bad = set(self.blanks) - set(BLANKS)
        if bad:
            raise ValueError(f"빈칸이 아니다: {sorted(bad)}")


_REGISTRY: dict[str, ActionSpec] = {}


def register(spec: ActionSpec) -> ActionSpec:
    _REGISTRY[spec.name] = spec
    return spec


def get(name: str) -> ActionSpec:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise UnknownAction(name) from None


def names() -> list[str]:
    return list(_REGISTRY)


# ---------------------------------------------------------------- 서명


def _normalize(name: str, args: dict[str, Any], exclude: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in sorted(args.items()):
        if k in exclude or v is None:
            continue
        if k == "queries" and isinstance(v, list):
            v = sorted({q.strip() for q in v if isinstance(q, str) and q.strip()})
        out[k] = v
    return out


def signature(node_id: str, name: str, args: dict[str, Any], inputs: Any = None,
              exclude: tuple[str, ...] = ()) -> str:
    """(마디, 행동, 정규화한 인자)의 해시 앞 8자리. 검색어는 앞뒤 공백을 빼고 정렬하고 중복을 뺀다."""
    payload: dict[str, Any] = {"node": node_id, "action": name, "args": _normalize(name, args or {}, exclude)}
    if inputs is not None:
        payload["inputs"] = sorted(inputs) if isinstance(inputs, (set, frozenset)) else inputs
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


def signature_for(ws: Workspace, node: Any, name: str, args: dict[str, Any]) -> str:
    """인자를 그 행동의 모양으로 맞춘 뒤(기본값 포함) 서명을 만든다. 모양이 틀린 인자는 받은 그대로 쓴다."""
    spec = get(name)
    try:
        args = check_args(spec, args)
    except ActionArgError:
        pass
    inputs = spec.signature_inputs(ws, node) if spec.signature_inputs is not None else None
    return signature(node.node_id, name, args, inputs, spec.sig_exclude)


def _counts(call: dict[str, Any]) -> bool:
    """실행한 것으로 세는 호출. 뒤따른 걸음이 실패했거나 다시 돌릴 조각이 남은 호출은 세지 않는다."""
    if not call.get("ok"):
        return False
    if call.get("follow") == "failed":
        # 뒤따른 걸음이 표시 검사로 막힌 호출은 서명을 소진한 것으로 본다(01의 "멈춤 조건", T07)
        return call.get("follow_reason") == "blocked_label"
    return not ((call.get("read") or {}).get("redo"))


def _only_skipped(call: dict[str, Any]) -> bool:
    rd = call.get("read") or {}
    return bool(rd.get("redo")) and not rd.get("chunks_failed")


def executed(ws: Workspace, node_id: str, *, revisited: bool = False,
             calls: list[dict[str, Any]] | None = None) -> set[str]:
    """이미 실행해 다시 돌리지 않을 서명.

    - 세는 호출이 하나라도 있으면 소진이다. 세지 않는 호출(뒤따른 걸음 실패, 남은 조각)도 2건이면 소진이다(재시도 1번).
    - 건너뛴 조각(`chunks_skipped`)만 남은 `read`는 횟수와 관계없이 이어 읽을 수 있다.
    - 다시 연 마디(`revisited`)에서 `search`와 `read`는 그 서명의 마지막 호출의 `corpus_rev`가 지금과 다르면 다시 돌릴 수 있다.
    - `search`는 다시 열지 않은 마디에서도 마지막 호출의 `corpus_rev`가 지금과 다르면 다시 돌릴 수 있다.
    """
    calls = calls if calls is not None else jsonl.read(ws.calls_file)
    by_sig: dict[str, list[dict[str, Any]]] = {}
    for c in calls:
        if c.get("node_id") == node_id and isinstance(c.get("signature"), str):
            by_sig.setdefault(c["signature"], []).append(c)
    rev = catalog.corpus_rev(ws)
    out: set[str] = set()
    # 거절된 승인 요청의 서명은 다시 내지 않는다(T08)
    for p in jsonl.fold_last(jsonl.read(ws.pending_file), "req_id").values():
        sig = (p.get("detail") or {}).get("signature")
        if p.get("node_id") == node_id and p.get("status") == "denied" and isinstance(sig, str):
            out.add(sig)
    for sig, recs in by_sig.items():
        last = recs[-1]
        if revisited and last.get("action") in CORPUS_SENSITIVE and last.get("corpus_rev") != rev:
            continue
        # 문서가 새로 들어온 뒤의 같은 `search`는 다시 돌릴 수 있다. 부재는 지금 문서 묶음의 탐색만 근거로 쓰기
        # 때문이다(03의 변경 기록 2026-12-07)
        if last.get("action") == "search" and last.get("corpus_rev") != rev:
            continue
        if last.get("action") == "read" and _only_skipped(last):
            continue
        if any(_counts(r) for r in recs) or len(recs) >= 2:
            out.add(sig)
    return out


# ---------------------------------------------------------------- 실행


def allowed(needs: str | None, level: str) -> bool:
    if level not in LEVELS:
        raise ValueError(f"권한 수준이 아니다: {level!r}")
    if needs is None:
        return True
    return LEVELS.index(level) >= LEVELS.index(needs)


def check_args(spec: ActionSpec, args: dict[str, Any] | BaseModel | None) -> dict[str, Any]:
    if isinstance(args, BaseModel):
        args = args.model_dump(mode="json")
    try:
        return spec.args.model_validate(args or {}).model_dump(mode="json")
    except ValidationError as e:
        raise ActionArgError(f"{spec.name}의 인자가 틀렸다: {e.errors()[0].get('msg')}") from None


def base_call(ws: Workspace, node: Any, name: str, sig: str, args: dict[str, Any], ctx: ActionCtx) -> dict[str, Any]:
    """02의 도구 호출 기록 한 줄의 틀. `call_id`와 `at`은 `log_call`이 붙인다."""
    return {
        "action": name, "purpose": None, "signature": sig, "args": args, "hits": [], "results": [],
        "read": None, "follow": None, "external": False, "query_label": node.label, "approved": "n/a",
        "corpus_rev": catalog.corpus_rev(ws), "ok": True, "error": None, "seconds": 0.0,
        "node_id": node.node_id, "run_id": ctx.run_id, "step_id": ctx.step_id,
    }


def execute(ws: Workspace, node: Any, name: str, args: dict[str, Any] | BaseModel | None, level: str,
            ctx: ActionCtx | None = None) -> ActionResult:
    """행동 하나를 실행한다(파일을 쓰지 않는다). 걸리면 실행하지 않고 `skipped`와 사유(`note`)를 돌려준다."""
    ctx = ctx or ActionCtx(level=level)
    ctx.level = level
    spec = get(name)
    clean = check_args(spec, args)
    sig = signature_for(ws, node, name, clean)
    if sig in executed(ws, node.node_id, revisited=ctx.revisited):
        return ActionResult(skipped="repeat", note=Note(f"{name}: 이미 실행한 선택이다", labels.PUBLIC, "repeat"),
                            data={"signature": sig})
    if spec.precondition is not None:
        why = spec.precondition(ws, node, clean, ctx)
        if why is not None:
            return ActionResult(skipped="precondition", note=Note(f"{name}: {why}", node.label, "precondition"),
                                data={"signature": sig})
    if not allowed(spec.needs, level) and not spec.approvable:
        return ActionResult(skipped="permission",
                            note=Note(f"{name}: 권한 수준 {level}로는 할 수 없다", labels.PUBLIC, "permission"),
                            data={"signature": sig})
    started = time.monotonic()
    call = base_call(ws, node, name, sig, clean, ctx)
    try:
        result = spec.run(ws, node, clean, ctx)
    except (OSError, ValueError, RuntimeError) as e:
        # 오류 글은 기록에만 남는다. 묶음(note)에는 성공 여부만 들어간다
        call.update(ok=False, error=f"{type(e).__name__}: {e}"[:300], seconds=time.monotonic() - started)
        return ActionResult(call=call, note=Note(f"{name}: 실패", labels.PUBLIC, "error"), data={"signature": sig})
    call.update(result.call or {})
    call["seconds"] = time.monotonic() - started
    # 승인 대기로 미룬 행동은 실행하지 않았으므로 호출 기록을 남기지 않는다(서명은 대기 줄의 detail에 남는다)
    result.call = None if result.data.get("deferred") else call
    result.data.setdefault("signature", sig)
    return result


def log_call(ws: Workspace, record: dict[str, Any]) -> str:
    """`log/calls.jsonl`에 한 줄을 추가하고 번호를 돌려준다. 이 파일에 쓰는 유일한 함수다."""
    rec = {k: v for k, v in record.items() if k not in ("call_id", "at")}
    if rec.get("query_label") is not None:
        labels.check(rec["query_label"])
    ws.log_dir.mkdir(parents=True, exist_ok=True)
    return jsonl.append_new(ws.calls_file, "call_id", "call", rec)


def finish_read(call: dict[str, Any], *, failed: list[int] = (), follow: str | None = None) -> dict[str, Any]:
    """뒤따른 걸음이 끝난 뒤 `read`의 실패 조각을 `redo`에 더하고 `follow`를 적는다(호출자가 `log_call` 전에 부른다)."""
    out = dict(call)
    rd = dict(out.get("read") or {})
    if rd:
        failed = sorted(set(failed))
        rd["chunks_failed"] = len(failed)
        rd["redo"] = sorted(set(rd.get("redo") or []) | set(failed))
        out["read"] = rd
    if follow is not None:
        out["follow"] = follow
    return out


__all__ = [
    "ActionArgError", "ActionCtx", "ActionResult", "ActionSpec", "Follow", "Note", "UnknownAction", "allowed",
    "base_call", "check_args", "execute", "executed", "finish_read", "get", "log_call", "names", "register",
    "signature", "signature_for",
]
