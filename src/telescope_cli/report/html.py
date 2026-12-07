"""보고를 한눈에 보는 결과 화면(HTML 파일 하나)으로 낸다.

모델을 부르지 않고 보고에 저장된 값만 쓴다(같은 보고 → 같은 글). 밖의 자원(스크립트, 글꼴, CSS)을 부르지 않고
스크립트도 쓰지 않는다. 펼치기는 `<details>`로만 한다. 보고에서 온 글은 모두 `html.escape`를 거친다.
화면의 말은 재무 담당자가 읽는 말이다. 내부 용어 대신 "질문", "단계", "근거", "찾은 내용"으로 쓴다."""

from __future__ import annotations

import html
import re
from typing import Any

from telescope_cli.report import render

__all__ = ["render_html"]

#: 문장 종류 → (딱지 글, CSS 이름)
TAG_VIEW = {"fact": ("사실", "fact"), "fact_stated": ("밝힌 내용", "stated"), "match": ("같은 항목 확인", "fact"),
            "absence": ("찾지 못함", "absence"), "calc": ("계산", "calc"), "calc_assumed": ("계산(가정 포함)", "assumed"),
            "estimate": ("추정", "estimate"), "proposal": ("제안", "proposal"), "premise": ("사용자가 준 정보", "premise")}
#: 멈춤의 종류 → 쉬운 한 줄
STOP_PLAIN = {
    "answered": "질문에 답하고 조사를 마쳤다.",
    "bounded": "남은 부분은 판단을 바꿀 만한 크기가 아니어서 여기서 멈췄다.",
    "frontier": "더 찾아도 새로운 내용이 나오지 않아 여기서 멈췄다.",
    "budget": "정해 둔 조사 한도에 닿아 멈췄다. 답이 끝난 보고가 아니다.",
    "waiting": "사용자의 승인이나 답을 기다리는 중이다. 조사가 끝나지 않았다.",
    "user": "조사가 끝나기 전에 만든 보고다.",
}
STOP_CLASS = {"answered": "ok", "bounded": "ok", "frontier": "mid", "budget": "warn", "waiting": "warn", "user": "warn"}
STATUS_PLAIN = {"open": "아직 조사 중", "answered": "답함", "not_found": "이 범위에서 찾지 못함", "hold": "보류",
                "limit": "중간에 멈춤"}
STATUS_CLASS = {"open": "mid", "answered": "ok", "not_found": "absence", "hold": "warn", "limit": "warn"}
#: 멈춘 이유와 경계 규칙 → 쉬운 말
RULE_PLAIN = {
    "needs_info": "하위 질문이 모두 멈춰 추가 정보가 필요하다", "pending": "승인을 기다린다",
    "ask_user": "사용자의 답을 기다린다", "user_hold": "사용자가 보류했다", "user_drop": "사용자가 뺐다",
    "node_steps": "이 질문에 쓸 수 있는 단계 수를 다 썼다", "no_new_claims": "더 찾아도 새 내용이 없었다",
    "step_failures": "단계 실패가 이어졌다", "no_options": "더 해 볼 방법이 남지 않았다",
    "blocked_label": "내부 자료라 밖으로 보낼 수 없어 막혔다", "saturated": "새 내용이 거의 나오지 않았다",
    "below_trivial": "크기가 아주 작아 더 보지 않았다", "below_materiality": "크기가 작아 더 깊이 보지 않았다",
    "below_tolerance": "차이가 허용 범위 안이라 더 보지 않았다", "faded_out": "영향이 여기서 사그라들었다",
    "ratio_unknown": "전달 비율을 확인하지 못해 멈췄다", "unmeasured": "크기를 재지 못한 채 한도에 닿았다",
    "no_signal": "더 볼 만한 신호가 없었다", "budget_share": "이 갈래에 배정한 조사량을 다 썼다",
    "material_unresolved": "큰 사건인데 한도 안에 풀지 못했다", "tail_share": "비중이 작은 나머지 상대방을 묶어 뺐다",
    "already_propagated": "이미 살펴본 대상이라 다시 펼치지 않았다", "out_of_horizon": "보는 기간을 넘는 먼 미래다",
    "max_rounds": "정해 둔 파급 단계 수를 넘었다", "rebase_blocked": "기준이 바뀌었지만 이번에는 다시 열지 못했다",
    "open": "조사가 끝나기 전에 멈췄다",
}
#: 기준 금액을 정한 계정 이름 → 쉬운 말
BASE_PLAIN = {"pretax_income": "세전이익", "revenue": "매출", "equity": "자본", "assets": "자산"}
REL_PLAIN = {"supplies": "공급", "owns": "보유", "affiliate": "계열", "competes": "경쟁", "regulates": "규제",
             "operates": "운영", "in_market": "시장", "other": "관계"}
