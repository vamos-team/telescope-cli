"""실행 기록(runs/<run_id>.jsonl). 02의 "실행 기록"."""

from __future__ import annotations

import json
import os
from typing import Any

from . import ids, jsonl
from .config import Config, load_config, read_key
from .workspace import Workspace

STAGES = ("intake", "recall", "agenda", "review", "investigate", "synthesize", "paused", "done")
STOP_REASONS = (
    "all_closed", "limit_calls", "limit_fetch", "limit_cost",
    "no_new_claims", "waiting_user", "user_stop", "materiality_bounded",
)
EVENTS = (
    "run_start", "stage", "step", "action", "claims", "node",
    "user_op", "approval", "mode", "revisit", "cut", "bound", "budget", "run_end",
)
#: 이 길이보다 짧은 환경 변수 값은 우연한 일치가 많아 검사하지 않는다.
MIN_SECRET_LEN = 6


class SecretLeakError(ValueError):
    """기록하려는 값에 키가 들어 있다. 오류 글에는 키 값을 넣지 않는다."""


class Run:
    def __init__(self, ws: Workspace, run_id: str, key_envs: list[str]):
        self.ws = ws
        self.run_id = run_id
        self.path = ws.run_file(run_id)
        self._key_envs = list(key_envs)

    def __repr__(self) -> str:
        return f"Run({self.run_id!r})"

    def _guard(self, record: dict[str, Any]) -> None:
        text = json.dumps(record, ensure_ascii=False, default=str)
        for env in self._key_envs:
            value = read_key(env)
            if value and len(value) >= MIN_SECRET_LEN and value in text:
                raise SecretLeakError(f"기록하려는 값에 환경 변수 {env}의 값이 들어 있어 쓰지 않았다")

    def _write(self, record: dict[str, Any]) -> dict[str, Any]:
        self._guard(record)
        return jsonl.append(self.path, record)

    def event(self, name: str, /, **fields: Any) -> dict[str, Any]:
        if name not in EVENTS:
            raise ValueError(f"모르는 사건이다: {name!r}")
        if name == "stage":
            _check_stage(fields)
        if name == "run_end":
            _check_end(fields)
        if name == "run_start":
            raise ValueError("run_start는 start_run만 쓴다")
        return self._write({"event": name, **fields})

    def stage(self, from_: str | None, to: str, reason: str) -> dict[str, Any]:
        return self.event("stage", **{"from": from_, "to": to, "reason": reason})

    # ---- T07의 사건 쓰기. 모양은 02의 "실행 기록"이다

    def action(self, step_id: str | None, name: str, call_id: str | None, skipped: str | None = None,
               **extra: Any) -> dict[str, Any]:
        return self.event("action", **{"step_id": step_id, "name": name, "call_id": call_id, "skipped": skipped,
                                       **extra})

    def claims(self, step_id: str | None, added: list[str], rejected: int, **extra: Any) -> dict[str, Any]:
        """`reused`(선택): 같은 위치의 사실이 이미 있어 새로 적지 않고 갈음한 주장 번호."""
        return self.event("claims", step_id=step_id, added=list(added), rejected=int(rejected), **extra)

    def node(self, node_id: str, from_: str | None, to: str, reason: str | None, **extra: Any) -> dict[str, Any]:
        return self.event("node", node_id=node_id, **{"from": from_}, to=to, reason=reason, **extra)

    def user_op(self, op: str, args: dict[str, Any], interpreted_from: str | None = None) -> dict[str, Any]:
        return self.event("user_op", op=op, args=dict(args), interpreted_from=interpreted_from)

    def approval(self, req_id: str, decision: str) -> dict[str, Any]:
        return self.event("approval", req_id=req_id, decision=decision)

    def mode(self, from_: str | None, to: str) -> dict[str, Any]:
        return self.event("mode", **{"from": from_}, to=to)

    def revisit(self, node_ids: list[str], trigger: str, **extra: Any) -> dict[str, Any]:
        return self.event("revisit", node_ids=list(node_ids), trigger=trigger, **extra)

    def cut(self, rule: str, **extra: Any) -> dict[str, Any]:
        """02의 `cut` 사건. `cut_id`(`<run_id>:cut<4자리>`)는 실행 안에서 순서대로 매긴다. `label`이 없으면 internal."""
        n = len(events(self.ws, self.run_id, "cut")) + 1
        fields = {"cut_id": f"{self.run_id}:cut{n:04d}", "step_id": None, "node_id": None, "proposed": None,
                  "basis": [], "value": None, "threshold": None, **extra}
        fields["label"] = extra.get("label") or "internal"
        return self.event("cut", rule=rule, **fields)

    def bound(self, **fields: Any) -> dict[str, Any]:
        """02의 `bound` 사건(T09): 판단 주체, 기준치, M·PM·CT, 상태, 출처 등급, 원인, 표시."""
        return self.event("bound", **fields)

    def end(self, stop_reason: str, counts: dict[str, int], cost: Any = "0", seconds: float = 0.0,
            **extra: Any) -> dict[str, Any]:
        return self.event(
            "run_end",
            stop_reason=stop_reason,
            **extra,
            counts=dict(counts),
            cost=jsonl.num_str(cost) if not isinstance(cost, str) else jsonl.num_str(jsonl.to_decimal(cost)),
            seconds=float(seconds),
        )


