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


def _free_text(connector: str | None) -> bool:
    """검색어로 찾는 연결 장치인가. 이런 장치의 탐색은 검색어마다 다르므로 (개체, 연결 장치, 기간)의 한 번 규칙에
    넣지 않고 마디마다의 서명으로만 반복을 거른다."""
    from ..connectors import by_name
    conn = by_name(connector or "")
    return bool(conn is not None and getattr(conn, "free_text", False))


def found_sources(ws: Workspace) -> set[tuple[str, str, str]]:
    """이미 한 `find_source`의 (개체, 연결 장치, 기간). 반증 탐색과 검색어로 찾는 장치는 세지 않는다(T08이 쓴다)."""
    out = set()
    for c in jsonl.read(ws.calls_file):
        if c.get("action") == "find_source" and c.get("ok") and c.get("purpose") != "counter":
            a = c.get("args") or {}
            if _free_text(a.get("connector")):
                continue
            out.add((a.get("entity") or "", a.get("connector") or "", a.get("period") or ""))
    return out


def cut_option(opt: Any, done_entities: set[str], done_sources: set[tuple[str, str, str]]) -> str | None:
    """선택지를 뺄 사유(`already_propagated`) 또는 None."""
    args = getattr(opt, "args", {}) or {}
    if opt.action == "neighbors" and args.get("entity") in done_entities:
        return "already_propagated"
    if (opt.action == "find_source" and args.get("purpose") != "counter"
            and not _free_text(args.get("connector"))):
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


