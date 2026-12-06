"""멈춤·경계 판정(drafts/stop-criteria-proposal.md의 T07 단계). 순수 판정 함수다. 모델과 네트워크를 쓰지 않는다.

이 작업에서 켜는 것:
- 정보 열쇠(§3.4): 새 주장 수 대신 새 정보 열쇠 수로 `idle_node`·`idle_run`을 센다. 열쇠는 코드가 원문에서 정한다.
- 개체 전파 1회(§3.6): 워크스페이스의 모든 실행을 접어 전파가 끝난 개체를 구한다. `neighbors`(T12)와
  `find_source`(T08)의 선택지를 뺄 때 쓴다.
- 시계(§3.8): 앞쪽으로만 `as_of + forward_quarters`. 추정의 `target_time`이 넘으면 `cut`(`out_of_horizon`).
- 다시 열기의 입력 해시(§3.7): 같은 입력으로 이미 다시 연 마디는 실행이 달라도 자동으로 다시 열지 않는다.
- `stop_kind`와 경계 표(§3.7, §3.11). 기준선(M·PM·CT)은 T09라 여기서는 `not_applicable`/판정 불가로만 적는다.

모델이 쓴 산식(`calc.expr`)과 `size.ratio`는 멈춤 판정에 쓰지 않는다.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from typing import Any, Iterable

from .. import jsonl, runlog
from ..ledger.schema import FORWARD_QUARTERS, beyond_horizon, horizon_end  # noqa: F401 - 시계는 ledger에 있다
from ..search import catalog
from ..search.tokenize import nouns
from ..workspace import Workspace

#: 코드 경계로 멈춘 마디의 사유(`stop_kind: frontier`). T07에서는 이 가운데 생기는 것이 없다.
FRONTIER_REASONS = frozenset({"saturated", "below_trivial", "faded_out", "ratio_unknown", "no_signal"})
BUDGET_REASONS = frozenset({"node_steps", "budget_share"})
CUT_RULES = ("below_trivial", "below_materiality", "below_tolerance", "faded_out", "ratio_unknown", "tail_share",
             "already_propagated", "no_signal", "out_of_horizon",
             "max_rounds")   # 미정: max_rounds를 넘는 가지의 규칙 이름(02의 cut.rule 목록에 없다)


# ---------------------------------------------------------------- 정보 열쇠


def _norm(text: str | None) -> str:
    import re
    t = re.sub(r"\([^)]*\)", "", text or "")
    return re.sub(r"\s+", "", t).lower()


def info_key(claim: dict[str, Any]) -> str | None:
    """주장 하나의 정보 열쇠(01의 "정보 열쇠와 포화"). 수치 사실의 열쇠에는 값을 넣지 않는다.
    파생 주장(대응, 부재, 계산, 추정, 제안)과 사용자 전제는 열쇠가 없다(None, 새 정보로 세지 않는다)."""
    if claim.get("kind") != "fact":
        return None
    subj = claim.get("subject")
    num = claim.get("num")
    if isinstance(num, dict) and num.get("value") is not None:
        what = _norm(claim.get("item")) or "|".join(sorted(nouns(claim.get("quote") or "")))
        key: Any = ["fact#", subj, what, claim.get("period"), num.get("basis")]
    else:
        key = ["fact", subj, sorted(nouns(claim.get("quote") or ""))]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _aligned_value(claim: dict[str, Any]) -> tuple[Any, ...] | None:
    """견줄 수 있게 맞춘 값(값 × 배수, 단위, 통화). 맞출 수 없으면 None(같은 값으로 보지 않는다)."""
    from decimal import Decimal, InvalidOperation
    num = claim.get("num") or {}
    try:
        v = Decimal(str(num.get("value")))
        scale = Decimal(str(num.get("scale")))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if num.get("unit") in (None, "unknown") or num.get("currency") == "unknown":
        return None
    return (v * scale, num.get("unit"), num.get("currency"))


def _same_value(a: dict[str, Any], b: dict[str, Any], tolerance: Any = 0) -> bool:
    """같은 열쇠의 두 수치가 허용 범위 T 안에서 같은가. 기준선이 없으므로 T = 0이다."""
    na, nb = a.get("num") or {}, b.get("num") or {}
    if (na.get("value"), na.get("scale"), na.get("unit"), na.get("currency")) == \
            (nb.get("value"), nb.get("scale"), nb.get("unit"), nb.get("currency")):
        return True
    va, vb = _aligned_value(a), _aligned_value(b)
    if va is None or vb is None or va[1:] != vb[1:]:
        return False
    return abs(va[0] - vb[0]) <= tolerance


def _is_numeric(claim: dict[str, Any]) -> bool:
    num = claim.get("num")
    return isinstance(num, dict) and num.get("value") is not None


def new_keys(known: Iterable[dict[str, Any]], added: Iterable[dict[str, Any]]) -> set[str]:
    """`added` 가운데 새 정보인 사실의 열쇠. 처음 나온 열쇠이거나, 같은 열쇠의 수치 값이 T(= 0)를 넘게 다른 것."""
    by_key: dict[str, list[dict[str, Any]]] = {}
    for c in known:
        k = info_key(c)
        if k is not None:
            by_key.setdefault(k, []).append(c)
    out: set[str] = set()
    for c in added:
        k = info_key(c)
        if k is None:
            continue
        prev = by_key.get(k)
        if not prev:
            out.add(k)
        elif _is_numeric(c) and not any(_same_value(p, c) for p in prev if _is_numeric(p)):
            out.add(k)       # 불일치 신호
        by_key.setdefault(k, []).append(c)
    return out


# ---------------------------------------------------------------- 개체 전파 1회


def propagated(ws: Workspace, agenda_tree: Any = None) -> set[str]:
    """전파가 끝난 개체(`I` 상태). 모든 실행의 `neighbors` 호출과, 그 개체가 대상인 마디에서 다른 대상의 하위 마디가
    만들어진 것을 접어서 구한다. 인자(검색어, 기간)는 보지 않는다."""
    out: set[str] = set()
    for c in jsonl.read(ws.calls_file):
        if c.get("action") == "neighbors" and c.get("ok"):
            e = (c.get("args") or {}).get("entity")
            if e:
                out.add(e)
    if agenda_tree is not None:
        for n in agenda_tree.nodes.values():
            src = n.target.entity
            if src is None:
                continue
            for k in agenda_tree.children(n.node_id):
                if k.target.entity and k.target.entity != src and k.stamped_from is None:
                    out.add(src)
    return out


def found_sources(ws: Workspace) -> set[tuple[str, str, str]]:
    """이미 한 `find_source`의 (개체, 연결 장치, 기간). 반증 탐색은 세지 않는다(T08이 쓴다)."""
    out = set()
    for c in jsonl.read(ws.calls_file):
        if c.get("action") == "find_source" and c.get("ok") and c.get("purpose") != "counter":
            a = c.get("args") or {}
            out.add((a.get("entity") or "", a.get("connector") or "", a.get("period") or ""))
    return out


def cut_option(opt: Any, done_entities: set[str], done_sources: set[tuple[str, str, str]]) -> str | None:
    """선택지를 뺄 사유(`already_propagated`) 또는 None."""
    args = getattr(opt, "args", {}) or {}
    if opt.action == "neighbors" and args.get("entity") in done_entities:
        return "already_propagated"
    if opt.action == "find_source" and args.get("purpose") != "counter":
        key = (args.get("entity") or "", args.get("connector") or "", args.get("period") or "")
        if key in done_sources:
            return "already_propagated"
    return None


# ---------------------------------------------------------------- 증거 충분성(T08 단계: 강한 단독 증거)

STRONG_SINGLE = "audited"           # audited만 강한 단독(초안 §3.3). reviewed는 아니다
SUFFICIENT_KINDS = ("value", "locate")
#: 충분해진 마디에서 뺄 선택지(초안 §3.3 "충분해진 뒤").
SUFFICIENT_CUT = ("find_source", "fetch", "read")


def _metas(ws: Workspace) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for d in ws.doc_ids():
        try:
            out[d] = json.loads(ws.meta_file(d).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def usable_for_sufficiency(meta: dict[str, Any]) -> bool:
    """`assurance`나 `primary`가 `unknown`인 문서는 충분성 판정에 쓰지 않는다."""
    a = meta.get("attrs") or {}
    return a.get("assurance", "unknown") != "unknown" and a.get("primary", "unknown") != "unknown"


def sufficiency_off_docs(ws: Workspace) -> int:
    """`assurance`나 `primary`가 `unknown`이라 충분성에 쓰지 못한 문서 수(보고의 `bounds.sufficiency_off_docs`)."""
    return sum(1 for m in _metas(ws).values() if not usable_for_sufficiency(m))


def _no_unknown(claim: dict[str, Any]) -> bool:
    num = claim.get("num")
    if not isinstance(num, dict):
        return True
    return all(num.get(k) != "unknown" for k in ("value", "unit", "scale", "currency", "basis", "period"))


def strong_single(claim: dict[str, Any], meta: dict[str, Any] | None) -> bool:
    """강한 단독 증거: 감사받은 1차 자료의 확정 실적이고 `unknown` 속성이 없는 사실 1건."""
    if claim.get("kind") != "fact" or claim.get("nature") != "actual" or meta is None:
        return False
    a = meta.get("attrs") or {}
    return (usable_for_sufficiency(meta) and a.get("assurance") == STRONG_SINGLE and a.get("primary") is True
            and meta.get("fact_eligible", True) and not meta.get("after_as_of") and _no_unknown(claim))


def sufficient(ws: Workspace, node: Any) -> bool:
    """`value`·`locate` 마디가 충분한가. 강한 단독 증거(T08) 또는 독립 확인(T10)이면 참이다.

    독립 확인: 같은 정보 열쇠의 사실이 서로 다른 문서 `independent_sources`개 이상에 있고, 그 문서가 모두 1차이며
    충분성에 쓸 수 있고, 값이 모두 같다(허용 범위 0. 미정: T10 CT 허용). 마디에 불일치(`conflicts` 연결)가 있으면 거짓."""
    kind = node.kind.value if hasattr(node.kind, "value") else node.kind
    if kind not in SUFFICIENT_KINDS:
        return False
    from ..ledger import store as ledger_store
    metas = _metas(ws)
    want = node.target.entity
    view = ledger_store.view(ws)
    mine = [c for c in view.current() if c.get("node_id") == node.node_id and c.get("kind") == "fact"
            and (want is None or c.get("subject") == want)]
    if discrepancy(ws, node, view, mine):
        return False
    groups: dict[str, list[dict[str, Any]]] = {}
    for c in mine:
        doc = str(c.get("loc") or "").split("#")[0]
        if strong_single(c, metas.get(doc)):
            return True
        k = info_key(c)
        if k is not None:
            groups.setdefault(k, []).append(c)
    try:
        need = int(getattr(ws.settings, "sufficiency").independent_sources)
    except AttributeError:
        need = 2
    for cs in groups.values():
        docs = {str(c.get("loc") or "").split("#")[0] for c in cs}
        if len(docs) < need:
            continue
        ok = all(metas.get(d) and usable_for_sufficiency(metas[d]) and (metas[d].get("attrs") or {}).get("primary") is True
                 and not metas[d].get("after_as_of") for d in docs)
        if ok and all(_no_unknown(c) for c in cs) and all(_same_value(cs[0], c) for c in cs[1:]):
            return True
    return False


def discrepancy(ws: Workspace, node: Any, view: Any = None, mine: list[dict[str, Any]] | None = None) -> bool:
    """마디에 붙은 사실에 `conflicts` 연결이 있는가(불일치 신호)."""
    from ..ledger import store as ledger_store
    view = view or ledger_store.view(ws)
    if mine is None:
        mine = [c for c in view.current() if c.get("node_id") == node.node_id]
    ids_ = {c["claim_id"] for c in mine}
    for m in view.marks:
        if m.get("mark") == "link" and m.get("relation") == "conflicts" and \
                (m.get("target") in ids_ or m.get("link_to") in ids_):
            return True
    return False


def amended(ws: Workspace, node: Any, view: Any = None) -> bool:
    from ..ledger import store as ledger_store
    view = view or ledger_store.view(ws)
    ids_ = {c["claim_id"] for c in view.current() if c.get("node_id") == node.node_id}
    return any(m.get("mark") == "review_needed" and m.get("reason") == "amended" and m.get("target") in ids_
               for m in view.marks)


def cut_sufficient(opt: Any) -> bool:
    """충분해진 마디에서 뺄 선택지인가: `purpose: find`인 `search`, `find_source`, `fetch`, 안 읽은 구역의 `read`."""
    args = getattr(opt, "args", {}) or {}
    if opt.action == "search":
        return args.get("purpose", "find") == "find"
    if opt.action == "find_source":
        return args.get("purpose", "find") == "find"
    return opt.action in SUFFICIENT_CUT


# ---------------------------------------------------------------- 확장 신호(T08: no_material)


def _entity_docs(ws: Workspace, entity_id: str) -> list[dict[str, Any]]:
    from ..notes import resolve
    from ..notes import store as notes_store
    e = notes_store.get_entity(ws, entity_id)
    if e is None:
        return []
    codes = set((e.get("codes") or {}).values())
    names = {resolve.normalize_name(e["name"])} | {resolve.normalize_name(a) for a, _ in
                                                    notes_store.aliases_of(ws, entity_id)}
    names.discard("")
    out = []
    for m in _metas(ws).values():
        if (m.get("entity_code") and m["entity_code"] in codes) or \
                (m.get("entity") and resolve.normalize_name(m["entity"]) in names):
            out.append(m)
    return out


def signals(ws: Workspace, node: Any) -> list[str]:
    """마디의 확장 신호(초안 §3.4의 닫힌 목록). T10: `no_material`, `discrepancy`, `amended`, `watched`, `size`.
    미정: `gap`, `unmeasured`, `material_event`는 아직 채우지 않는다."""
    from ..agenda import priority
    out: list[str] = []
    ent = node.target.entity
    if ent is not None:
        docs = [m for m in _entity_docs(ws, ent) if m.get("fact_eligible", True) and not m.get("after_as_of")]
        if not docs:
            out.append("no_material")
    if discrepancy(ws, node):
        out.append("discrepancy")
    if amended(ws, node):
        out.append("amended")
    if priority.is_watched(node, priority.watched_ids(ws)):
        out.append("watched")
    if node.size is not None:
        out.append("size")
    return out


def may_collect(ws: Workspace, node: Any) -> bool:
    """신호 없이 `find_source`·`fetch`를 낼 수 있는 마디: 뿌리, 뿌리 대상(판단 주체는 T09 전에는 뿌리 대상)의 마디.
    기준치 마디는 T09다. 권한 규칙과 표시 검사는 그대로다. T10의 신호 관문이 이 함수를 먼저 본다."""
    from ..agenda import store as agenda_store
    if node.parent is None or node.origin == "code":
        return True
    root = agenda_store.get(ws, node.root)
    if root is None:
        return False
    rt = root.target.entity
    return rt is not None and node.target.entity == rt


# ---------------------------------------------------------------- 시계


_PERIOD_IN_TEXT = re.compile(r"((?:19|20)\d{2})\s*(?:년)?\s*(?:(?:Q([1-4]))|(?:([1-4])\s*분기)|(?:H([12]))|(?:(상|하)\s*반기))?")


def question_periods(text: str) -> list[str]:
    """질문 글에 적힌 기간(02의 형식). 연도, 분기, 반기만 읽는다.  # 미정: 질문 글에서 기간을 읽는 규칙"""
    out: list[str] = []
    for m in _PERIOD_IN_TEXT.finditer(text or ""):
        year, q1, q2, h1, h2 = m.groups()
        if q1 or q2:
            out.append(f"{year}Q{q1 or q2}")
        elif h1 or h2:
            out.append(f"{year}H{h1 or ('1' if h2 == '상' else '2')}")
        else:
            out.append(year)
    return out