SCALE_WORD = {"1": "", "1000": "천", "10000": "만", "1000000": "백만", "100000000": "억", "1000000000000": "조"}
UNDETERMINED_PLAIN = {"no_baseline": "기준 금액을 정하지 못했다", "unaligned": "단위나 기준이 달라 더할 수 없다",
                      "unmeasured_bound": "크기를 재지 못한 부분이 있다", "no_size_nodes": "크기를 따질 질문이 없다",
                      "rho_over_1": "전달 비율의 합이 1을 넘는다", "ratio_unknown": "전달 비율을 확인하지 못했다"}

CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f4f5f7;color:#16181d;font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",
"Malgun Gothic","Noto Sans KR","Segoe UI",sans-serif;font-size:15px;line-height:1.6;word-break:keep-all;
overflow-wrap:anywhere}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px}
.page{max-width:1080px;margin:0 auto;padding:24px 16px 48px;display:flex;flex-direction:column;gap:16px}
.hero{background:#16181d;color:#f4f5f7;border-radius:10px;padding:22px 24px}
.hero h1{margin:0 0 10px;font-size:22px;line-height:1.4}
.hero .sub{color:#c9ccd4;font-size:13px;margin-top:6px}
.stop{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:15px}
.pill{display:inline-block;font-size:12px;padding:3px 10px;border-radius:999px;font-weight:700;white-space:nowrap}
.pill.ok{background:#dcf2e3;color:#14532d}.pill.mid{background:#e3e9fb;color:#1e3a8a}
.pill.warn{background:#fdecdc;color:#9a3412}.pill.absence{background:#eceef2;color:#3b404c}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:16px}
.tile{background:#2b2f38;border-radius:8px;padding:12px 14px}
.tile b{display:block;font-size:26px;line-height:1.2}
.tile span{font-size:12px;color:#c9ccd4}
section.card{background:#fff;border:1px solid #dfe2e8;border-radius:10px;padding:18px 20px}
section.card>h2{margin:0 0 4px;font-size:17px}
section.card>p.lead{margin:0 0 12px;font-size:13px;color:#5b6170}
.muted{color:#5b6170}.small{font-size:12px}
.krow{display:grid;grid-template-columns:2.2fr 1.4fr 1fr 2fr 1fr;gap:10px;padding:9px 8px;align-items:baseline}
.khead{font-size:12px;color:#5b6170;border-bottom:1px solid #dfe2e8}
details.k{border-bottom:1px solid #eceef2}
details.k>summary{list-style:none;cursor:pointer}
details.k>summary::-webkit-details-marker{display:none}
details.k>summary:hover{background:#f7f8fa}
details.k[open]>summary{background:#f7f8fa}
.kval{font-weight:700;font-variant-numeric:tabular-nums}
.kbody{padding:10px 12px 14px;background:#f7f8fa;font-size:13px}
blockquote{margin:6px 0;padding:8px 12px;border-left:3px solid #c9ccd4;background:#fff;border-radius:0 6px 6px 0}
.kbody blockquote{background:#fff}
dl.kv{margin:6px 0 0;display:grid;grid-template-columns:max-content 1fr;gap:3px 12px}
dl.kv dt{color:#5b6170}dl.kv dd{margin:0}
.q{margin-top:14px;padding-left:12px;border-left:2px solid #dfe2e8}
.q>.qh{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline}
.q>.qh h3{margin:0;font-size:15px}
.line{display:flex;gap:10px;margin-top:8px;align-items:flex-start}
.tag{flex:0 0 auto;min-width:64px;text-align:center;font-size:11px;font-weight:700;padding:2px 8px;border-radius:4px;
margin-top:3px}
.tag.fact{background:#dcf2e3;color:#14532d}.tag.stated{background:#e6f1ee;color:#1f4f46}
.tag.calc{background:#e3e9fb;color:#1e3a8a}.tag.assumed{background:#e8e3fb;color:#3b1e8a}
.tag.estimate{background:#fdecdc;color:#9a3412}.tag.proposal{background:#c2410c;color:#fff}
.tag.absence{background:#eceef2;color:#3b404c}.tag.premise{background:#fff3c4;color:#6b4e00}
.line.soft{background:#fff8f1;border:1px dashed #e7a877;border-radius:8px;padding:8px 10px}
.line.soft.proposal{background:#fff1e8;border-style:solid}
.line .txt{flex:1 1 auto;min-width:0}
.refs{color:#5b6170;white-space:nowrap}
.cite{display:block;font-size:12px;color:#5b6170;margin-top:2px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid #eceef2;vertical-align:top}
th{font-size:12px;color:#5b6170;font-weight:500}
.scroll{overflow-x:auto}
h3.sub{margin:18px 0 6px;font-size:14px}
ul.plain{margin:0;padding-left:18px}
.legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12px;color:#5b6170;margin-top:8px}
.legend i{display:inline-block;width:26px;border-top:2px solid #5b6170;vertical-align:middle;margin-right:6px}
.legend i.cut{border-top:2px dashed #c2410c}
footer{font-size:12px;color:#5b6170;padding:0 4px}
svg text{font-family:inherit}
@media (max-width:720px){
.tiles{grid-template-columns:repeat(2,minmax(0,1fr))}
.krow{grid-template-columns:1fr 1fr}.khead{display:none}
.krow>span:nth-child(1){grid-column:1/-1;font-weight:700}
.hero h1{font-size:19px}
}
@media print{
body{background:#fff;font-size:12px}
.page{max-width:none;padding:0}
.hero{background:#fff;color:#16181d;border:1px solid #16181d}
.hero .sub,.tile span{color:#3b404c}
.tile{background:#fff;border:1px solid #c9ccd4}
section.card{break-inside:auto;border-color:#c9ccd4}
details.k,.line,.q>.qh,tr{break-inside:avoid}
details.k>.kbody{display:block}
details.k::details-content{display:block;content-visibility:visible;height:auto}
.scroll{overflow:visible}
}
"""


def _e(v: Any) -> str:
    """보고에서 온 값은 모두 여기를 거쳐 글이 된다."""
    return html.escape("" if v is None else str(v), quote=True)


def _dash(v: Any) -> str:
    return _e(v) if v not in (None, "") else "-"


def _amount(v: Any) -> str:
    """꾸밈 없는 십진수면 세 자리마다 쉼표를 넣는다. 그 밖의 글(가림, 미확인 등)은 그대로 둔다."""
    text = "" if v is None else str(v)
    m = re.fullmatch(r"(-?)(\d+)(\.\d+)?", text)
    return f"{m.group(1)}{int(m.group(2)):,}{m.group(3) or ''}" if m else text


def _depth(n: dict[str, Any]) -> int:
    try:
        return max(0, min(int(n.get("depth") or 0), 4))
    except (TypeError, ValueError):
        return 0


def _num_text(num: dict[str, Any]) -> str:
    """값, 배수 낱말, 단위를 이은 글(`unknown`은 붙이지 않는다)."""
    value = num.get("raw") or num.get("value")
    if value in (None, ""):
        return ""
    scale = str(num.get("scale") or "1")
    word = SCALE_WORD.get(scale, "" if scale == "unknown" else f"×{scale} ")
    unit = num.get("unit") or ""
    if unit == "unknown":
        unit = ""
    tail = f"{word}{unit}"
    return f"{value}{tail}" if tail in ("%", "") or not word and len(unit) == 1 else f"{value} {tail}".strip()


def _filled(sentence: dict[str, Any], field: str) -> str | None:
    """문장의 틀에 `{…. field}` 자리가 하나뿐이면 채워진 문장에서 그 자리의 글을 되찾는다. 못 찾으면 None."""
    template, text = sentence.get("template"), sentence.get("text")
    if not template or not text:
        return None
    slots = re.findall(r"\{[^{}]*\}", template)
    if sum(1 for s in slots if s.endswith(f".{field}}}")) != 1:
        return None
    pattern, pos = "", 0
    for m in re.finditer(r"\{[^{}]*\}", template):
        pattern += re.escape(template[pos:m.start()])
        pattern += "(?P<v>.+?)" if m.group().endswith(f".{field}}}") else ".+?"
        pos = m.end()
    pattern += re.escape(template[pos:])
    got = re.fullmatch(pattern, text, flags=re.S)
    return got.group("v").strip() if got else None


def _filled_value(sentence: dict[str, Any] | None) -> str | None:
    """문장에서 되찾은 값. 숫자가 없거나 긴 글이면(틀이 문장과 어긋났거나 수치가 아닌 인용) 쓰지 않는다."""
    got = _filled(sentence, "value") if sentence else None
    return got if got and re.search(r"\d", got) and len(got) <= 30 else None


def _filled_item(sentence: dict[str, Any] | None) -> str | None:
    got = _filled(sentence, "item") if sentence else None
    return got if got and len(got) <= 40 else None


def _own_sentence(cid: str, sentences: list[dict[str, Any]]) -> dict[str, Any] | None:
    """그 근거 하나만 가리키는 문장(없으면 그 근거를 가리키는 첫 문장)."""
    hits = [s for s in sentences if cid in (s.get("claims") or [])]
    return next((s for s in hits if s.get("claims") == [cid]), hits[0] if hits else None)


def _is_numeric_fact(e: dict[str, Any]) -> bool:
    if isinstance(e.get("num"), dict):
        return True
    return bool(re.search(r"\d", str(e.get("quote") or ""))) and len(str(e.get("quote") or "")) <= 40


def _key_rows(rep: dict[str, Any]) -> list[dict[str, Any]]:
    """"핵심 숫자"의 행. 수치인 사실과 계산만 담는다. 근거 줄에 항목·기간이 없으면 그 근거를 쓴 문장과 질문에서 채운다."""
    ev = rep.get("evidence") or []
    by_id = {e.get("claim_id"): e for e in ev}
    sentences = rep.get("sentences") or []
    nodes = {n.get("node_id"): n for n in rep.get("nodes") or []}
    rows = []
    for e in sorted(ev, key=lambda x: str(x.get("claim_id") or "")):
        kind = e.get("kind")
        if not (kind == "calc" or kind == "fact" and _is_numeric_fact(e)):
            continue
        cid = e.get("claim_id")
        s = _own_sentence(cid, sentences)
        alone = s is not None and s.get("claims") == [cid]
        question = (nodes.get(s.get("node_id")) or {}).get("question") if s else None
        num = e.get("num") if isinstance(e.get("num"), dict) else {}
        res = e.get("result") if isinstance(e.get("result"), dict) else {}
        if kind == "calc":
            value = _num_text(res) or (_filled_value(s) if alone else None)
            docs = sorted({by_id[c].get("doc_title") for c in (e.get("inputs") or {}).values()
                           if c in by_id and by_id[c].get("doc_title")})
            doc = ", ".join(docs)
        else:
            value = (_filled_value(s) if alone else None) or _num_text(num) or e.get("quote")
            doc = e.get("doc_title")
        period = e.get("period") or num.get("period") or res.get("period") or (_filled(s, "period") if alone else None)
        if period == "unknown":
            period = "미확인"
        item = e.get("item") or (_filled_item(s) if alone else None) or question or (s or {}).get("text")
        if not item:
            # 문장에 직접 쓰이지 않은 근거(계산의 입력 등)는 번호 대신 쉬운 말로 적는다
            item = "계산에 쓴 값" if any(cid in (x.get("inputs") or {}).values() for x in ev) else "답에 쓰이지 않은 값"
        rows.append({"e": e, "item": item, "value": value,
                     "period": period, "doc": doc, "published": e.get("published_date"), "by_id": by_id})
    return rows


def _key_detail(row: dict[str, Any]) -> str:
    e, by_id = row["e"], row["by_id"]
    out = []
    if e.get("kind") == "fact":
        out.append(f"<div class='muted small'>원문 인용</div><blockquote>“{_e(e.get('quote'))}”</blockquote>")
        pairs = [("위치", f"<span class='mono'>{_dash(e.get('loc'))}</span>"), ("문서", _dash(e.get("doc_title"))),
                 ("발행일", _dash(e.get("published_date")))]
        if e.get("url"):
            # 웹 자료는 인용 문구와 주소, 받은 시각만 보인다(사본의 글은 내지 않는다)
            pairs.append(("주소", f"{_e(e['url'])} (받은 시각 {_dash(e.get('fetched_at'))})"))
    else:
        res = e.get("result") if isinstance(e.get("result"), dict) else {}
        out.append(f"<div class='muted small'>산식</div><blockquote class='mono'>{_dash(e.get('expr'))}</blockquote>")
        pairs = []
        for name, cid in sorted((e.get("inputs") or {}).items()):
            src = by_id.get(cid) or {}
            shown = src.get("quote") if src.get("kind") == "fact" else _num_text(src.get("result") or {})
            where = f" · {_e(src['doc_title'])}" if src.get("doc_title") else ""
            pairs.append((f"입력 {_e(name)}", f"{_dash(shown)}{where} <span class='mono muted'>[{_e(cid)}]</span>"))
        pairs.append(("결과", _dash(_num_text(res))))
    for note in e.get("notes") or []:
        pairs.append(("참고", _e(note)))
    out.append("<dl class='kv'>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in pairs) + "</dl>")
    return "".join(out)


def _key_section(rep: dict[str, Any]) -> str:
    rows = _key_rows(rep)
    head = "<section class='card' id='key'><h2>핵심 숫자</h2>"
    if not rows:
        return head + "<p class='lead'>숫자로 된 근거가 아직 없다.</p></section>"
    out = [head, "<p class='lead'>행을 누르면 원문 인용과 위치, 계산이면 산식과 입력이 펼쳐진다.</p>",
           "<div class='krow khead'><span>항목</span><span>값</span><span>기간</span><span>출처 문서</span>"
           "<span>발행일</span></div>"]
    for r in rows:
        e = r["e"]
        mark = " <span class='tag calc'>계산</span>" if e.get("kind") == "calc" else ""
        out.append(
            f"<details class='k' id='ev-{_e(e.get('claim_id'))}'><summary class='krow'>"
            f"<span>{_e(r['item'])}{mark}</span><span class='kval'>{_dash(r['value'])}</span>"
            f"<span>{_dash(r['period'])}</span><span>{_dash(r['doc'])}</span><span>{_dash(r['published'])}</span>"
            f"</summary><div class='kbody'>{_key_detail(r)}</div></details>")
    out.append("</section>")
    return "".join(out)


def _status_text(n: dict[str, Any]) -> str:
    text = STATUS_PLAIN.get(n.get("status"), str(n.get("status") or "-"))
    reason = n.get("status_reason")
    if reason and reason not in ("claims", "absence"):
        text += f" — {RULE_PLAIN.get(reason, reason)}"
    if n.get("basis") == "absence_only":
        text += " (찾은 사실 없이, 하위 질문이 찾지 못했거나 멈췄다)"
    return text


def _answer_section(rep: dict[str, Any]) -> str:
    ev = {e.get("claim_id"): e for e in rep.get("evidence") or []}
    by_node: dict[str, list[dict[str, Any]]] = {}
    for s in rep.get("sentences") or []:
        by_node.setdefault(s.get("node_id") or "", []).append(s)
    out = ["<section class='card' id='answer'><h2>답</h2>",
           "<p class='lead'>질문마다 찾은 내용이다. 문장 끝의 번호는 근거 번호이고, 추정과 제안은 사실과 따로 표시한다.</p>"]
    nodes = rep.get("nodes") or []
    if not nodes:
        out.append("<p class='muted'>질문이 아직 없다.</p>")
    for n in nodes:
        depth = _depth(n)
        cls = STATUS_CLASS.get(n.get("status"), "mid")
        out.append(f"<div class='q' style='margin-left:{depth * 16}px'><div class='qh'>"
                   f"<h3>{_e(n.get('question'))}</h3><span class='pill {cls}'>{_e(_status_text(n))}</span></div>")
        lines = by_node.get(n.get("node_id") or "", [])
        for s in lines:
            label, cls = TAG_VIEW.get(s.get("tag"), (str(s.get("tag") or "-"), "absence"))
            soft = " soft" + (" proposal" if cls == "proposal" else "") if cls in ("estimate", "proposal", "assumed") else ""
            refs = ", ".join(_e(c) for c in s.get("claims") or [])
            cites = ""
            for cid in s.get("claims") or []:
                e = ev.get(cid) or {}
                if e.get("kind") == "fact" and s.get("template") is not None:
                    src = " · ".join(_e(x) for x in (e.get("doc_title"), e.get("published_date")) if x)
                    cites += f"<span class='cite'>인용: “{_e(e.get('quote'))}”{' — ' + src if src else ''}</span>"
            out.append(f"<div class='line{soft}'><span class='tag {cls}'>{_e(label)}</span><span class='txt'>"
                       f"{_e(s.get('text'))} <span class='refs mono'>[{refs or '-'}]</span>{cites}</span></div>")
        if not lines and n.get("status") != "answered":
            out.append("<div class='line'><span class='txt muted small'>이 질문에는 아직 쓸 수 있는 내용이 없다.</span></div>")
        out.append("</div>")
    out.append("</section>")
    return "".join(out)


def _short(text: Any, n: int = 11) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[:n - 1] + "…"


def _graph_svg(b: dict[str, Any]) -> str:
    """관계망을 인라인 SVG로. 개체는 라운드별 세로 층(왼쪽이 0), 좌표는 단순 격자다. 결정적이다(번호 순)."""
    ents, rels = render._graph_parts(b)
    ents = [e for e in ents if e.get("entity_id")]
    known = {e["entity_id"] for e in ents}
    for rel in rels:
        for end in (rel.get("src"), rel.get("dst")):
            if end and end not in known:
                known.add(end)
                ents.append({"entity_id": end, "name": end, "round": None})
    layers: dict[str, list[dict[str, Any]]] = {}
    for e in sorted(ents, key=lambda x: str(x["entity_id"])):
        r = e.get("round")
        layers.setdefault("?" if not isinstance(r, int) else str(r), []).append(e)
    keys = sorted(layers, key=lambda k: (k == "?", int(k) if k != "?" else 0))
    w, h, gap_x, gap_y, pad, top = 150, 44, 170, 40, 20, 34
    pos: dict[str, tuple[int, int, int]] = {}
    for i, k in enumerate(keys):
        for j, e in enumerate(layers[k]):
            pos[e["entity_id"]] = (pad + i * (w + gap_x), top + pad + j * (h + gap_y), i)
    width = pad * 2 + len(keys) * w + (len(keys) - 1) * gap_x + 60
    height = top + pad * 2 + max((len(v) for v in layers.values()), default=1) * (h + gap_y)
    out = [f"<svg viewBox='0 0 {width} {height}' width='{width}' height='{height}' role='img' "
           "aria-label='관계망' xmlns='http://www.w3.org/2000/svg' style='max-width:100%;height:auto'>",
           "<defs><marker id='ah' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' "
           "orient='auto-start-reverse'><path d='M0 0L10 5L0 10z' fill='#5b6170'/></marker>"
           "<marker id='ahc' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' "
           "orient='auto-start-reverse'><path d='M0 0L10 5L0 10z' fill='#c2410c'/></marker></defs>"]
    for i, k in enumerate(keys):
        x = pad + i * (w + gap_x)
        name = "단계 미확인" if k == "?" else ("직접 관련 (0단계)" if k == "0" else f"파급 {k}단계")
        out.append(f"<text x='{x + w // 2}' y='{top - 6}' text-anchor='middle' font-size='12' fill='#5b6170'>"
                   f"{_e(name)}</text>")
        out.append(f"<rect x='{x - 10}' y='{top + 4}' width='{w + 20}' height='{height - top - 12}' rx='10' "
                   "fill='#f7f8fa' stroke='#eceef2'/>")
    labels = []
    for n, rel in enumerate(sorted(rels, key=lambda x: (str(x.get("rel_id") or ""), str(x.get("src") or ""),
                                                        str(x.get("dst") or "")))):
        if rel.get("src") not in pos or rel.get("dst") not in pos:
            continue
        sx, sy, si = pos[rel["src"]]
        dx, dy, di = pos[rel["dst"]]
        rule = render._edge_boundary(rel, b)
        masked = rel.get("type") == render.MASKED
        if di > si:
            x1, y1, x2, y2 = sx + w, sy + h // 2, dx, dy + h // 2
            mid = (x1 + x2) // 2
            path = f"M{x1} {y1}C{mid} {y1} {mid} {y2} {x2} {y2}"
            lx, ly = mid, (y1 + y2) // 2
        elif di < si:
            x1, y1, x2, y2 = sx, sy + h // 2, dx + w, dy + h // 2
            mid = (x1 + x2) // 2
            path = f"M{x1} {y1}C{mid} {y1} {mid} {y2} {x2} {y2}"
            lx, ly = mid, (y1 + y2) // 2
        else:
            x1, y1, x2, y2 = sx + w, sy + h // 2, dx + w, dy + h // 2
            bulge = x1 + 46
            path = f"M{x1} {y1}C{bulge} {y1} {bulge} {y2} {x2} {y2}"
            lx, ly = x1 + 38, (y1 + y2) // 2
        color = "#c2410c" if rule else "#5b6170"
        dash = " stroke-dasharray='6 4'" if rule or masked else ""
        out.append(f"<path d='{path}' fill='none' stroke='{color}' stroke-width='1.6'{dash} "
                   f"marker-end='url(#{'ahc' if rule else 'ah'})'/>")
        if masked:
            text = render.MASKED
        else:
            kind = rel.get("type_label") or REL_PLAIN.get(rel.get("type"), rel.get("type") or "관계")
            ratio = render._ratio(rel)
            text = f"{_short(kind, 8)} · 비율 {'미확인' if ratio == '?' else ratio}"
        ly += (n % 3 - 1) * 13  # 겹치는 글을 조금씩 어긋나게 둔다
        labels.append(f"<text x='{lx}' y='{ly - 4}' text-anchor='middle' font-size='11' fill='{color}' "
                      f"stroke='#fff' stroke-width='3' paint-order='stroke'>{_e(text)}</text>")
        if rule:
            labels.append(f"<text x='{lx}' y='{ly + 9}' text-anchor='middle' font-size='10' fill='#c2410c' "
                          f"stroke='#fff' stroke-width='3' paint-order='stroke'>"
                          f"{_e(_short(RULE_PLAIN.get(rule, rule), 16))}</text>")
    for eid, (x, y, _) in sorted(pos.items()):
        e = next(v for v in ents if v["entity_id"] == eid)
        name = e.get("name") or eid
        out.append(f"<g><title>{_e(name)}</title><rect x='{x}' y='{y}' width='{w}' height='{h}' rx='8' fill='#fff' "
                   f"stroke='#16181d' stroke-width='1.2'/><text x='{x + w // 2}' y='{y + h // 2 + 5}' "
                   f"text-anchor='middle' font-size='13' fill='#16181d'>{_e(_short(name))}</text></g>")
    out += labels
    out.append("</svg>")
    return "".join(out)


def _graph_section(b: dict[str, Any]) -> str:
    ents, rels = render._graph_parts(b)
    out = ["<section class='card' id='graph'><h2>관계망</h2>"]
    if not ents or not rels:
        out.append("<p class='lead'>관계가 아직 없다.</p></section>")
        return "".join(out)
    out.append("<p class='lead'>조사에서 확인된 대상 사이의 관계다. 왼쪽이 질문에 직접 관련된 대상이고, 오른쪽으로 갈수록 "
               "한 다리씩 건너간 파급이다.</p>")
    out.append(f"<div class='scroll'>{_graph_svg(b)}</div>")
    out.append("<div class='legend'><span><i></i>확인된 관계(종류 · 전달 비율)</span>"
               "<span><i class='cut'></i>여기서 더 따라가지 않은 관계</span></div></section>")
    return "".join(out)


def _coverage_section(rep: dict[str, Any], public_only: bool = False) -> str:
    b = rep.get("bounds") or {}
    nodes = {n.get("node_id"): n for n in rep.get("nodes") or []}
    names = {e.get("entity_id"): e.get("name") for e in render._graph_parts(b)[0]}
    out = ["<section class='card' id='coverage'><h2>어디까지 봤나</h2>",
           "<p class='lead'>조사가 멈춘 자리와 이유다. 여기에 적힌 부분은 답에 들어 있지 않다.</p>"]
    bl = b.get("baseline") or {}
    res = b.get("residual") or {}
    notes = []
    if bl.get("status") == "set":
        notes.append(f"판단을 바꿀 만한 크기의 기준 금액: {_dash(_amount(bl.get('M')))}"
                     + (f" (기준 항목 {_e(BASE_PLAIN.get(bl['base_item'], bl['base_item']))})"
                        if bl.get("base_item") else ""))
        if res.get("R") is not None:
            notes.append(f"남은 부분의 크기는 기준 금액의 {_e(res['R'])}배로 본다.")
        elif res.get("undetermined_because"):
            why = UNDETERMINED_PLAIN.get(res["undetermined_because"], res["undetermined_because"])
            notes.append(f"남은 부분의 크기는 판정하지 못했다({_e(why)}).")
    else:
        notes.append("기준 금액을 정하지 못해, 크기를 따져 멈추는 판단은 쓰지 않았다.")
    if res.get("may_change", res.get("R") is None):
        notes.append("남은 조사로 결론이 바뀔 수 있다.")
    if b.get("defaults_only", True):
        notes.append("멈춤 기준의 숫자는 보정하지 않은 기본값이다.")
    out.append("<ul class='plain small'>" + "".join(f"<li>{n}</li>" for n in notes) + "</ul>")

    out.append("<h3 class='sub'>더 보지 않은 곳</h3>")
    rows = []
    for r in b.get("boundary") or []:
        p = r.get("proposed")
        if isinstance(p, dict) and p.get("entity") and not r.get("entity"):
            r = {**r, "entity": p["entity"], "count": p.get("count"), "share": p.get("share")}
        if r.get("entity"):
            where = f"{names.get(r['entity']) or r['entity']}" + (f"의 나머지 상대방 {r['count']}곳" if r.get("count") else "")
        elif r.get("cut") or p:
            # 만들지 않은 질문의 줄은 그 줄을 낸 질문(node_id)이 아니라 만들려던 질문을 보인다.
            # 공개본에서는 공개 표시가 분명한 줄만 글을 보이고, 아니면 번호만 보인다.
            text = p.get("question") if isinstance(p, dict) else p
            if public_only and r.get("label") != "public":
                text = None
            where = text or r.get("cut") or "-"
            if isinstance(where, str) and text:
                where = f"(열지 않은 질문) {where}"
        elif r.get("node_id"):
            where = (nodes.get(r["node_id"]) or {}).get("question") or r["node_id"]
        else:
            where = "-"
        value = r.get("exposure") if r.get("exposure") is not None else r.get("share") or r.get("value")
        rows.append(f"<tr><td>{_e(where)}</td><td>{_e(RULE_PLAIN.get(r.get('rule'), r.get('rule') or '-'))}</td>"
                    f"<td>{_dash('미확인' if value == 'unknown' else _amount(value))}</td></tr>")
    if rows:
        out.append("<div class='scroll'><table><thead><tr><th>무엇을</th><th>왜 멈췄나</th><th>잰 크기</th></tr></thead>"
                   f"<tbody>{''.join(rows)}</tbody></table></div>")
    else:
        out.append("<p class='muted small'>잘라 낸 곳이 없다.</p>")

    rounds = b.get("rounds") or []
    if rounds:
        out.append("<h3 class='sub'>직접 효과와 파급 효과</h3><div class='scroll'><table><thead><tr><th>구분</th>"
                   "<th>다룬 질문 수</th><th>잰 크기의 합</th></tr></thead><tbody>")
        for r in rounds:
            name = "직접 효과" if not r.get("round") else f"파급 효과 {_e(r.get('round'))}단계"
            out.append(f"<tr><td>{name}</td><td>{_dash(r.get('nodes'))}</td><td>{_dash(_amount(r.get('exposure_sum')))}</td></tr>")
        out.append("</tbody></table></div>")

    out.append("<h3 class='sub'>답하지 못한 질문</h3>")
    un = rep.get("unanswered") or []
    if un:
        out.append("<ul class='plain'>")
        for i in un:
            n = nodes.get(i) or {"question": i}
            out.append(f"<li>{_e(n.get('question'))} <span class='muted small'>— {_e(_status_text(n))}</span></li>")
        out.append("</ul>")
    else:
        out.append("<p class='muted small'>없다.</p>")
    out.append("</section>")
    return "".join(out)


def _hero(rep: dict[str, Any], public_only: bool) -> str:
    b = rep.get("bounds") or {}
    root = render._root_node(rep)
    kind = b.get("stop_kind")
    ev = rep.get("evidence") or []
    tiles = [("찾은 사실", sum(1 for e in ev if e.get("kind") == "fact")),
             ("계산", sum(1 for e in ev if e.get("kind") == "calc")),
             ("답하지 못한 질문", len(rep.get("unanswered") or [])),
             ("읽은 문서", len({e.get("doc_title") for e in ev if e.get("doc_title")}))]
    plain = STOP_PLAIN.get(kind, "조사가 어떻게 끝났는지 기록이 없다.")
    return ("<header class='hero'>"
            f"<h1>{_e((root or {}).get('question') or '조사 결과')}</h1>"
            f"<div class='stop'><span class='pill {STOP_CLASS.get(kind, 'warn')}'>"
            f"{_e(render.stop_kind_text(kind, root))}</span><span>{_e(plain)}</span></div>"
            f"<div class='sub'>기준 시점 {_dash(rep.get('as_of'))} · 이 날짜 뒤에 나온 자료는 쓰지 않았다"
            + (" · 공개본(내부 자료에서 온 내용은 뺐다)" if public_only else "")
            + "</div><div class='tiles'>"
            + "".join(f"<div class='tile'><b>{n}</b><span>{_e(t)}</span></div>" for t, n in tiles)
            + "</div></header>")


def _footer(rep: dict[str, Any], removed: dict[str, int] | None) -> str:
    c = rep.get("counts") or {}
    models = ", ".join(f"{_e(k)}={_e(v)}" for k, v in sorted((rep.get("models") or {}).items())) or "-"
    hashes = ", ".join(f"{_e(k)}={_e(v)}" for k, v in sorted((rep.get("prompt_hashes") or {}).items())) or "-"
    parts = [f"보고 {_dash(rep.get('report_id'))} · 만든 시각 {_dash(rep.get('generated_at'))}",
             f"모델 {models}", f"프롬프트 판 {hashes}",
             f"단계 {_e(c.get('steps', 0))} · 단계 실패 {_e(c.get('steps_failed', 0))} · "
             f"확인에서 탈락한 내용 {_e(c.get('rejected', 0))} · 버린 문장 {_e(c.get('sentences_dropped', 0))}"]
    if removed is not None:
        parts.append(f"공개본에서 뺀 것: 문장 {removed.get('sentences', 0)}, 근거 {removed.get('evidence', 0)}, "
                     f"가린 질문 {removed.get('questions', 0)}, 멈춤 기준의 값 {removed.get('bounds', 0)}")
    return "<footer>" + "<br>".join(parts) + "</footer>"


def render_html(report: dict[str, Any], *, public_only: bool = False) -> str:
    """02의 보고 모양 하나를 HTML 문서 하나로. 문장을 새로 쓰지 않고, 밖의 자원 없이 한 파일로 열린다.

    `public_only`면 `render.public_filter`를 거친 보고로 그린다(internal 문장·근거를 빼고 이름과 값을 가린다)."""
    rep, removed = report, None
    if public_only:
        rep, removed = render.public_filter(report)
    root = render._root_node(rep)
    title = (root or {}).get("question") or "조사 결과"
    body = "".join([_hero(rep, public_only), _key_section(rep), _answer_section(rep),
                    _graph_section(rep.get("bounds") or {}), _coverage_section(rep, public_only), _footer(rep, removed)])
    return ("<!doctype html>\n<html lang='ko'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{_e(title)}</title><style>{CSS}</style></head>"
            f"<body><div class='page'>{body}</div></body></html>\n")