def _check_stage(fields: dict[str, Any]) -> None:
    for key in ("from", "to", "reason"):
        if key not in fields:
            raise ValueError(f"stage 사건에 {key}가 없다")
    src, dst = fields["from"], fields["to"]
    if src is not None and src not in STAGES:
        raise ValueError(f"모르는 단계다: {src!r}")
    if dst not in STAGES:
        raise ValueError(f"모르는 단계다: {dst!r}")
    if not isinstance(fields["reason"], str) or not fields["reason"]:
        raise ValueError("stage 사건의 reason이 비었다")


def _check_end(fields: dict[str, Any]) -> None:
    reason = fields.get("stop_reason")
    if reason not in STOP_REASONS:
        raise ValueError(f"목록에 없는 stop_reason이다: {reason!r}. 목록: {', '.join(STOP_REASONS)}")
    if not isinstance(fields.get("counts"), dict):
        raise ValueError("run_end 사건의 counts는 객체여야 한다")


def _allocate_run_id(ws: Workspace) -> str:
    ws.runs_dir.mkdir(parents=True, exist_ok=True)
    while True:
        best = None
        best_n = 0
        for p in ws.runs_dir.glob("r-*.jsonl"):
            try:
                n = ids.id_number("run", p.stem)
            except ValueError:
                continue
            if n > best_n:
                best_n, best = n, p.stem
        run_id = ids.next_id("run", best)
        try:
            fd = os.open(ws.run_file(run_id), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            continue  # 다른 프로세스가 먼저 잡았다
        os.close(fd)
        return run_id


def start_run(
    ws: Workspace,
    *,
    root: str | None,
    roles: dict[str, str],
    prompt_hashes: dict[str, str],
    resumed_from: str | None = None,
    config: Config | None = None,
) -> Run:
    settings = ws.settings
    config = config if config is not None else load_config()
    run = Run(ws, _allocate_run_id(ws), config.key_env_names())
    run._write(
        {
            "event": "run_start",
            "run_id": run.run_id,
            "root": root,
            "as_of": settings.as_of,
            "permission": settings.permission,
            "mode": settings.mode,
            "limits": settings.limits.model_dump(),
            "roles": dict(roles),
            "prompt_hashes": dict(prompt_hashes),
            "resumed_from": resumed_from,
        }
    )
    return run


#: 02의 `step` 사건이 가지는 필드.
STEP_FIELDS = (
    "step_id", "type", "role", "node_id", "model", "external", "prompt_hash", "label", "mode", "masked",
    "masked_count", "options_blocked", "options_cut", "handles", "messages", "output", "tokens_in", "tokens_out", "seconds",
    "retried", "outcome", "fail_reason",
)
STEP_OUTCOMES = ("ok", "partial", "failed", "aborted")


def write_step(ws: Workspace, run_id: str, record: dict[str, Any], config: Config | None = None) -> dict[str, Any]:
    """02의 `step` 사건 한 줄을 추가한다. `messages`, `output`, `handles`를 그대로 남긴다.

    키는 어댑터 안에서만 다루므로 `record`에 들어갈 수 없다. 그래도 설정에 적힌 키 환경 변수의 값이 섞였으면 쓰지 않는다.
    """
    if record.get("event", "step") != "step":
        raise ValueError("step 사건이 아니다")
    missing = [k for k in STEP_FIELDS if k not in record]
    if missing:
        raise ValueError(f"step 사건에 필드가 없다: {', '.join(missing)}")
    extra = sorted(set(record) - set(STEP_FIELDS) - {"event", "at"})
    if extra:
        raise ValueError(f"step 사건에 모르는 필드가 있다: {', '.join(extra)}")
    if record["outcome"] not in STEP_OUTCOMES:
        raise ValueError(f"모르는 outcome이다: {record['outcome']!r}")
    if not ids_ok(run_id, record.get("step_id")):
        raise ValueError(f"걸음 번호 {record.get('step_id')!r}가 실행 {run_id}의 것이 아니다")
    config = config if config is not None else load_config()
    run = Run(ws, run_id, config.key_env_names())
    rec = {k: v for k, v in record.items() if k != "at"}
    rec["event"] = "step"
    return run._write(rec)


def ids_ok(run_id: str, step_id: Any) -> bool:
    return isinstance(step_id, str) and step_id.startswith(f"{run_id}:")


# ---------------------------------------------------------------- 읽기(T07)


def open_run(ws: Workspace, run_id: str, config: Config | None = None) -> Run:
    """이미 있는 실행 기록에 이어 쓴다(같은 실행 안의 다음 프로세스, 또는 `tele report`)."""
    config = config if config is not None else load_config()
    if not ws.run_file(run_id).exists():
        raise ValueError(f"없는 실행이다: {run_id}")
    return Run(ws, run_id, config.key_env_names())


def run_ids(ws: Workspace) -> list[str]:
    """실행 번호를 앞에서부터."""
    out = []
    for p in ws.runs_dir.glob("r-*.jsonl") if ws.runs_dir.exists() else []:
        try:
            out.append((ids.id_number("run", p.stem), p.stem))
        except ValueError:
            continue
    return [r for _, r in sorted(out)]


def events(ws: Workspace, run_id: str, name: str | None = None) -> list[dict[str, Any]]:
    if not ws.run_file(run_id).exists():
        return []
    recs = jsonl.read(ws.run_file(run_id))
    return [r for r in recs if name is None or r.get("event") == name]


def ended(ws: Workspace, run_id: str) -> bool:
    """그 실행 기록에 `run_end`가 있는가. 끝난 실행 뒤에는 걸음 줄을 쓰지 않는다."""
    return bool(events(ws, run_id, "run_end"))


def last_loop_run(ws: Workspace) -> str | None:
    """루프를 돈(단계 사건이 있는) 마지막 실행. 자연어 해석만 남긴 실행(단계 사건이 없다)은 건너뛴다."""
    for rid in reversed(run_ids(ws)):
        if events(ws, rid, "stage"):
            return rid
    return None


def last_stage(ws: Workspace, run_id: str) -> str | None:
    """실행 기록의 마지막 `stage` 사건이 가리키는 단계."""
    st = events(ws, run_id, "stage")
    return st[-1]["to"] if st else None


def last_mode(ws: Workspace, run_id: str) -> str | None:
    """그 실행에 마지막으로 적힌 전송 모드(`mode` 사건, 없으면 `run_start.mode`)."""
    mode = None
    for r in events(ws, run_id):
        if r.get("event") == "run_start":
            mode = r.get("mode")
        elif r.get("event") == "mode":
            mode = r.get("to")
    return mode