def branch_cut(*, question: str, round_: int, as_of: str, quarters: int, max_rounds: int,
               target: str | None = None, done_entities: set[str] | None = None) -> str | None:
    """가지 하나를 만들기 전의 검사(01의 "라운드" 다음 줄): 개체 전파 1회, `max_rounds`, 시계. 걸리면 규칙 이름."""
    if target is not None and done_entities and target in done_entities and round_ > 0:
        return "already_propagated"
    if round_ > max_rounds:
        return "max_rounds"
    if any(beyond_horizon(p, as_of, quarters) for p in question_periods(question)):
        return "out_of_horizon"
    return None


# ---------------------------------------------------------------- 다시 열기의 입력 해시


def input_hash(ws: Workspace) -> str:
    """(기준치 주장의 판, 직속 가지의 S_def, corpus_rev). 기준치와 S_def는 T09 전이라 비어 있다."""
    raw = json.dumps({"base": None, "s_def": None, "corpus_rev": catalog.corpus_rev(ws)}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:8]


def revisited_with(ws: Workspace, h: str) -> set[str]:
    """모든 실행에서 입력 해시 `h`로 자동으로 다시 연 마디."""
    out: set[str] = set()
    for rid in runlog.run_ids(ws):
        for r in runlog.events(ws, rid, "revisit"):
            if r.get("trigger") != "user" and r.get("input_hash") == h:
                out.update(r.get("node_ids") or [])
    return out


