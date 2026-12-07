"""직접 찾기: 도구를 쓸 수 있는 모델(설치된 Claude Code)이 적재된 문서를 직접 뒤져 근거 위치를 고른다.

- 코드가 문서를 번호 붙은 글 파일(보기 폴더)로 풀어 준다. 모델은 그 안에서 읽기와 찾기만 한다.
- 모델이 내는 것은 위치 문자열뿐이다. 문구와 수치는 장부가 원문에서 자른다(01의 원칙 2). 없는 위치는 탈락한다.
- 외부 전송 별칭에는 `public` 문서만 풀어 준다(원칙 9).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from typing import Any

from .. import ids, labels
from ..ingest import shape
from ..search import catalog
from ..steps.extract import NATURES, SPEAKERS
from ..workspace import Workspace

PICKS_MAX = 30
VIEW_DIR = ".view"

SYSTEM = """너는 재무·회계 자료에서 질문의 근거가 되는 위치를 찾는 조사원이다.
현재 폴더에는 적재된 문서가 번호 붙은 글 파일로 풀려 있다. Read, Grep, Glob만 쓴다.

폴더 모양
- INDEX.txt: 문서 목록(문서 번호 | 제목 | 대상 기간 | 발행일 | 연결·별도)
- <문서 번호>/SECTIONS.txt: 그 문서의 구역 목록(구역 번호 | text 또는 table | 제목 | 크기)
- <문서 번호>/<구역 번호>.txt: 구역의 내용
  - 글 줄: [u003] 문장. 문장 안의 수 뒤에는 {n1} 같은 수 번호가 붙어 있다
  - 표 머리: [h01] c01=구분 | c02=당기 …   표 행: [r004] c01=매출액 | c02=1,234 …

찾는 법
- 먼저 INDEX.txt를 읽고, Grep으로 낱말을 찾는다(긴 문장으로 찾지 말고 낱말 하나나 둘로). 맞는 구역 파일을 Read로 읽는다.
- 수치는 표의 칸을 먼저 고른다. 비교가 필요한 질문이면 견줄 기간의 값도 함께 고른다.
- 파일에 실제로 있는 것만 고른다. 기억으로 아는 내용은 쓰지 않는다. 없으면 없다고 한다.

마지막 답은 아래 JSON 하나만 낸다. 다른 글을 붙이지 않는다.
{"picks": [{"loc": "<위치>", "nature": "<성격>", "speaker": "<말한 주체>", "item": "<그 줄에 글자 그대로 있는 짧은 항목 이름 또는 null>"}],
 "searched": ["<찾아본 낱말>", …], "note": "<찾지 못한 것이 있으면 한 줄>"}