def on_node(c: dict[str, Any], node: Any) -> bool:
    """마디에 붙은 주장인가: 그 마디에 적혔거나, 다른 마디에 이미 적혀 이 마디에 붙인(`attached`) 사실."""
    return c.get("node_id") == node.node_id or c.get("claim_id") in (getattr(node, "attached", None) or [])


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
    mine = [c for c in view.current() if on_node(c, node) and c.get("kind") == "fact"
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
        mine = [c for c in view.current() if on_node(c, node)]
    ids_ = {c["claim_id"] for c in mine}
    for m in view.marks:
        if m.get("mark") == "link" and m.get("relation") == "conflicts" and \
                (m.get("target") in ids_ or m.get("link_to") in ids_):
            return True
    return False


def amended(ws: Workspace, node: Any, view: Any = None) -> bool:
    from ..ledger import store as ledger_store
    view = view or ledger_store.view(ws)
    ids_ = {c["claim_id"] for c in view.current() if on_node(c, node)}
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
    if node.root and node.root != node.node_id:
        from ..agenda import store as _ast
        rt = _ast.get(ws, node.root)
        if rt is not None and direct_link(ws, node, rt.target.entities):
            out.append("direct_link")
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
    """라운드별 마디 수와 파급 마디의 노출 합(`bound.ripple.x`. 재지 못한 마디가 있으면 null)."""
    counts: dict[int, int] = {}
    sums: dict[int, Any] = {}
    for i in nodes:
        n = tree.get(i)
        if n is not None:
            r = int(getattr(n, "round", 0) or 0)
            counts[r] = counts.get(r, 0) + 1
            x = ((n.bound or {}).get("ripple") or {}).get("x")
            if r >= 1:
                v = _dec(x) if x is not None else None
                sums[r] = None if (v is None or sums.get(r, 0) is None) else sums.get(r, _D(0)) + v
    return [{"round": r, "nodes": counts[r],
             "exposure_sum": None if sums.get(r) is None else format(sums[r], "f")} for r in sorted(counts)]


def _graph_block(ws: Workspace, nodes: list[Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """보고의 관계 그래프(개체와 관계, 관계마다 전달 비율과 근거)와 누출 몫(마디 범위 밖 개체로 나간 비율의 합)."""
    from ..notes import store as notes_store
    ents = {e for n in nodes for e in n.target.entities}
    rounds = {e: int(getattr(n, "round", 0) or 0) for n in nodes for e in n.target.entities}
    rels = [r for r in notes_store.current_relations(ws) if r["src"] in ents or r["dst"] in ents]
    out_rels = []
    leak = _D(0)
    leak_claims: list[str] = []
    for r in rels:
        ratio = transfer_ratio(ws, r, r["src"])
        out_rels.append({"rel_id": r["rel_id"], "type": r["type"], "src": r["src"], "dst": r["dst"],
                         "ratio": None if ratio is None else format(ratio, "f"), "claims": r.get("claims") or [],
                         "stale": r.get("stale", False), "label": r.get("label") or "internal"})
        if r["src"] in ents and r["dst"] not in ents and ratio is not None:
            leak += ratio
            leak_claims.extend(r.get("claims") or [])
    all_e = sorted(ents | {x for r in rels for x in (r["src"], r["dst"])})
    entities = []
    for eid in all_e:
        e = notes_store.get_entity(ws, eid)
        if e is not None:
            entities.append({"entity_id": eid, "name": e["name"], "round": rounds.get(eid), "label": e["label"]})
    leakage = {"out_of_scope_share": format(leak, "f"), "claims": leak_claims} if leak_claims else None
    return {"entities": entities, "relations": out_rels}, leakage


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
    resid = None
    graph = None
    leakage = None
    if ws is not None:
        from . import baseline as _bl
        b = _bl.baseline(ws, rt)
        base_blk = b.block()
        if b.status == "set":
            resid = residual(ws, tree, root, b, cuts)
        graph, leakage = _graph_block(ws, node_objs)
        if b.status == "set":
            unmeasured = [n.node_id for n in size_nodes if (n.bound or {}).get("exposure", "unknown") == "unknown"]
    is_set = base_blk["status"] == "set"
    defaults_only = all(v == "default" for v in (base_blk.get("sources") or {}).values())
    extra_notes = [f"출처 속성(assurance, primary)이 unknown인 문서 {off}건은 증거 충분성 판정에 쓰지 않았다"] if off else []
    return {
        "stop_kind": stop_kind(stop_reason, rt.status if rt else None, judged_reasons(tree, root, stop_reason)),
        "baseline": base_blk,
        "residual": ({k: v for k, v in resid.items() if k != "boundary"} | {"may_change": resid["R"] is None
                                                                             or _D(resid["R"]) >= 1})
        if resid is not None else {"R": None, "undetermined_because": "no_baseline", "may_change": True},
        "graph": graph,
        "size_scope": {"size_nodes": len(size_nodes) if is_set else 0, "all_nodes": len(nodes)},
        "defaults_only": defaults_only,
        "boundary": boundary(tree, cuts, nodes),
        "rounds": rounds_table(tree, nodes),
        "leakage": leakage,
        "unmeasured": unmeasured,
        "held_candidates": [c for c in cuts if c.get("rule") in CUT_RULES],
        "held_out": [c.get("cut_id") for c in cuts if c.get("rule") in HELD_OUT_RULES and c.get("cut_id")],
        "sufficiency_off_docs": off,
        "notes": [*extra_notes,
            *([] if is_set else ["기준치 미확정: 크기 기반 판정을 쓰지 않았다. 멈춤은 구조 조건(전파 1회, 포화)과 횟수 상한에 따른 것이다"]),
            "멈춤 기준은 보정되지 않은 기본값이다",
        ],
    }


# ---------------------------------------------------------------- 파급(T12): 감쇠, 너비, 잔여, 중요성 경계

from decimal import Decimal as _D, InvalidOperation as _Inv

RIPPLE_KINDS = ("value", "estimate")


def _dec(v: Any) -> "_D | None":
    try:
        return _D(str(v))
    except (_Inv, ValueError, TypeError):
        return None


#: 비율로 받는 단위. `%`는 값/100, 나머지는 값 그대로(0..1일 때만).  # 미정: U56 — 비율 단위의 목록
RATIO_UNITS = ("%", "배", None)
_NUM_ATTRS = ("unit", "scale", "currency", "basis", "period")


def _ratio_of(c: dict[str, Any], parent: str) -> "_D | None":
    """사실 하나가 `parent`에서 나가는 전달 비율이면 그 값(0..1), 아니면 None. 대상이 `parent`인 가정 없는 수치 사실이고,
    수치 속성에 `unknown`이 없으며, 금액이 아닌(통화 null) 비율 단위일 때만 받는다."""
    if c.get("kind") != "fact" or c.get("assumed") or c.get("subject") != parent:
        return None
    num = c.get("num")
    if not isinstance(num, dict) or any(num.get(k) == "unknown" for k in _NUM_ATTRS):
        return None
    if num.get("currency") is not None or num.get("unit") not in RATIO_UNITS:
        return None
    v, scale = _dec(num.get("value")), _dec(num.get("scale") if num.get("scale") is not None else "1")
    if v is None or scale is None:
        return None
    v = v * scale
    r = v / 100 if num.get("unit") == "%" else v
    return r if 0 <= r <= 1 else None


def transfer_ratio(ws: Workspace, rel: dict[str, Any], parent: str, view: Any = None) -> "_D | None":
    """관계 하나의 전달 비율 r(0..1). 관계의 근거와 속성 주장 가운데 `_ratio_of`를 채운 것만 받고 여럿이면 최대값이다.
    방향이 있는 관계는 `parent`가 src일 때만. 재지 못하면 None(재지 못한 홉).  # 미정: U56"""
    from ..ledger import store as ledger_store
    from ..notes.store import UNDIRECTED
    if rel.get("type") not in UNDIRECTED and rel.get("src") != parent:
        return None
    view = view or ledger_store.view(ws)
    ids_ = [*(rel.get("claims") or []), *(a.get("claim_id") for a in (rel.get("attrs") or {}).values())]
    best = None
    for cid in dict.fromkeys(i for i in ids_ if i):
        c = view.get(cid)
        if c is None or not view.is_current(cid):
            continue
        r = _ratio_of(c, parent)
        if r is not None and (best is None or r > best):
            best = r
    return best


def ripple_x(ws: Workspace, node: Any, bl: Any) -> "_D | None":
    """마디의 노출 X_k. 파급으로 찍은 마디는 `bound.ripple.x`, 아니면 대상의 정렬된 노출(`baseline.exposure`)."""
    rp = (node.bound or {}).get("ripple") or {}
    if rp:
        return _dec(rp.get("x"))
    from . import baseline as _bl
    return _bl.exposure(ws, node, bl).value if bl is not None and bl.status == "set" else None


def ripple_plan(ws: Workspace, node: Any, bl: Any, neighbors: list[dict[str, Any]], *,
                room: int, closed_round: tuple[str, str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """이웃에서 다음 라운드의 마디 요청과 잘라낸 것(`cut`)을 만든다. 모델을 부르지 않는다.

    - 밖으로 나가는 관계(그리고 방향 없는 관계)만 따른다.  # 미정: T12 — 들어오는 관계는 파급으로 보지 않는다
    - X_child = X_k × r. r을 재지 못하면 r=1로 두고 재지 못한 홉을 센다. 그 수가 `max_unknown_hops`를 넘으면 `ratio_unknown`.
    - 기준치가 있으면 X_child < CT이면 `faded_out`(값과 기준을 남긴다).
    - `closed_round`(라운드 합, 문턱)가 주어지면 다음 라운드가 열리지 않은 것이라 남은 후보를 모두 `faded_out`으로 자른다.
    - 남은 후보는 r이 큰 순으로 누적 비율이 `cum_share`에 닿거나 `room`이 찰 때까지 두고 나머지는 `tail_share`.
    """
    from ..notes.store import UNDIRECTED
    b = ws.settings.bounds
    rp = (node.bound or {}).get("ripple") or {}
    x_k = ripple_x(ws, node, bl)
    x0 = _dec(rp.get("x0")) if rp else x_k
    hops0 = int(rp.get("unknown_hops") or 0)
    ent = node.target.entity
    ct = bl.CT if bl is not None and bl.status == "set" else None
    cands: list[dict[str, Any]] = []
    cuts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for nb in neighbors:
        if nb.get("reverse") and nb.get("type") not in UNDIRECTED:
            continue
        other = nb["entity"]
        if other == ent or other in seen:
            continue
        seen.add(other)
        rel = {"type": nb["type"], "src": nb["src"], "dst": nb["dst"], "claims": nb.get("claims") or [],
               "attrs": nb.get("attrs") or {}}
        from ..notes import store as notes_store
        full = next((r for r in notes_store.current_relations(ws) if r["rel_id"] == nb["rel_id"]), None)
        if full is not None:
            rel["attrs"] = full.get("attrs") or {}
        r = transfer_ratio(ws, rel, ent)
        hops = hops0 + (1 if r is None else 0)
        x = None if x_k is None else x_k * (r if r is not None else _D(1))
        c = {"entity": other, "rel_id": nb["rel_id"], "ratio": r, "x": x, "unknown_hops": hops,
             "round": int(getattr(node, "round", 0) or 0) + 1,
             "claims": rel["claims"], "label": nb.get("label") or "internal"}
        if hops > b.max_unknown_hops:
            cuts.append({**c, "rule": "ratio_unknown", "value": None, "threshold": str(b.max_unknown_hops)})
            continue
        if closed_round is not None:
            cuts.append({**c, "rule": "faded_out", "value": closed_round[0], "threshold": closed_round[1]})
            continue
        if x is not None and ct is not None and x < ct:
            cuts.append({**c, "rule": "faded_out", "value": format(x, "f"), "threshold": format(ct, "f")})
            continue
        cands.append(c)
    cands.sort(key=lambda c: (-(c["ratio"] if c["ratio"] is not None else _D(1)), c["entity"]))
    total = sum((c["ratio"] if c["ratio"] is not None else _D(1)) for c in cands) or _D(1)
    share_cap = _dec(b.cum_share) or _D(1)
    kept: list[dict[str, Any]] = []
    cum = _D(0)
    for c in cands:
        if len(kept) >= room or (kept and cum >= share_cap):
            cuts.append({**c, "rule": "tail_share", "value": format(cum, "f"), "threshold": format(share_cap, "f")})
            continue
        kept.append(c)
        cum += (c["ratio"] if c["ratio"] is not None else _D(1)) / total
    reqs = [{"entity": c["entity"], "rel_id": c["rel_id"], "claims": c["claims"], "label": c["label"],
             "ripple": {"from": node.node_id, "rel": c["rel_id"],
                        "ratio": None if c["ratio"] is None else format(c["ratio"], "f"),
                        "x": None if c["x"] is None else format(c["x"], "f"),
                        "x0": None if x0 is None else format(x0, "f"), "unknown_hops": c["unknown_hops"]}}
            for c in kept]
    return reqs, cuts


def rho(ws: Workspace, entity: str) -> "_D | None":
    """ρ_e: 개체에서 나가는 관계 가운데 잰 전달 비율의 합. 하나도 재지 못하면 None."""
    vals = [v for v, _ in _out_ratios(ws, entity) if v is not None]
    return sum(vals, _D(0)) if vals else None


def _out_ratios(ws: Workspace, entity: str) -> list[tuple["_D | None", str]]:
    """개체에서 나가는 관계(방향 없는 관계 포함)마다 (전달 비율 또는 None, 관계 번호)."""
    from ..notes import store as notes_store
    from ..notes.store import UNDIRECTED
    out = []
    for r in notes_store.current_relations(ws):
        if r["src"] == entity or (r.get("type") in UNDIRECTED and r["dst"] == entity):
            out.append((transfer_ratio(ws, r, entity), r["rel_id"]))
    return out


def hop_bound_reason(ws: Workspace, entities: Iterable[str]) -> str | None:
    """구조 상한을 보장할 수 있는가(요구 14). 홉 개체마다 나가는 관계가 모두 재졌고 ρ_e ≤ 1이어야 한다.
    아니면 이유(`unmeasured_bound`, `rho_over_1`)."""
    for e in dict.fromkeys(x for x in entities if x):
        outs = _out_ratios(ws, e)
        if any(v is None for v, _ in outs):
            return "unmeasured_bound"
        if sum((v for v, _ in outs), _D(0)) > 1:
            return "rho_over_1"
    return None


def path_entities(tree: Any, node: Any) -> list[str]:
    """파급 사슬(`bound.ripple.from`)을 따라 올라간 홉 개체. 마디 자신의 대상부터."""
    out: list[str] = []
    seen: set[str] = set()
    cur = node
    while cur is not None and cur.node_id not in seen:
        seen.add(cur.node_id)
        if cur.target.entity:
            out.append(cur.target.entity)
        rp = (cur.bound or {}).get("ripple") or {}
        cur = tree.get(rp["from"]) if rp.get("from") else None
    return out


def round_sums(ws: Workspace, tree: Any, root: str, bl: Any) -> dict[int, "_D | None"]:
    """라운드별 관측 노출 합(크기 마디만). 그 라운드에 아는 노출이 하나도 없으면 None."""
    rt = tree.get(root)
    out: dict[int, Any] = {}
    for n in ([rt, *tree.descendants(root)] if rt else []):
        if n.kind not in RIPPLE_KINDS or n.origin == "code":
            continue
        k = int(getattr(n, "round", 0) or 0)
        x = ripple_x(ws, n, bl)
        out.setdefault(k, None)
        if x is not None:
            out[k] = (out[k] or _D(0)) + x
    return out


def round_opens(ws: Workspace, tree: Any, root: str, k: int, bl: Any) -> tuple[bool, str | None, str | None]:
    """라운드 k+1을 열 수 있는가(요구 11). k ≥ 1이면 라운드 k의 관측 노출 합이 라운드 0..k 누적의 `round_theta` 이상일
    때만 연다. 노출을 하나도 모르면 `max_rounds`만 본다. (열림, 라운드 합, 문턱)."""
    if k < 1:
        return True, None, None
    sums = round_sums(ws, tree, root, bl)
    known = [v for r, v in sums.items() if r <= k and v is not None]
    if not known:
        return True, None, None
    cum = sum(known, _D(0))
    cur = sums.get(k) or _D(0)
    thr = (_dec(ws.settings.bounds.round_theta) or _D(0)) * cum
    return cur >= thr, format(cur, "f"), format(thr, "f")


def residual(ws: Workspace, tree: Any, root: str, bl: Any, cuts: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """잔여 R(01): 경계 마디(답하지 못한 최상위 크기 마디)와 감쇠·꼬리로 자른 후보마다 X + E_bound를 더해 ÷ M.
    E_bound = X × (max_rounds − k)는 경로의 모든 홉이 재졌고 홉 개체마다 ρ_e ≤ 1일 때만 쓴다(요구 14). 그렇지 않거나,
    `ratio_unknown`으로 자른 가지가 있으면 R은 판정 불가(`R: null`과 이유)다(요구 19)."""
    if bl is None or bl.status != "set" or not bl.M:
        return {"R": None, "undetermined_because": "no_baseline", "may_change": True, "boundary": []}
    rt = tree.get(root)
    nodes = [rt, *tree.descendants(root)] if rt else []
    size_nodes = [n for n in nodes if n.kind in RIPPLE_KINDS and n.origin != "code"]
    if not size_nodes:
        return {"R": None, "undetermined_because": "no_size_nodes", "may_change": True, "boundary": []}
    b = ws.settings.bounds
    total = _D(0)
    rows: list[dict[str, Any]] = []

    def undetermined(why: str) -> dict[str, Any]:
        return {"R": None, "undetermined_because": why, "may_change": True, "boundary": rows}

    for n in size_nodes:
        if n.status in ("answered", "not_found"):
            continue
        if any(a.status not in ("answered", "not_found") and a.kind in RIPPLE_KINDS for a in tree.ancestors(n.node_id)
               if a.node_id != root and a.origin != "code"):
            continue      # 위 마디가 경계에 있으면 그 마디가 센다
        x = ripple_x(ws, n, bl)
        if x is None:
            return undetermined("unaligned")
        rp = (n.bound or {}).get("ripple") or {}
        k = int(getattr(n, "round", 0) or 0)
        if rp and int(rp.get("unknown_hops") or 0) > 0:
            return undetermined("unmeasured_bound")
        why = hop_bound_reason(ws, path_entities(tree, n))
        if why is not None:
            return undetermined(why)
        e_bound = x * max(0, b.max_rounds - k)
        total += x + e_bound
        rows.append({"node_id": n.node_id, "x": format(x, "f"), "e_bound": format(e_bound, "f")})
    for c in cuts:
        rule = c.get("rule")
        if rule == "ratio_unknown":
            return undetermined("ratio_unknown")
        if rule not in ("faded_out", "tail_share"):
            continue
        v = _dec(c.get("x")) if c.get("x") is not None else None
        if v is None:
            return undetermined("unaligned")
        if c.get("ratio") is None or int(c.get("unknown_hops") or 0) > 0:
            return undetermined("unmeasured_bound")
        parent = tree.get(c.get("node_id")) if c.get("node_id") else None
        ents = [*(((c.get("proposed") or {}).get("target") or {}).get("entities") or []),
                *(path_entities(tree, parent) if parent is not None else [])]
        why = hop_bound_reason(ws, ents)
        if why is not None:
            return undetermined(why)
        k = int(c.get("round") or ((int(getattr(parent, "round", 0) or 0) + 1) if parent is not None else 1))
        e_bound = v * max(0, b.max_rounds - k)
        total += v + e_bound
        rows.append({"cut": c.get("cut_id"), "x": format(v, "f"), "e_bound": format(e_bound, "f")})
    # 미정: T12 — 해소 안 된 불일치의 |차이|는 아직 더하지 않는다
    r = total / bl.M
    return {"R": format(r.quantize(_D("0.0001")), "f"), "undetermined_because": None, "may_change": True,
            "boundary": rows}


def materiality_bounded(ws: Workspace, tree: Any, root: str, bl: Any, cuts: Iterable[dict[str, Any]] = ()) -> bool:
    """멈춤 `materiality_bounded`: 기준치가 있고, 경계가 비지 않았고, R < 1이며, 약화 표시 2개 이상인 열린 마디가 없다."""
    res = residual(ws, tree, root, bl, cuts)
    if res["R"] is None or not res["boundary"]:
        return False
    from . import baseline as _bl
    from ..ledger import store as ledger_store
    view = ledger_store.view(ws)
    for row in res["boundary"]:
        n = tree.get(row.get("node_id")) if row.get("node_id") else None
        if n is not None and n.status == "open" and len(set(_bl.flags(ws, n, bl, view))) >= 2:
            return False
    return _D(res["R"]) < 1


def direct_link(ws: Workspace, node: Any, root_entities: Iterable[str]) -> bool:
    """확장 신호 `direct_link`: 마디 대상이 뿌리의 대상(또는 판단 주체)과 관계 노트로 바로 이어진다."""
    from ..notes import store as notes_store
    ent = node.target.entity
    roots = set(root_entities) - {ent}
    if ent is None or not roots:
        return False
    return any({r["src"], r["dst"]} & {ent} and {r["src"], r["dst"]} & roots
               for r in notes_store.current_relations(ws))


__all__ = ["RIPPLE_KINDS", "direct_link", "hop_bound_reason", "materiality_bounded", "path_entities", "residual", "rho",
           "round_opens", "round_sums", "ripple_plan", "ripple_x",
           "transfer_ratio", "CUT_RULES", "cut_sufficient", "may_collect", "signals", "strong_single", "sufficiency_off_docs",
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
