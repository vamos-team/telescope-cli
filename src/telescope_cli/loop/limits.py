"""실행 한도 계수기(01의 "멈춤 조건"). 실행 기록을 접어서 센다. 프로세스 메모리에만 있는 계수는 없다.

모델 호출 수는 재시도를 포함한다. `agenda`, `investigate`, `synthesize` 단계와 `tele report`가 같은 계수기를 본다.
계수는 실행 단위이고 이어 가기는 `resumed_from`을 가진 새 실행이다(# 미정: U39).
횟수 상한은 멈춤 기준 설계(drafts/stop-criteria-proposal)에서 "마지막 안전장치"다.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .. import jsonl, runlog
from ..config import Config
from ..llm.gate import BLOCK_REASONS
from ..workspace import Workspace

MILLION = Decimal(1_000_000)


def step_calls(rec: dict[str, Any]) -> int:
    """`step` 사건 한 줄이 쓴 모델 호출 수. 관문에서 막힌 걸음은 0, 다시 시킨 걸음은 2다."""
    if rec.get("model") is None:
        return 0
    if rec.get("fail_reason") in BLOCK_REASONS:
        return 0
    if rec.get("outcome") == "aborted":
        return 1
    return 2 if rec.get("retried") else 1


@dataclass
class Counters:
    model_calls: int = 0
    fetch: int = 0
    questions: int = 0
    cost: Decimal = Decimal(0)
    steps: int = 0
    steps_failed: int = 0

    @classmethod
    def from_run(cls, ws: Workspace, run_id: str | None, config: Config | None = None) -> "Counters":
        out = cls()
        if not run_id:
            return out
        for r in runlog.events(ws, run_id):
            ev = r.get("event")
            if ev == "step":
                out.steps += 1
                if r.get("outcome") in ("failed", "aborted"):
                    out.steps_failed += 1
                n = step_calls(r)
                out.model_calls += n
                if config is not None and n and r.get("model") in config.models:
                    conf = config.model(r["model"])
                    tin = r.get("tokens_in") or 0
                    tout = r.get("tokens_out") or 0
                    out.cost += (Decimal(str(conf.cost_in)) * tin + Decimal(str(conf.cost_out)) * tout) / MILLION
            elif ev == "action" and r.get("name") == "fetch" and not r.get("skipped"):
                # 수집 건수: 접수번호 하나, 재무제표 응답 하나가 1건. 이미 적재한 원본과 승인 대기는 0건이다
                out.fetch += int(r.get("fetched") or 0)
        pend = jsonl.fold_last(jsonl.read(ws.pending_file), "req_id").values()
        out.questions = sum(1 for p in pend if p.get("kind") == "question" and p.get("run_id") == run_id)
        return out

    def calls_left(self, limits: Any, reserve: int = 0) -> int:
        return max(0, limits.max_model_calls - reserve - self.model_calls)

    def exceeded(self, limits: Any, reserve: int = 0) -> str | None:
        """닿은 한도의 `stop_reason`. `reserve`는 종합 단계에 남겨 둘 모델 호출 수다(멈춤 기준 설계의 종합 예약분)."""
        if self.model_calls >= limits.max_model_calls - reserve:
            return "limit_calls"
        if self.fetch > 0 and self.fetch >= limits.max_fetch:
            return "limit_fetch"
        if limits.max_cost and self.cost >= Decimal(str(limits.max_cost)):
            return "limit_cost"
        return None

    def fetch_left(self, limits: Any) -> int:
        return max(0, limits.max_fetch - self.fetch)

    def as_dict(self) -> dict[str, Any]:
        return {"model_calls": self.model_calls, "fetch": self.fetch, "questions": self.questions,
                "cost": jsonl.num_str(self.cost), "steps": self.steps, "steps_failed": self.steps_failed}


__all__ = ["Counters", "step_calls"]