위치의 모양
- 표의 칸: <문서 번호>#<구역 번호>.<행 번호>.<열 번호>   예: abc-20250101-1a2b3c4d#s0013.r004.c02
- 문장: <문서 번호>#<구역 번호>.<문장 번호>               예: abc-20250101-1a2b3c4d#s0012.u003
- 문장 안의 수: <문서 번호>#<구역 번호>.<문장 번호>.<수 번호>   예: abc-20250101-1a2b3c4d#s0012.u003.n1
성격: actual(확정 실적), term(계약·규정 조건), plan(계획·목표), outlook(전망), report(보도)
말한 주체: party(당사자), auditor(감사인), regulator(규제 기관), third_party(제3자)
picks는 가장 관련 있는 것부터 %d개까지."""  % PICKS_MAX

PROMPT_HASH = hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest()[:6]


def _line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _unit_line(text: str, u: dict[str, Any]) -> str:
    """문장 하나. 수 토큰 뒤에 {n1}을 붙인다."""
    start, end = u["start"], u["end"]
    out, pos = [], start
    for n in sorted(u.get("numbers") or [], key=lambda x: x["start"]):
        out.append(text[pos:n["end"]] + "{" + n["n"] + "}")
        pos = n["end"]
    out.append(text[pos:end])
    return f"[{u['unit_id']}] " + _line("".join(out))


def build_view(ws: Workspace, *, public_only: bool) -> tuple[Any, int]:
    """문서를 보기 폴더로 푼다. 문서 묶음이 그대로면 다시 만들지 않는다. (폴더, 문서 수)를 돌려준다."""
    root = ws.root / VIEW_DIR
    rev = catalog.corpus_rev(ws) + ("-p" if public_only else "-a")
    stamp = root / ".rev"
    metas = []
    for d in sorted(p.name for p in ws.docs_dir.iterdir() if p.is_dir()) if ws.docs_dir.exists() else []:
        try:
            m = shape.load_meta(ws, d)
        except shape.LocError:
            continue
        if public_only and m.get("label") != labels.PUBLIC:
            continue
        if not m.get("fact_eligible", True) or m.get("after_as_of"):
            continue
        metas.append(m)
    if stamp.exists() and stamp.read_text(encoding="utf-8") == rev:
        return root, len(metas)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    index = ["문서 번호 | 제목 | 대상 기간 | 발행일 | 연결·별도"]
    for m in metas:
        doc = m["doc_id"]
        basis = (m.get("attrs") or {}).get("basis") or "-"
        index.append(f"{doc} | {m.get('title')} | {m.get('period') or '-'} | {m.get('published_date')} | {basis}")
        ddir = root / doc
        ddir.mkdir()
        secs = ["구역 번호 | 종류 | 제목 | 크기"]
        for s in shape.list_sections(ws, doc):
            sid = s["section_id"]
            try:
                text = shape.load_text(ws, doc, sid)
            except shape.LocError:
                continue
            lines = [f"# {m.get('title')} / {s.get('title') or '(제목 없음)'}"]
            for u in shape.load_units(ws, doc, sid):
                lines.append(_unit_line(text, u))
            tbl = shape.load_table(ws, doc, sid) if s.get("kind") == "table" else None
            rows = 0
            if tbl is not None:
                for h in tbl["header"]:
                    lines.append(f"[{h['h']}] " + " | ".join(f"{c['c']}={_line(str(c.get('raw') or ''))}" for c in h["cells"]))
                for r in tbl["rows"]:
                    rows += 1
                    lines.append(f"[{r['r']}] " + " | ".join(f"{c['c']}={_line(str(c.get('raw') or ''))}" for c in r["cells"]))
            if len(lines) == 1:
                continue
            (ddir / f"{sid}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
            size = f"행 {rows}" if tbl is not None else f"문장 {s.get('unit_count') or 0}"
            secs.append(f"{sid} | {s.get('kind')} | {s.get('title') or '-'} | {size}")
        (ddir / "SECTIONS.txt").write_text("\n".join(secs) + "\n", encoding="utf-8")
    (root / "INDEX.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    stamp.write_text(rev, encoding="utf-8")
    return root, len(metas)


def user_text(question: str, ancestors: list[str], target: str | None, as_of: str) -> str:
    lines = [f"질문: {question}"]
    if ancestors:
        lines.append("이 질문이 속한 위 질문: " + " > ".join(ancestors))
    if target:
        lines.append(f"대상: {target}")
    lines.append(f"기준 시점: {as_of}")
    return "\n".join(lines)


def parse_output(text: str) -> dict[str, Any] | None:
    """모델 글에서 JSON 객체 하나를 찾는다."""
    text = text.strip()
    for cand in (text, *re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
        except ValueError:
            continue
    i, j = text.find("{"), text.rfind("}")
    if 0 <= i < j:
        try:
            v = json.loads(text[i:j + 1])
            return v if isinstance(v, dict) else None
        except ValueError:
            return None
    return None


def to_requests(ws: Workspace, output: dict[str, Any], subject: str | None) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], str]]]:
    """고른 위치를 사실 요청으로 바꾼다. 모양이 틀렸거나 없는 위치는 탈락(사유와 함께)."""
    reqs: list[dict[str, Any]] = []
    drops: list[tuple[dict[str, Any], str]] = []
    seen: set[str] = set()
    picks = output.get("picks")
    for p in (picks if isinstance(picks, list) else [])[:PICKS_MAX]:
        if not isinstance(p, dict) or not isinstance(p.get("loc"), str):
            drops.append(({"kind": "fact", "pick": p}, "schema"))
            continue
        raw = p["loc"].strip()
        try:
            loc = ids.parse_loc(raw)
            ok = loc.kind in ("unit", "unit_range", "number", "cell") and shape.exists(ws, loc)
        except (ValueError, KeyError, shape.LocError):
            ok = False
        if not ok:
            drops.append(({"kind": "fact", "loc": raw}, "bad_handle"))
            continue
        if p.get("nature") not in NATURES or p.get("speaker") not in SPEAKERS:
            drops.append(({"kind": "fact", "loc": raw}, "out_of_list"))
            continue
        key = ids.format_loc(loc)
        if key in seen:
            continue
        seen.add(key)
        req: dict[str, Any] = {"kind": "fact", "loc": key, "speaker": p["speaker"], "nature": p["nature"],
                               "subject": subject}
        if loc.kind != "cell":
            item = p.get("item")
            # 항목 이름은 그 문장에 글자 그대로 있을 때만 받는다(모델의 글을 장부에 넣지 않는다)
            unit_loc = ids.Loc(loc.doc_id, loc.section, unit=loc.unit, unit_end=loc.unit_end)
            try:
                src = shape.text_at(ws, unit_loc)
            except (shape.LocError, ValueError):
                src = ""
            req["item"] = item.strip()[:40] if isinstance(item, str) and item.strip() and item.strip() in src else None
        reqs.append(req)
    return reqs, drops


__all__ = ["PICKS_MAX", "PROMPT_HASH", "SYSTEM", "build_view", "parse_output", "to_requests", "user_text"]
