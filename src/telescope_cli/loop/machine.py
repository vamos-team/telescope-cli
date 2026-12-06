"""상태 기계(01의 "상태 기계", "마디 주기", "멈춤 조건", "다시 찾기").

단계: intake → recall → agenda → review → investigate → synthesize → done. 멈추면 paused. 전환마다 `stage` 사건과
이유를 쓴다. 현재 단계는 실행 기록의 마지막 `stage` 사건에서 구한다. 상태는 파일에만 있다.

걸음 하나의 결과는 확인이 끝날 때까지 메모리에만 둔다. 쓰는 순서는 `calls.jsonl` → 장부 → `agenda.jsonl` →
`pending.jsonl` → 실행 기록(`step`, `action`, `claims`, `node`)이다. 모델 호출은 쓰기 전에 모두 끝난다.

멈춤 기준(drafts/stop-criteria-proposal의 T07 단계): 새 주장 수가 아니라 새 정보 열쇠 수로 `idle`을 세고,
개체 전파 1회와 시계(앞쪽 8분기)로 선택지와 추정을 자르며 잘린 것은 `cut` 사건으로 남긴다. 자동 다시 열기는
입력 해시가 바뀌었을 때만 한다. 횟수 상한은 마지막 안전장치로 남는다.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import ids, jsonl, labels, runlog
from ..actions import registry
from ..actions import local as _local_actions  # noqa: F401 - 행동 등록
from ..actions import record as _record_actions  # noqa: F401 - 행동 등록
from ..actions import source as source_actions
from ..agenda import close, expand, priority
from ..agenda import store as agenda_store
from ..agenda.schema import SLOT, Status
from ..config import Config
from ..ledger import store as ledger_store
from ..ledger.schema import Ctx, RejectReason
from ..notes import resolve
from ..report import build as report_build
from ..report import check as report_check
from ..search.tokenize import nouns
from ..steps import choose as choose_step
from ..steps import estimate as estimate_step
from ..steps import calc as calc_step
from ..steps import extract as extract_step
from ..steps import pick_cells as cells_step
from ..steps import read_attrs as attrs_step
from ..steps import plan as plan_step
from ..steps import propose as propose_step
from ..steps import synthesize as synth_step
from ..steps.base import StepCtx, StepResult, load_prompt, run_step
from ..ingest.shape import value_at as shape_value
from ..workspace import ROLES, Workspace
from . import baseline as baseline_mod
from . import bounds, permissions, policy
from .limits import Counters

STEP_TYPES_BY_ROLE = {"agenda": ("plan",), "investigate": ("choose", "calc"),
                      "extract": ("extract", "pick_cells", "read_attrs"),
                      "synthesize": ("estimate", "propose", "synthesize")}
#: 01의 전환 표. 새 실행의 첫 `stage`는 `from`이 null이다. `tele report`는 어느 단계에서든 `synthesize`로 간다.
TRANSITIONS = frozenset({
    ("intake", "recall"), ("recall", "agenda"), ("recall", "done"), ("agenda", "review"), ("review", "investigate"),
    ("investigate", "synthesize"), ("investigate", "paused"), ("synthesize", "done"), ("paused", "investigate"),
    ("done", "intake"),
})
PAUSE_REASONS = ("waiting_user", "user_stop")
WARN_INTERNAL = "내부 자료는 읽지 않는다(internal_model이 없다)"
_REJECT_OK = {r.value for r in RejectReason}


class RunBusy(RuntimeError):
    """이 워크스페이스에서 다른 조사 실행이 돌고 있다."""


def transition_ok(src: str | None, dst: str) -> bool:
    return src is None or (src, dst) in TRANSITIONS or dst == "synthesize"


# ---------------------------------------------------------------- 실행 표시


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def acquire(ws: Workspace) -> None:
    """`.run`에 프로세스 번호를 쓴다. 살아 있는 다른 실행이 있으면 RunBusy. 죽은 프로세스의 `.run`은 치운다."""
    flag = ws.run_flag
    if flag.exists():
        try:
            pid = int(flag.read_text().strip() or "0")
        except ValueError:
            pid = 0
        if pid and pid != os.getpid() and _alive(pid):
            raise RunBusy(f"다른 조사 실행(프로세스 {pid})이 돌고 있다. tele stop으로 멈추거나 끝나기를 기다린다")
        flag.unlink(missing_ok=True)
    flag.write_text(str(os.getpid()))


def release(ws: Workspace) -> None:
    ws.run_flag.unlink(missing_ok=True)


def internal_warning(ws: Workspace) -> str | None:
    """`internal_model`이 없는데 `internal` 문서가 있으면 경고 한 줄."""
    if ws.settings.internal_model:
        return None
    from ..ingest import shape
    for d in ws.doc_ids():
        try:
            if shape.load_meta(ws, d).get("label") == labels.INTERNAL:
                return WARN_INTERNAL
        except shape.LocError:
            continue
    return None


# ---------------------------------------------------------------- 실행 열기


@dataclass
class LoopIO:
    config: Config
    make_llm: Callable[[str], Any] | None = None
    prompts_root: Path | None = None
    echo: Callable[[str], None] | None = None

    def say(self, line: str) -> None:
        if self.echo is not None:
            self.echo(line)


def _prompt_hashes(ws: Workspace, io: LoopIO) -> dict[str, str]:
    s = ws.settings
    out: dict[str, str] = {}
    for role, types in STEP_TYPES_BY_ROLE.items():
        alias = s.model_for(role)
        for t in types:
            try:
                out[t] = load_prompt(alias, t, io.config, io.prompts_root)[1]
            except (ValueError, OSError):
                continue
    return out


def mark_aborted(ws: Workspace, config: Config) -> list[str]:
    """`step` 사건이 없는 걸음 번호를 다른 파일에서 찾아 `aborted`로 적는다(다시 돌리지 않는다)."""
    seen: dict[str, set[str]] = {}
    for rid in runlog.run_ids(ws):
        seen[rid] = {r.get("step_id") for r in runlog.events(ws, rid, "step")}
    orphan: list[tuple[str, str]] = []
    for path in (ws.calls_file, ws.claims_file, ws.rejected_file, ws.pending_file):
        for r in jsonl.read(path):
            sid, rid = r.get("step_id"), r.get("run_id")
            if isinstance(sid, str) and rid in seen and sid not in seen[rid] and (rid, sid) not in orphan:
                orphan.append((rid, sid))
    for rid, sid in orphan:
        runlog.write_step(ws, rid, aborted_record(sid), config)
        seen[rid].add(sid)
    return [s for _, s in orphan]


def aborted_record(step_id: str, node_id: str | None = None, mode: str | None = None) -> dict[str, Any]:
    return {"step_id": step_id, "type": "choose", "role": "investigate", "node_id": node_id, "model": None,
            "external": False, "prompt_hash": None, "label": None, "mode": mode, "masked": False, "masked_count": 0,
            "options_blocked": None, "options_cut": None, "handles": {}, "messages": [], "output": None, "tokens_in": None,
            "tokens_out": None, "seconds": 0.0, "retried": False, "outcome": "aborted", "fail_reason": None}


def open_run(ws: Workspace, io: LoopIO, root: str | None, resumed_from: str | None = None) -> runlog.Run:
    """새 실행을 연다. 앞선 실행에 마지막으로 적힌 모드와 지금 모드가 다르면 `run_start` 바로 뒤에 `mode`를 쓴다."""
    prev = runlog.run_ids(ws)
    mark_aborted(ws, io.config)
    s = ws.settings
    run = runlog.start_run(ws, root=root, roles={r: s.model_for(r) for r in ROLES},
                           prompt_hashes=_prompt_hashes(ws, io), resumed_from=resumed_from, config=io.config)
    if prev:
        last = runlog.last_mode(ws, prev[-1])
        if last is not None and last != s.mode:
            run.mode(last, s.mode)       # 미정: U42
    return run


# ---------------------------------------------------------------- 상태 기계


@dataclass
class _Pending:
    """걸음 하나의 쓰기 묶음(메모리). `flush`가 정해진 순서로 쓴다."""

    steps: list[dict[str, Any]] = field(default_factory=list)
    call: dict[str, Any] | None = None
    claims: list[tuple[dict[str, Any], Ctx]] = field(default_factory=list)
    drops: list[tuple[dict[str, Any], str, Ctx]] = field(default_factory=list)
    action: dict[str, Any] | None = None
    cuts: list[dict[str, Any]] = field(default_factory=list)


class Machine:
    def __init__(self, ws: Workspace, io: LoopIO, run: runlog.Run, root: str, *, max_steps: int | None = None,
                 within: str | None = None):
        self.ws = ws
        self.io = io
        self.run = run
        self.root = root
        self.max_steps = max_steps
        self.within = within
        self.mode = ws.settings.mode
        self.steps_written = 0
        self.run_idle = 0
        self.last_note: dict[str, Any] = {}
        self.revisited: set[str] = set()
        for r in runlog.events(ws, run.run_id, "revisit"):
            self.revisited.update(r.get("node_ids") or [])
        self._n = 0
        for r in runlog.events(ws, run.run_id, "step"):
            try:
                self._n = max(self._n, int(str(r.get("step_id")).split(":")[1]))
            except (IndexError, ValueError):
                continue

    # ---- 기본

    @property
    def run_id(self) -> str:
        return self.run.run_id

    def stage(self, to: str, reason: str) -> None:
        src = runlog.last_stage(self.ws, self.run_id)
        if not transition_ok(src, to):
            raise ValueError(f"전환 표에 없는 전환이다: {src} → {to}")
        self.run.stage(src, to, reason)

    def counters(self) -> Counters:
        return Counters.from_run(self.ws, self.run_id, self.io.config)

    def next_step_id(self) -> str:
        self._n += 1
        return ids.step_id(self.run_id, self._n)

    def step_ctx(self, node_id: str | None, step_id: str, reserve: int = 0) -> StepCtx:
        s = self.ws.settings
        left = self.counters().calls_left(s.limits, reserve)
        return StepCtx(ws=self.ws, config=self.io.config, settings=s, mode=self.mode, run_id=self.run_id,
                       step_id=step_id, node_id=node_id, make_llm=self.io.make_llm,
                       prompts_root=self.io.prompts_root, calls_left=left)

    def write_step(self, rec: dict[str, Any]) -> None:
        runlog.write_step(self.ws, self.run_id, rec, self.io.config)
        self.steps_written += 1

    def reserve(self) -> int:
        """종합 단계에 남겨 둘 모델 호출 수(초안의 종합 예약분): 뿌리 나무의 마디 수."""
        tree = agenda_store.load(self.ws)
        if self.root not in tree:
            return 0
        return 1 + len(tree.descendants(self.root))

    def node_event(self, before: dict[str, tuple[str, str | None]], reasons: dict[str, str] | None = None,
                   **extra: Any) -> None:
        tree = agenda_store.load(self.ws)
        for nid, n in tree.nodes.items():
            old = before.get(nid)
            now = (n.status.value if hasattr(n.status, "value") else n.status, n.status_reason)
            if old is None or old != now:
                why = (reasons or {}).get(nid, now[1])
                self.run.node(nid, old[0] if old else None, now[0], why, **extra)

    def snapshot(self) -> dict[str, tuple[str, str | None]]:
        return {nid: (n.status.value if hasattr(n.status, "value") else n.status, n.status_reason)
                for nid, n in agenda_store.load(self.ws).nodes.items()}

    # ---- recall

    def recall(self, text: str) -> list[dict[str, Any]]:
        """모델 없이 장부에서 관련 주장을 발행일과 함께 찾는다(01의 `recall`)."""
        qs = nouns(text)[:5]
        view = ledger_store.view(self.ws)
        calls = jsonl.read(self.ws.calls_file)
        out = []
        for c in view.current():
            hay = " ".join(str(c.get(k) or "") for k in ("item", "quote", "text"))
            if qs and any(q in hay for q in qs):
                out.append({"claim_id": c["claim_id"], "kind": c["kind"], "published_date": c.get("published_date"),
                            "fresh": report_build.freshness(self.ws, self.run_id, c, calls),
                            "note": None if c.get("run_id") == self.run_id else report_build.stale_note(c)})
        return out[:50]

    # ---- agenda

    def make_root(self, text: str, kind: str, trigger_type: str, doc_id: str | None, label: str) -> str:
        root = agenda_store.add_node(self.ws, parent=None, kind=kind, question=text, target={}, origin="user",
                                     label=label, approved=False,
                                     trigger={"type": trigger_type, "text": text, "doc_id": doc_id}, run_id=self.run_id)
        self.root = root.node_id
        self.run.node(root.node_id, None, "open", None)
        return root.node_id

    def agenda(self) -> None:
        """뿌리부터 마디 하나씩 `plan`. 깊이·가지·마디 수와 모델 호출 한도에서 멈추고 남은 마디는 잎으로 둔다."""
        lim = self.ws.settings.limits
        queue = [self.root]
        while queue:
            if self.counters().exceeded(lim) is not None:
                break
            node = agenda_store.get(self.ws, queue.pop(0))
            if node is None or node.stamped_from is not None or node.depth + 1 > lim.max_depth:
                continue
            queue.extend(self.plan(node))
        self.identify()
        self.baseline_node()
        self.stage("review", "draft_done")

    # ---- 기준선(T09)
    def baseline_node(self) -> str | None:
        """판단 주체가 있고 기준치가 없으면 뿌리 밑에 `value` 잎 하나(`origin: code`, 승인됨, 라운드 0).
        판단 주체당 1개다. 권한 수준과 관계없이 만든다. 한도에 걸리면 만들지 않는다."""
        tree = agenda_store.load(self.ws)
        root = tree.get(self.root)
        bl = baseline_mod.baseline(self.ws, root)
        if bl.status != "unresolved" or bl.decision_entity is None:
            return None
        for n in tree.nodes.values():
            if n.origin == "code" and n.target.entity == bl.decision_entity:
                return None
        from ..notes import store as notes_store
        ent = notes_store.get_entity(self.ws, bl.decision_entity) or {}
        try:
            node = agenda_store.add_node(self.ws, parent=self.root, kind="value",
                                         question=f"{ent.get('name') or bl.decision_entity}의 기준 수치",
                                         target={"entities": [bl.decision_entity]}, origin="code",
                                         label=ent.get("label") or labels.INTERNAL, approved=True,
                                         run_id=self.run_id, round=0)
        except agenda_store.LimitError:
            return None
        self.run.node(node.node_id, None, "open", None)
        return node.node_id

    def check_bound(self) -> dict[str, Any] | None:
        """걸음 경계에서 기준선을 다시 계산하고, 앞선 `bound` 사건과 다르면 새 사건을 쓴다.
        원인: 처음이면 `initial`, 설정이 바뀌었으면 `user`, 기준치가 대체되었으면 `rebase`."""
        tree = agenda_store.load(self.ws)
        bl = baseline_mod.baseline(self.ws, tree.get(self.root))
        ev = bl.event()
        ev["settings"] = self.ws.settings.bounds.model_dump(mode="json")
        prev = None
        for rid in runlog.run_ids(self.ws):
            for r in runlog.events(self.ws, rid, "bound"):
                if r.get("root") == self.root:
                    prev = r
        if prev is not None and all(prev.get(k) == ev.get(k) for k in ev):
            return None
        if prev is None:
            cause = "initial"
        elif prev.get("settings") != ev["settings"]:
            cause = "user"
        else:
            cause = "rebase"
        self._bl = bl
        return self.run.bound(root=self.root, cause=cause, **ev)

    def size_check(self, node: Any) -> bool:
        """열린 크기 규칙 대상 마디의 노출이 CT 미만이고 닫는 조건 미달이면 `limit`/`below_trivial`. 마디의
        `bound` 필드(노출, 노출 주장, 약화 표시, 표시)를 새 줄로 쓴다. 멈췄으면 True."""
        tree = agenda_store.load(self.ws)
        bl = baseline_mod.baseline(self.ws, tree.get(self.root))
        if bl.status != "set" or node.origin == "code":
            return False
        rule, ex = baseline_mod.size_rule(self.ws, node, bl, watched=priority.watched_ids(self.ws))
        rec = ex.record()
        if (node.bound or {}).get("override"):
            rec["override"] = node.bound["override"]
        if node.bound != rec:
            node = agenda_store.update(self.ws, node.node_id, bound=rec)
        if rule != "below_trivial":
            return False
        decision, _ = close.check(self.ws, node)
        if decision is not None:
            return False
        before = self.snapshot()
        agenda_store.set_status(self.ws, node.node_id, Status.LIMIT, "below_trivial")
        self.node_event(before)
        return True

    def plan(self, node: Any) -> list[str]:
        sid = self.next_step_id()
        b = plan_step.build(self.ws, node)
        res = run_step(plan_step.SPEC, b, self.step_ctx(node.node_id, sid))
        reqs = plan_step.to_requests(res, b, node)
        before = self.snapshot()
        created: list[str] = []
        cuts: list[dict[str, Any]] = []
        extra: dict[str, Any] = {}
        if node.target.set is not None:
            tpls = reqs.templates
            lab = reqs.template_label or node.label
            if reqs.failed or not tpls:
                q = node.question if SLOT in node.question else f"{SLOT}: {node.question}"
                tpls, lab = [{"kind": node.kind.value if hasattr(node.kind, 'value') else node.kind, "question": q}], node.label
            try:
                st = expand.stamp(self.ws, node.node_id, tpls, lab)
                created = [n.node_id for n in st.created]
                extra = {"trimmed": st.trimmed}
            except (agenda_store.LimitError, ValueError):
                extra = {"trimmed": len(tpls)}
        elif not reqs.failed:
            lim = self.ws.settings.limits
            for req in reqs.nodes:
                try:
                    agenda_store.check_add(agenda_store.load(self.ws), lim, node.node_id)
                except agenda_store.LimitError:
                    break
                target = req.get("target") or {}
                if req.get("target_name"):
                    ent = next((e for e in reqs.entities if e["name"] == req["target_name"]), None)
                    lab = labels.merge([ent["label"] if ent else req["label"], req["label"]])
                    try:
                        eid = resolve.ensure(self.ws, req["target_name"], "other", None, lab, run_id=self.run_id)
                    except ValueError:
                        continue
                    target = {"entities": [eid]}
                rnd = agenda_store.default_round(self.ws, agenda_store.load(self.ws), node.node_id, target, None)
                if rnd > 0:
                    cut = self.branch_cut(node.node_id, req["question"], target, [])
                    if cut is not None:
                        cuts.append({"rule": cut, "node_id": node.node_id,
                                     "proposed": {"kind": req["kind"], "question": req["question"],
                                                  "target": self._target_of(target)},
                                     "basis": [], "label": labels.merge([req["label"], res.record.get("label")
                                                                         or labels.INTERNAL])})
                        continue
                try:
                    n = agenda_store.add_node(self.ws, parent=node.node_id, kind=req["kind"], question=req["question"],
                                              target=target, origin="model", label=req["label"], approved=False,
                                              run_id=self.run_id, round=rnd)
                except (agenda_store.LimitError, ValueError):
                    break
                created.append(n.node_id)
        self.write_step(res.record)
        for c in cuts:
            self.run.cut(c.pop("rule"), step_id=sid, **c)
        self.node_event(before, **({"reason_detail": "stamped", **extra} if extra else {}))
        self.io.say(f"[{self.mode}] {node.node_id} plan: 하위 {len(created)}개" + self._masked(res.record))
        return created

    def confirm(self) -> int:
        """확정: 뿌리 나무의 승인 안 된 마디(승인 대기 중인 가지는 빼고)에 `approved: true`를 쓴다."""
        tree = agenda_store.load(self.ws)
        waiting = {(p.get("detail") or {}).get("child") for p in permissions.waiting(self.ws) if p.get("kind") == "branch"}
        n = 0
        for node in [tree.need(self.root), *tree.descendants(self.root)]:
            if not node.approved and node.node_id not in waiting:
                agenda_store.update(self.ws, node.node_id, approved=True)
                n += 1
        return n

    # ---- investigate

    def boundary(self) -> str | None:
        """걸음 경계의 확인: 멈춤 요청, 전송 모드 다시 읽기, 한도, `--steps`."""
        if self.ws.stop_flag.exists():
            self.ws.stop_flag.unlink(missing_ok=True)
            return "user_stop"
        s = self.ws.settings
        if s.mode != self.mode:
            self.run.mode(self.mode, s.mode)
            self.mode = s.mode
        why = self.counters().exceeded(s.limits, self.reserve())
        if why:
            return why
        if self.max_steps is not None and self.steps_written >= self.max_steps:
            return "user_stop"
        return None

    def investigate(self) -> str:
        warn = internal_warning(self.ws)
        if warn:
            self.io.say(warn)
        idle_run = self.ws.settings.limits.idle_run
        while True:
            why = self.boundary()
            if why:
                return why
            self.check_bound()
            self.run_approved()
            node = priority.next_node(self.ws, back=self.revisited, root=self.root, within=self.within)
            if node is not None and self.size_check(node):
                continue
            if node is None:
                self.settle_open()
                node = priority.next_node(self.ws, back=self.revisited, root=self.root, within=self.within)
            if node is None:
                if self.revisit("idle"):
                    continue
                # 마디를 보류시킨 대기만 실행을 멈춘다(식별자 목록 받기 `code`는 마디를 보류하지 않는다)
                if any(p.get("status") == "pending" and p.get("node_id") for p in permissions.waiting(self.ws)):
                    return "waiting_user"
                return "all_closed"
            self.cycle(node)
            if self.run_idle >= idle_run:
                return "no_new_claims"

    def run_approved(self) -> list[str]:
        """승인된 `fetch`·`external_query`를 실행한다(걸음 경계). 같은 `req_id`로 `done`·`failed`와 `call_id`를 더하고
        마디를 다시 연다. 수집 한도에 닿았으면 실행하지 않고 승인된 채로 둔다."""
        ws = self.ws
        s = ws.settings
        done: list[str] = []
        for req in permissions.approved_runs(ws):
            d = req.get("detail") or {}
            action = d.get("action")
            node = agenda_store.get(ws, req.get("node_id") or "")
            if node is None or action not in ("find_source", "fetch"):
                permissions.set_status(ws, req["req_id"], "failed")
                continue
            if action == "fetch" and self.counters().fetch_left(s.limits) <= 0:
                continue
            before = self.snapshot()
            actx = registry.ActionCtx(level=s.permission, run_id=self.run_id, step_id=None, config=self.io.config,
                                      mode=self.mode, approved=True)
            try:
                ar = registry.execute(ws, node, action, d.get("args") or {}, s.permission, actx)
            except (registry.ActionArgError, registry.UnknownAction):
                permissions.set_status(ws, req["req_id"], "failed")
                continue
            call_id = registry.log_call(ws, ar.call) if ar.call is not None else None
            ok = ar.call is not None and bool(ar.call.get("ok"))
            permissions.set_status(ws, req["req_id"], "done" if ok else "failed", call_id=call_id)
            extra = {"fetched": int((ar.data or {}).get("fetched") or 0)} if action == "fetch" else {}
            self.run.action(None, action, call_id, ar.skipped, req_id=req["req_id"], **extra)
            if node.status == Status.HOLD and node.status_reason == "pending":
                permissions.reopen(ws, node.node_id)
            self.node_event(before)
            self.io.say(f"[{self.mode}] {node.node_id} 승인된 {action}: {'완료' if ok else '실패'}")
            done.append(req["req_id"])
        return done

    def identify(self) -> dict[str, Any]:
        """식별자 찾기(01): 뿌리 나무의 대상 개체 가운데 `codes`가 비었고 `lookup` 기록이 없는 것. 모델을 부르지 않는다.
        목록을 받으려면 승인이 필요한 개체는 `code`(`need: list`) 대기 하나로 모은다."""
        ws = self.ws
        s = ws.settings
        tree = agenda_store.load(ws)
        if self.root not in tree:
            return {}
        ents: list[str] = []
        for n in [tree.need(self.root), *tree.descendants(self.root)]:
            for e in policy._target_entities(n):
                if e not in ents:
                    ents.append(e)
        from ..notes import store as notes_store
        waiting = {e for p in permissions.waiting(ws) if p.get("kind") == "code"
                   for e in ((p.get("detail") or {}).get("entities") or [(p.get("detail") or {}).get("entity")])}
        out: dict[str, Any] = {}
        need: list[str] = []
        for e in ents:
            ent = notes_store.get_entity(ws, e)
            if ent is None or ent.get("codes") or e in waiting or source_actions.looked_up(ws, e):
                continue
            r = source_actions.lookup_entity(ws, e, level=s.permission, mode=self.mode, config=self.io.config,
                                             run_id=self.run_id)
            out[e] = r["status"]
            if r["status"] == "need_list":
                need.append(e)
            elif r["status"] == "skipped":
                self.io.say(f"[{self.mode}] {e}: 식별자 목록 캐시가 없어 찾지 않았다(local 또는 외부 전송 막음)")
        if need:
            permissions.enqueue(ws, {"kind": "code", "detail": {"need": "list", "entities": need, "candidates": []},
                                     "label": labels.PUBLIC, "node_id": None, "run_id": self.run_id})
        return out

    def settle_open(self) -> None:
        """자식이 모두 열림이 아닌데 열려 있는 마디를 아래에서 위로 다시 판정한다."""
        tree = agenda_store.load(self.ws)
        if self.root not in tree:
            return
        nodes = [tree.need(self.root), *tree.descendants(self.root)]
        before = self.snapshot()
        for n in sorted(nodes, key=lambda x: -x.depth):
            if n.status == Status.OPEN and [k for k in tree.children(n.node_id) if k.origin != "code"]:
                close.apply(self.ws, n.node_id)
        self.node_event(before)

    def revisit(self, trigger: str, node_id: str | None = None) -> list[str]:
        """다시 찾기(01). `needs_info` 밑의 `limit` 잎을 연다. 자동(`idle`)은 입력 해시가 바뀌었을 때만 연다."""
        from ..ops.agenda import revisit_targets   # 01이 정한 대상 함수(T04). 순수 함수만 쓴다
        tree = agenda_store.load(self.ws)
        if node_id is not None and node_id not in tree:
            raise ValueError(f"없는 마디다: {node_id}")
        targets = [t for t in revisit_targets(tree, node_id) if tree.need(t).root == self.root or node_id]
        h = bounds.input_hash(self.ws)
        if trigger != "user":
            if self.counters().exceeded(self.ws.settings.limits, self.reserve()):
                return []
            blocked = bounds.revisited_with(self.ws, h)
            targets = [t for t in targets if t not in self.revisited and t not in blocked]
        if not targets:
            return []
        before = self.snapshot()
        for t in targets:
            agenda_store.update(self.ws, t, status=Status.OPEN.value, status_reason=None, closed_by=[],
                                counters={"steps": 0, "idle": 0, "failures": 0})
            close.reopen_ancestors(self.ws, t)
        self.run.revisit(targets, trigger, input_hash=h)
        self.node_event(before)
        self.revisited.update(targets)
        self.io.say(f"[{self.mode}] 다시 찾기({trigger}): {', '.join(targets)}")
        return targets

    def _masked(self, rec: dict[str, Any]) -> str:
        return f" (가림 {rec.get('masked_count')}개)" if rec.get("masked") else ""

    def cycle(self, node: Any) -> None:
        """마디 주기 하나(01의 표 1~7)."""
        ws = self.ws
        s = ws.settings
        lim = s.limits
        level = s.permission
        revisited = node.node_id in self.revisited
        out = _Pending()
        tree = agenda_store.load(ws)
        opts = policy.options(ws, node, level, mode=self.mode, settings=s, config=self.io.config,
                              run_id=self.run_id, revisited=revisited,
                              fetch_left=self.counters().fetch_left(lim))
        enough = bounds.sufficient(ws, node)
        # 멈춤 기준: 전파 1회로 뺄 선택지
        done_e, done_s = bounds.propagated(ws, tree), bounds.found_sources(ws)
        kept = policy.OptionList()
        kept.blocked, kept.executed = opts.blocked, opts.executed
        options_cut: dict[str, int] = {}
        for o in opts:
            rule = "sufficient" if enough and bounds.cut_sufficient(o) else bounds.cut_option(o, done_e, done_s)
            if rule:
                options_cut[rule] = options_cut.get(rule, 0) + 1     # 선택지는 사건이 아니라 수로 남긴다(02)
            else:
                kept.append(o)
        opts = kept
        before = self.snapshot()
        if not opts:
            reason = "blocked_label" if opts.blocked else "no_options"
            self.set_status(node.node_id, Status.LIMIT.value, reason)
            self.node_event(before)
            return
        step_id = self.next_step_id()
        failed = False
        try:
            b = choose_step.build(ws, node, opts, last_note=self.last_note.get(node.node_id),
                                  remaining={"model_calls": self.counters().calls_left(lim, self.reserve())},
                                  steps_left=max(0, lim.node_steps - node.counters.steps))
            res = run_step(choose_step.SPEC, b, self.step_ctx(node.node_id, step_id, self.reserve()))
            rec = dict(res.record)
            rec["options_blocked"] = opts.blocked
            rec["options_cut"] = options_cut
            if opts.blocked:
                self.io.say(f"[{self.mode}] {node.node_id}: 표시 검사로 뺀 선택지 {opts.blocked}개")
            if res.fail_reason == "external_not_allowed":
                # 걸음 도중 local로 바뀌었다. 서명과 failures에 세지 않고 다음 걸음 경계에서 다시 돈다
                self.write_step(rec)
                self.io.say(f"[{self.mode}] {node.node_id} choose: 외부 전송이 막혀 다음 걸음에서 다시 돈다")
                return
            out.steps.append(rec)
            picked = choose_step.to_requests(res, b)
            if res.outcome == "failed" and res.fail_reason != "blocked_label":
                failed = True
            if picked is None:
                picked = policy.default_choice(opts, node)
            if picked is None:
                self.finish(node, out, before, added=[], new_keys=0, failed=failed, picked=None, ar=None)
                return
            ar, follow_failed = self.act(node, picked, step_id, out)
        except KeyboardInterrupt:
            self.write_step(aborted_record(step_id, node.node_id, self.mode))
            raise
        self.finish(node, out, before, added=None, new_keys=None, failed=failed or follow_failed, picked=picked, ar=ar)

    def act(self, node: Any, picked: Any, step_id: str, out: _Pending) -> tuple[Any, bool]:
        """행동을 실행하고 뒤따를 걸음을 돌린다. 파일은 쓰지 않는다(`out`에 모은다)."""
        ws = self.ws
        s = ws.settings
        actx = registry.ActionCtx(level=s.permission, run_id=self.run_id, step_id=step_id,
                                  step_label=picked.step_label, query_label=picked.query_label,
                                  revisited=node.node_id in self.revisited, chunk_chars=self.chunk_chars(),
                                  config=self.io.config, mode=self.mode)
        ar = registry.execute(ws, node, picked.action, picked.args, s.permission, actx)
        out.action = {"name": picked.action, "skipped": ar.skipped}
        if picked.action == "fetch":
            out.action["fetched"] = int((ar.data or {}).get("fetched") or 0)
        if ar.note is not None:
            self.last_note[node.node_id] = ar.note
        follow_failed = False
        if ar.follow is None or ar.skipped:
            return ar, False
        f = ar.follow
        if f.step == "extract":
            follow_failed = self._extract(node, ar, out)
        elif f.step == "pick_cells":
            follow_failed = self._cells(node, ar, out)
        elif f.step == "calc":
            follow_failed = self._calc(node, ar, out)
        elif f.step in ("estimate", "propose"):
            follow_failed = self._draft(node, ar, out)
        return ar, follow_failed

    def chunk_chars(self) -> int:
        s = self.ws.settings
        alias = s.internal_model or s.model_for("extract")
        try:
            conf = self.io.config.model(alias)
        except ValueError:
            return 3000
        return max(200, min(3000, int(conf.max_input_tokens * float(conf.chars_per_token) * 0.4)))

    def _ctx_for(self, node: Any, res: StepResult, call_ref: str | None = None) -> Ctx:
        rec = res.record
        return Ctx(node_id=node.node_id, run_id=self.run_id, step_id=rec["step_id"], model=res.model,
                   prompt_hash=res.prompt_hash if res.model else None,
                   bundle_label=rec.get("label") or node.label)

    def _extract(self, node: Any, ar: Any, out: _Pending) -> bool:
        lim = self.ws.settings.limits
        bundles = extract_step.build(self.ws, node, ar.follow.inputs, body_chars=self.chunk_chars())
        done_chunks: list[tuple[StepResult, Any]] = []
        skipped: list[int] = []
        blocked = False
        seen_locs: set[str] = set()
        for b in bundles:
            if self.counters_with(out).exceeded(lim) is not None:
                skipped.append(b.meta.get("chunk"))
                continue
            sid = self.next_step_id()
            r = run_step(extract_step.SPEC, b, self.step_ctx(node.node_id, sid))
            out.steps.append(r.record)
            done_chunks.append((r, b))
            if r.fail_reason == "blocked_label":
                blocked = True
            reqs = extract_step.to_requests([(r, b)], node)
            ctx = self._ctx_for(node, r)
            for item, why in reqs.dropped:
                out.drops.append((item, why, ctx))
            for req in reqs.claims:
                if req["loc"] in seen_locs:
                    continue
                seen_locs.add(req["loc"])
                out.claims.append((req, ctx))
        self._attrs(node, out)
        return self._read_call(ar, done_chunks, skipped, blocked)

    def _cells(self, node: Any, ar: Any, out: _Pending) -> bool:
        """표 경로(T09): 행 조각마다 `pick_cells`를 돌리고 칸마다 사실 요청을 만든다."""
        lim = self.ws.settings.limits
        bundles = cells_step.build(self.ws, node, ar.follow.inputs)
        done_chunks: list[tuple[StepResult, Any]] = []
        skipped: list[int] = []
        blocked = False
        seen = {req["loc"] for req, _ in out.claims}
        for b in bundles:
            if self.counters_with(out).exceeded(lim) is not None:
                skipped.append(b.meta.get("chunk"))
                continue
            sid = self.next_step_id()
            r = run_step(cells_step.SPEC, b, self.step_ctx(node.node_id, sid))
            out.steps.append(r.record)
            done_chunks.append((r, b))
            if r.fail_reason == "blocked_label":
                blocked = True
            ctx = self._ctx_for(node, r)
            for item, why in r.dropped:
                out.drops.append((item, why, ctx))
            for req in cells_step.to_requests(r, b):
                if req["loc"] in seen:
                    continue
                seen.add(req["loc"])
                out.claims.append((req, ctx))
        self._attrs(node, out)
        return self._read_call(ar, done_chunks, skipped, blocked)

    def _attrs(self, node: Any, out: _Pending) -> None:
        """수치 사실의 속성(T09 요구 9, 10). 규칙이 먼저 돌고, `unknown`이 남은 무리(같은 열, 같은 문장)마다
        `read_attrs`를 한 번 부른다. 받은 답은 그 무리의 수치에 나눠 쓴다. 걸음이 실패해도 사실은 그대로 적는다."""
        from ..ledger import quantity
        lim = self.ws.settings.limits
        groups: dict[tuple, list[tuple[int, list[str]]]] = {}
        for i, (req, _) in enumerate(out.claims):
            if req.get("kind") != "fact":
                continue
            try:
                loc = ids.parse_loc(req["loc"])
                if loc.kind not in ("cell", "number") or shape_value(self.ws, loc) is None:
                    continue
                found = quantity.find_attrs(self.ws, loc)
            except (ValueError, KeyError, StopIteration):
                continue
            missing = [a for a in attrs_step.ASKABLE if found.values.get(a) == "unknown"]
            if missing:
                groups.setdefault(attrs_step.group_key(req["loc"]), []).append((i, missing))
        for key, members in groups.items():
            if self.counters_with(out).exceeded(lim) is not None:
                break
            locs = [out.claims[i][0]["loc"] for i, _ in members]
            missing = sorted({m for _, ms in members for m in ms})
            b = attrs_step.build(self.ws, locs, missing)
            sid = self.next_step_id()
            r = run_step(attrs_step.SPEC, b, self.step_ctx(node.node_id, sid))
            out.steps.append(r.record)
            got = attrs_step.accept(self.ws, r, b)
            if not got:
                continue
            for i, ms in members:
                req, ctx = out.claims[i]
                num = dict(req.get("num") or {})
                src = dict(num.get("src") or {})
                for name in ms:
                    if name not in got:
                        continue
                    value, where = got[name]
                    if name == "unit":
                        u, sc, cur = value
                        num.update(unit=u, scale=sc)
                        src["unit"] = where
                        if cur is not None:
                            num["currency"], src["currency"] = cur, where
                    else:
                        num[name], src[name] = value, where
                if num:
                    num["src"] = src
                    # 묶음의 표시를 합친다(read_attrs 묶음이 internal이면 그 사실의 표시도 internal이 된다)
                    lab = labels.merge([ctx.bundle_label or labels.PUBLIC, r.record.get("label") or labels.PUBLIC])
                    out.claims[i] = ({**req, "num": num}, ctx.model_copy(update={"bundle_label": lab}))

    def _calc(self, node: Any, ar: Any, out: _Pending) -> bool:
        if self.counters_with(out).exceeded(self.ws.settings.limits) is not None:
            return False
        b = calc_step.build(self.ws, node, ar.follow.inputs)
        sid = self.next_step_id()
        r = run_step(calc_step.SPEC, b, self.step_ctx(node.node_id, sid))
        out.steps.append(r.record)
        ctx = self._ctx_for(node, r)
        for item, why in r.dropped:
            out.drops.append((item, why, ctx))
        req = calc_step.to_requests(r, b, node)
        if req is not None:
            out.claims.append((req, ctx))
        if ar.call is not None:
            ar.call = dict(ar.call, follow="failed" if r.outcome == "failed" else r.outcome)
        return r.outcome == "failed" and r.fail_reason != "blocked_label"

    def _read_call(self, ar: Any, done_chunks: list, skipped: list, blocked: bool) -> bool:
        failed_chunks = sorted({b.meta.get("chunk") for r, b in done_chunks if r.outcome == "failed"} - {None})
        oks = [r for r, _ in done_chunks if r.outcome != "failed"]
        follow = "failed" if (done_chunks and not oks) else ("partial" if failed_chunks or skipped else "ok")
        if not done_chunks:
            follow = None
        call = registry.finish_read(ar.call, failed=failed_chunks, follow=follow) if ar.call else None
        if call is not None and skipped:
            rd = dict(call.get("read") or {})
            skip = sorted(set(c for c in skipped if c is not None))
            rd["chunks"] = max(0, int(rd.get("chunks") or 0) - len(skip))
            rd["chunks_skipped"] = int(rd.get("chunks_skipped") or 0) + len(skip)
            rd["redo"] = sorted(set(rd.get("redo") or []) | set(skip))
            call["read"] = rd
        if call is not None and blocked and not oks:
            call["follow_reason"] = "blocked_label"
        ar.call = call
        return follow == "failed" and not blocked

    def counters_with(self, out: _Pending) -> Counters:
        """아직 쓰지 않은 걸음까지 더한 계수기(행동 중간의 한도 검사)."""
        c = self.counters()
        from .limits import step_calls
        c.model_calls += sum(step_calls(r) for r in out.steps)
        return c

    def _draft(self, node: Any, ar: Any, out: _Pending) -> bool:
        if self.counters_with(out).exceeded(self.ws.settings.limits) is not None:
            return False
        mod = estimate_step if ar.follow.step == "estimate" else propose_step
        b = mod.build(self.ws, node, ar.follow.inputs)
        sid = self.next_step_id()
        r = run_step(mod.SPEC, b, self.step_ctx(node.node_id, sid))
        out.steps.append(r.record)
        ctx = self._ctx_for(node, r)
        for item, why in r.dropped:
            out.drops.append((item, why, ctx))
        req = mod.to_requests(r, b, node)
        if req is not None:
            out.claims.append((req, ctx))    # 시계 밖의 추정은 ledger.verify가 out_of_horizon으로 탈락시킨다
        if ar.call is not None:
            ar.call = dict(ar.call, follow="failed" if r.outcome == "failed" else r.outcome)
        return r.outcome == "failed" and r.fail_reason != "blocked_label"

    def set_status(self, node_id: str, status: str, reason: str | None) -> None:
        agenda_store.set_status(self.ws, node_id, status, reason)
        self.settle_parent(node_id)

    def settle_parent(self, node_id: str) -> None:
        tree = agenda_store.load(self.ws)
        n = tree.get(node_id)
        if n is None or n.parent is None or n.origin == "code":
            return      # 기준치 마디는 부모의 판정에 세지 않는다
        p = tree.need(n.parent)
        if p.status in close.CLOSED:
            close.recheck(self.ws, p.node_id)
        else:
            close.apply(self.ws, p.node_id)

    def finish(self, node: Any, out: _Pending, before: dict[str, Any], *, added: Any, new_keys: Any, failed: bool,
               picked: Any, ar: Any) -> None:
        """정해진 순서로 쓴다: calls → 장부 → 아젠다 → 대기열 → 실행 기록."""
        ws = self.ws
        lim = ws.settings.limits
        known = ledger_store.current(ws)
        # 1. calls
        call_id = None
        if ar is not None and ar.call is not None:
            call_id = registry.log_call(ws, ar.call)
        # 2. 장부
        added_claims: list[dict[str, Any]] = []
        rejected = 0
        for req, ctx in out.claims:
            ctx = ctx.model_copy(update={"call_id": call_id})
            try:
                r = ledger_store.append(ws, req, ctx)
            except (ValueError, NotImplementedError) as e:
                ledger_store.reject_item(ws, req, "required_empty", ctx, detail=str(e)[:200])
                rejected += 1
                continue
            if r.ok:
                added_claims.append(r.claim)
                if req.get("kind") == "calc" and req.get("as_size") and ctx.node_id:
                    # 크기 재기(T09 요구 13): 결과 단위가 배나 %일 때만 장부가 받는다
                    agenda_store.update(ws, ctx.node_id, size={"claim_id": r.claim_id,
                                                               "ratio": r.claim["result"]["value"]})
            else:
                rejected += 1
        for item, why, ctx in out.drops:
            ledger_store.reject_item(ws, item, why if why in _REJECT_OK else "schema", ctx.model_copy(update={"call_id": call_id}))
            rejected += 1
        nk = bounds.new_keys(known, added_claims)
        self.run_idle = 0 if nk else self.run_idle + 1
        # 3. 아젠다(행동의 마디 요청, 계수기, 닫기, 멈춤)
        pend_reqs: list[dict[str, Any]] = []
        if ar is not None and not ar.skipped:
            for req in ar.node_requests:
                if req.get("op") == "add":
                    cut = self.branch_cut(req["parent"], req["question"], req.get("target") or {},
                                          req.get("basis_claims") or [])
                    if cut is not None:
                        val, thr = getattr(self, "_cut_size", (None, None)) if cut in ("below_trivial", "below_materiality") else (None, None)
                        out.cuts.append({"rule": cut, "node_id": req["parent"],
                                         "value": None if val is None else format(val, "f"),
                                         "threshold": None if thr is None else format(thr, "f"),
                                         "proposed": {"kind": req["kind"], "question": req["question"],
                                                      "target": self._target_of(req.get("target"))},
                                         "basis": list(req.get("basis_claims") or []),
                                         "label": labels.merge([self._cut_label(req),
                                                                getattr(self, "_cut_bl_label", labels.PUBLIC)
                                                                if val is not None else labels.PUBLIC])})
                        continue      # 마디를 만들지 않고 승인 대기에도 올리지 않는다
                    try:
                        child = agenda_store.add_node(ws, parent=req["parent"], kind=req["kind"], question=req["question"],
                                                      target=req.get("target") or {},
                                                      origin=req.get("origin") or "model", label=req["label"],
                                                      basis_claims=req.get("basis_claims") or [],
                                                      approved=bool(req.get("approved")), run_id=self.run_id)
                    except (agenda_store.LimitError, ValueError):
                        continue
                    if ar.pending is not None and ar.pending.get("kind") == "branch":
                        pend_reqs.append({**ar.pending, "detail": {**ar.pending["detail"], "child": child.node_id}})
                        agenda_store.set_status(ws, node.node_id, Status.HOLD.value, "pending")
                elif req.get("op") == "status":
                    agenda_store.set_status(ws, req["node_id"], req["status"], req.get("status_reason"))
            if ar.pending is not None and ar.pending.get("kind") in ("question", "fetch", "external_query"):
                p = dict(ar.pending)
                if p["kind"] != "question":
                    p["detail"] = {**p["detail"], "signature": (ar.data or {}).get("signature")}
                pend_reqs.append(p)
        cur = agenda_store.get(ws, node.node_id)
        c = cur.counters
        steps = c.steps + 1
        idle = 0 if nk else c.idle + 1
        fails = c.failures + 1 if failed else 0
        cur = agenda_store.update(ws, node.node_id, counters={"steps": steps, "idle": idle, "failures": fails})
        reasons: dict[str, str] = {}
        if cur.status == Status.OPEN:
            decision, _ = close.check(ws, cur)
            if decision is not None and decision.closes:
                proposed = picked is not None and picked.action == "propose_close" and ar is not None \
                    and (ar.data or {}).get("decision") is not None
                enough = bounds.sufficient(ws, cur)
                if proposed or enough or not self._unread(cur):
                    close.apply(ws, cur.node_id)
                    if enough:
                        reasons[cur.node_id] = "sufficient"   # 상태 사유는 claims 그대로, node 사건의 reason만
        cur = agenda_store.get(ws, node.node_id)
        if cur.status == Status.OPEN:
            if steps >= lim.node_steps:
                self.set_status(cur.node_id, Status.LIMIT.value, "node_steps")
            elif idle >= lim.idle_node:
                decision, _ = close.check(ws, cur)
                if decision is not None and decision.status == Status.NOT_FOUND:
                    close.apply(ws, cur.node_id)
                else:
                    self.set_status(cur.node_id, Status.LIMIT.value, "no_new_claims")
            elif fails >= lim.step_failures:
                self.set_status(cur.node_id, Status.LIMIT.value, "step_failures")
        elif cur.status == Status.HOLD:
            self.settle_parent(cur.node_id)
        # 4. 대기열
        for p in pend_reqs:
            permissions.enqueue(ws, {**p, "run_id": self.run_id})
        # 5. 실행 기록
        for rec in out.steps:
            self.write_step(rec)
        step_id = out.steps[0]["step_id"] if out.steps else None
        if out.action is not None:
            extra = {"fetched": out.action["fetched"]} if "fetched" in out.action else {}
            self.run.action(step_id, out.action["name"], call_id, out.action["skipped"], **extra)
        if out.claims or out.drops:
            self.run.claims(step_id, [x["claim_id"] for x in added_claims], rejected)
        for cut in out.cuts:
            cut = dict(cut)
            self.run.cut(cut.pop("rule"), step_id=step_id, **cut)
        self.node_event(before, reasons=reasons)
        masked = self._masked(out.steps[0]) if out.steps else ""
        self.io.say(f"[{self.mode}] {node.node_id} {picked.action if picked else '-'}: 주장 +{len(added_claims)}, "
                    f"탈락 {rejected}{masked}")

    def branch_cut(self, parent: str, question: str, target: dict[str, Any], basis: list[str]) -> str | None:
        """가지를 만들기 전의 검사(01의 "라운드"): 개체 전파 1회, `max_rounds`, 시계. 걸리면 규칙 이름."""
        s = self.ws.settings
        tree = agenda_store.load(self.ws)
        rnd = agenda_store.default_round(self.ws, tree, parent, target, None)
        ent = agenda_store._target_entity(target)
        done = bounds.propagated(self.ws, tree) if ent is not None else set()
        cut = bounds.branch_cut(question=question, round_=rnd, as_of=s.as_of, quarters=s.bounds.forward_quarters,
                                max_rounds=s.bounds.max_rounds, target=ent, done_entities=done)
        if cut is not None:
            return cut
        # 크기 규칙(T09 요구 28): 근거 노출 < CT면 `below_trivial`, 부모가 CT ≤ 노출 < PM이면 `below_materiality`
        bl = baseline_mod.baseline(self.ws, tree.get(self.root))
        if bl.status != "set":
            return None
        rule, value = baseline_mod.basis_cut(self.ws, bl, list(basis))
        self._cut_size = (value, bl.CT)
        self._cut_bl_label = bl.label
        if rule is not None:
            return rule
        p = tree.get(parent)
        if p is not None and p.origin != "code":
            prule, ex = baseline_mod.size_rule(self.ws, p, bl)
            if prule == "below_materiality":
                self._cut_size = (ex.value, bl.PM)
                return "below_materiality"
        return None

    @staticmethod
    def _target_of(target: Any) -> str | None:
        return agenda_store._target_entity(target or {})

    def _cut_label(self, req: dict[str, Any]) -> str:
        """`cut`의 표시: 근거 주장과 만들려던 질문 글의 표시를 합친다. 모르는 것은 internal."""
        view = ledger_store.view(self.ws)
        labs = [req.get("label") or labels.INTERNAL]
        labs += [(view.get(c) or {}).get("label") or labels.INTERNAL for c in req.get("basis_claims") or []]
        return labels.merge(labs)

    def _unread(self, node: Any) -> bool:
        opts = policy.options(self.ws, node, self.ws.settings.permission, run_id=self.run_id,
                              revisited=node.node_id in self.revisited)
        return any(o.action == "read" for o in opts)

    # ---- synthesize

    def synthesize(self, stop_reason: str, *, node: str | None = None, reason: str = "investigate_done") -> dict[str, Any]:
        self.stage("synthesize", reason)
        tree = agenda_store.load(self.ws)
        top = tree.need(node or self.root)
        nodes = [top, *tree.descendants(top.node_id)]
        drafts: dict[str, list[dict[str, Any]]] = {}
        passed: dict[str, list[tuple[str, str]]] = {}
        lim = self.ws.settings.limits
        for n in sorted(nodes, key=lambda x: -x.depth):
            view = ledger_store.view(self.ws)
            own = [c for c in view.current() if c.get("node_id") == n.node_id]
            kids = [s for k in tree.children(n.node_id) for s in passed.get(k.node_id, [])]
            if not own and not kids:
                continue
            if self.counters().exceeded(lim) is not None:
                continue        # 한도 뒤에는 모델을 부르지 않는다(틀 문장은 build가 쓴다)
            b = synth_step.build(self.ws, n, child_sentences=kids)
            sid = self.next_step_id()
            r = run_step(synth_step.SPEC, b, self.step_ctx(n.node_id, sid))
            self.write_step(r.record)
            if r.outcome == "failed":
                continue
            entities = {e: v for e, v in b.handles.as_dict().items()}
            for cand in synth_step.to_requests(r, b):
                mapping = {h: b.handles.resolve(h) for h, _ in report_check.placeholders(cand["text"])
                           if b.handles.resolve(h) is not None}
                # 걸음 묶음의 표시: 문장이 가리키지 않은 internal 항목이나 NOTES.md를 본 걸음이면 internal(02)
                d = {"text": cand["text"], "claims": cand["claims"], "handles": mapping, "by": "model",
                     "label": r.record.get("label") or labels.INTERNAL}
                drafts.setdefault(n.node_id, []).append(d)
                from ..notes import store as notes_store
                ents = {e["entity_id"]: e for e in notes_store.current_entities(self.ws)}
                ok, _ = report_check.check_sentence(d, view, ents)
                if ok is not None:
                    # 걸음 묶음, 가리킨 주장, {E}로 채운 개체의 표시를 합친 값(report.check.sentence_label)
                    passed.setdefault(n.node_id, []).append((ok["text"], ok["label"]))
            del entities
        blk = self.bounds_for(stop_reason, top.node_id)
        report = report_build.build(self.ws, self.run_id, self.root, node, drafts=drafts, stop_reason=stop_reason,
                                    bounds=blk)
        self.stage("done", "report_written")
        return report

    def bounds_for(self, stop_reason: str | None, top: str | None = None) -> dict[str, Any] | None:
        """`loop.bounds`가 계산한 보고의 `bounds` 블록. `run_end.bounds`와 보고에 같은 값을 쓴다."""
        tree = agenda_store.load(self.ws)
        top = top or self.root
        if top not in tree:
            return None
        cuts = runlog.events(self.ws, self.run_id, "cut")
        node_ids = [x.node_id for x in [tree.need(top), *tree.descendants(top)]]
        return bounds.bounds_block(stop_reason=stop_reason, tree=tree, root=top, cuts=cuts, nodes=node_ids, ws=self.ws)

    def end(self, stop_reason: str, started: float) -> None:
        c = self.counters()
        tree = agenda_store.load(self.ws)
        nodes = [tree.need(self.root), *tree.descendants(self.root)] if self.root in tree else []
        blk = self.bounds_for(stop_reason)
        extra: dict[str, Any] = {}
        if blk is not None:
            extra = {"stop_kind": blk["stop_kind"], "bounds": blk}
        claims = [x for x in ledger_store.load(self.ws) if x.get("run_id") == self.run_id]
        rej = [x for x in jsonl.read(self.ws.rejected_file) if x.get("run_id") == self.run_id]
        self.run.end(stop_reason, {"steps": c.steps, "steps_failed": c.steps_failed, "claims": len(claims),
                                   "rejected": len(rej), "nodes_open": sum(1 for n in nodes if n.status == Status.OPEN),
                                   "model_calls": c.model_calls},
                     cost=c.cost, seconds=time.monotonic() - started, **extra)


# ---------------------------------------------------------------- 실행 단위의 흐름


def finish_run(m: Machine, stop_reason: str, started: float) -> dict[str, Any]:
    """조사의 끝: 멈춤이면 paused(보고 없음), 아니면 종합과 보고."""
    report = None
    if stop_reason in PAUSE_REASONS:
        m.stage("paused", stop_reason)
    else:
        report = m.synthesize(stop_reason)
    m.end(stop_reason, started)
    return {"run_id": m.run_id, "root": m.root, "stop_reason": stop_reason, "report": report}


def start(ws: Workspace, io: LoopIO, *, text: str, kind: str = "locate", trigger_type: str = "question",
          doc_id: str | None = None, label: str, yes: bool = False, max_steps: int | None = None) -> dict[str, Any]:
    """`tele ask`: intake → recall → agenda → review(→ investigate → synthesize)."""
    acquire(ws)
    started = time.monotonic()
    try:
        run = open_run(ws, io, None)
        m = Machine(ws, io, run, root="", max_steps=max_steps)
        m.stage("intake", "ask")
        m.stage("recall", "new_trigger")
        known = m.recall(text)
        m.stage("agenda", "recall_insufficient")
        m.make_root(text, kind, trigger_type, doc_id, label)
        m.agenda()
        tree = agenda_store.load(ws)
        draft = [n.node_id for n in [tree.need(m.root), *tree.descendants(m.root)]]
        if not yes:
            m.end("waiting_user", started)
            return {"run_id": m.run_id, "root": m.root, "recall": known, "agenda": draft, "stop_reason": "waiting_user",
                    "report": None, "stage": "review"}
        m.confirm()
        m.stage("investigate", "confirmed")
        try:
            why = m.investigate()
        except KeyboardInterrupt:
            why = "user_stop"
        out = finish_run(m, why, started)
        out.update(recall=known, agenda=draft)
        return out
    finally:
        release(ws)


def resume(ws: Workspace, io: LoopIO, *, node: str | None = None, max_steps: int | None = None,
           revisit: bool = False) -> dict[str, Any]:
    """`tele run`: 앞선 실행의 마지막 단계에서 이어 간다. 계수는 새 실행에서 다시 시작한다(# 미정: U39)."""
    prev = runlog.run_ids(ws)
    if not prev:
        raise ValueError("이어 갈 실행이 없다. tele ask로 시작한다")
    root = None
    last = None
    for rid in reversed(prev):
        st = runlog.events(ws, rid, "run_start")
        if st and st[0].get("root"):
            root, last = st[0]["root"], rid
            break
        nodes = [r for r in runlog.events(ws, rid, "node") if r.get("from") is None]
        if nodes:
            tree = agenda_store.load(ws)
            n = tree.get(nodes[0]["node_id"])
            if n is not None:
                root, last = n.root, rid
                break
    if root is None:
        raise ValueError("이어 갈 아젠다가 없다")
    stage = runlog.last_stage(ws, prev[-1]) if last == prev[-1] else runlog.last_stage(ws, last)
    acquire(ws)
    started = time.monotonic()
    try:
        run = open_run(ws, io, root, resumed_from=prev[-1])
        m = Machine(ws, io, run, root=root, max_steps=max_steps, within=node)
        if stage == "review":
            m.stage("review", "resume")
            m.confirm()
            m.stage("investigate", "confirmed")
        elif stage == "paused":
            m.stage("paused", "resume")
            m.stage("investigate", "resume")
        else:
            m.stage("investigate", "resume")
        m.identify()
        m.baseline_node()
        if revisit:
            m.revisit("user", node)
        try:
            why = m.investigate()
        except KeyboardInterrupt:
            why = "user_stop"
        return finish_run(m, why, started)
    finally:
        release(ws)


def report_now(ws: Workspace, io: LoopIO, *, node: str | None = None) -> dict[str, Any]:
    """`tele report`: 어느 단계에서든 현재 상태로 종합한다. 마지막 실행의 계수기를 쓴다."""
    prev = runlog.run_ids(ws)
    if not prev:
        raise ValueError("보고할 실행이 없다")
    rid = prev[-1]
    start_ev = runlog.events(ws, rid, "run_start")
    root = start_ev[0].get("root") if start_ev else None
    if root is None:
        tree = agenda_store.load(ws)
        roots = tree.roots()
        if not roots:
            raise ValueError("아젠다가 없다")
        root = roots[-1].node_id
    run = runlog.open_run(ws, rid, io.config)
    m = Machine(ws, io, run, root=root)
    ends = runlog.events(ws, rid, "run_end")
    stop_reason = ends[-1]["stop_reason"] if ends else None
    return m.synthesize(stop_reason, node=node, reason="report")


__all__ = ["LoopIO", "Machine", "RunBusy", "TRANSITIONS", "WARN_INTERNAL", "acquire", "finish_run", "internal_warning",
           "mark_aborted", "open_run", "release", "report_now", "resume", "start", "transition_ok"]
