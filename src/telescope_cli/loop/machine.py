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
from ..config import Config, check_prompts
from ..ledger import store as ledger_store
from ..ledger.schema import Ctx, RejectReason
from ..notes import resolve
from ..report import build as report_build
from ..report import check as report_check
from ..search import catalog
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
    ("investigate", "investigate"),     # 1단계 끝(`pass1_done`). 단계 값은 그대로다(01)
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
    s = ws.settings
    # 실행 전에 프롬프트 묶음을 확인한다. 빠진 파일이 있으면 설정 오류로 끝낸다(T14).
    check_prompts(io.config, [a for a in s.aliases() if a in io.config.models], io.prompts_root)
    prev = runlog.run_ids(ws)
    mark_aborted(ws, io.config)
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
    relations: list[tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=list)   # (요청, 새 이름의 개체 요청)
    ripples: list[dict[str, Any]] = field(default_factory=list)
    fixed_point: bool = False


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
        self.relations_rejected = 0
        self.last_note: dict[str, Any] = {}
        #: 끝난 실행을 보고만 다시 할 때(`tele report`) 그 조사 실행. 보고의 집계와 확장 후보는 그 실행에서도 읽는다
        self.report_basis: str | None = None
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

    def recall_neighbors(self, text: str) -> list[dict[str, Any]]:
        """`recall` 단계의 관계 노트 이웃(T12 요구 9): 계기 글에 이름이 든 개체의 이웃. 모델을 부르지 않는다."""
        from ..notes import query
        return query.recall_neighbors(self.ws, query.entities_in_text(self.ws, text))[:50]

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
            if n.origin == "code" and n.target.entity == bl.decision_entity and n.kind == "value":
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
                        # 종류를 주지 않은 이름은 종류와 관계없이 풀고, 새 개체만 `other`로 만든다(03의 T04 기록)
                        eid = resolve.resolve(self.ws, req["target_name"]) or \
                            resolve.ensure(self.ws, req["target_name"], "other", None, lab, run_id=self.run_id)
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
                from .. import packs as packs_mod
                si = packs_mod.slot_of(packs_mod.try_load(self.ws), req["question"])
                origin, nlab = ("pack", labels.merge([req["label"], si.label])) if si else ("model", req["label"])
                try:
                    n = agenda_store.add_node(self.ws, parent=node.node_id, kind=req["kind"], question=req["question"],
                                              target=target, origin=origin, label=nlab, approved=False,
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
            if self.bounded():
                return "materiality_bounded"
            self.run_approved()
            if self.pass_no() == 1:
                node = priority.next_node(self.ws, exclude=self.pass1_done_nodes(), back=self.revisited,
                                          root=self.root, within=self.within)
                if node is None or self.pass1_spent():
                    if priority.next_node(self.ws, back=self.revisited, root=self.root, within=self.within) is not None:
                        self.end_pass1()
                        continue
            else:
                node = priority.next_node(self.ws, back=self.revisited, root=self.root, within=self.within)
                if node is not None and self.over_share(node):
                    continue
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
            if self.can_dig(node):
                self.dig(node)
                continue
            self.cycle(node)
            if self.run_idle >= idle_run:
                return "no_new_claims"

    # ---- 두 단계 훑기와 가지별 예산 몫(T10, 초안 §3.5)

    def _root_runs(self) -> list[str]:
        out = []
        for rid in runlog.run_ids(self.ws):
            st = runlog.events(self.ws, rid, "run_start")
            if st and st[0].get("root") == self.root:
                out.append(rid)
        return out

    def pass_no(self) -> int:
        """`investigate` 안의 단계. 이 뿌리의 실행 기록에 `stage`(`pass1_done`)가 있으면 2다."""
        if getattr(self, "_pass", None) == 2:
            return 2
        for rid in self._root_runs():
            if any(r.get("reason") == "pass1_done" for r in runlog.events(self.ws, rid, "stage")):
                self._pass = 2
                return 2
        return 1

    def pass1_done_nodes(self) -> set[str]:
        """1단계에서 더 다루지 않을 마디: `pass1_steps` 주기를 다 쓴 마디."""
        n1 = int(self.ws.settings.bounds.pass1_steps)
        tree = agenda_store.load(self.ws)
        return {n.node_id for n in tree.nodes.values()
                if n.counters.steps >= n1 or (n.origin != "code" and self.branch_of(n.node_id, tree) is None)}

    def pass1_spent(self) -> bool:
        """1단계 몫(`pass1_share` × 조사 예산)을 다 썼는가. 조사 예산은 이 실행에서 1단계를 시작할 때의 잔량이다."""
        from decimal import Decimal
        lim = self.ws.settings.limits
        c = self.counters()
        if not hasattr(self, "_pass1_base"):
            self._pass1_base = (c.model_calls, c.calls_left(lim, self.reserve()))
        start, left = self._pass1_base
        share = Decimal(str(self.ws.settings.bounds.pass1_share)) * Decimal(max(0, left))
        return left > 0 and Decimal(c.model_calls - start) >= share

    def branch_of(self, node_id: str, tree: Any = None) -> str | None:
        """뿌리의 직속 가지(마디 번호). 뿌리 자신이면 None."""
        tree = tree or agenda_store.load(self.ws)
        n = tree.get(node_id)
        while n is not None and n.parent is not None and n.parent != self.root:
            n = tree.get(n.parent)
        return n.node_id if n is not None and n.parent == self.root else None

    def branch_signals(self) -> dict[str, list[str]]:
        """1단계 끝에 정한 가지별 신호(`node` 사건의 `signals`)."""
        out: dict[str, list[str]] = {}
        for rid in self._root_runs():
            for r in runlog.events(self.ws, rid, "node"):
                if r.get("reason") == "pass1_done" and "signals" in r:
                    out[r["node_id"]] = list(r.get("signals") or [])
        return out

    def end_pass1(self) -> None:
        """1단계 끝: 가지마다 신호를 한 번 정해 남기고, 신호 없는 가지는 닫거나 `limit`/`no_signal`로 둔다.
        가지별 예산 몫을 한 번 정해 `budget` 사건으로 고정한다."""
        from decimal import Decimal
        ws = self.ws
        tree = agenda_store.load(ws)
        if self.root not in tree:
            return
        before = self.snapshot()
        branches = [k for k in tree.children(self.root)]
        sigs: dict[str, list[str]] = {}
        for b in branches:
            sub = [b, *tree.descendants(b.node_id)]
            sig: list[str] = []
            for n in sub:
                for x in bounds.signals(ws, n):
                    if x not in sig:
                        sig.append(x)
            sigs[b.node_id] = sig
            st = b.status.value if hasattr(b.status, "value") else b.status
            self.run.node(b.node_id, st, st, "pass1_done", signals=sig)
            if sig or b.origin == "code":
                continue
            for n in sorted(sub, key=lambda x: -x.depth):
                cur = agenda_store.get(ws, n.node_id)
                if cur.status != Status.OPEN or [k for k in tree.children(n.node_id)]:
                    continue
                decision, _ = close.check(ws, cur)
                if decision is not None and decision.closes:
                    close.apply(ws, cur.node_id)
                    self.settle_parent(cur.node_id)
                else:
                    self.set_status(cur.node_id, Status.LIMIT.value, "no_signal")
        # 가지별 예산 몫
        lim = ws.settings.limits
        left = self.counters().calls_left(lim, self.reserve())
        live = [b.node_id for b in branches if sigs.get(b.node_id) or b.origin == "code"]
        shares: dict[str, int] = {}
        if live and left > 0:
            bl = baseline_mod.baseline(ws, tree.get(self.root))
            ws_ = {}
            for nid in live:
                v = None
                if bl.status == "set":
                    v = baseline_mod.exposure(ws, tree.need(nid), bl).value
                ws_[nid] = v
            known = sum((v for v in ws_.values() if v is not None), Decimal(0))
            floor = Decimal(str(ws.settings.bounds.budget_floor)) / len(live)
            w = {nid: (v / known if v is not None and known > 0 else Decimal(1) / len(live)) for nid, v in ws_.items()}
            w = {nid: max(floor, x) for nid, x in w.items()}
            tot = sum(w.values())
            shares = {nid: max(1, int(Decimal(left) * x / tot)) for nid, x in w.items()}
        self.run.event("budget", root=self.root, left=left, shares=shares, label=labels.PUBLIC)
        self.run.stage("investigate", "investigate", "pass1_done")
        self._pass = 2
        self.node_event(before, reasons={})
        self.io.say(f"[{self.mode}] 1단계 끝: 신호 있는 가지 {len(live)}/{len(branches)}")

    def budget_shares(self) -> tuple[dict[str, int], str | None]:
        last = None
        for rid in self._root_runs():
            for r in runlog.events(self.ws, rid, "budget"):
                last = r
        return (dict(last.get("shares") or {}), last.get("at")) if last else ({}, None)

    def over_share(self, node: Any) -> bool:
        """몫을 다 쓴 가지의 열린 마디는 `limit`/`budget_share`. 멈췄으면 True."""
        from .limits import step_calls
        shares, since = self.budget_shares()
        tree = agenda_store.load(self.ws)
        b = self.branch_of(node.node_id, tree)
        if b is None or b not in shares or since is None:
            return False
        sub = {b, *(d.node_id for d in tree.descendants(b))}
        used = 0
        for rid in self._root_runs():
            for r in runlog.events(self.ws, rid, "step"):
                if (r.get("at") or "") >= since and r.get("node_id") in sub:
                    used += step_calls(r)
        if used < shares[b]:
            return False
        before = self.snapshot()
        self.set_status(node.node_id, Status.LIMIT.value, "budget_share")
        self.node_event(before)
        return True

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
            if ar.call is not None and isinstance(d.get("signature"), str):
                # 대기에 올린 선택지의 서명으로 남긴다. 나갈 인자는 올릴 때 다듬어져(대상 이름 더하기) 서명이 달라지므로,
                # 실행한 인자의 서명만 남기면 같은 선택지가 실행되지 않은 것으로 보여 같은 승인 요청이 되풀이된다
                ar.call = dict(ar.call, signature=d["signature"])
            call_id = registry.log_call(ws, ar.call) if ar.call is not None else None
            ok = ar.call is not None and bool(ar.call.get("ok"))
            permissions.set_status(ws, req["req_id"], "done" if ok else "failed", call_id=call_id)
            extra = {"fetched": int((ar.data or {}).get("fetched") or 0)} if action == "fetch" else {}
            self.run.action(None, action, call_id, ar.skipped, req_id=req["req_id"], **extra)
            for nid in [node.node_id, *((d.get("nodes") or []))]:
                cur = agenda_store.get(ws, nid)
                if cur is not None and cur.status == Status.HOLD and cur.status_reason == "pending":
                    permissions.reopen(ws, nid)
            if extra.get("fetched"):
                self.reset_idle()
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

    # ---- 직접 찾기(도구를 쓸 수 있는 모델이 적재된 문서를 직접 뒤진다)

    DIG_KINDS = ("locate", "value", "criterion")

    def _browser(self) -> Any:
        """근거 고르기 역할의 별칭이 폴더를 읽고 찾을 수 있는 어댑터면 그것을, 아니면 None."""
        s = self.ws.settings
        if self.mode != "external":
            return None
        alias = s.model_for("extract")
        conf = self.io.config.models.get(alias)
        if conf is None or conf.adapter != "claude":
            return None
        if not hasattr(self, "_browser_cache"):
            ad = None
            try:
                if self.io.make_llm is not None:
                    ad = self.io.make_llm(alias)
                if not getattr(ad, "can_browse", False):
                    # 화면이 어댑터를 감싸 넘기면(오류 지켜보기) 폴더 읽기 기능이 가려진다. 설정의 어댑터를 직접 만든다
                    from ..llm.base import make
                    ad = make(alias, self.io.config)
            except Exception:  # noqa: BLE001
                ad = None
            self._browser_cache = ad if getattr(ad, "can_browse", False) else None
        return self._browser_cache

    def can_dig(self, node: Any) -> bool:
        if node.kind not in self.DIG_KINDS or node.origin == "code" and node.kind != "value":
            return False
        if agenda_store.load(self.ws).children(node.node_id):
            return False
        if self._browser() is None:
            return False
        rev = catalog.corpus_rev(self.ws)
        if rev.startswith("0-"):
            return False
        dug = getattr(self, "_dug", None)
        if dug is None:
            dug = self._dug = {(c.get("node_id"), c.get("corpus_rev")) for c in jsonl.read(self.ws.calls_file)
                               if c.get("action") == "read" and (c.get("args") or {}).get("dig")}
        return (node.node_id, rev) not in dug

    def dig(self, node: Any) -> None:
        """마디 하나를 직접 찾는다. 모델은 위치만 내고, 사실은 장부의 대조를 통과한 것만 들어간다."""
        from ..llm.base import LLMError
        from ..notes import store as notes_store
        from . import dig as dig_mod
        ws, s = self.ws, self.ws.settings
        ad = self._browser()
        alias = s.model_for("extract")
        rev = catalog.corpus_rev(ws)
        self._dug.add((node.node_id, rev))
        before = self.snapshot()
        out = _Pending()
        step_id = self.next_step_id()
        view, n_docs = dig_mod.build_view(ws, public_only=True)
        tree = agenda_store.load(ws)
        anc, cur = [], node
        while cur.parent is not None:
            cur = tree.need(cur.parent)
            if cur.label == labels.PUBLIC:
                anc.append(cur.question)
        root = tree.need(self.root)
        subject = node.target.entity or root.target.entity
        ent = notes_store.get_entity(ws, subject) if subject else None
        target = ent["name"] if ent and ent.get("label") == labels.PUBLIC else None
        rec = {**aborted_record(step_id, node.node_id, self.mode), "type": "extract", "role": "extract",
               "model": alias, "external": True, "prompt_hash": dig_mod.PROMPT_HASH, "label": labels.PUBLIC,
               "outcome": "failed", "fail_reason": None}
        call = {"action": "read", "purpose": "find", "args": {"dig": True, "docs": n_docs},
                "signature": registry.signature(node.node_id, "dig", {"rev": rev}), "hits": [], "results": [],
                "read": {"chunks": 1, "chunks_failed": 0, "chunks_skipped": 0, "redo": []}, "follow": "failed",
                "external": True, "query_label": labels.PUBLIC, "approved": "auto", "corpus_rev": rev, "ok": True,
                "error": None, "node_id": node.node_id, "run_id": self.run_id, "step_id": step_id}
        failed = True
        if node.label != labels.PUBLIC or n_docs == 0:
            rec["fail_reason"] = "blocked_label"
        else:
            user = dig_mod.user_text(node.question, list(reversed(anc)), target, str(s.as_of))
            self.io.say(f"[{self.mode}] {node.node_id} 문서 {n_docs}건에서 직접 찾는 중: {node.question[:60]}")
            try:
                reply = ad.browse(dig_mod.SYSTEM, user, str(view))
                parsed = dig_mod.parse_output(reply.text)
                rec.update(tokens_in=reply.tokens_in, tokens_out=reply.tokens_out, seconds=reply.seconds,
                           messages=[{"role": "system", "content": dig_mod.SYSTEM}, {"role": "user", "content": user}])
                if parsed is None:
                    rec["fail_reason"] = "not_json"
                else:
                    reqs, drops = dig_mod.to_requests(ws, parsed, subject)
                    ctx = Ctx(node_id=node.node_id, run_id=self.run_id, step_id=step_id, model=alias,
                              prompt_hash=dig_mod.PROMPT_HASH, bundle_label=labels.PUBLIC)
                    for req in reqs:
                        out.claims.append((req, ctx))
                    for item, why in drops:
                        out.drops.append((item, why, ctx))
                    rec.update(output=parsed, outcome="ok" if not drops else "partial")
                    call.update(follow="ok", results=sorted({r["loc"].rsplit(".", 1)[0] if r["loc"].count(".") > 1
                                                             else r["loc"] for r in reqs})[:50],
                                hits=[{"query": str(q)[:60], "count": 0} for q in (parsed.get("searched") or [])[:5]
                                      if isinstance(q, str)])
                    failed = False
            except LLMError as e:
                rec["fail_reason"] = e.kind
                call.update(ok=False, error=str(e)[:200])
        out.steps.append(rec)
        if out.claims:
            self._attrs(node, out)

        class _AR:  # 행동 결과의 모양만 맞춘다(호출 기록 하나)
            pending = None
            skipped = None
            node_requests: list = []
            data: dict = {}
        ar = _AR()
        ar.call = call
        self.finish(node, out, before, added=None, new_keys=None, failed=failed, picked=None, ar=ar)

    def seed(self) -> int:
        """기본 자료 받기: 뿌리 대상에 외부 식별자가 있으면, 조사 전에 코드가 기본 자료(연결 장치의 `core`)를 받아 적재한다.

        모델을 부르지 않는다. 기간은 질문 글의 연도(없으면 기준 시점의 전해)와 그 전해다. 수치 자료는 두 해 모두,
        원문은 질문의 해만 받는다. 권한 수준 `collect` 이상, 전송 모드 `external`일 때만 한다. 수집 한도를 센다."""
        from ..connectors import base as cbase
        from ..notes import store as notes_store
        ws, s = self.ws, self.ws.settings
        if self.mode != "external" or not s.allow_external or not permissions.allowed("collect", s.permission):
            return 0
        root = agenda_store.get(ws, self.root)
        if root is None:
            return 0
        as_of_year = int(str(s.as_of)[:4])
        years = sorted({int(p[:4]) for p in bounds.question_periods(root.question) if int(p[:4]) <= as_of_year})
        years = years or [as_of_year - 1]
        q_from, q_to = str(years[0]), str(years[-1])
        got = 0
        for e in policy._target_entities(root):
            ent = notes_store.get_entity(ws, e)
            if ent is None or not ent.get("codes"):
                continue
            for conn in cbase.registered():
                core = getattr(conn, "core", None)
                if not callable(core):
                    continue
                done = any(c.get("action") == "find_source" and c.get("ok") and (c.get("args") or {}).get("seed")
                           and (c.get("args") or {}).get("entity") == e and (c.get("args") or {}).get("connector") == conn.name
                           and (c.get("args") or {}).get("period") == f"{years[0] - 1}/{q_to}"
                           for c in jsonl.read(ws.calls_file))
                if done:
                    continue
                base_call = {"purpose": "find", "signature": registry.signature(root.node_id, "seed", {"entity": e, "connector": conn.name, "to": q_to}),
                             "hits": [], "read": None, "follow": None,
                             "external": True, "query_label": labels.PUBLIC, "approved": "auto", "node_id": root.node_id,
                             "run_id": self.run_id, "step_id": None}
                started = time.monotonic()
                try:
                    with cbase.using(ws, self.io.config):
                        cands = core(cbase.FindQuery(codes=tuple(sorted(ent["codes"].items())), period_from=str(years[0] - 1),
                                                     period_to=q_to, as_of=str(s.as_of)))
                    ok, err = True, None
                except cbase.ConnectorError as ex:
                    cands, ok, err = [], False, str(ex)[:300]
                registry.log_call(ws, {**base_call, "action": "find_source",
                                       "args": {"connector": conn.name, "entity": e, "seed": True,
                                                "period": f"{years[0] - 1}/{q_to}"},
                                       "results": [source_actions.candidate_dict(c) for c in cands],
                                       "corpus_rev": catalog.corpus_rev(ws), "ok": ok, "error": err,
                                       "seconds": time.monotonic() - started})
                if not ok:
                    self.io.say(f"[{self.mode}] 기본 자료 목록을 받지 못했다({conn.name}): {err}")
                    continue
                self.io.say(f"[{self.mode}] 기본 자료 {len(cands)}건을 받는다({conn.name}, {years[0] - 1}~{q_to})")
                for c in cands:
                    if c.kind == "filing" and (c.params.get("period") or "")[:4] < q_from:
                        continue                         # 원문은 질문의 해만. 전해는 수치 자료로 견준다
                    if self.counters().exceeded(s.limits) is not None:
                        break
                    cd = source_actions.candidate_dict(c)
                    started = time.monotonic()
                    try:
                        out = source_actions.load(ws, c, self.io.config)
                        call = {"ok": True, "error": None, "results": [d["doc_id"] for d in out["docs"]]}
                        n = out["new"]
                    except cbase.ConnectorError as ex:
                        call, n = {"ok": False, "error": str(ex)[:300], "results": []}, 0
                    call_id = registry.log_call(ws, {**base_call, "action": "fetch", "purpose": None, "args": cd, **call,
                                                     "corpus_rev": catalog.corpus_rev(ws),
                                                     "seconds": time.monotonic() - started})
                    self.run.action(None, "fetch", call_id, None, fetched=n)
                    mark = "받음" if call["ok"] else f"실패: {call['error']}"
                    self.io.say(f"[{self.mode}]   {c.title} ({c.published_date}) {mark}")
                    got += n
        if got:
            self.reset_idle()
        return got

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
        p1 = self.pass_no() == 1 and (node.origin == "code" or self.branch_of(node.node_id, tree) is not None)
        collect_ok = bounds.may_collect(ws, node)
        for o in opts:
            rule = "sufficient" if enough and bounds.cut_sufficient(o) else bounds.cut_option(o, done_e, done_s)
            if rule is None and p1 and (o.action == "propose_branch"
                                        or (o.action in ("find_source", "fetch") and not collect_ok)):
                rule = "pass1"      # 1단계(넓고 얕게)에서는 가지를 늘리지 않고, 신호 없이 수집하지 않는다
            if rule:
                options_cut[rule] = options_cut.get(rule, 0) + 1     # 선택지는 사건이 아니라 수로 남긴다(02)
            else:
                kept.append(o)
        opts = kept
        before = self.snapshot()
        if node.counters.idle >= lim.idle_node and self.absence_due(node):
            # 새 정보가 끊긴 마디: 모델 없이 부재 기록을 한 번 해 본다(T10). 조건 미달이면 거부가 남는다
            step_id = self.next_step_id()
            picked = policy.Option("record_absence", {"kind": "not_found", "refs": []}, label=node.label,
                                   target_label=node.label, node_id=node.node_id, step_label=node.label)
            # 모델을 부르지 않은 고르기다. 무엇을 코드가 골랐는지 출력 칸에 남긴다(빈 출력의 ok로 보이지 않게)
            out.steps.append({**aborted_record(step_id, node.node_id, self.mode), "type": "choose",
                              "outcome": "ok", "fail_reason": None, "label": node.label,
                              "output": {"by": "code", "action": "record_absence", "kind": "not_found",
                                         "reason": "idle_node"}})
            ar, _ = self.act(node, picked, step_id, out)
            self.finish(node, out, before, added=None, new_keys=None, failed=False, picked=picked, ar=ar)
            return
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
        if picked.action == "draft_estimate":
            actx.counter_req = bounds.counter_requirement(ws, node, agenda_store.get(ws, self.root))
        ar = registry.execute(ws, node, picked.action, picked.args, s.permission, actx)
        out.action = {"name": picked.action, "skipped": ar.skipped}
        if picked.action == "fetch":
            out.action["fetched"] = int((ar.data or {}).get("fetched") or 0)
        if ar.note is not None:
            self.last_note[node.node_id] = ar.note
        follow_failed = False
        if not ar.skipped:
            # 코드가 만든 주장 요청(try_match의 코드 판정, record_absence)과 거부(T10)
            cctx = Ctx(node_id=node.node_id, run_id=self.run_id, step_id=step_id,
                       bundle_label=picked.step_label or node.label)
            for req in ar.claim_requests:
                out.claims.append((req, cctx))
            data = ar.data or {}
            rej = data.get("reject")
            mo = data.get("match")
            if mo is not None and getattr(mo, "reject", None):
                rej = mo.reject
            if rej:
                out.drops.append(({"kind": picked.action, **dict(picked.args or {})}, rej[0], cctx, rej[1]))
        if picked.action == "neighbors":
            self.ripple(node, ar, out)
        if ar.follow is None or ar.skipped:
            return ar, False
        f = ar.follow
        if f.step == "match":
            return ar, self._match(node, ar, out)
        if f.step == "extract":
            follow_failed = self._extract(node, ar, out)
        elif f.step == "pick_cells":
            follow_failed = self._cells(node, ar, out)
        elif f.step == "calc":
            follow_failed = self._calc(node, ar, out)
        elif f.step in ("estimate", "propose"):
            follow_failed = self._draft(node, ar, out)
        elif f.step == "relate":
            follow_failed = self._relate(node, ar, out)
        return ar, follow_failed

    def _relate(self, node: Any, ar: Any, out: _Pending) -> bool:
        """`note_relation`(T12): 풀리지 않은 이름마다 `resolve`, 이어서 `relate`. 관계 요청은 `finish`가 검사해 쓴다.
        이름 하나라도 `unsure`나 걸음 실패로 남으면 관계를 쓰지 않는다."""
        from .. import packs as packs_mod
        from ..notes import store as notes_store
        from ..steps import relate as relate_step, resolve as resolve_step
        ws, lim = self.ws, self.ws.settings.limits
        inp = ar.follow.inputs
        view = ledger_store.view(ws)
        claim = view.get(inp["claim"])
        ents: list[dict[str, Any]] = []
        for eid in inp["entities"]:
            e = notes_store.get_entity(ws, eid)
            if e is not None:
                ents.append(e)
        new_names: dict[str, dict[str, Any]] = {}
        for name, cands in (inp.get("ask") or {}).items():
            if self.counters_with(out).exceeded(lim) is not None:
                return False
            b = resolve_step.build(ws, name, claim["label"], claim.get("quote") or "", claim["label"], cands)
            r = run_step(resolve_step.SPEC, b, self.step_ctx(node.node_id, self.next_step_id()))
            out.steps.append(r.record)
            res = resolve_step.to_request(r, b)
            if res["status"] == "entity":
                e = notes_store.get_entity(ws, res["entity_id"])
                if e is not None and all(x["entity_id"] != e["entity_id"] for x in ents):
                    ents.append(e)
            elif res["status"] == "new":
                new_names[relate_step.NEW_PREFIX + name] = res
                ents.append({"entity_id": relate_step.NEW_PREFIX + name, "name": name, "type": res["type"],
                             "label": res["label"]})
            else:
                self.last_note[node.node_id] = registry.Note("관계 노트: 이름을 풀지 못했다", claim["label"], reason="unsure")
                return res["status"] == "failed" and r.fail_reason != "blocked_label"
        if len(ents) < 2 or self.counters_with(out).exceeded(lim) is not None:
            return False
        pk = packs_mod.try_load(ws)
        tgt = notes_store.get_entity(ws, node.target.entity) if node.target.entity else None
        attrs = packs_mod.slot_attrs(pk, tgt["type"] if tgt else None)
        types = (*notes_store.RELATION_TYPES, *pk.relation_types)
        b = relate_step.build(ws, claim, ents, rel_types=tuple(dict.fromkeys(types)), attrs=attrs,
                              doc_subject=inp.get("doc_subject"))
        r = run_step(relate_step.spec(tuple(dict.fromkeys(types))), b, self.step_ctx(node.node_id, self.next_step_id()))
        out.steps.append(r.record)
        if ar.call is not None:
            ar.call = dict(ar.call, follow=r.outcome)
        req = relate_step.to_request(r, b)
        if req is None:
            return r.outcome == "failed" and r.fail_reason != "blocked_label"
        if inp.get("evidence") and inp["evidence"] != claim["claim_id"]:
            req["claims"] = [inp["evidence"]]
        news = {k: v for k, v in new_names.items() if k in (req["src"], req["dst"])}
        req["_label"] = r.record.get("label") or labels.INTERNAL
        out.relations.append((req, news))
        return False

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
            if loc.kind == "number" and quantity.time_token(self.ws, loc):
                missing = [a for a in missing if a != "unit"]     # 기간·차례의 수에는 단위를 묻지 않는다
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
                        if quantity.unit_allowed(self.ws, req["loc"], where, (u, sc)) is not None:
                            # 무리에 나눠 쓰는 답이라도 이 수에 맞지 않으면(기간 낱말 앞의 수, 다른 수의 단위) 받지 않는다
                            continue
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

    def _match(self, node: Any, ar: Any, out: _Pending) -> bool:
        """`match` 걸음(T10): 코드가 가르지 못한 `name`만 모델이 고르고, 판정은 `ledger.match.decide`가 한다."""
        from ..ledger import match as match_mod
        from ..steps import match as match_step
        if self.counters_with(out).exceeded(self.ws.settings.limits) is not None:
            return False
        b = match_step.build(self.ws, node, ar.follow.inputs)
        sid = self.next_step_id()
        r = run_step(match_step.SPEC, b, self.step_ctx(node.node_id, sid))
        out.steps.append(r.record)
        ctx = self._ctx_for(node, r)
        for item, why in r.dropped:
            out.drops.append((item, why, ctx))
        pick = match_step.pick_of(r, b)
        if ar.call is not None:
            ar.call = dict(ar.call, follow="failed" if r.outcome == "failed" else r.outcome)
        if pick is False:
            return r.fail_reason != "blocked_label"
        res = match_mod.decide(ledger_store.view(self.ws), ar.follow.inputs["evaluation"], pick, model=True)
        if res.claim is not None:
            out.claims.append((res.claim, ctx))
        elif res.reject is not None:
            out.drops.append(({"kind": "match", "left": ar.follow.inputs["left"], "pick": pick}, res.reject[0], ctx,
                              res.reject[1]))
        return False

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
        pend_after: list[dict[str, Any]] = []
        rejected = 0
        reused: list[str] = []
        attached_now: list[str] = []
        for req, ctx in out.claims:
            ctx = ctx.model_copy(update={"call_id": call_id})
            got = self._reuse_existing(req, ctx)
            if got:
                if isinstance(got, tuple):
                    # 같은 위치의 사실이 이미 있다: 다시 적지 않고 이 마디에 붙인다. 실행 기록에 갈음한 번호를 남긴다
                    cid, newly = got
                    reused.append(cid)
                    if newly:
                        attached_now.append(cid)
                continue
            try:
                r = ledger_store.append(ws, req, ctx)
            except (ValueError, NotImplementedError) as e:
                ledger_store.reject_item(ws, req, "required_empty", ctx, detail=str(e)[:200])
                rejected += 1
                continue
            if r.ok:
                added_claims.append(r.claim)
                self._after_append(node, r, pend_after)
                if req.get("kind") == "calc" and req.get("as_size") and ctx.node_id and self.size_ok(r.claim):
                    # 크기 재기(T09 요구 13): 결과 단위가 배나 %일 때만 장부가 받고, 분모가 기준치일 때만 붙인다
                    agenda_store.update(ws, ctx.node_id, size={"claim_id": r.claim_id,
                                                               "ratio": r.claim["result"]["value"]})
            else:
                rejected += 1
        for d in out.drops:
            item, why, ctx = d[:3]
            ledger_store.reject_item(ws, item, why if why in _REJECT_OK else "schema",
                                     ctx.model_copy(update={"call_id": call_id}),
                                     detail=str(d[3])[:200] if len(d) > 3 else "")
            rejected += 1
        nk = bounds.new_keys(known, added_claims)
        if attached_now:
            # 이 마디에 새로 붙은 사실은 이 마디의 새 근거다(장부의 새 주장은 아니다)
            nk = set(nk) | {f"attach:{node.node_id}:{c}" for c in attached_now}
        before_rej = self.relations_rejected
        added_rels = self._write_relations(out)
        rejected += self.relations_rejected - before_rej
        if added_rels:
            nk = set(nk) | {f"rel:{x}" for x in added_rels}
        # 승인 대기로 미룬 걸음은 새 정보가 없던 걸음으로 세지 않는다. 문서를 새로 적재한 걸음은 새 정보다
        deferred = ar is not None and ar.pending is not None
        loaded = ar is not None and not ar.skipped and bool(((ar.data or {}).get("load") or {}).get("created"))
        if not deferred:
            self.run_idle = 0 if (nk or loaded) else self.run_idle + 1
        if loaded:
            self.reset_idle(skip=node.node_id)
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
        for x in pend_after:
            if "pending" in x:
                pend_reqs.append(x["pending"])
                agenda_store.set_status(ws, x["hold"], Status.HOLD.value, "ask_user")
            elif "discrepancy" in x:
                cut = self.discrepancy_node(node, *x["discrepancy"])
                if cut is not None:
                    out.cuts.append(cut)
        self._write_ripples(node, out)
        if out.ripples:
            nk = set(nk) | {f"ripple:{r['entity']}" for r in out.ripples}
        cur = agenda_store.get(ws, node.node_id)
        c = cur.counters
        steps = c.steps + 1
        idle = c.idle if deferred else (0 if (nk or loaded) else c.idle + 1)
        fails = c.failures + 1 if failed else 0
        cur = agenda_store.update(ws, node.node_id, counters={"steps": steps, "idle": idle, "failures": fails})
        reasons: dict[str, str] = {}
        if cur.status == Status.OPEN:
            from .. import packs as packs_mod
            extra_n = packs_mod.close_extra(packs_mod.try_load(ws), cur)
            decision, _ = close.check(ws, cur, extra=extra_n)
            if decision is not None and decision.closes:
                proposed = picked is not None and picked.action == "propose_close" and ar is not None \
                    and (ar.data or {}).get("decision") is not None
                enough = bounds.sufficient(ws, cur)
                if proposed or enough or not self._unread(cur):
                    close.apply(ws, cur.node_id, extra=extra_n)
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
                elif self.absence_due(cur):
                    pass        # 다음 주기에 부재 기록을 한 번 해 본다(T10)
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
            self.run.claims(step_id, [x["claim_id"] for x in added_claims], rejected,
                            **({"reused": list(dict.fromkeys(reused))} if reused else {}))
        for cut in out.cuts:
            cut = dict(cut)
            self.run.cut(cut.pop("rule"), step_id=step_id, **cut)
        if out.fixed_point:
            reasons.setdefault(node.node_id, f"fixed_point:{int(getattr(node, 'round', 0) or 0) + 1}")
        self.node_event(before, reasons=reasons)
        masked = self._masked(out.steps[0]) if out.steps else ""
        failed_note = ""
        if (picked is not None and picked.action in ("find_source", "fetch") and ar is not None
                and ar.call is not None and not ar.call.get("ok") and ar.call.get("error")):
            # 밖에서 찾기·받기의 실패는 사용자 화면에 이유를 보인다(오류 글에는 키가 없다). 모델 묶음에는 넣지 않는다
            failed_note = f" | 실패: {str(ar.call['error'])[:200]}"
        self.io.say(f"[{self.mode}] {node.node_id} {picked.action if picked else '-'}: 주장 +{len(added_claims)}, "
                    f"탈락 {rejected}{masked}{failed_note}")

    def _write_relations(self, out: _Pending) -> list[str]:
        """관계 요청을 검사해 쓴다. 새 이름의 개체는 관계가 검사를 통과할 때만 만든다(표시: 걸음 묶음과 이름의 표시)."""
        from .. import packs as packs_mod
        from ..notes import resolve as nres, store as notes_store
        ws = self.ws
        pk = packs_mod.try_load(ws)
        extra = tuple(pk.relation_types)
        written: list[str] = []
        for req, news in out.relations:
            req = dict(req)
            step_label = req.pop("_label", labels.INTERNAL)
            try:
                for side in ("src", "dst"):
                    if req[side] in news:
                        n = news[req[side]]
                        req[side] = nres.ensure(ws, n["name"], n["type"], None,
                                                labels.merge([step_label, n["label"]]), run_id=self.run_id)
                written.append(notes_store.add_relation(ws, {**req, "run_id": self.run_id}, extra_types=extra))
            except (notes_store.NoteRejected, ValueError):
                self.relations_rejected += 1     # 미정: T12 — 관계 탈락은 장부의 rejected가 아니라 수만 센다
        return written

    def _reuse_existing(self, req: dict[str, Any], ctx: Any) -> bool | tuple[str, bool]:
        """이미 장부에 있는 것을 다시 적지 않는다. 같은 마디의 같은 계산(산식, 입력, 기준 검사)과, 같은 위치의
        현재 판 사실이다. 사실이 다른 마디의 것이면 이 마디의 `attached`에 더해 닫는 주장으로 세게 한다
        (문구는 위치에서 코드가 자르므로 위치가 같으면 인용도 같다).
        대상(`subject`)이 다른 사실, 정정으로 대체하는 요청, 재검토·기각 표시가 붙은 사실은 갈음하지 않는다.
        사실을 갈음했으면 (갈음한 주장 번호, 이 마디에 새로 붙였는가)를 돌려준다."""
        if req.get("kind") == "calc" and not req.get("supersedes") and ctx.node_id:
            # 같은 마디에 산식, 입력, 기준 검사가 같은 현재 판 계산이 있으면 다시 적지 않는다(결과도 같다)
            view = ledger_store.view(self.ws)
            same = next((c for c in view.current() if c.get("kind") == "calc" and c.get("node_id") == ctx.node_id
                         and c.get("expr") == req.get("expr") and c.get("inputs") == req.get("inputs")
                         and ((c.get("test") or {}).get("op"), (c.get("test") or {}).get("threshold"))
                         == ((req.get("test") or {}).get("op"), (req.get("test") or {}).get("threshold"))), None)
            if same is None:
                return False
            if req.get("as_size"):
                # 크기 재기는 장부와 같은 단위 검사(배나 %)를 거친 뒤에만 그 계산을 마디의 크기로 붙인다
                if (same.get("result") or {}).get("unit") not in ("배", "%"):
                    return False
                if not self.size_ok(same):
                    return True     # 같은 계산은 이미 있다. 기준치 대비가 아니면 크기로 붙이지 않는다
                agenda_store.update(self.ws, ctx.node_id, size={"claim_id": same["claim_id"],
                                                                 "ratio": same["result"]["value"]})
            return True
        if req.get("kind") != "fact" or not req.get("loc") or req.get("supersedes") or not ctx.node_id:
            return False
        view = ledger_store.view(self.ws)
        for c in view.current():
            if c.get("kind") != "fact" or c.get("loc") != req["loc"]:
                continue
            if req.get("subject") is not None and c.get("subject") != req.get("subject"):
                continue    # 대상이 다른 주장은 다른 주장이다(대상이 없는 요청은 있는 사실로 갈음한다)
            st = view.marks_of(c["claim_id"])
            if st.review_needed or st.rejected:
                continue
            newly = False
            if c.get("node_id") != ctx.node_id:
                n = agenda_store.get(self.ws, ctx.node_id)
                if n is not None and c["claim_id"] not in (n.attached or []):
                    agenda_store.update(self.ws, ctx.node_id, attached=[*(n.attached or []), c["claim_id"]])
                    newly = True
            return c["claim_id"], newly
        return False

    def _after_append(self, node: Any, r: Any, later: list[dict[str, Any]]) -> None:
        """장부에 들어간 주장 뒤의 일(T10). 아젠다와 대기열에 쓸 것은 `later`에 모아 정해진 순서에 쓴다.

        - `not_separable` 부재: 구조 근거의 인용을 보이는 확인 질문을 올리고 마디를 `hold`(`ask_user`)로 둔다(U36).
        - `conflicts` 연결: 불일치를 푸는 `match` 마디를 코드가 만든다. 차이가 CT 이하면 만들지 않고 `cut`.
        - 전제의 근거 찾기 마디에 붙은 수치 사실: 전제와 값을 견줘 잇는다(U35)."""
        from ..ledger import conflict
        c = r.claim
        if c.get("kind") == "absence" and c.get("type") == "not_separable":
            view = ledger_store.view(self.ws)
            quotes = [str((view.get(x) or {}).get("quote") or "") for x in c.get("structural_basis") or []]
            later.append({"pending": {"kind": "question", "label": c["label"], "node_id": node.node_id,
                                      "status": "pending",
                                      "detail": {"text": "구조상 따로 드러날 수 없다고 볼까요? 받아들이려면 "
                                                         f"tele accept {c['claim_id']}",
                                                 "claim_id": c["claim_id"], "quotes": quotes}},
                          "hold": node.node_id})
        for rel, other in r.links or []:
            if rel == "conflicts":
                later.append({"discrepancy": (other, c["claim_id"])})
        cur = agenda_store.get(self.ws, node.node_id)
        if c.get("kind") == "fact" and cur is not None:
            for pid in cur.basis_claims or []:
                try:
                    conflict.link_premise(self.ws, pid, c["claim_id"])
                except (ValueError, KeyError):
                    continue

    def size_ok(self, calc: dict[str, Any]) -> bool:
        """크기로 붙일 계산인가: 기준선이 정해졌고 산식이 기준치에 대비한 크기(분모가 기준치)다. 기준치가 분자인
        비율이나 기준선이 없을 때의 비율은 크기로 붙이지 않는다(계산 주장은 장부에 남는다)."""
        bl = baseline_mod.baseline(self.ws, agenda_store.get(self.ws, self.root))
        if bl.status != "set":
            return False
        return baseline_mod.relative_to_base(calc.get("expr") or "", calc.get("inputs") or {}, bl.base)

    def reset_idle(self, skip: str | None = None) -> list[str]:
        """새 문서가 적재되면 뿌리 나무의 열린 마디의 `idle`을 0으로 둔다(새 문서를 찾고 읽기 전에 부재로 닫지
        않게). 바꾼 마디의 번호."""
        tree = agenda_store.load(self.ws)
        if self.root not in tree:
            return []
        out = []
        for n in [tree.need(self.root), *tree.descendants(self.root)]:
            if n.node_id != skip and n.status == Status.OPEN and n.counters.idle:
                agenda_store.update(self.ws, n.node_id, counters={**n.counters.model_dump(), "idle": 0})
                out.append(n.node_id)
        return out

    def absence_due(self, node: Any) -> bool:
        """부재 기록을 지금 문서 묶음에서 아직 해 보지 않았고 해 볼 수 있는 마디인가. 해 볼 수 있으려면 지금 문서
        묶음에서 돈 탐색이 있어야 한다(`record_absence`의 전제 조건)."""
        from ..actions import record as record_actions
        rev = catalog.corpus_rev(self.ws)
        for c in jsonl.read(self.ws.calls_file):
            if (c.get("node_id") == node.node_id and c.get("action") == "record_absence"
                    and c.get("corpus_rev") == rev):
                return False
        ctx = registry.ActionCtx(level=self.ws.settings.permission)
        return record_actions._pre_absence(self.ws, node, None, ctx) is None

    def discrepancy_node(self, node: Any, a: str, b: str) -> dict[str, Any] | None:
        """불일치 두 사실을 근거로 `match` 마디 하나(`origin: code`, 승인됨). 같은 쌍의 마디가 있으면 만들지 않는다.
        기준선이 있고 차이가 CT 이하면 `cut`(`below_tolerance`)를 돌려준다."""
        from decimal import Decimal
        from ..ledger import conflict
        tree = agenda_store.load(self.ws)
        for n in tree.nodes.values():
            if n.origin == "code" and set(n.basis_claims or []) == {a, b}:
                return None
        view = ledger_store.view(self.ws)
        ca, cb = view.get(a), view.get(b)
        if ca is None or cb is None:
            return None
        lab = labels.merge([ca["label"], cb["label"]])
        d = conflict.diff(ca, cb)
        bl = baseline_mod.baseline(self.ws, tree.get(self.root)) if self.root in tree else None
        base = view.get(bl.base) if bl is not None and bl.base else None
        # CT는 기준치의 단위·통화·연결 여부로 잰 값이다. 두 사실이 기준치와 정렬될 때만 견준다
        aligned = base is not None and all(baseline_mod._aligned_abs(base, x) is not None for x in (ca, cb))
        if (bl is not None and bl.status == "set" and bl.CT is not None and d is not None and aligned
                and Decimal(d) <= bl.CT):
            return {"rule": "below_tolerance", "node_id": node.node_id, "value": format(d, "f"),
                    "threshold": format(bl.CT, "f"), "basis": [a, b],
                    "proposed": {"kind": "match", "question": None, "target": None},
                    "label": labels.merge([lab, bl.label])}
        later = cb if (cb.get("at") or "") >= (ca.get("at") or "") else ca
        parent = later.get("node_id") or node.node_id
        q = f"{ca.get('item') or '항목'}의 두 값이 다르다: 어느 쪽이 같은 대상·기간·기준인가"
        tgt = {"entities": [ca["subject"]]} if ca.get("subject") else {}
        try:
            child = agenda_store.add_node(self.ws, parent=parent, kind="match", question=q, target=tgt,
                                          origin="code", label=lab, basis_claims=[a, b], approved=True,
                                          run_id=self.run_id)
        except (agenda_store.LimitError, ValueError):
            return None
        return None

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
        if self.pass_no() == 2 and self.root in tree:
            # 신호 관문(초안 §3.5): 신호 없는 가지에는 더하지 않고, 확정 뒤 가지 추가는 `branch_growth` 비율까지
            from decimal import Decimal
            sigs = self.branch_signals()
            b = self.branch_of(parent, tree)
            if b is not None and b in sigs and not sigs[b]:
                return "no_signal"
            n_branch = len(tree.children(self.root))
            grown = sum(1 for n in tree.descendants(self.root) if n.origin == "model" and n.basis_claims)
            cap = max(1, int(Decimal(str(s.bounds.branch_growth)) * n_branch))
            if grown >= cap:
                return "no_signal"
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
        self._synth_dropped: dict[str, int] = {}
        for n in sorted(nodes, key=lambda x: -x.depth):
            view = ledger_store.view(self.ws)
            own = synth_step.own_claims(view.current(), n)     # 이 마디에서 적힌 것과 붙은(`attached`) 것
            kids = [s for k in tree.children(n.node_id) for s in passed.get(k.node_id, [])]
            if not own and not kids:
                continue
            for part_claims, part_kids, internal_only in synth_step.split(n, own, kids):
                self._synth_part(n, part_claims, part_kids, internal_only, view, drafts, passed)
        blk = self.bounds_for(stop_reason, top.node_id)
        report = report_build.build(self.ws, self.run_id, self.root, node, drafts=drafts, stop_reason=stop_reason,
                                    bounds=blk, pre_dropped=self._synth_dropped, basis_run=self.report_basis)
        self.stage("done", "report_written")
        return report

    def _synth_part(self, n: Any, part_claims: list[dict[str, Any]], kids: list[tuple[str, str]],
                    internal_only: bool, view: Any, drafts: dict[str, list[dict[str, Any]]],
                    passed: dict[str, list[tuple[str, str]]]) -> None:
        """종합 호출 하나(`synth_step.split`의 한 조각)."""
        if self.counters().exceeded(self.ws.settings.limits) is not None:
            return          # 한도 뒤에는 모델을 부르지 않는다(틀 문장은 build가 쓴다)
        b = synth_step.build(self.ws, n, child_sentences=kids, claims=part_claims)
        sid = self.next_step_id()
        r = run_step(synth_step.SPEC, b, self.step_ctx(n.node_id, sid))
        self.write_step(r.record)
        if r.outcome == "failed":
            return
        entities = {e: v for e, v in b.handles.as_dict().items()}
        for cand in synth_step.to_requests(r, b):
            if internal_only and all((view.get(c) or {}).get("label") == labels.PUBLIC for c in cand["claims"]):
                # public 주장만 가리키는 문장은 public 재료만 넣은 호출이 쓴다. 버린 문장으로 센다
                self._synth_dropped["public_in_internal_call"] = self._synth_dropped.get("public_in_internal_call", 0) + 1
                continue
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

    def bounded(self) -> bool:
        """남은 영향이 중요성 미만인가(01의 `materiality_bounded`). 기준치가 있고 크기 마디가 있을 때만 본다."""
        bl = baseline_mod.baseline(self.ws, agenda_store.get(self.ws, self.root))
        if bl.status != "set":
            return False
        tree = agenda_store.load(self.ws)
        return bounds.materiality_bounded(self.ws, tree, self.root, bl, runlog.events(self.ws, self.run_id, "cut"))

    def ripple(self, node: Any, ar: Any, out: _Pending) -> None:
        """`neighbors` 뒤의 파급(T12): 크기 마디에서 밖으로 나가는 관계를 따라 다음 라운드의 마디를 코드가 만든다.
        감쇠, 미측정 홉, 너비로 자른 것은 `cut`으로 남긴다. 모델을 부르지 않는다."""
        if node.kind not in bounds.RIPPLE_KINDS or ar.skipped or not (ar.data or {}).get("neighbors"):
            return
        b = self.ws.settings.bounds
        if int(getattr(node, "round", 0) or 0) >= b.max_rounds:
            return
        bl = baseline_mod.baseline(self.ws, agenda_store.get(self.ws, self.root))
        tree = agenda_store.load(self.ws)
        room = max(0, self.ws.settings.limits.max_children - len(tree.children(node.node_id)))
        opens, rsum, rthr = bounds.round_opens(self.ws, tree, self.root, int(getattr(node, "round", 0) or 0), bl)
        reqs, cuts = bounds.ripple_plan(self.ws, node, bl, ar.data["neighbors"], room=room,
                                        closed_round=None if opens else (rsum, rthr))
        out.ripples = reqs
        for c in cuts:
            out.cuts.append({"rule": c["rule"], "node_id": node.node_id, "value": c.get("value"),
                             "threshold": c.get("threshold"), "x": None if c.get("x") is None else format(c["x"], "f"),
                             "ratio": None if c.get("ratio") is None else format(c["ratio"], "f"),
                             "unknown_hops": c.get("unknown_hops"), "round": c.get("round"),
                             "proposed": {"kind": node.kind.value if hasattr(node.kind, "value") else node.kind,
                                          "question": None, "target": {"entities": [c["entity"]]}},
                             "basis": list(c.get("claims") or []), "label": labels.merge([node.label, c["label"]])})
        if not reqs and cuts:
            out.fixed_point = True

    def _write_ripples(self, node: Any, out: _Pending) -> None:
        from ..notes import store as notes_store
        for r in out.ripples:
            e = notes_store.get_entity(self.ws, r["entity"])
            if e is None:
                continue
            q = f"{e['name']}: {node.question}"
            tgt = {"entities": [r["entity"]]}
            rnd = agenda_store.default_round(self.ws, agenda_store.load(self.ws), node.node_id, tgt, None)
            if rnd > self.ws.settings.bounds.max_rounds:
                continue
            try:
                # 미정: T12 — 파급 마디는 코드가 관계에서 만들지만 사용자에게 보이는 질문이라 origin을 model로 둔다
                child = agenda_store.add_node(self.ws, parent=node.node_id,
                                              kind=node.kind.value if hasattr(node.kind, "value") else node.kind,
                                              question=q, target=tgt, origin="model",
                                              label=labels.merge([node.label, e["label"], r["label"]]),
                                              basis_claims=r["claims"], approved=True, run_id=self.run_id, round=rnd)
            except (agenda_store.LimitError, ValueError):
                continue
            agenda_store.update(self.ws, child.node_id, bound={**(child.bound or {}), "ripple": r["ripple"]})

    def bounds_for(self, stop_reason: str | None, top: str | None = None) -> dict[str, Any] | None:
        """`loop.bounds`가 계산한 보고의 `bounds` 블록. `run_end.bounds`와 보고에 같은 값을 쓴다."""
        tree = agenda_store.load(self.ws)
        top = top or self.root
        if top not in tree:
            return None
        cuts = [*(runlog.events(self.ws, self.report_basis, "cut") if self.report_basis else []),
                *runlog.events(self.ws, self.run_id, "cut")]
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
        known_rels = m.recall_neighbors(text)
        m.stage("agenda", "recall_insufficient")
        m.make_root(text, kind, trigger_type, doc_id, label)
        m.agenda()
        tree = agenda_store.load(ws)
        draft = [n.node_id for n in [tree.need(m.root), *tree.descendants(m.root)]]
        if not yes:
            m.end("waiting_user", started)
            return {"run_id": m.run_id, "root": m.root, "recall": known, "recall_neighbors": known_rels,
                    "agenda": draft, "stop_reason": "waiting_user",
                    "report": None, "stage": "review"}
        m.confirm()
        m.stage("investigate", "confirmed")
        try:
            why = m.investigate()
        except KeyboardInterrupt:
            why = "user_stop"
        out = finish_run(m, why, started)
        out.update(recall=known, recall_neighbors=known_rels, agenda=draft)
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
        run = open_run(ws, io, root, resumed_from=last)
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
        m.seed()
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
    """`tele report`: 어느 단계에서든 현재 상태로 종합한다. 루프를 돈 마지막 실행을 본다.

    그 실행이 아직 끝나지 않았으면 거기에 이어 쓰고 그 계수기를 쓴다. 이미 끝났으면(`run_end`) 끝난 실행 뒤에
    줄을 쓰지 않고, 그 실행을 `resumed_from`으로 가진 새 실행을 열어 종합만 하고 닫는다(02: 모델을 부르는 명령은
    실행 하나를 연다). 그때 보고의 걸음 수는 앞 실행의 조사 걸음(종합 제외)과 이번 종합 걸음을 합친 것이다."""
    prev = runlog.run_ids(ws)
    if not prev:
        raise ValueError("보고할 실행이 없다")
    rid = runlog.last_loop_run(ws) or prev[-1]
    start_ev = runlog.events(ws, rid, "run_start")
    root = start_ev[0].get("root") if start_ev else None
    if root is None:
        tree = agenda_store.load(ws)
        made = [r for r in runlog.events(ws, rid, "node") if r.get("from") is None]
        n = tree.get(made[0]["node_id"]) if made else None
        if n is not None:
            root = n.root
        else:
            roots = tree.roots()
            if not roots:
                raise ValueError("아젠다가 없다")
            root = roots[-1].node_id
    ends = runlog.events(ws, rid, "run_end")
    stop_reason = ends[-1]["stop_reason"] if ends else None
    if not ends:
        run = runlog.open_run(ws, rid, io.config)
        m = Machine(ws, io, run, root=root)
        return m.synthesize(stop_reason, node=node, reason="report")
    started = time.monotonic()
    run = open_run(ws, io, root, resumed_from=rid)
    m = Machine(ws, io, run, root=root)
    m.report_basis = rid
    report = m.synthesize(stop_reason, node=node, reason="report")
    m.end(stop_reason, started)
    return report


def interpret(ws: Workspace, io: LoopIO, text: str, mode: str, *, focus: str | None = None,
              recent_claims: list[str] | None = None, recent_entities: list[str] | None = None
              ) -> tuple[dict[str, Any] | None, Any]:
    """`intake`의 자연어 경로: `interpret` 걸음 한 번. (해석한 조작 또는 None, 걸음 결과).

    `mode`는 부르는 쪽(`ops.session.say`)이 한 번 읽은 값이고, 입력 글의 표시와 `gate.route`에 같은 값을 쓴다.
    걸음 줄은 아직 끝나지 않은 마지막 실행 기록에 붙인다. 실행이 하나도 없거나 마지막 실행이 끝났으면(`run_end`)
    뿌리 없는 실행(`root: null`)을 새로 열어 거기에 남긴다(02: 모델을 부르는 명령은 실행 하나를 연다. 끝난 실행
    뒤에는 줄을 쓰지 않는다). 기록 없이 나가는 모델 호출은 없다.
    """
    from ..steps import interpret as interpret_step
    rids = runlog.run_ids(ws)
    run_id = rids[-1] if rids and not runlog.ended(ws, rids[-1]) else open_run(ws, io, None).run_id
    step_id = None
    if run_id is not None:
        n = 0
        for r in runlog.events(ws, run_id, "step"):
            try:
                n = max(n, int(str(r.get("step_id", "")).rsplit(":", 1)[-1]))
            except ValueError:
                continue
        step_id = ids.step_id(run_id, n + 1)
    s = ws.settings
    b = interpret_step.build(ws, text, mode, focus=focus, recent_claims=recent_claims, recent_entities=recent_entities)
    ctx = StepCtx(ws=ws, config=io.config, settings=s, mode=mode, run_id=run_id, step_id=step_id, node_id=focus,
                  make_llm=io.make_llm, prompts_root=io.prompts_root)
    res = run_step(interpret_step.SPEC, b, ctx)
    if run_id is not None:
        runlog.write_step(ws, run_id, res.record, io.config)
    return interpret_step.to_op(res), res


__all__ = ["LoopIO", "Machine", "interpret", "RunBusy", "TRANSITIONS", "WARN_INTERNAL", "acquire", "finish_run", "internal_warning",
           "mark_aborted", "open_run", "release", "report_now", "resume", "start", "transition_ok"]