# ---------------------------------------------------------------- 멈춤의 종류와 경계 표


def stop_kind(stop_reason: str | None, root_status: str | None, node_reasons: Iterable[str | None]) -> str:
    """01의 `stop_kind` 표를 위에서부터 처음 맞는 것으로. `node_reasons`는 따질 마디(`judged_reasons`)의 멈춤 사유다.
    `stop_reason`이 None이면 끝난 실행 없이 만든 보고다(`user`)."""
    reasons = set(node_reasons)
    if stop_reason == "waiting_user":
        return "waiting"
    if stop_reason in ("user_stop", None):
        return "user"
    if stop_reason == "materiality_bounded":
        return "bounded"
    if stop_reason == "all_closed" and root_status == "answered":
        return "answered"
    if stop_reason in ("limit_calls", "limit_fetch", "limit_cost") or reasons & BUDGET_REASONS:
        return "budget"
    if stop_reason in ("all_closed", "no_new_claims") and reasons <= FRONTIER_REASONS | {"no_new_claims"}:
        return "frontier"
    return "budget"


def judged_reasons(tree: Any, root: str, stop_reason: str | None) -> list[str | None]:
    """따질 마디(01): `answered`·`not_found`가 아닌 잎 가운데 `origin: code`가 아닌 것. 사용자 보류는 뺀다.
    `needs_info`는 그 밑의 잎으로 본다(잎만 보므로 저절로 그렇다). 실행이 `no_new_claims`로 멈췄으면 남은 열린
    잎도 열쇠 기준 idle로 멈춘 것으로 본다."""
    from ..agenda.schema import USER_HOLD_REASONS
    rt = tree.get(root)
    if rt is None:
        return []
    out: list[str | None] = []
    for n in [rt, *tree.descendants(root)]:
        if getattr(n, "origin", None) == "code":
            continue
        kids = [k for k in tree.children(n.node_id) if getattr(k, "origin", None) != "code"]
        if kids or n.status in ("answered", "not_found"):
            continue
        if n.status == "hold" and n.status_reason in USER_HOLD_REASONS:
            continue
        if n.status == "open":
            out.append("no_new_claims" if stop_reason == "no_new_claims" else "open")
        else:
            out.append(n.status_reason)
    return out


