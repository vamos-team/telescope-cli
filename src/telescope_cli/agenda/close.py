"""마디를 닫는 조건(01의 "마디를 닫는 조건"). 장부만 본다. 모델과 네트워크를 쓰지 않는다.

모델이나 사용자의 말로는 닫지 않는다. 닫는 길은 `check`가 장부의 주장에서 조건을 찾았을 때 하나다.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ..ledger import deps as ledger_deps
from ..ledger import store as ledger_store
from ..ledger.schema import UNKNOWN, ClaimKind, LedgerView, period_within
from ..workspace import Workspace
from . import store
from .schema import NEEDS_INFO, Node, NodeKind, Status

#: 부재로 `not_found`를 낼 수 있는 종류
NOT_FOUND_KINDS = frozenset({NodeKind.LOCATE, NodeKind.VALUE, NodeKind.MATCH, NodeKind.CRITERION})
CLOSED = frozenset({Status.ANSWERED, Status.NOT_FOUND})
#: 사용자를 기다리는 보류. 이런 자식이 있으면 부모를 `needs_info`로 두지 않는다.
WAITING_REASONS = frozenset({"pending", "ask_user"})
_NUM_ATTRS = ("unit", "scale", "currency", "basis", "period")


@dataclass(frozen=True)
class Decision:
    """`check`의 결정. 닫는 결정(`answered`, `not_found`)이거나 추가 정보 필요(`hold`, `needs_info`)다."""

    status: str
    status_reason: str
    closed_by: tuple[str, ...] = field(default_factory=tuple)

    @property
    def closes(self) -> bool:
        return self.status in CLOSED


#: 추가 정보 필요의 결정. 장부의 주장 없이 닫지 않는다(01).
NEEDS_INFO_DECISION = Decision(Status.HOLD.value, NEEDS_INFO)


def needs_info(node: Node) -> bool:
    return node.status == Status.HOLD and node.status_reason == NEEDS_INFO


def _judged(node: Node) -> bool:
    """코드가 다시 판정하는 마디: 열린 마디와 추가 정보 필요 마디. 사용자 보류, 승인 대기, 한도는 건드리지 않는다."""
    return node.status == Status.OPEN or needs_info(node)


# ---------------------------------------------------------------- 닫는 주장


def counts(node: Node, claim: dict[str, Any]) -> bool:
    """주장이 이 마디를 닫는 주장으로 세어지는가(대상과 기간). 판정은 이 함수 한 곳에만 둔다.

    마디에 대상 개체가 있으면 `subject`가 그 개체여야 하고, 대상이 집합이면 그 구성원이어야 한다.
    `scope`에 기간이 있으면 `period` 전체가 그 안이어야 한다. 이때 `subject`나 `period`가 null이면 세지 않는다.
    """
    entity = node.target.entity
    if entity is not None and claim.get("subject") != entity:
        return False
    if node.target.set is not None and claim.get("subject") not in node.target.set.members:
        return False
    sc = node.scope
    if sc.period_from is not None or sc.period_to is not None:
        period = claim.get("period")
        if not isinstance(period, str):
            return False
        try:
            if not period_within(period, sc.period_from, sc.period_to):
                return False
        except ValueError:
            return False
    return True


def node_claims(view: LedgerView, node: Node) -> list[dict[str, Any]]:
    """마디에 붙은 현재 판 가운데 재검토 표시나 기각 표시가 없고 `counts`를 통과한 주장."""
    out = []
    attached = set(getattr(node, "attached", None) or [])
    for c in view.current():
        if c.get("node_id") != node.node_id and c["claim_id"] not in attached:
            continue
        st = view.marks_of(c["claim_id"])
        if st.review_needed or st.rejected:
            continue
        if counts(node, c):
            out.append(c)
    return out


# ---------------------------------------------------------------- 종류별 조건


def _known_number(c: dict[str, Any]) -> bool:
    num = c.get("num")
    return isinstance(num, dict) and all(num.get(k) != UNKNOWN for k in _NUM_ATTRS)


def _need(found: list[str], need: int, what: str) -> tuple[list[str], list[str]]:
    if len(found) >= need:
        return found, []
    return [], [f"{what} {need}개가 필요하다(지금 {len(found)}개)"]


def _answered(node: Node, claims: list[dict[str, Any]], view: LedgerView, need: int) -> tuple[list[str], list[str]]:
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for c in claims:
        by_kind.setdefault(c["kind"], []).append(c)
    ids = lambda cs: [c["claim_id"] for c in cs]  # noqa: E731
    kind = NodeKind(node.kind)
    confirmed = [m for m in by_kind.get(ClaimKind.MATCH, []) if m.get("decision") == "confirmed"]
    if kind == NodeKind.LOCATE:
        return _need(ids(by_kind.get(ClaimKind.FACT, []) + confirmed), need, "사실 또는 확정된 대응")
    if kind == NodeKind.VALUE:
        nums = [c for c in by_kind.get(ClaimKind.FACT, []) if _known_number(c)]
        calcs = [c for c in by_kind.get(ClaimKind.CALC, []) if c.get("aligned") is True]
        return _need(ids(nums + calcs), need, "속성에 unknown이 없는 수치 사실 또는 정렬된 계산")
    if kind == NodeKind.MATCH:
        missing_note = "확정된 대응"
        if not confirmed and by_kind.get(ClaimKind.MATCH):
            missing_note = "확정된 대응(ambiguous인 대응만 있다)"
        return _need(ids(confirmed), need, missing_note)
    if kind == NodeKind.CRITERION:
        terms = {c["claim_id"] for c in by_kind.get(ClaimKind.FACT, []) if c.get("nature") == "term"}
        found: list[str] = []
        pairs = 0
        for calc in by_kind.get(ClaimKind.CALC, []):
            if not calc.get("test"):
                continue
            hit = [d for d in calc.get("deps") or [] if d in terms]
            if hit:
                pairs += 1
                found.extend([*hit, calc["claim_id"]])
        if pairs >= need:
            return list(dict.fromkeys(found)), []
        missing = []
        if not terms:
            missing.append("성격이 term인 사실이 필요하다")
        missing.append(f"term 사실을 입력으로 하고 test가 있는 계산 {need}개가 필요하다(지금 {pairs}개)")
        return [], missing
    if kind == NodeKind.ESTIMATE:
        ests = [c for c in by_kind.get(ClaimKind.ESTIMATE, []) if (c.get("counter") or {}).get("calls")]
        return _need(ids(ests), need, "반증 탐색 기록이 있는 추정")
    if kind == NodeKind.OPTIONS:
        good = []
        for p in by_kind.get(ClaimKind.PROPOSAL, []):
            based = p.get("based_on") or []
            if based and all(view.exists(e) and not view.marks_of(e).rejected for e in based):
                good.append(p)
        return _need(ids(good), need, "기댄 추정이 기각되지 않은 제안")
    if kind == NodeKind.COMPARE:
        return [], ["찍어 낸 하위 마디가 없다"]
    raise ValueError(f"모르는 마디 종류: {node.kind}")  # pragma: no cover


def _not_found(node: Node, claims: list[dict[str, Any]], view: LedgerView, need: int) -> list[str]:
    if NodeKind(node.kind) not in NOT_FOUND_KINDS:
        return []
    if NodeKind(node.kind) == NodeKind.MATCH and any(
            c["kind"] == ClaimKind.MATCH and c.get("decision") == "ambiguous" for c in claims):
        return []   # 01: 후보가 여럿 남으면 닫지 않는다(찾지 못함으로도)
    found = []
    for c in claims:
        if c["kind"] != ClaimKind.ABSENCE:
            continue
        if c.get("type") == "not_separable" and not view.marks_of(c["claim_id"]).accepted:
            continue   # 03의 U36: 사용자가 받아들인 뒤에만 센다
        found.append(c["claim_id"])
    return found if len(found) >= need else []


def check(ws: Workspace, node: Node, *, tree: store.Tree | None = None, view: LedgerView | None = None,
          extra: int = 0) -> tuple[Decision | None, list[str]]:
    """(결정, 모자란 것). 조건 미달이면 결정은 None이다.

    자식이 있는 마디는 종류와 관계없이 자식이 모두 `open`이 아니고 하나 이상이 `answered`나 `not_found`일 때
    `answered`다(`closed_by`는 자식들의 것을 모은다). 자식이 모두 보류나 한도이면 닫지 않고
    `hold`(`needs_info`)를 낸다(01의 "추가 정보 필요"). 다만 승인이나 사용자 답을 기다리는 자식(`pending`,
    `ask_user`)이 있으면 판정하지 않는다(None). 결정이 닫는 것인지는 `Decision.closes`로 본다.
    `extra`는 닫는 데 더 필요한 주장 수다(지식 묶음의 `min_count`, T12).
    """
    if extra < 0:
        raise ValueError("extra는 0 이상이다")
    tree = tree or store.load(ws)
    # 기준치 마디(`origin: code`)는 부모의 닫힘 판정에 세지 않는다(01의 "부모 판정에서 빼기")
    kids = [k for k in tree.children(node.node_id) if getattr(k, "origin", None) != "code"]
    if kids:
        still_open = [k.node_id for k in kids if k.status == Status.OPEN]
        if still_open:
            return None, [f"열린 하위 마디: {', '.join(still_open)}"]
        if not any(k.status in CLOSED for k in kids):
            waiting = [k.node_id for k in kids if k.status == Status.HOLD and k.status_reason in WAITING_REASONS]
            if waiting:
                # 승인이나 사용자 답을 기다리는 자식은 멈춘 것이 아니다. 답이 오기 전에는 판정하지 않는다
                return None, [f"사용자를 기다리는 하위 마디: {', '.join(waiting)}"]
            return NEEDS_INFO_DECISION, ["답한 하위 마디가 없다(모두 보류나 한도)"]
        closed = [c for k in kids if k.status in CLOSED for c in k.closed_by]
        return Decision(Status.ANSWERED.value, "claims", tuple(dict.fromkeys(closed))), []
    view = view or ledger_store.view(ws)
    claims = node_claims(view, node)
    need = 1 + extra
    found, missing = _answered(node, claims, view, need)
    if found:
        return Decision(Status.ANSWERED.value, "claims", tuple(found)), []
    absent = _not_found(node, claims, view, need)
    if absent:
        return Decision(Status.NOT_FOUND.value, "absence", tuple(absent)), []
    if NodeKind(node.kind) in NOT_FOUND_KINDS:
        missing = [*missing, "또는 조건을 채운 부재"]
    return None, missing


def _close(ws: Workspace, node: Node, decision: Decision) -> Node:
    return store.set_status(ws, node.node_id, decision.status, decision.status_reason, decision.closed_by)


def apply(ws: Workspace, node_id: str, *, extra: int = 0) -> list[Node]:
    """`open`이거나 `needs_info`이고 `approved`인 마디에 `check`를 돌려 닫고, 바뀌면 부모를 따라 올라가며 다시 본다.

    상태가 바뀐 마디의 목록을 돌려준다(아래에서 위로). 닫힌 마디와 `needs_info`가 된 마디가 든다.
    `needs_info` 마디의 자식이 다시 열렸으면 그 마디와 위의 `needs_info`, 닫힌 조상을 연다.
    닫는 시점의 규칙은 부르는 쪽이 본다(01).
    """
    changed: list[Node] = []
    with store.agenda_lock(ws):
        view = ledger_store.view(ws)
        cur: str | None = node_id
        while cur is not None:
            tree = store.load(ws)
            node = tree.need(cur)
            if not _judged(node) or not node.approved:
                break
            if cur != node_id and not [k for k in tree.children(cur) if k.origin != "code"]:
                break   # 기준치 마디만 자식인 마디는 잎이다. 잎의 닫는 시점은 부르는 쪽이 본다
            if needs_info(node) and not tree.children(cur):
                decision = None     # 자식을 잃은 needs_info 마디는 잎이다. 열어서 잎의 규칙으로 다시 본다
            else:
                decision, _ = check(ws, node, tree=tree, view=view, extra=extra if cur == node_id else 0)
            if decision is None:
                if needs_info(node):
                    changed += [store.set_status(ws, node.node_id, Status.OPEN, None), *_reopen_ancestors(ws, cur)]
                break
            if decision.status == node.status and decision.status_reason == node.status_reason:
                break   # 이미 needs_info다. 위는 바뀔 이유가 없다
            changed.append(_close(ws, node, decision))
            cur = node.parent
    return changed


def _affected_claims(ws: Workspace, claim_ids: Iterable[str], view: LedgerView) -> set[str]:
    out = set(claim_ids)
    for cid in list(out):
        out.update(c["claim_id"] for c in ledger_deps.dependents(ws, cid, view))
    return out


def reopen_affected(ws: Workspace, claim_ids: Iterable[str]) -> list[Node]:
    """`closed_by`의 주장(또는 그것에 기댄 주장)이 대체, 재검토, 기각된 닫힌 마디를 다시 확인한다.

    조건이 깨진 마디는 `open`으로 돌리고 `closed_by`를 비운다. 닫혀 있던 조상도 다시 연다.
    조건이 다른 주장으로 여전히 차면 닫힌 채로 두고 `closed_by`만 고친다. 다시 연 마디의 목록을 돌려준다.
    """
    reopened: list[Node] = []
    with store.agenda_lock(ws):
        view = ledger_store.view(ws)
        affected = _affected_claims(ws, claim_ids, view)
        tree = store.load(ws)
        targets = sorted(
            (n for n in tree.nodes.values() if n.status in CLOSED and affected & set(n.closed_by)),
            key=lambda n: (-n.depth, n.node_id),
        )
        for n in targets:
            reopened.extend(_recheck(ws, n.node_id, view))
    return _unique(reopened)


def _recheck(ws: Workspace, node_id: str, view: LedgerView) -> list[Node]:
    """닫힌 마디나 `needs_info` 마디 하나를 지금의 나무와 장부로 다시 본다. 깨졌으면 열고 닫혀 있던 조상도 연다.

    여전히 닫히면 닫힌 채로 두고 상태와 `closed_by`만 고친다. 자식이 모두 보류나 한도가 되었으면 `needs_info`로 둔다.
    열린 마디, 사용자 보류, 승인 대기, 한도 마디는 건드리지 않는다.
    """
    tree = store.load(ws)
    node = tree.need(node_id)
    if node.status not in CLOSED and not needs_info(node):
        return []
    decision, _ = check(ws, node, tree=tree, view=view)
    if decision is not None:
        if (list(decision.closed_by) != node.closed_by or decision.status != node.status
                or decision.status_reason != node.status_reason):
            _close(ws, node, decision)
        return []
    return [store.set_status(ws, node.node_id, Status.OPEN, None), *_reopen_ancestors(ws, node.node_id)]


def recheck(ws: Workspace, node_id: str) -> list[Node]:
    """닫힌 마디와 그 위의 닫힌 조상을 아래에서 위로 다시 본다. 다시 연 마디의 목록을 돌려준다.

    나무의 모양이나 범위가 바뀌어 닫는 근거가 달라졌을 때(옮기기, 범위 바꾸기) 부른다.
    """
    reopened: list[Node] = []
    with store.agenda_lock(ws):
        view = ledger_store.view(ws)
        chain = [node_id, *(a.node_id for a in store.load(ws).ancestors(node_id))]
        for nid in chain:
            reopened.extend(_recheck(ws, nid, view))
    return _unique(reopened)


def _reopen_ancestors(ws: Workspace, node_id: str) -> list[Node]:
    """하위 마디가 다시 열렸으니 닫혀 있던 조상과 `needs_info`인 조상을 연다."""
    out = []
    for a in store.load(ws).ancestors(node_id):
        if a.status in CLOSED or needs_info(a):
            out.append(store.set_status(ws, a.node_id, Status.OPEN, None))
        elif a.status != Status.OPEN:
            # 보류나 한도 마디는 그 밑이 어떻든 부모에게 "열림이 아님"이다. 그 위는 다시 열 이유가 없다.
            break
    return out


def reopen_ancestors(ws: Workspace, node_id: str) -> list[Node]:
    with store.agenda_lock(ws):
        return _reopen_ancestors(ws, node_id)


def _unique(nodes: list[Node]) -> list[Node]:
    last: dict[str, Node] = {}
    for n in nodes:
        last[n.node_id] = n
    return list(last.values())


__all__ = [
    "CLOSED", "NEEDS_INFO_DECISION", "Decision", "apply", "check", "counts", "needs_info", "node_claims", "recheck",
    "reopen_affected", "reopen_ancestors",
]
