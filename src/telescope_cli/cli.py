"""Typer 진입점. 하위 명령은 ops의 함수 하나를 부르고 결과를 출력한다. 로직을 두지 않는다."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

import typer

from .ops import material, session
from .search.rg import SearchError
from .workspace import find_workspace

app = typer.Typer(
    name="tele",
    help="재무·회계·경영 판단을 위한 조사 에이전트 하네스",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def main(
    ctx: typer.Context,
    workspace: Optional[Path] = typer.Option(None, "--workspace", help="워크스페이스 폴더. 없으면 위로 올라가며 tele.toml을 찾는다"),
) -> None:
    ctx.obj = {"workspace": workspace}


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
    roles = ", ".join(f"{k}={v}" for k, v in out["roles"].items())
    nodes = ", ".join(f"{k} {v}" for k, v in out["nodes"].items())
    _emit(out, as_json, [
        f"전송 모드: {out['mode']}",
        f"기준 시점: {out['as_of']}  권한 수준: {out['permission']}  외부 전송: {'허용' if out['allow_external'] else '막음'}",
        f"역할별 별칭: {roles}  internal_model: {out['internal_model'] or '-'}",
        f"문서 {out['documents']}  마디: {nodes}",
        f"주장 {out['claims']}  탈락 {out['rejected']}  승인 대기 {out['pending']}  실행 중: {'예' if out['running'] else '아니오'}",
    ])


@app.command()
def add(
    ctx: typer.Context,
    file: Path = typer.Argument(..., help="넣을 파일"),
    date: str = typer.Option(..., "--date", help="발행일 YYYY-MM-DD"),
    label: str = typer.Option(..., "--label", help="public | internal. 기본값이 없다"),
    entity: Optional[str] = typer.Option(None, "--entity", help="대상 개체의 이름(문서 정보에만 적는다)"),
    entity_code: Optional[str] = typer.Option(None, "--entity-code", help="대상 개체의 외부 식별자"),
    period: Optional[str] = typer.Option(None, "--period", help="대상 기간(YYYY, YYYYHn, YYYYQn, 날짜, 구간)"),
    title: Optional[str] = typer.Option(None, "--title", help="제목. 없으면 파일 이름"),
    fmt: str = typer.Option("xml_generic", "--format", help="xml_generic | xml_dart"),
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
        if d["after_as_of"]:
            lines.append(f"  주의: 발행일이 기준 시점({out['as_of']}) 뒤다. 저장했지만 근거로 쓰지 못한다")
    _emit(out, as_json, lines)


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


if __name__ == "__main__":
    app()
