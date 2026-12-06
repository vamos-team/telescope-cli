"""Typer 진입점. 하위 명령은 ops의 함수 하나를 부르고 결과를 출력한다. 로직을 두지 않는다."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

import typer

from .ops import session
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
        ws = find_workspace(explicit=ctx.obj.get("workspace"))
        out = session.status(ws)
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


if __name__ == "__main__":
    app()
