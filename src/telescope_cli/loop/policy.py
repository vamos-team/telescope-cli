"""선택지 목록과 모델 실패 시 기본 선택(01의 "마디 주기" 2와 3).

순서는 고정이다: 기준 검색어의 search → 읽지 않은 탐색 결과의 read → search(find) → outline → recall →
search(counter, 마디 종류가 estimate나 options일 때만) → draft_estimate → draft_proposal → propose_close →
propose_branch → ask_user. 넘치면 뒤에서 자른다. 같은 입력에는 같은 목록이 나온다(시각과 난수를 쓰지 않는다).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Callable

from .. import ids, jsonl, labels
from ..actions import registry
from ..actions import source as source_actions
from ..connectors import base as cbase
from ..connectors import registered as registered_connectors
from ..agenda.schema import NodeKind
from ..ingest import shape
from ..llm import gate
from ..notes import store as notes_store
from ..search.tokenize import nouns
from ..steps.bundle import Bundle
from ..workspace import Workspace

MAX_OPTIONS = 16
QUERIES_MAX = 5
#: 뒤따를 걸음과 그 역할(표시 검사로 막힐 선택지를 미리 뺄 때 쓴다).
FOLLOW_ROLE = {"extract": "extract", "pick_cells": "extract", "calc": "investigate", "estimate": "synthesize",
               "propose": "synthesize", "match": "investigate", "relate": "extract", "resolve": "extract"}
CLOSE_KINDS = ("answered", "not_found")
NODE_KINDS = tuple(k.value for k in NodeKind)


@dataclass(frozen=True)
class Option:
    """선택지 하나. `desc`는 모델에게 보일 설명(대상 번호는 `choose.build`가 붙인다), `label`은 그 줄의 표시다.

    `target`은 (종류, 실제 식별자)이고 종류는 `section`, `doc`, `claim`, `entity`, `node`다.
    `queries`는 코드가 채운 검색어, `query_label`은 그 재료의 표시를 합친 값이다.
    """

    action: str
    args: dict[str, Any]
    blanks: tuple[str, ...] = ()
    desc: str = ""
    label: str = labels.PUBLIC
    target: tuple[str, str] | None = None
    target_label: str = labels.PUBLIC
    queries: tuple[str, ...] = ()
    query_label: str | None = None
    kinds: tuple[str, ...] = ()
    follow: str | None = None
    node_id: str = ""
    step_label: str | None = None
    signer: Callable[[dict[str, Any]], str] | None = field(default=None, compare=False, repr=False)

    def sign(self, args: dict[str, Any] | None = None) -> str:
        if self.signer is None:
            raise ValueError("서명 함수가 없는 선택지다")
        return self.signer(dict(self.args if args is None else args))


class OptionList(list):
    """선택지 목록. `blocked`는 표시 검사로 뺀 수, `executed`는 이미 실행한 서명이다."""

    blocked: int = 0
    executed: frozenset[str] = frozenset()


# ---------------------------------------------------------------- 재료


def base_queries(ws: Workspace, node: Any) -> tuple[list[str], str]:
    """기준 검색어(마디 질문의 명사, 대상 개체의 이름과 별칭)와 그 표시(재료마다의 표시를 합친 값).
    부재의 최소 탐색 조건과 같은 함수(`ledger.absence.baseline_queries`)를 쓴다(T10 요구 9)."""
    from ..ledger import absence
    pairs = absence.baseline_queries(ws, node, limit=QUERIES_MAX)
    return [q for q, _ in pairs], labels.merge([node.label, *(lab for _, lab in pairs)])


def _doc_label(ws: Workspace, doc_id: str) -> str:
    try:
        return shape.load_meta(ws, doc_id)["label"]
    except shape.LocError:
        return labels.INTERNAL


def _unread(calls: list[dict[str, Any]], node_id: str) -> list[str]:
    from ..ledger.absence import read_targets
    mine = [c for c in calls if c.get("node_id") == node_id]
    done = read_targets(mine)
    found = [r for c in mine if c.get("action") == "search" and c.get("ok") for r in (c.get("results") or [])
             if isinstance(r, str)]
    # 남은 조각이 있는 read의 구역도 이어 읽을 대상이다
    redo = [(c.get("args") or {}).get("target") for c in mine
            if c.get("action") == "read" and ((c.get("read") or {}).get("redo"))]
    return [r for r in dict.fromkeys([*found, *[x for x in redo if x]]) if r not in done or r in redo]


def _blocked(step: str, target_label: str, mode: str | None, settings: Any, config: Any) -> bool:
    """뒤따를 걸음이 표시 검사로 막히는가(대상이 internal인데 internal_model이 없음)."""
    if mode is None or settings is None or config is None:
        return False
    b = Bundle(focus_label=target_label)
    b.add("", target_label)
    try:
        gate.route(step, FOLLOW_ROLE[step], b, mode, settings, config)
    except gate.GateBlocked:
        return True
    return False


# ---------------------------------------------------------------- 목록


def options(ws: Workspace, node: Any, level: str, limits: Any = None, *, masked: bool = False,
            mode: str | None = None, settings: Any = None, config: Any = None, run_id: str | None = None,
            revisited: bool = False, fetch_left: int | None = None) -> OptionList:
    """지금 가능한 선택지를 `O1`부터 최대 16개. `mode`, `settings`, `config`를 주면 표시 검사로 막힐 선택지를 뺀다."""
    limits = limits or ws.settings.limits
    calls = jsonl.read(ws.calls_file)
    done = registry.executed(ws, node.node_id, revisited=revisited, calls=calls)
    actx = registry.ActionCtx(level=level, run_id=run_id, revisited=revisited)

    def signer(name: str) -> Callable[[dict[str, Any]], str]:
        return lambda args: registry.signature_for(ws, node, name, args)

    def pre(name: str, args: dict[str, Any] | None = None) -> bool:
        spec = registry.get(name)
        if spec.precondition is None:
            return True
        return spec.precondition(ws, node, args, actx) is None

    out: list[Option] = []
    blocked = 0

    def push(opt: Option) -> None:
        nonlocal blocked
        opt = dataclasses.replace(opt, node_id=node.node_id, signer=signer(opt.action))
        if not opt.blanks and opt.sign() in done:
            return
        if opt.follow and _blocked(opt.follow, opt.target_label, mode, settings, config):
            blocked += 1
            return
        if masked and opt.target_label == labels.INTERNAL and set(opt.blanks) & {"queries", "text"}:
            return
        out.append(opt)

    # 1. 기준 검색어
    qs, ql = base_queries(ws, node)
    if qs:
        push(Option("search", {"queries": qs, "purpose": "find"}, desc="기준 검색어: " + ", ".join(qs),
                    label=labels.merge([node.label, ql]), target_label=node.label, queries=tuple(qs),
                    query_label=ql))
    # 2. 읽지 않은 탐색 결과
    for loc in _unread(calls, node.node_id):
        lab = _doc_label(ws, ids.parse_loc(loc).doc_id)
        if not pre("read", {"target": loc}):
            continue
        from ..actions.local import is_table
        push(Option("read", {"target": loc}, desc="표 읽기" if is_table(ws, loc) else "구역 읽기", label=lab,
                    target=("section", loc), target_label=lab, follow="pick_cells" if is_table(ws, loc) else "extract"))
    # 3. 새 검색어
    push(Option("search", {"purpose": "find"}, blanks=("queries",), desc="검색어를 정해 워크스페이스를 찾는다",
                label=node.label, target_label=node.label))
    # 4. 목차: 탐색 결과에 나온 문서
    seen_docs = []
    for c in calls:
        if c.get("node_id") == node.node_id and c.get("action") == "search":
            for r in c.get("results") or []:
                d = r.split("#")[0]
                if d not in seen_docs:
                    seen_docs.append(d)
    for d in seen_docs:
        if not pre("outline", {"doc": d}):
            continue
        lab = _doc_label(ws, d)
        push(Option("outline", {"doc": d}, desc="문서 목차", label=lab, target=("doc", d), target_label=lab))
    # 5. 장부 찾기
    ent = node.target.entity
    if ent is not None and notes_store.get_entity(ws, ent) is not None:
        elab = notes_store.get_entity(ws, ent)["label"]
        push(Option("recall", {"entity": ent}, desc="이 개체의 기존 주장", label=elab, target=("entity", ent),
                    target_label=elab))
    else:
        push(Option("recall", {}, blanks=("queries",), desc="장부의 기존 주장을 찾는다", label=node.label,
                    target_label=node.label))
    # 5'. 밖에서 찾기와 받기(T08). 연결 장치마다 `can_find`를 묻는다. 수집 한도에 닿으면 둘 다 뺀다
    if fetch_left is None or fetch_left > 0:
        for opt in collect_options(ws, node, calls, config):
            push(opt)
    # 6. 반증 탐색
    if node.kind in (NodeKind.ESTIMATE, NodeKind.OPTIONS):
        push(Option("search", {"purpose": "counter"}, blanks=("queries",), desc="반증 탐색(뒤집을 근거를 찾는다)",
                    label=node.label, target_label=node.label))
    # 6'. 계산(T09). 쓸 수 있는 수치 주장이 있을 때만. 크기 재기는 value·estimate 마디에서 크기가 없을 때
    if pre("compute"):
        push(Option("compute", {"as_size": False}, desc="수치 주장으로 계산한다", label=node.label,
                    target_label=node.label, follow="calc"))
        if node.kind in (NodeKind.VALUE, NodeKind.ESTIMATE) and node.size is None:
            push(Option("compute", {"as_size": True}, desc="크기를 잰다(결과는 배나 %)", label=node.label,
                        target_label=node.label, follow="calc"))
    # 6''. 대응(T10). 마디에 사실이 2개 이상일 때만. match 마디와 불일치 해소 마디는 코드가 후보를 채운다
    if pre("try_match"):
        from ..actions.record import node_facts
        facts = node_facts(ws, node)
        basis = [c for c in (getattr(node, "basis_claims", None) or []) if c in facts]
        if node.kind == NodeKind.MATCH or basis:
            left = basis[0] if basis else facts[0]
            cands = [c for c in facts if c != left][:6]
            push(Option("try_match", {"refs": [left, *cands]}, desc=f"대응: 왼쪽 사실 1개와 후보 {len(cands)}개",
                        label=node.label, target_label=node.label, follow="match"))
        push(Option("try_match", {}, blanks=("refs",), desc="대응: 왼쪽 사실 하나와 후보를 고른다(refs 첫째가 왼쪽)",
                    label=node.label, target_label=node.label, follow="match"))
    # 6-4. 관계 노트(T12). 관계로 아직 오르지 않은 사실, 대상 개체의 이웃
    if pre("note_relation"):
        from ..actions.record import relation_candidates
        from ..ledger import store as ledger_store
        view = ledger_store.view(ws)
        for cid in relation_candidates(ws, node):
            lab = view.get(cid)["label"]
            push(Option("note_relation", {"refs": [cid]}, desc="사실에서 관계를 관계 노트에 적는다", label=lab,
                        target=("claim", cid), target_label=lab, follow="relate"))
    if ent is not None and notes_store.get_entity(ws, ent) is not None and pre("neighbors", {"entity": ent}):
        elab = notes_store.get_entity(ws, ent)["label"]
        push(Option("neighbors", {"entity": ent}, desc="관계 노트의 이웃(파급 경로)", label=elab,
                    target=("entity", ent), target_label=elab))
    # 7~8. 초안
    if pre("draft_estimate"):
        push(Option("draft_estimate", {}, desc="추정 초안", label=node.label, target_label=node.label,
                    follow="estimate"))
    if pre("draft_proposal"):
        push(Option("draft_proposal", {}, desc="제안 초안", label=node.label, target_label=node.label,
                    follow="propose"))
    # 8'. 부재(T10). 탐색이 있고 부재로 닫을 수 있는 마디만
    if pre("record_absence"):
        push(Option("record_absence", {"kind": "not_found", "refs": []}, desc="찾지 못했다고 기록한다(범위는 코드가 쓴다)",
                    label=node.label, target_label=node.label))
        push(Option("record_absence", {"kind": "not_separable"}, blanks=("refs",),
                    desc="구조상 따로 드러날 수 없다고 기록한다(refs: 합산 구조를 보이는 사실)",
                    label=node.label, target_label=node.label))
    # 9. 닫기 제안
    push(Option("propose_close", {}, blanks=("kind",), desc="마디를 닫자고 제안한다", label=node.label,
                target_label=node.label, kinds=CLOSE_KINDS))
    # 10. 가지 제안
    if pre("propose_branch"):
        push(Option("propose_branch", {}, blanks=("text", "kind", "refs"), desc="하위 질문을 더하자고 제안한다",
                    label=node.label, target_label=node.label, kinds=NODE_KINDS))
    # 11. 사용자에게 묻기(끝에만)
    ask = None
    if pre("ask_user"):
        ask = Option("ask_user", {}, blanks=("text",), desc="사용자에게 묻는다", label=node.label,
                     target_label=node.label)
    if ask is not None:
        before = len(out)
        push(ask)
        if len(out) > before and len(out) > MAX_OPTIONS:
            last = out.pop()
            out[:] = out[:MAX_OPTIONS - 1] + [last]
    result = OptionList(out[:MAX_OPTIONS])
    result.blocked = blocked
    result.executed = frozenset(done)
    return result


FETCH_OPTIONS_MAX = 5


def _target_entities(node: Any) -> list[str]:
    ents = list(node.target.entities)
    if node.target.set is not None:
        ents += [m for m in (node.target.set.members or []) if m not in ents]
    return ents


def _period(node: Any) -> str | None:
    sc = node.scope
    if sc.period_from and sc.period_to:
        return sc.period_from if sc.period_from == sc.period_to else None   # 미정: 범위 기간을 한 기간으로 바꾸지 않는다
    return sc.period_from or sc.period_to


def collect_options(ws: Workspace, node: Any, calls: list[dict[str, Any]], config: Any = None) -> list[Option]:
    """`find_source`(식별자로 찾는 연결 장치 × 대상 개체, 검색어로 찾는 연결 장치)와,
    이 마디의 탐색이 낸 아직 받지 않은 후보의 `fetch`."""
    out: list[Option] = []
    qs, ql = base_queries(ws, node)
    conns = registered_connectors()
    for eid in _target_entities(node):
        e = notes_store.get_entity(ws, eid)
        if e is None:
            continue
        for conn in conns:
            if conn.free_text or not conn.can_find(e, node.scope):
                continue
            lab = labels.merge([ql, source_actions.entity_label(e)])
            out.append(Option("find_source", {"connector": conn.name, "entity": eid, "period": _period(node),
                                              "queries": qs, "purpose": "find"},
                              desc=f"{conn.name}에서 목록을 찾는다", label=lab, target=("entity", eid),
                              target_label=e["label"], queries=tuple(qs), query_label=lab))
    # 검색어로 찾는 장치(T11 뒤, U9): 기준 검색어를 한 줄로 이은 검색과, 모델이 검색어를 정하는 검색.
    # 검색어의 표시는 재료(마디 질문, 개체 이름과 별칭)의 표시를 합친 값이다. 나갈지 말지는 `actions.source`가 본다
    for conn in conns:
        if not conn.free_text:
            continue
        with cbase.using(ws, config):
            if not conn.can_find(None, node.scope):
                continue
        if qs:
            line = " ".join(qs)
            out.append(Option("find_source", {"connector": conn.name, "entity": None, "period": None,
                                              "queries": [line], "purpose": "find"},
                              desc=f"{conn.name}에서 검색어로 찾는다: {line}", label=labels.merge([node.label, ql]),
                              target_label=node.label, queries=(line,), query_label=ql))
        out.append(Option("find_source", {"connector": conn.name, "entity": None, "period": None, "purpose": "find"},
                          blanks=("queries",), desc=f"{conn.name}에서 검색어를 정해 찾는다(검색어 하나가 검색 한 번)",
                          label=node.label, target_label=node.label))
    # 다른 마디가 이미 받기를 대기열에 올렸거나 받은 후보는 다시 내지 않는다(같은 주소를 여러 번 받지 않게)
    from . import permissions
    queued = permissions.queued_fetch_keys(ws)
    cands = [(c, lab) for c, lab in source_actions.node_candidates_labelled(calls, node.node_id)
             if source_actions.candidate_key(c) not in queued]
    for c, clab in cands[:FETCH_OPTIONS_MAX]:
        args = {k: c.get(k) for k in ("connector", "kind", "ref", "title", "published_date")}
        args["params"] = {k: v for k, v in (c.get("params") or {}).items() if k != "loaded"}
        pub = (c.get("params") or {}).get("publisher")
        desc = (f"받기: {c.get('title') or c.get('ref')} ({c.get('kind')}, {c.get('published_date') or '-'}"
                f"{', ' + pub if pub else ''})")
        # 설명에 든 제목은 검색어를 되풀이하곤 한다. 표시는 그 후보를 낸 호출의 `query_label`을 합친 값이다
        out.append(Option("fetch", args, desc=desc, label=clab,
                          target=("candidate", "|".join(source_actions.candidate_key(c))),
                          target_label=clab))
    return out


def default_choice(opts: list[Option], node: Any) -> Option | None:
    """`text`, `kind`, `refs`가 필요 없는 첫 선택지. `queries`가 필요하면 마디 질문의 명사 앞 5개를 쓴다.
    그 검색어로 채운 서명이 이미 실행한 것이면 그 선택지를 건너뛴다.

    이 검색어의 표시는 그 마디의 `label`이다.
    """
    done = getattr(opts, "executed", frozenset()) or frozenset()
    for opt in opts:
        if set(opt.blanks) & {"text", "kind", "refs"}:
            continue
        if "queries" in opt.blanks:
            qs = nouns(node.question)[:QUERIES_MAX]
            if not qs:
                continue
            args = {**opt.args, "queries": qs}
            if opt.signer is not None and opt.sign(args) in done:
                continue        # 같은 검색어로 이미 실행했다. 채워 넣으면 반복이다
            return dataclasses.replace(opt, args=args, blanks=(), query_label=node.label)
        return opt
    return None


__all__ = ["MAX_OPTIONS", "Option", "OptionList", "base_queries", "collect_options", "default_choice", "options"]
