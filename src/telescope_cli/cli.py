"""Typer 진입점. 하위 명령은 ops의 함수 하나를 부르고 결과를 출력한다. 로직을 두지 않는다."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

import typer
from typer.core import TyperGroup

from .ops import agenda as agenda_ops
from .ops import claims, material, session
from .ops import notes as notes_ops
from .search.rg import SearchError
from .workspace import find_workspace

app = typer.Typer(
    name="tele",
    help="재무·회계·경영 판단을 위한 조사 에이전트 하네스",
    no_args_is_help=False,
    add_completion=False,
)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    workspace: Optional[Path] = typer.Option(None, "--workspace", help="워크스페이스 폴더. 없으면 위로 올라가며 tele.toml을 찾는다"),
) -> None:
    """하위 명령 없이 `tele`만 치면 대화 화면(`tele chat`)이 열린다."""
    ctx.obj = {"workspace": workspace}
    if ctx.invoked_subcommand is None:
        _chat(ctx)


def _ws(ctx: typer.Context):
    return find_workspace(explicit=ctx.obj.get("workspace"))


def _fail(err: Exception) -> None:
    typer.echo(f"오류: {err}", err=True)
    raise typer.Exit(1)


def _emit(data: dict[str, Any], as_json: bool, lines: list[str]) -> None:
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for line in lines:
            typer.echo(line)


@app.command()
def init(
    alias: str = typer.Option(..., "--alias", help="모델 별칭"),
    adapter: str = typer.Option("openai", "--adapter", help="openai | command"),
    base_url: Optional[str] = typer.Option(None, "--base-url"),
    model: Optional[str] = typer.Option(None, "--model", help="서버에 등록된 모델 이름"),
    command: Optional[list[str]] = typer.Option(None, "--command", help="command 어댑터의 실행 명령(여러 번 줄 수 있다)"),
    api_key_env: str = typer.Option("", "--api-key-env", help="키가 든 환경 변수의 이름. 키 자체는 적지 않는다"),
    external: bool = typer.Option(False, "--external", help="자료가 외부로 나가는 별칭인가"),
    max_input_tokens: int = typer.Option(8000, "--max-input-tokens"),
    force: bool = typer.Option(False, "--force", help="같은 별칭이 있으면 바꾼다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """사용자 설정에 모델 별칭을 더한다."""
    try:
        out = session.init(
            alias=alias, adapter=adapter, base_url=base_url, model=model, command=command,
            api_key_env=api_key_env, external=external, max_input_tokens=max_input_tokens, force=force,
        )
    except ValueError as e:
        _fail(e)
    _emit(out, as_json, [f"설정: {out['config']}", f"별칭: {', '.join(out['aliases'])}"])


@app.command()
def new(
    folder: Path = typer.Argument(..., help="만들 워크스페이스 폴더"),
    as_of: Optional[str] = typer.Option(None, "--as-of", help="기준 시점 YYYY-MM-DD. 기본은 오늘"),
    model: Optional[str] = typer.Option(None, "--model", help="기본 모델 별칭"),
    mode: Optional[str] = typer.Option(None, "--mode", help="external | local"),
    internal_model: Optional[str] = typer.Option(None, "--internal-model", help="local 모드와 내부 자료 호출을 받을 별칭"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """워크스페이스를 만든다."""
    if mode is None and sys.stdin.isatty() and sys.stdout.isatty():
        mode = typer.prompt("전송 모드 (external: 외부 모델 사용 / local: 온프레미스만)", default="external")
    try:
        out = session.new(folder, as_of=as_of, model=model, mode=mode, internal_model=internal_model)
    except ValueError as e:
        _fail(e)
    _emit(out, as_json, [
        f"전송 모드: {out['mode']}",
        f"워크스페이스: {out['workspace']}",
        f"기준 시점: {out['as_of']}  모델: {out['model']}  internal_model: {out['internal_model'] or '-'}",
    ])


@app.command()
def status(
    ctx: typer.Context,
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """현재 전송 모드와 워크스페이스 상태를 보인다."""
    try:
        out = session.status(_ws(ctx))
    except ValueError as e:
        _fail(e)
    usage = out.get("usage") or {}
    roles = ", ".join(f"{k}={v}" for k, v in out["roles"].items())
    nodes = ", ".join(f"{k} {v}" for k, v in out["nodes"].items())
    _emit(out, as_json, [
        f"전송 모드: {out['mode']}",
        f"기준 시점: {out['as_of']}  권한 수준: {out['permission']}  외부 전송: {'허용' if out['allow_external'] else '막음'}",
        f"역할별 별칭: {roles}  internal_model: {out['internal_model'] or '-'}",
        f"문서 {out['documents']}  마디: {nodes}",
        f"주장 {out['claims']}  탈락 {out['rejected']}  승인 대기 {out['pending']}  실행 중: {'예' if out['running'] else '아니오'}",
        f"마지막 실행: {out['run_id'] or '-'}  단계: {out['stage'] or '-'}  멈춘 이유: {out['stop_reason'] or '-'}",
        f"한도 사용: 모델 호출 {usage.get('model_calls', 0)}/{out['limits']['max_model_calls']}"
        f"  수집 {usage.get('fetch', 0)}/{out['limits']['max_fetch']}  걸음 실패 {usage.get('steps_failed', 0)}",
        *([out["warning"]] if out.get("warning") else []),
        *([f"식별자를 찾지 못한 대상 {len(out['codes_missing'])}개(목록 캐시가 없고 local이거나 외부 전송을 막았다): "
           + ", ".join(out["codes_missing"])] if out.get("codes_missing") else []),
    ])


@app.command()
def add(
    ctx: typer.Context,
    file: Path = typer.Argument(..., help="넣을 파일"),
    date: str = typer.Option(..., "--date", help="발행일 YYYY-MM-DD"),
    label: str = typer.Option(..., "--label", help="public | internal. 기본값이 없다"),
    entity: Optional[str] = typer.Option(None, "--entity", help="대상 개체의 이름. 문서 정보에 적고 개체 줄을 만든다"),
    entity_code: Optional[str] = typer.Option(None, "--entity-code", help="대상 개체의 외부 식별자"),
    period: Optional[str] = typer.Option(None, "--period", help="대상 기간(YYYY, YYYYHn, YYYYQn, 날짜, 구간)"),
    title: Optional[str] = typer.Option(None, "--title", help="제목. 없으면 파일 이름"),
    fmt: Optional[str] = typer.Option(None, "--format",
                                      help="xml_generic | xml_dart | html | pdf. 없으면 확장자와 파일 머리로 정한다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """파일을 적재한다."""
    try:
        out = material.add(_ws(ctx), file, date=date, label=label, entity=entity, entity_code=entity_code,
                           period=period, title=title, fmt=fmt)
    except ValueError as e:
        _fail(e)
    lines = []
    for d in out["docs"]:
        if d["duplicate"]:
            lines.append(f"이미 적재한 원본이다: {d['doc_id']}. 아무것도 쓰지 않았다")
            if d["stored_published_date"] != date:
                lines.append(f"  저장된 발행일은 {d['stored_published_date']}다. 요청한 {date}는 쓰지 않았다")
            continue
        lines.append(f"적재: {d['doc_id']}  {d['title'] or ''}")
        lines.append(f"  구역 {d['sections']}  문장 단위 {d['units']}  표 {d['tables']}  글로 저장한 표 {d['text_tables']}")
        if d.get("fact_eligible") is False:
            lines.append(f"  주의: 사실의 근거로 쓰지 못한다({d.get('ineligible_reason')}). 글자 인식은 하지 않는다")
        if d["after_as_of"]:
            lines.append(f"  주의: 발행일이 기준 시점({out['as_of']}) 뒤다. 저장했지만 근거로 쓰지 못한다")
    if out.get("entity_id"):
        lines.append(f"개체: {out['entity_id']}")
    lines.extend(f"알림: {n['text']}" for n in out.get("notices") or [])
    _emit(out, as_json, lines)


@app.command("fetch")
def fetch_cmd(
    ctx: typer.Context,
    ref: str = typer.Argument(..., help="출처의 식별자(접수번호 등) 또는 주소"),
    kind: Optional[str] = typer.Option(None, "--kind", help="후보 종류(filing | financials | url 등)"),
    date: Optional[str] = typer.Option(None, "--date", help="발행일 YYYY-MM-DD. 없으면 문서 안의 표기, 받은 날짜 순"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """자료를 직접 받아 적재한다(승인 대기를 거치지 않는다)."""
    try:
        out = material.fetch(_ws(ctx), ref, kind=kind, date=date)
    except ValueError as e:
        _fail(e)
    notes = [f"알림: {n['text'] if isinstance(n, dict) else n}" for n in out.get("notices") or []]
    _emit(out, as_json, [*out["lines"], *notes, f"기준 시점: {out['as_of']}"])


@app.command("docs")
def docs_cmd(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    """적재한 문서 목록."""
    try:
        out = material.docs(_ws(ctx))
    except ValueError as e:
        _fail(e)
    lines = [f"문서 {len(out['docs'])}  기준 시점 {out['as_of']}  corpus_rev {out['corpus_rev']}"]
    for d in out["docs"]:
        flag = "  [기준 시점 이후]" if d["after_as_of"] else ""
        if d.get("fact_eligible") is False:
            flag += f"  [사실 근거 아님: {d.get('ineligible_reason')}]"
        if d.get("url"):
            flag += f"  <{d['url']}, 받은 시각 {d.get('fetched_at')}>"
        lines.append(f"{d['doc_id']}  {d['published_date']}  {d['label']}  구역 {d['sections']}  표 {d['tables']}  {d['title'] or ''}{flag}")
    _emit(out, as_json, lines)


@app.command()
def show(
    ctx: typer.Context,
    loc: str = typer.Argument(..., help="위치 문자열"),
    around: int = typer.Option(2, "--around", help="앞뒤로 보일 문장 수"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """위치의 원문과 주변을 보인다."""
    try:
        out = material.show(_ws(ctx), loc, around=around)
    except ValueError as e:
        _fail(e)
    doc = out["doc"]
    lines = [f"{out['loc']}  ({out['kind']})", f"문서: {doc['title'] or ''}  발행일 {doc['published_date']}  표시 {doc['label']}"]
    sec = out.get("section")
    if sec:
        lines.append(f"구역: {sec['section_id']} {sec.get('title') or ''}  ({sec.get('path')})")
    for c in out.get("caption", []):
        lines.append(f"  설명 {c['unit_id']}: {c['text']}")
    if out.get("headers"):
        hs = out["headers"]
        if hs and isinstance(hs[0], list):
            for h in hs:
                lines.append("  머리행: " + " | ".join(h))
        else:
            lines.append("  머리 칸: " + " / ".join(hs))
    if out.get("row_label") is not None:
        lines.append(f"  행: {out['row_label']}")
    for u in out.get("before", []):
        lines.append(f"  {u['unit_id']}: {u['text']}")
    if "text" in out:
        lines.append(f"> {out['text']}")
    if out.get("value") is not None:
        lines.append(f"  값: {out['value']}")
    for u in out.get("after", []):
        lines.append(f"  {u['unit_id']}: {u['text']}")
    for s in out.get("sections", []):
        lines.append(f"  {s['section_id']} {s.get('kind')} 문장 {s.get('unit_count')}  {s.get('title') or ''}  ({s.get('path')})")
    _emit(out, as_json, lines)


@app.command()
def search(
    ctx: typer.Context,
    queries: list[str] = typer.Argument(..., help="검색어(최대 5개)"),
    doc: Optional[list[str]] = typer.Option(None, "--doc", help="문서 식별자(여러 번 줄 수 있다)"),
    source: Optional[list[str]] = typer.Option(None, "--source", help="연결 장치(여러 번 줄 수 있다)"),
    date_from: Optional[str] = typer.Option(None, "--from", help="발행일 시작 YYYY-MM-DD"),
    date_to: Optional[str] = typer.Option(None, "--to", help="발행일 끝 YYYY-MM-DD"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """워크스페이스의 문서를 검색한다. 기준 시점 이후 문서는 뺀다."""
    try:
        out = material.search(_ws(ctx), queries, doc=doc, source=source, date_from=date_from, date_to=date_to)
    except (ValueError, SearchError) as e:
        _fail(e)
    lines = [", ".join(f"{h['query']} {h['count']}건" for h in out["hits_by_query"]) + f"  (문서 {out['docs_searched']})"]
    for h in out["hits"]:
        lines.append(f"{h['loc']}  {h['text']}")
    _emit(out, as_json, lines)


# ---------------------------------------------------------------- 주장


class _ClaimGroup(TyperGroup):
    """`tele claim <주장>`은 `tele claim show <주장>`이다. `add`, `link`는 하위 명령이다."""

    def resolve_command(self, ctx, args):  # type: ignore[override]
        if args and args[0] not in self.commands and not args[0].startswith("-"):
            args = ["show", *args]
        return super().resolve_command(ctx, args)


claim_app = typer.Typer(cls=_ClaimGroup, help="주장을 보고, 손으로 적고, 잇는다", no_args_is_help=True)
app.add_typer(claim_app, name="claim")

_KIND_KO = {"fact": "사실", "match": "대응", "absence": "부재", "calc": "계산", "estimate": "추정",
            "proposal": "제안", "premise": "사용자 전제"}


def _flags(c: dict[str, Any]) -> str:
    bits = [c.get("label") or "?"]
    if c.get("assumed"):
        bits.append("가정 포함")
    return ", ".join(bits)


def _one_line(c: dict[str, Any]) -> str:
    kind = c.get("kind")
    head = f"{c.get('claim_id')} {_KIND_KO.get(kind, kind)} [{_flags(c)}]"
    if c.get("item"):
        head += f" {c['item']}"
    if kind == "fact":
        return f"{head}  \"{c.get('quote')}\"  ({c.get('loc')}, {c.get('published_date')})"
    if c.get("text"):
        return f"{head}  {c['text']}"
    return head


def _tree_lines(rows: list[dict[str, Any]], indent: int = 0) -> list[str]:
    out = []
    for row in rows:
        c = row["claim"]
        pad = "  " * (row["depth"] + indent)
        if row.get("missing"):
            out.append(f"{pad}{c['claim_id']} (장부에 없음)")
            continue
        line = pad + _one_line(c)
        if not row.get("current", True):
            line += "  [현재 판 아님]"
        if row.get("cycle"):
            line += "  [고리]"
        elif row.get("repeat"):
            line = f"{pad}{c['claim_id']}  [위에 펼침]"
        out.append(line)
    return out


@claim_app.command("show")
def claim_show(
    ctx: typer.Context,
    claim_id: str = typer.Argument(..., help="주장 번호"),
    tree: bool = typer.Option(False, "--tree", help="기댄 주장의 사슬을 끝까지 펼친다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """주장 하나를 보인다. 사실 옆에는 항상 인용을 함께 낸다."""
    try:
        out = claims.claim_show(_ws(ctx), claim_id, tree=tree)
    except ValueError as e:
        _fail(e)
    c = out["claim"]
    lines = [_one_line(c)]
    lines.append(f"  종류 {c.get('kind')}  발행일 {c.get('published_date') or '-'}  기간 {c.get('period') or '-'}  "
                 f"표시 {c.get('label')}  가정 포함 {'예' if c.get('assumed') else '아니오'}")
    if c.get("kind") == "fact":
        lines.append(f"  인용: \"{c.get('quote')}\"")
        lines.append(f"  위치: {c.get('loc')}  말한 주체 {c.get('speaker')}  성격 {c.get('nature')}")
        if c.get("num"):
            n = c["num"]
            lines.append(f"  수치: {n['raw']} (값 {n['value']}, 단위 {n['unit']}, 배수 {n['scale']}, 통화 {n['currency']}, "
                         f"연결 여부 {n['basis']}, 기간 {n['period']}, 재작성 {n['restated']})")
    if c.get("kind") == "premise" and c.get("num"):
        n = c["num"]
        lines.append(f"  수치: {n['value']} (단위 {n['unit']}, 배수 {n['scale']}, 통화 {n['currency']}, "
                     f"연결 여부 {n['basis']}, 기간 {n['period']})")
    if out.get("about"):
        lines.append("  반박하는 주장: " + _one_line(out["about"]))
    if c.get("deps"):
        lines.append(f"  기댄 주장: {', '.join(c['deps'])}")
    lines.append(f"  현재 판: {'예' if out['current'] else '아니오'}"
                 + (f"  대체한 줄: {', '.join(out['superseded_by'])}" if out["superseded_by"] else "")
                 + (f"  이 줄이 대체한 것: {out['supersedes']}" if out["supersedes"] else ""))
    m = out["marks"]
    for key in ("review", "judgment", "watch"):
        if m[key]:
            mk = m[key]
            lines.append(f"  표시: {mk['mark']}" + (f" ({mk['reason']})" if mk.get("reason") else "")
                         + (f" 원인 {mk['cause']}" if mk.get("cause") else ""))
    for lk in m["links"]:
        lines.append(f"  연결: {lk['target']} {lk['relation']} {lk['link_to']}")
    if tree:
        lines.append("사슬:")
        lines.extend(_tree_lines(out["tree"], 1))
    _emit(out, as_json, lines)


@claim_app.command("add")
def claim_add(
    ctx: typer.Context,
    loc: str = typer.Option(..., "--loc", help="위치 문자열(문장, 문장 범위, 수치 토큰, 표의 칸)"),
    speaker: Optional[str] = typer.Option(None, "--speaker", help="party | auditor | regulator | third_party"),
    nature: Optional[str] = typer.Option(None, "--nature", help="actual | term | plan | outlook | report"),
    node: Optional[str] = typer.Option(None, "--node", help="붙일 마디"),
    item: Optional[str] = typer.Option(None, "--item", help="짧은 항목 이름(40자 이하)"),
    subject: Optional[str] = typer.Option(None, "--subject", help="대상 개체"),
    period: Optional[str] = typer.Option(None, "--period", help="대상 기간. 없으면 문서의 기간"),
    supersedes: Optional[str] = typer.Option(None, "--supersedes", help="대체할 주장"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """위치를 손으로 주어 사실을 적는다. 인용은 코드가 원문에서 자른다."""
    try:
        out = claims.claim_add(_ws(ctx), loc=loc, speaker=speaker, nature=nature, node=node, item=item,
                               subject=subject, period=period, supersedes=supersedes)
    except ValueError as e:
        _fail(e)
    if out["ok"]:
        lines = [f"추가: {_one_line(out['claim'])}"]
        if out["review_marked"]:
            lines.append(f"  재검토 표시를 붙였다: {', '.join(out['review_marked'])}")
        if out["closed"]:
            lines.append(f"  닫힌 마디: {', '.join(out['closed'])}")
        if out["reopened"]:
            lines.append(f"  다시 열린 마디: {', '.join(out['reopened'])}")
        _emit(out, as_json, lines)
        return
    _emit(out, as_json, [f"탈락: {out['reason']}  {out['detail']}"])
    raise typer.Exit(1)


@claim_app.command("link")
def claim_link(
    ctx: typer.Context,
    premise_id: str = typer.Argument(..., help="사용자 전제"),
    fact_id: str = typer.Argument(..., help="사실"),
    relation: str = typer.Option(..., "--relation", help="supports | contradicts"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """사용자 전제와 같은 내용의 사실을 잇는다. 전제 줄은 고치지 않는다."""
    try:
        out = claims.link(_ws(ctx), premise_id, fact_id, relation)
    except ValueError as e:
        _fail(e)
    _emit(out, as_json, [f"연결: {premise_id} {relation} {fact_id}", "  " + _one_line(out["fact"])])


@app.command()
def premise(
    ctx: typer.Context,
    text: str = typer.Argument(..., help="전제의 글"),
    about: Optional[str] = typer.Option(None, "--about", help="반박하는 주장"),
    value: Optional[str] = typer.Option(None, "--value", help="수치 전제의 값"),
    like: Optional[str] = typer.Option(None, "--like", help="단위와 기준을 물려받을 수치 주장"),
    unit: Optional[str] = typer.Option(None, "--unit"),
    scale: Optional[str] = typer.Option(None, "--scale", help="단위 낱말의 배수(예: 1000000)"),
    currency: Optional[str] = typer.Option(None, "--currency", help="통화 코드. 금액이 아니면 none"),
    basis: Optional[str] = typer.Option(None, "--basis", help="consolidated | separate | none"),
    period: Optional[str] = typer.Option(None, "--period"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """사용자 전제를 적는다. 표시는 지금의 전송 모드가 정한다."""
    try:
        out = claims.premise(_ws(ctx), text, about=about, value=value, like=like, unit=unit, scale=scale,
                             currency=currency, basis=basis, period=period)
    except ValueError as e:
        _fail(e)
    if not out["ok"]:
        _emit(out, as_json, [f"탈락: {out['reason']}  {out['detail']}"])
        raise typer.Exit(1)
    lines = [f"추가: {_one_line(out['claim'])}"]
    n = out["claim"].get("num")
    if n:
        lines.append(f"  수치: {n['value']} (단위 {n['unit']}, 배수 {n['scale']}, 통화 {n['currency']}, "
                     f"연결 여부 {n['basis']}, 기간 {n['period']})")
    if out.get("about"):
        lines.append("  반박하는 주장: " + _one_line(out["about"]))
    _emit(out, as_json, lines)


@app.command()
def accept(
    ctx: typer.Context,
    claim_id: str = typer.Argument(..., help="추정 또는 제안"),
    reason: Optional[str] = typer.Option(None, "--reason"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """추정이나 제안을 받아들인다."""
    try:
        out = claims.accept(_ws(ctx), claim_id, reason)
    except ValueError as e:
        _fail(e)
    _emit(out, as_json, [f"받아들임: {claim_id}"])


@app.command()
def reject(
    ctx: typer.Context,
    claim_id: str = typer.Argument(..., help="추정 또는 제안"),
    reason: str = typer.Option(..., "--reason"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """추정이나 제안을 기각한다. 기각된 추정에 기댄 제안은 보고에서 빠진다."""
    try:
        out = claims.reject(_ws(ctx), claim_id, reason)
    except ValueError as e:
        _fail(e)
    lines = [f"기각: {claim_id}"]
    for p in out["dropped_proposals"]:
        lines.append(f"  보고에서 빠질 제안: {_one_line(p)}")
    if out["reopened"]:
        lines.append(f"  다시 열린 마디: {', '.join(out['reopened'])}")
    _emit(out, as_json, lines)


@app.command("verify")
def verify_cmd(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    """장부의 모든 줄을 다시 확인한다. 파일을 고치지 않는다."""
    try:
        out = claims.verify_all(_ws(ctx))
    except ValueError as e:
        _fail(e)
    lines = [f"경고: {w}" for w in out["warnings"]]
    for line in out["lines"]:
        if line["ok"]:
            lines.append(f"{line['claim_id']} ok")
        else:
            for p in line["problems"]:
                lines.append(f"{line['claim_id']} {p}")
    bad = sum(1 for x in out["lines"] if not x["ok"])
    lines.append(f"주장 {out['claims']}  어긋남 {bad}")
    _emit(out, as_json, lines)
    if not out["ok"]:
        raise typer.Exit(1)


# ---------------------------------------------------------------- 아젠다

agenda_app = typer.Typer(help="아젠다(질문 나무)를 보고 고친다. 마디를 지우지 않는다", no_args_is_help=True)
app.add_typer(agenda_app, name="agenda")

_STATUS_KO = {"open": "열림", "answered": "답함", "not_found": "이 범위에서 찾지 못함", "hold": "보류", "limit": "한도 도달"}


def _node_line(r: dict[str, Any]) -> str:
    status = _STATUS_KO.get(r["status"], r["status"])
    if r.get("status_reason"):
        status += f"({r['status_reason']})"
    bits = [f"{r['node_id']} [{r['kind']}] {status}"]
    if r.get("size") is not None:
        bits.append(f"크기 {r['size']}")
    bits.append(f"주장 {r['claims']}")
    if r.get("watched"):
        bits.append("지켜보기")
    if r.get("label") == "internal":
        bits.append("internal")
    if r.get("closed_by"):
        bits.append(f"닫은 주장 {', '.join(r['closed_by'])}")
    return "  " * r["indent"] + "  ".join(bits) + f"  {r['question']}"


def _agenda_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as e:   # LimitError 포함
        _fail(e)


@agenda_app.command("show")
def agenda_show(
    ctx: typer.Context,
    node: Optional[str] = typer.Argument(None, help="이 마디부터. 없으면 나무 전체"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """나무를 들여쓰기로 낸다. 마디마다 번호, 종류, 상태와 사유, 크기, 주장 수, 지켜보기 여부."""
    out = _agenda_call(agenda_ops.show, _ws(ctx), node)
    lines = [_node_line(r) for r in out["nodes"]] or ["마디가 없다"]
    lines.append(f"마디 {out['total']}/{out['limits']['max_nodes']}")
    _emit(out, as_json, lines)


@agenda_app.command("add")
def agenda_add(
    ctx: typer.Context,
    question: Optional[str] = typer.Argument(None, help="질문. 집합이면 대상 자리 {대상}을 둔다"),
    kind: Optional[str] = typer.Option(None, "--kind", help="locate | value | match | criterion | compare | estimate | options"),
    parent: Optional[str] = typer.Option(None, "--parent", help="부모 마디. 없으면 뿌리 마디"),
    target: Optional[str] = typer.Option(None, "--target", help="대상 개체(번호 또는 이름)"),
    target_type: Optional[str] = typer.Option(None, "--target-type", help="이름의 개체 종류. 없으면 종류와 관계없이 풀고 새 개체는 other"),
    set_name: Optional[str] = typer.Option(None, "--set", help="대상 집합의 이름"),
    member: Optional[list[str]] = typer.Option(None, "--member", help="집합의 대상(여러 번)"),
    child_kind: str = typer.Option("value", "--child-kind", help="집합에서 찍어 낼 마디의 종류"),
    cut: Optional[str] = typer.Option(None, "--cut", help="보류된 확장 후보(cut_id)를 살린다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """마디를 만든다. 사용자가 만든 마디는 승인된 것이고, 표시는 지금의 전송 모드가 정한다."""
    if cut is not None:
        out = _agenda_call(agenda_ops.add_cut, _ws(ctx), cut)
        n = out["node"]
        _emit(out, as_json, [f"살림: {cut} → {n['node_id']} [{n['kind']}] {n['label']}  {n['question']}"])
        return
    if not question or not kind:
        _fail(ValueError("질문과 --kind를 준다(또는 --cut)"))
    out = _agenda_call(agenda_ops.add, _ws(ctx), question, kind=kind, parent=parent, target=target,
                       target_type=target_type, set_name=set_name, members=member, child_kind=child_kind)
    n = out["node"]
    lines = [f"추가: {n['node_id']} [{n['kind']}] {n['label']}  {n['question']}"]
    for k in out["stamped"]:
        lines.append(f"  찍음: {k['node_id']} [{k['kind']}] {k['question']}")
    if out["trimmed"]:
        lines.append(f"  마디 수 한도로 줄인 틀: {out['trimmed']}개")
    if out["reopened"]:
        lines.append(f"  다시 열린 마디: {', '.join(out['reopened'])}")
    _emit(out, as_json, lines)


@agenda_app.command("edit")
def agenda_edit(
    ctx: typer.Context,
    node: str = typer.Argument(...),
    question: Optional[str] = typer.Option(None, "--question"),
    kind: Optional[str] = typer.Option(None, "--kind"),
    target: Optional[str] = typer.Option(None, "--target"),
    target_type: Optional[str] = typer.Option(None, "--target-type"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """질문, 종류, 대상을 고친다. 닫힌 마디는 다시 열고 닫는 조건을 다시 본다."""
    out = _agenda_call(agenda_ops.edit, _ws(ctx), node, question=question, kind=kind, target=target,
                       target_type=target_type)
    n = out["node"]
    lines = [f"고침: {n['node_id']} [{n['kind']}] {n['status']} {n['label']}  {n['question']}"]
    if out["reopened"]:
        lines.append(f"  다시 열린 마디: {', '.join(out['reopened'])}")
    if out["closed"]:
        lines.append(f"  닫힌 마디: {', '.join(out['closed'])}")
    _emit(out, as_json, lines)


def _hold_cmd(ctx: typer.Context, fn, node: str, as_json: bool, verb: str) -> None:
    out = _agenda_call(fn, _ws(ctx), node)
    _emit(out, as_json, [f"{verb}: {', '.join(out['changed'])}"])


@agenda_app.command("hold")
def agenda_hold(ctx: typer.Context, node: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")) -> None:
    """보류한다(user_hold). 열린 후손도 함께."""
    _hold_cmd(ctx, agenda_ops.hold, node, as_json, "보류")


@agenda_app.command("drop")
def agenda_drop(ctx: typer.Context, node: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")) -> None:
    """지우지 않고 보류(user_drop)로 둔다. 열린 후손도 함께."""
    _hold_cmd(ctx, agenda_ops.drop, node, as_json, "뺌(보류 user_drop)")


@agenda_app.command("reopen")
def agenda_reopen(ctx: typer.Context, node: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")) -> None:
    """다시 연다. 계수기를 0으로 하고 사용자가 보류한 후손도 연다."""
    out = _agenda_call(agenda_ops.reopen, _ws(ctx), node)
    lines = [f"다시 엶: {', '.join(out['changed'])}"]
    if out["reopened_ancestors"]:
        lines.append(f"  함께 열린 조상: {', '.join(out['reopened_ancestors'])}")
    _emit(out, as_json, lines)


@agenda_app.command("move")
def agenda_move(
    ctx: typer.Context,
    node: str = typer.Argument(...),
    parent: str = typer.Option(..., "--parent"),
    order: Optional[int] = typer.Option(None, "--order", help="형제 사이의 자리(1부터)"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """가지를 옮긴다. 자기 후손 밑이나 한도 밖으로는 옮기지 못한다."""
    out = _agenda_call(agenda_ops.move, _ws(ctx), node, parent=parent, order=order)
    n = out["node"]
    lines = [f"옮김: {n['node_id']} → {n['parent']} (자리 {n['order']}, 깊이 {n['depth']})"]
    if out["reopened"]:
        lines.append(f"  다시 열린 마디: {', '.join(out['reopened'])}")
    if out["closed"]:
        lines.append(f"  닫힌 마디: {', '.join(out['closed'])}")
    _emit(out, as_json, lines)


@app.command("scope")
def scope_cmd(
    ctx: typer.Context,
    node: str = typer.Argument(...),
    sources: Optional[list[str]] = typer.Option(None, "--sources", help="출처(여러 번)"),
    period_from: Optional[str] = typer.Option(None, "--from", help="기간의 시작"),
    period_to: Optional[str] = typer.Option(None, "--to", help="기간의 끝"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """마디와 후손의 조사 범위를 바꾼다. 찾지 못함과 한도 도달인 마디는 다시 연다."""
    out = _agenda_call(agenda_ops.scope, _ws(ctx), node, sources=sources, period_from=period_from, period_to=period_to)
    lines = [f"범위를 바꾼 마디: {', '.join(out['affected'])}"]
    if out["reopened"]:
        lines.append(f"  다시 열린 마디: {', '.join(out['reopened'])}")
    _emit(out, as_json, lines)


@app.command("watch")
def watch_cmd(
    ctx: typer.Context,
    target: str = typer.Argument(..., help="개체(번호 또는 이름) 또는 마디"),
    off: bool = typer.Option(False, "--off", help="지켜보기를 끈다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """지켜볼 대상으로 표시한다. 다음에 다룰 마디의 순서가 바뀐다. 다시 조사하지는 않는다."""
    out = _agenda_call(agenda_ops.watch, _ws(ctx), target, off=off)
    lines = [f"{'지켜보기 끔' if off else '지켜보기'}: {out['target']}",
             f"다음 순서: {', '.join(out['ranked']) or '(열린 잎 마디 없음)'}"]
    _emit(out, as_json, lines)


# ---------------------------------------------------------------- T07: 실행, 승인, 보고


def _echo(line: str) -> None:
    typer.echo(line, err=True)


def _run_lines(out: dict[str, Any]) -> list[str]:
    from .report import render
    lines: list[str] = []
    for c in out.get("recall") or []:
        lines.append(f"이미 아는 것: {c['claim_id']} {c['kind']} 발행일 {c.get('published_date') or '-'}"
                     + (f" ({c['note']})" if c.get("note") else ""))
    for r in out.get("recall_neighbors") or []:
        lines.append(f"관계 노트: {r['rel_id']} {r['src']} -{r['type']}-> {r['dst']} 근거 {', '.join(r['claims'])}"
                     + (" (stale)" if r.get("stale") else ""))
    if out.get("stage") == "review":
        lines.append(f"아젠다 초안({out['run_id']}): {', '.join(out.get('agenda') or [])}")
        lines.append("tele agenda show로 보고 고친 뒤 tele run으로 확정하고 조사한다")
    lines.append(f"실행 {out['run_id']} 멈춘 이유: {out['stop_reason']}")
    if out.get("report"):
        lines.append(render.to_terminal(out["report"]))
    return lines


def _loop_call(fn, *args, **kwargs):
    from .loop.machine import RunBusy
    try:
        return fn(*args, **kwargs)
    except (ValueError, RunBusy) as e:
        _fail(e)


@app.command()
def ask(
    ctx: typer.Context,
    text: str = typer.Argument(..., help="질문 또는 계기 글"),
    file: Optional[Path] = typer.Option(None, "--file", help="계기 문서. --label이 필수다"),
    label: Optional[str] = typer.Option(None, "--label", help="--file의 표시 public | internal"),
    date: Optional[str] = typer.Option(None, "--date", help="--file·--url의 발행일. --file은 없으면 기준 시점"),
    url: Optional[str] = typer.Option(None, "--url", help="계기 주소. 조사 전에 받아 적재한다"),
    kind: str = typer.Option("locate", "--kind", help="뿌리 마디의 종류"),
    trigger: Optional[str] = typer.Option(None, "--trigger", help="event | entity"),
    yes: bool = typer.Option(False, "--yes", help="아젠다를 바로 확정하고 조사한다"),
    steps: Optional[int] = typer.Option(None, "--steps", help="이번 실행의 걸음 수 상한"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """질문하거나 계기를 준다: 이미 아는 것과 아젠다 초안을 보이고, --yes면 조사해 보고까지 낸다."""
    out = _loop_call(session.ask, _ws(ctx), text, file=file, label=label, date=date, url=url, kind=kind,
                     trigger=trigger, yes=yes, steps=steps, echo=None if as_json else _echo)
    _emit(out, as_json, _run_lines(out))


@app.command("run")
def run_cmd(
    ctx: typer.Context,
    node: Optional[str] = typer.Option(None, "--node", help="이 마디 밑만 조사한다"),
    steps: Optional[int] = typer.Option(None, "--steps", help="이번 실행의 걸음 수 상한"),
    revisit: bool = typer.Option(False, "--revisit", help="추가 정보 필요 밑의 멈춘 질문을 다시 연다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """멈춘 곳에서 이어 간다(아젠다 확정 포함)."""
    out = _loop_call(session.run, _ws(ctx), node=node, steps=steps, revisit=revisit,
                     echo=None if as_json else _echo)
    _emit(out, as_json, _run_lines(out))


@app.command()
def stop(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    """진행 중인 조사를 다음 걸음 경계에서 멈춘다."""
    out = session.stop(_ws(ctx))
    _emit(out, as_json, ["멈춤 요청을 남겼다" + ("" if out["running"] else " (돌고 있는 실행은 없다)")])


@app.command()
def switch(
    ctx: typer.Context,
    mode: Optional[str] = typer.Argument(None, help="external | local. 없으면 현재 모드만 보인다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """전송 모드를 바꾼다."""
    try:
        out = session.switch(_ws(ctx), mode)
    except ValueError as e:
        _fail(e)
    routes = ", ".join(f"{k}={v}" for k, v in out["routes"].items())
    _emit(out, as_json, [
        f"전송 모드: {out['mode']}" + (f" (이전 {out['from']})" if out["changed"] else ""),
        f"이후 입력 글의 표시: {out['input_label']}",
        f"모델 호출이 가는 별칭: {routes}",
        *([out["warning"]] if out.get("warning") else []),
    ])


@app.command("pending")
def pending_cmd(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    """승인 대기를 보인다."""
    out = session.pending(_ws(ctx))
    lines = [f"[{r['req_id']}] {r['kind']} | 마디 {r.get('node_id') or '-'} | "
             + json.dumps(r.get("detail") or {}, ensure_ascii=False) for r in out["pending"]]
    _emit(out, as_json, lines or ["승인 대기가 없다"])


notes_app = typer.Typer(help="관계 노트: 개체, 이웃, 경로, 별칭, 식별자", invoke_without_command=True)
app.add_typer(notes_app, name="notes")


@notes_app.callback()
def notes_main(ctx: typer.Context, entity: Optional[str] = typer.Option(None, "--entity", "-e", help="개체 번호나 이름"),
               as_json: bool = typer.Option(False, "--json")) -> None:
    """개체 목록, 또는 개체 하나의 이웃."""
    if ctx.invoked_subcommand is not None:
        return
    try:
        out = notes_ops.listing(_ws(ctx), entity)
    except ValueError as e:
        _fail(e)
    if entity is None:
        lines = [f"{e['entity_id']} {e['name']} ({e['type']}, {e['label']}) 관계 {e['relations']}"
                 for e in out["entities"]] or ["개체가 없다"]
    else:
        lines = [f"{out['entity']} {out['name']}"]
        for n in out["neighbors"]:
            arrow = "<-" if n["reverse"] else "->"
            lines.append(f"  {arrow} {n['entity']} {n['name']} [{n['type']}{' ' + n['type_label'] if n.get('type_label') else ''}]"
                         f" {n['rel_id']} 근거 {', '.join(n['claims'])}{' (재검토)' if n['stale'] else ''}")
    _emit(out, as_json, lines)


@notes_app.command("path")
def notes_path(ctx: typer.Context, a: str = typer.Argument(...), b: str = typer.Argument(...),
               hops: int = typer.Option(3, "--hops"), as_json: bool = typer.Option(False, "--json")) -> None:
    """두 개체 사이의 경로와 홉마다의 근거 주장."""
    try:
        out = notes_ops.path(_ws(ctx), a, b, max_hops=hops)
    except ValueError as e:
        _fail(e)
    lines = []
    for i, p in enumerate(out["paths"], 1):
        lines.append(f"경로 {i}: " + " / ".join(f"{h['src_name']} -{h['type']}-> {h['dst_name']}" for h in p))
        for h in p:
            for ev in h["evidence"]:
                lines.append(f"    {h['rel_id']} {ev.get('claim_id')}: \"{ev.get('quote') or ''}\" ({ev.get('loc') or '-'})")
    _emit(out, as_json, lines or ["경로를 찾지 못했다"])


@notes_app.command("alias")
def notes_alias(ctx: typer.Context, name: Optional[str] = typer.Argument(None), entity: Optional[str] = typer.Argument(None),
                as_json: bool = typer.Option(False, "--json")) -> None:
    """별칭을 보이거나 확정한다(`tele notes alias <별칭> <개체>`)."""
    try:
        out = notes_ops.alias(_ws(ctx), name, entity)
    except ValueError as e:
        _fail(e)
    _emit(out, as_json, [f"{k} -> {v['entity_id']} ({v['label']})" for k, v in out["aliases"].items()] or ["별칭이 없다"])


pack_app = typer.Typer(help="지식 묶음(선택 자료)", invoke_without_command=True)
app.add_typer(pack_app, name="pack")


@pack_app.callback()
def pack_main(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    """묶음 목록."""
    if ctx.invoked_subcommand is not None:
        return
    out = material.pack_list(_ws(ctx))
    _emit(out, as_json, [f"{p['name']} ({p['label'] or '오류'}) 자리 {p['slots']}{' 사용 중' if p['used'] else ''}"
                         + (f"  {p['error']}" if p["error"] else "") for p in out["packs"]] or ["묶음이 없다"])


@pack_app.command("show")
def pack_show(ctx: typer.Context, name: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")) -> None:
    from . import packs as packs_mod
    try:
        out = material.pack_show(_ws(ctx), name)
    except packs_mod.PackError as e:
        _fail(e)
    _emit(out, as_json, [json.dumps(out["pack"], ensure_ascii=False, indent=1)])


@pack_app.command("add")
def pack_add(ctx: typer.Context, path: Path = typer.Argument(..., help="묶음 파일, 또는 함께 설치된 묶음의 이름(예: example)"), use: bool = typer.Option(False, "--use"),
             as_json: bool = typer.Option(False, "--json")) -> None:
    """묶음 파일을 검사해 워크스페이스에 넣는다."""
    from . import packs as packs_mod
    try:
        out = material.pack_add(_ws(ctx), path, use=use)
    except packs_mod.PackError as e:
        _fail(e)
    _emit(out, as_json, [f"묶음 {out['name']} ({out['label']})" + (" 사용" if out["used"] else "")])


@pack_app.command("use")
def pack_use(ctx: typer.Context, name: str = typer.Argument(...), off: bool = typer.Option(False, "--off"),
             as_json: bool = typer.Option(False, "--json")) -> None:
    """묶음을 쓰거나(`--off`면 끈다)."""
    from . import packs as packs_mod
    try:
        out = material.pack_use(_ws(ctx), name, on=not off)
    except packs_mod.PackError as e:
        _fail(e)
    _emit(out, as_json, [f"쓰는 묶음: {', '.join(out['used']) or '-'}"])


@notes_app.command("code")
def notes_code(
    ctx: typer.Context,
    entity: str = typer.Argument(..., help="개체 번호"),
    lookup: bool = typer.Option(False, "--lookup", help="식별자를 바로 찾는다"),
    pick: Optional[int] = typer.Option(None, "--pick", help="후보 순번(1부터)을 확정한다"),
    set_: Optional[str] = typer.Option(None, "--set", help="<키>=<값>을 확정한다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """대상의 외부 식별자와 후보를 보이고, 찾거나 고르거나 적는다."""
    try:
        out = notes_ops.code(_ws(ctx), entity, lookup=lookup, pick=pick, set_=set_)
    except ValueError as e:
        _fail(e)
    lines = [f"{out['entity']} {out['name']}  식별자: " + (", ".join(f"{k}={v}" for k, v in out["codes"].items()) or "-")]
    for i, c in enumerate(out["candidates"], 1):
        lines.append(f"  [{i}] {c['key']}={c['value']} {c.get('name') or ''} ({c['status']}, 조회 {c.get('call_id') or '-'})")
    if out.get("lookup"):
        lines.append(f"찾기: {out['lookup']['status']}" + (f"  승인 대기 {out['lookup']['req_id']}"
                                                           if out["lookup"].get("req_id") else ""))
    _emit(out, as_json, lines)


@app.command()
def approve(
    ctx: typer.Context,
    req_id: Optional[str] = typer.Argument(None),
    all_: bool = typer.Option(False, "--all"),
    pick: Optional[int] = typer.Option(None, "--pick"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """승인한다."""
    out = _loop_call(session.approve, _ws(ctx), req_id, all_=all_, pick=pick)
    skipped = out.get("skipped_ids") or []
    _emit(out, as_json, [f"승인: {', '.join(out['approved']) or '-'}  건너뜀: {out['skipped']}"
                         + (f" ({', '.join(skipped)}. 원문을 보고 하나씩 승인한다)" if skipped else "")])


@app.command()
def deny(ctx: typer.Context, req_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")) -> None:
    """거절한다."""
    out = _loop_call(session.deny, _ws(ctx), req_id)
    _emit(out, as_json, [f"거절: {out['denied']}"])


@app.command("level")
def level_cmd(ctx: typer.Context, value: Optional[str] = typer.Argument(None, help="ask | collect | auto"),
              as_json: bool = typer.Option(False, "--json")) -> None:
    """권한 수준을 보이거나 바꾼다."""
    try:
        out = session.level(_ws(ctx), value)
    except ValueError as e:
        _fail(e)
    _emit(out, as_json, [f"권한 수준: {out['permission']}"])


@app.command("report")
def report_cmd(
    ctx: typer.Context,
    node: Optional[str] = typer.Option(None, "--node", help="이 마디 밑만 보고한다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """현재 상태로 종합해 보고를 낸다."""
    from .report import render
    out = _loop_call(session.report, _ws(ctx), node=node, echo=None if as_json else _echo)
    _emit(out, as_json, [render.to_terminal(out), f"보고 파일: reports/{out['report_id']}.json"])




# ---------------------------------------------------------------- T09: 값 바꾸기, whatif, 기준선


def _assignments(items: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for it in items:
        if "=" not in it:
            _fail(ValueError(f"키=값 모양이어야 한다: {it}"))
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip()
    return out


@app.command("set")
def set_cmd(
    ctx: typer.Context,
    claim: str = typer.Argument(..., help="사용자 전제나 추정의 번호"),
    value: Optional[str] = typer.Option(None, "--value"),
    like: Optional[str] = typer.Option(None, "--like", help="속성을 복사할 수치 주장"),
    unit: Optional[str] = typer.Option(None, "--unit"),
    scale: Optional[str] = typer.Option(None, "--scale"),
    currency: Optional[str] = typer.Option(None, "--currency"),
    basis: Optional[str] = typer.Option(None, "--basis"),
    period: Optional[str] = typer.Option(None, "--period"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """전제나 추정의 값을 바꾼다. 영향받는 계산이 새 판으로 다시 돌고 이전 판은 남는다."""
    try:
        out = claims.set_value(_ws(ctx), claim, value=value, like=like, unit=unit, scale=scale, currency=currency,
                               basis=basis, period=period)
    except ValueError as e:
        _fail(e)
    lines = [f"새 줄: {out.get('new') or out.get('claim_id') or '-'}"]
    for r in out.get("recomputed") or []:
        lines.append(f"  다시 계산: {r['old']} → {r['new'] or '실패(재검토 표시)'}")
    if out.get("review_marked"):
        lines.append(f"  재검토 표시: {', '.join(out['review_marked'])}")
    if out.get("reopened"):
        lines.append(f"  다시 열린 마디: {', '.join(out['reopened'])}")
    _emit(out, as_json, lines)


@app.command("whatif")
def whatif_cmd(
    ctx: typer.Context,
    assignments: list[str] = typer.Argument(..., help="<주장>=<값> 여럿"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """값을 바꿨을 때의 계산을 메모리에서만 보인다. 기록하지 않는다."""
    try:
        out = claims.whatif(_ws(ctx), _assignments(assignments))
    except ValueError as e:
        _fail(e)
    lines = [f"{c['claim_id']}: {c['old']} → {c['new']}" for c in out.get("calcs") or []]
    if out.get("failed"):
        lines.append(f"다시 계산 실패: {', '.join(f['claim_id'] for f in out['failed'])}")
    if out.get("review_needed"):
        lines.append(f"재검토가 붙을 주장: {', '.join(out['review_needed'])}")
    _emit(out, as_json, lines or ["바뀌는 계산이 없다"])


bound_app = typer.Typer(help="중요성 기준선(판단 주체, 기준치, M·PM·CT)", no_args_is_help=False)
app.add_typer(bound_app, name="bound")


def _bound_lines(out: dict[str, Any]) -> list[str]:
    lines = [f"기준선: {out.get('status')}  판단 주체 {out.get('decision_entity') or '-'}  "
             f"기준치 {out.get('base') or '-'}({out.get('account') or '-'})",
             f"  M {out.get('M') or '-'}  PM {out.get('PM') or '-'}  CT {out.get('CT') or '-'}  "
             f"fallback {out.get('fallback')}  표시 {out.get('label')}"]
    for s in out.get("skipped") or []:
        lines.append(f"  건너뜀: {s}")
    return lines


@bound_app.callback(invoke_without_command=True)
def bound_main(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    if ctx.invoked_subcommand is None:
        out = _agenda_call(agenda_ops.bound_show, _ws(ctx))
        _emit(out, as_json, _bound_lines(out))


@bound_app.command("show")
def bound_show_cmd(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    """현재 기준선을 보인다."""
    out = _agenda_call(agenda_ops.bound_show, _ws(ctx))
    _emit(out, as_json, _bound_lines(out))


@bound_app.command("entity")
def bound_entity_cmd(ctx: typer.Context, ref: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")) -> None:
    """판단 주체를 정한다."""
    out = _agenda_call(agenda_ops.bound_entity, _ws(ctx), ref)
    _emit(out, as_json, _bound_lines(out))


@bound_app.command("base")
def bound_base_cmd(ctx: typer.Context, claim: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")) -> None:
    """기준치 주장을 정한다."""
    out = _agenda_call(agenda_ops.bound_base, _ws(ctx), claim)
    _emit(out, as_json, _bound_lines(out))


@bound_app.command("set")
def bound_set_cmd(ctx: typer.Context, assignments: list[str] = typer.Argument(..., help="pct.<계정>=값, pm_ratio=값 …"),
                  as_json: bool = typer.Option(False, "--json")) -> None:
    """문턱 설정을 고친다(tele.toml)."""
    out = _agenda_call(agenda_ops.bound_set, _ws(ctx), _assignments(assignments))
    _emit(out, as_json, _bound_lines(out))


@bound_app.command("off")
def bound_off_cmd(ctx: typer.Context, node: Optional[str] = typer.Option(None, "--node"),
                  as_json: bool = typer.Option(False, "--json")) -> None:
    """크기 규칙만 끈다. --node면 그 마디만."""
    out = _agenda_call(agenda_ops.bound_off, _ws(ctx), node)
    _emit(out, as_json, _bound_lines(out) if node is None else [f"{node}: 크기 규칙 끔(user_off)"])


@bound_app.command("whatif")
def bound_whatif_cmd(ctx: typer.Context, assignments: list[str] = typer.Argument(...),
                     as_json: bool = typer.Option(False, "--json")) -> None:
    """기록하지 않고 바꾼 문턱을 보인다."""
    out = _agenda_call(agenda_ops.bound_whatif, _ws(ctx), _assignments(assignments))
    _emit(out, as_json, ["이전:", *_bound_lines(out["before"]), "이후:", *_bound_lines(out["after"]),
                         f"다시 판정될 마디: {out['would_reopen']}"])


# ---------------------------------------------------------------- T13: 내보내기, 자연어, 화면


@app.command("export")
def export_cmd(
    ctx: typer.Context,
    fmt: str = typer.Option("md", "--format", help="md | json | html"),
    public_only: bool = typer.Option(False, "--public-only", help="internal 주장과 그에 기댄 문장·근거를 뺀다"),
    report_id: Optional[str] = typer.Option(None, "--report", help="보고 번호. 없으면 가장 최근 보고"),
    out: Optional[Path] = typer.Option(None, "--out", help="쓸 경로"),
) -> None:
    """보고를 파일로 내보낸다. 종합을 다시 돌리지 않는다."""
    try:
        res = session.export(_ws(ctx), fmt, public_only=public_only, report_id=report_id, out=out)
    except ValueError as e:
        _fail(e)
    if res["path"] is None:
        typer.echo(res["text"], nl=False)
        return
    typer.echo(f"내보냄: {res['path']}" + (f" (규칙 1로 뺀 문장 {res['sentences_stale']})" if res["sentences_stale"] else ""))


@app.command()
def say(
    ctx: typer.Context,
    text: str = typer.Argument(..., help="자연어 입력"),
    yes: bool = typer.Option(False, "--yes", help="조회 조작이면 확인 없이 실행한다"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """자연어 입력을 명령 하나로 해석해 보여 준 뒤 확인을 받고 실행한다."""
    tty = sys.stdin.isatty() and sys.stdout.isatty()

    def confirm(command: str) -> bool:
        return typer.confirm(f"실행할까: {command}", default=False)

    try:
        out = session.say(_ws(ctx), text, yes=yes, confirm=confirm if tty else None, echo=None if as_json else _echo)
    except Exception as e:  # noqa: BLE001 - 실행한 조작의 오류를 그대로 보인다
        _fail(e)
    if as_json:
        typer.echo(json.dumps({k: v for k, v in out.items()}, ensure_ascii=False, indent=2, default=str))
        return
    if out["interpreted"] is None:
        typer.echo(f"해석하지 못했다({out['outcome']}, {out['fail_reason']}). 아무것도 하지 않았다")
        typer.echo("쓸 수 있는 조작:")
        for line in out["commands"]:
            typer.echo(f"  {line}")
        raise typer.Exit(1)
    typer.echo(f"해석한 명령: {out['command']}")
    if not out["executed"]:
        typer.echo("거절해서 실행하지 않았다" if out.get("declined") else "터미널이 아니라 실행하지 않았다")
        return
    typer.echo(json.dumps(out["result"], ensure_ascii=False, indent=2, default=str))


def _dispatch(root: Path, argv: list[str]) -> None:
    """대화 화면의 `/명령`: 같은 `tele` 하위 명령을 한 번 부른다. 끝나도(오류여도) 화면은 닫지 않는다."""
    try:
        app(args=["--workspace", str(root), *argv], prog_name="tele", standalone_mode=False)
    except (typer.Exit, SystemExit):
        pass
    except typer.Abort:
        typer.echo("취소했다")
    except Exception as e:  # noqa: BLE001 - 인자 오류(UsageError 등)는 click식 안내를 낸다
        if not hasattr(e, "show"):
            raise
        e.show()


def _chat(ctx: typer.Context) -> None:
    from .tui.repl import Chat, default_history, readline_input
    from .workspace import WorkspaceError
    try:
        ws = _ws(ctx)
    except WorkspaceError:
        if ctx.obj.get("workspace") is not None:
            _fail(WorkspaceError(f"{ctx.obj['workspace']}에 tele.toml이 없다"))
        ws = None
    tty = sys.stdin.isatty()
    console = None
    write = print
    if tty and sys.stdout.isatty():
        from rich.console import Console
        console = Console(highlight=False)

        def write(line: str) -> None:
            console.print(line, markup=False, highlight=False)
    chat = Chat(ws, dispatch=lambda argv: _dispatch(chat.ws.root, argv),
                read=readline_input(default_history()) if tty else _plain_input, write=write, console=console,
                auto=not os.environ.get("TELE_NO_AUTOCONNECT"),
                read_secret=__import__("getpass").getpass if tty else None)
    raise typer.Exit(chat.run())


def _plain_input(prompt: str) -> str:
    """터미널이 아닐 때(파이프): 프롬프트와 받은 줄을 함께 찍어 기록이 읽히게 한다."""
    line = input(prompt)
    typer.echo(line)
    return line


@app.command("chat")
def chat_cmd(ctx: typer.Context) -> None:
    """대화 화면을 연다(`tele`만 쳐도 같다). 질문을 그냥 쓰고, /help로 명령을 본다."""
    _chat(ctx)


@app.command()
def view(
    ctx: typer.Context,
    report_id: Optional[str] = typer.Option(None, "--report", help="보고 번호. 없으면 가장 최근 보고"),
    no_open: bool = typer.Option(False, "--no-open", help="파일만 만들고 브라우저를 열지 않는다"),
) -> None:
    """가장 최근 보고를 결과 화면(HTML)으로 만들어 브라우저로 연다."""
    try:
        res = session.export(_ws(ctx), "html", report_id=report_id)
    except ValueError as e:
        _fail(e)
    typer.echo(f"결과 화면: {res['path']}")
    if not no_open and sys.stdout.isatty():
        import webbrowser
        webbrowser.open(Path(res["path"]).resolve().as_uri())


@app.command()
def key(
    name: Optional[str] = typer.Argument(None, help="키 이름(환경 변수 이름). 없으면 DART 키"),
    delete: bool = typer.Option(False, "--delete", help="키체인에서 지운다"),
) -> None:
    """키 하나를 화면에 보이지 않게 받아 이 컴퓨터의 키체인에 둔다. 한 번 넣으면 다시 묻지 않는다."""
    import getpass
    from . import keystore
    try:
        name = name or session.dart_key_env()
        if delete:
            typer.echo("지웠다" if keystore.delete(name) else "키체인에 그 이름의 키가 없다")
            return
        value = getpass.getpass(f"{name} 값(화면에 보이지 않는다): ").strip()
        if not value:
            _fail(ValueError("빈 값은 저장하지 않는다"))
        session.store_key(name, value)
    except (ValueError, RuntimeError) as e:
        _fail(e)
    typer.echo(f"{name}를 키체인에 저장했다")


@app.command()
def ui(ctx: typer.Context) -> None:
    """워크스페이스를 열어 터미널 화면을 띄운다."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        _fail(ValueError("터미널이 아니라 화면을 띄울 수 없다"))
    from .tui.app import TeleApp
    TeleApp(_ws(ctx)).run()


if __name__ == "__main__":
    app()