def boundary(tree: Any, cuts: Iterable[dict[str, Any]], nodes: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """경계 표: 멈추거나 보류된 마디마다 규칙 하나, 그리고 `cut` 사건마다 한 줄."""
    keep = set(nodes) if nodes is not None else None
    rows: list[dict[str, Any]] = []
    for n in tree.walk():
        if keep is not None and n.node_id not in keep:
            continue
        if n.status in ("limit", "hold") or n.status == "open":
            rows.append({"node_id": n.node_id, "round": None, "rule": n.status_reason or "open",
                         "status": n.status, "exposure": "unknown", "threshold": None, "exempt": False})
    for c in cuts:
        rows.append({"cut": c.get("cut_id"), "step_id": c.get("step_id"), "rule": c.get("rule"),
                     "node_id": c.get("node_id"), "proposed": c.get("proposed"), "basis": c.get("basis") or [],
                     "label": c.get("label") or "internal"})
    return rows


HELD_OUT_RULES = frozenset({"no_signal", "below_trivial", "below_materiality", "already_propagated", "out_of_horizon",
                            "max_rounds"})


def rounds_table(tree: Any, nodes: Iterable[str]) -> list[dict[str, Any]]:
    """라운드별 마디 수. 노출 합은 T09 전이라 null이다."""
    counts: dict[int, int] = {}
    for i in nodes:
        n = tree.get(i)
        if n is not None:
            r = int(getattr(n, "round", 0) or 0)
            counts[r] = counts.get(r, 0) + 1
    return [{"round": r, "nodes": counts[r], "exposure_sum": None} for r in sorted(counts)]


def bounds_block(*, stop_reason: str | None, tree: Any, root: str, cuts: list[dict[str, Any]],
                 nodes: list[str], ws: Workspace | None = None) -> dict[str, Any]:
    """보고의 `bounds` 블록(초안 §3.11). 기준선과 크기 규칙은 T09 전이라 판정 불가로 적는다."""
    rt = tree.get(root)
    off = sufficiency_off_docs(ws) if ws is not None else None
    node_objs = [tree.get(i) for i in nodes if tree.get(i) is not None]
    size_nodes = [n for n in node_objs if n.kind in ("value", "estimate") and n.origin != "code"]
    base_blk = {"status": "not_applicable", "decision_entity": None, "base": None, "M": None, "PM": None,
                "CT": None, "fallback": False, "sources": {}, "calibrated": False, "label": "public"}
    unmeasured: list[str] = []
    if ws is not None:
        from . import baseline as _bl
        b = _bl.baseline(ws, rt)
        base_blk = b.block()
        if b.status == "set":
            unmeasured = [n.node_id for n in size_nodes if (n.bound or {}).get("exposure", "unknown") == "unknown"]
    is_set = base_blk["status"] == "set"
    defaults_only = all(v == "default" for v in (base_blk.get("sources") or {}).values())
    extra_notes = [f"출처 속성(assurance, primary)이 unknown인 문서 {off}건은 증거 충분성 판정에 쓰지 않았다"] if off else []
    return {
        "stop_kind": stop_kind(stop_reason, rt.status if rt else None, judged_reasons(tree, root, stop_reason)),
        "baseline": base_blk,
        "residual": {"R": None, "undetermined_because": "not_computed" if is_set else "no_baseline", "may_change": True},
        "size_scope": {"size_nodes": len(size_nodes) if is_set else 0, "all_nodes": len(nodes)},
        "defaults_only": defaults_only,
        "boundary": boundary(tree, cuts, nodes),
        "rounds": rounds_table(tree, nodes),
        "leakage": None,
        "unmeasured": unmeasured,
        "held_candidates": [c for c in cuts if c.get("rule") in CUT_RULES],
        "held_out": [c.get("cut_id") for c in cuts if c.get("rule") in HELD_OUT_RULES and c.get("cut_id")],
        "sufficiency_off_docs": off,
        "notes": [*extra_notes,
            *([] if is_set else ["기준치 미확정: 크기 기반 판정을 쓰지 않았다. 멈춤은 구조 조건(전파 1회, 포화)과 횟수 상한에 따른 것이다"]),
            "멈춤 기준은 보정되지 않은 기본값이다",
        ],
    }


__all__ = ["CUT_RULES", "cut_sufficient", "may_collect", "signals", "strong_single", "sufficiency_off_docs",
           "sufficient", "usable_for_sufficiency", "FORWARD_QUARTERS", "beyond_horizon", "boundary", "bounds_block", "branch_cut", "cut_option",
           "found_sources", "horizon_end", "info_key", "input_hash", "judged_reasons", "new_keys", "propagated", "question_periods",
           "revisited_with",
           "stop_kind", "counter_requirement", "usable_connectors"]


# ---------------------------------------------------------------- 반증 탐색의 범위(T10, 초안 §3.3)


def usable_connectors(ws: Workspace, node: Any) -> set[str]:
    """이 마디의 반증 탐색이 실제로 닿을 수 있는 연결 장치: 워크스페이스에 문서가 있는 장치와,
    마디의 대상 개체에 `can_find`가 참인 장치. 등록만 된 장치는 세지 않는다."""
    from ..connectors import base as conn_base
    from ..notes import store as notes_store
    from ..search import catalog
    out = {str(d.get("connector")) for d in catalog.list_docs(ws) if d.get("connector")}
    target = getattr(node, "target", None) or {}
    target = target if isinstance(target, dict) else (target.model_dump() if hasattr(target, "model_dump") else {})
    eids = list(target.get("entities") or [])
    s = target.get("set") or {}
    if isinstance(s, dict):
        eids += list(s.get("members") or [])
    for eid in eids:
        e = notes_store.get_entity(ws, eid)
        if e is None:
            continue
        for conn in conn_base.registered():
            try:
                if conn.can_find(e, getattr(node, "scope", None)):
                    out.add(conn.name)
            except Exception:    # noqa: BLE001 - 물을 수 없는 장치는 쓸 수 없는 것으로 본다
                continue
    return out


def counter_requirement(ws: Workspace, node: Any, root: Any) -> dict[str, Any]:
    """`draft_estimate`가 요구할 반증 탐색의 범위. 추정 크기는 아직 모르므로 마디 대상의 노출로 가늠한다.

    노출이 M 이상이면 서로 다른 검색어 `min_queries + 1`개와 연결 장치 2개(쓸 수 있는 장치가 1개뿐이면 1개),
    그 밖(CT 이상 M 미만, 측정 불가)은 `[absence]` 기본값이다. 미정: 추정 값 자체로 다시 재지 않는다."""
    from . import baseline as baseline_mod
    mq = int(ws.settings.absence.min_queries)
    try:
        available = max(1, len(usable_connectors(ws, node)))
    except Exception:            # noqa: BLE001 - 연결 장치 목록을 못 읽으면 1개로 본다
        available = 1
    req = {"queries": mq, "connectors": 1, "available": available}
    if root is None:
        return req
    bl = baseline_mod.baseline(ws, root)
    if bl.status != "set" or bl.M is None:
        return req
    ex = baseline_mod.exposure(ws, node, bl)
    if ex.value is not None and ex.value >= bl.M:
        req.update(queries=mq + 1, connectors=2)
    return req
