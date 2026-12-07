"""세션 조작: init, new, status, switch, ask, run, stop, pending, approve, deny, level, report.

함수는 출력하지 않고 결과를 dict로 돌려준다. 출력은 cli가 한다.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from pathlib import Path
from typing import Any

from .. import jsonl
from ..config import Config, ConfigError, ModelAlias, config_path, load_config, parse_config, read_key, save_config
from ..workspace import ROLES, Workspace, WorkspaceError, create_workspace

NODE_STATUSES = ("open", "answered", "not_found", "hold", "limit")


def init(
    *,
    alias: str,
    adapter: str,
    base_url: str | None = None,
    model: str | None = None,
    command: list[str] | None = None,
    api_key_env: str = "",
    external: bool = False,
    max_input_tokens: int = 8000,
    force: bool = False,
    path: Path | None = None,
) -> dict[str, Any]:
    """사용자 설정에 모델 별칭 하나를 더한다. 파일이 없으면 만든다. 키는 묻지 않는다.

    ripgrep 실행 파일이 경로에 없으면 설치 방법 한 줄과 함께 설정을 쓰지 않고 끝낸다(T14).
    """
    from ..search.rg import RgNotFound, rg_path
    try:
        rg_path()
    except RgNotFound as e:
        raise ConfigError(str(e)) from None
    path = path or config_path()
    config = load_config(path)
    if alias in config.models and not force:
        raise ConfigError(f"별칭 {alias}가 이미 있다. 바꾸려면 --force를 준다")
    entry: dict[str, Any] = {
        "adapter": adapter,
        "api_key_env": api_key_env,
        "external": external,
        "max_input_tokens": max_input_tokens,
    }
    if base_url is not None:
        entry["base_url"] = base_url
    if model is not None:
        entry["model"] = model
    if command:
        entry["command"] = list(command)
    data = config.model_dump(exclude_none=True)
    data["models"][alias] = entry
    new_config = parse_config(data, source=f"별칭 {alias}")
    written = save_config(new_config, path)
    return {"config": str(written), "alias": alias, "aliases": sorted(new_config.models)}


def _pick_model(config: Config, model: str | None) -> str:
    if model:
        config.model(model)
        return model
    if len(config.models) == 1:
        return next(iter(config.models))
    known = ", ".join(sorted(config.models)) or "(없음)"
    raise ConfigError(f"--model로 기본 모델 별칭을 정한다. 등록된 별칭: {known}")


def new(
    folder: Path | str,
    *,
    as_of: str | None = None,
    model: str | None = None,
    mode: str | None = None,
    internal_model: str | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    config = config if config is not None else load_config()
    as_of = as_of or dt.date.today().isoformat()
    mode = mode or "external"
    if mode not in ("external", "local"):
        raise WorkspaceError(f"--mode는 external 또는 local이다: {mode!r}")
    model = _pick_model(config, model)
    if internal_model:
        config.model(internal_model)
    elif not config.model(model).external:
        internal_model = model
    elif mode == "local":
        raise WorkspaceError(
            f"local 모드에는 internal_model이 필요하다. --model {model}은 외부 전송 별칭이라 쓸 수 없다. "
            "--internal-model로 외부 전송이 아닌 별칭을 준다"
        )
    ws = create_workspace(
        folder,
        as_of=as_of,
        model=model,
        mode=mode,
        internal_model=internal_model,
        allow_external=True,  # 미정: U43
        config=config,
    )
    s = ws.settings
    return {
        "workspace": str(ws.root),
        "mode": s.mode,
        "as_of": s.as_of,
        "model": s.model,
        "internal_model": s.internal_model,
    }


def status(ws: Workspace, config: Config | None = None) -> dict[str, Any]:
    s = ws.settings
    nodes = jsonl.fold_last(jsonl.read(ws.agenda_file), "node_id").values()
    by_status = Counter(n.get("status") for n in nodes)
    claims = jsonl.current(jsonl.read(ws.claims_file), "claim_id")
    pending = [
        r for r in jsonl.fold_last(jsonl.read(ws.pending_file), "req_id").values()
        if r.get("status") == "pending"
    ]
    return {
        "mode": s.mode,
        "as_of": s.as_of,
        "permission": s.permission,
        "allow_external": s.allow_external,
        "roles": {role: s.model_for(role) for role in ROLES},
        "internal_model": s.internal_model,
        "documents": len(ws.doc_ids()),
        "nodes": {k: by_status.get(k, 0) for k in NODE_STATUSES},
        "claims": len(claims),
        "rejected": len(jsonl.read(ws.rejected_file)),
        "pending": len(pending),
        "running": ws.run_flag.exists(),
        "codes_missing": _codes_missing(ws, nodes),
        **_run_state(ws, config),
    }


def _codes_missing(ws: Workspace, nodes: Any) -> list[str]:
    """식별자 찾기를 하지 못한 대상 개체(local이거나 외부 전송을 막았고 목록 캐시가 없을 때)."""
    s = ws.settings
    if s.mode != "local" and s.allow_external:
        return []
    from ..actions import source
    from ..notes import store as notes_store
    out = []
    for n in nodes:
        tgt = n.get("target") or {}
        for e in [*(tgt.get("entities") or []), *((tgt.get("set") or {}).get("members") or [])]:
            ent = notes_store.get_entity(ws, e)
            if ent is not None and not ent.get("codes") and not source.looked_up(ws, e) and e not in out:
                out.append(e)
    return out


# ---------------------------------------------------------------- T07: 실행과 승인


def _run_state(ws: Workspace, config: Config | None) -> dict[str, Any]:
    """마지막 실행의 단계, 멈춘 이유, 한도 사용량. `internal_model`이 없는데 internal 문서가 있으면 경고."""
    from .. import runlog
    from ..loop import machine
    from ..loop.limits import Counters
    rids = runlog.run_ids(ws)
    out: dict[str, Any] = {"run_id": None, "stage": None, "stop_reason": None, "usage": None,
                           "limits": ws.settings.limits.model_dump(), "warning": machine.internal_warning(ws)}
    if rids:
        # 자연어 해석만 남긴 실행(단계 사건이 없다)은 건너뛰고 루프를 돈 마지막 실행을 보인다
        rid = runlog.last_loop_run(ws) or rids[-1]
        ends = runlog.events(ws, rid, "run_end")
        out.update(run_id=rid, stage=runlog.last_stage(ws, rid),
                   stop_reason=ends[-1]["stop_reason"] if ends else None,
                   usage=Counters.from_run(ws, rid, config).as_dict())
    return out


def _io(config: Config | None, make_llm: Any = None, echo: Any = None):
    from ..loop.machine import LoopIO
    return LoopIO(config=config if config is not None else load_config(), make_llm=make_llm, echo=echo)


def _user_op(ws: Workspace, op: str, args: dict[str, Any], config: Config | None = None) -> None:
    """실행 밖 조작의 기록. 마지막 실행 기록에 `user_op`를 붙인다(실행이 없으면 남기지 않는다)."""
    from .. import runlog
    rids = runlog.run_ids(ws)
    if rids:
        runlog.open_run(ws, rids[-1], config).user_op(op, args)


def switch(ws: Workspace, mode: str | None = None, *, config: Config | None = None) -> dict[str, Any]:
    """전송 모드를 보이거나 바꾼다. 바꿀 수 없으면 아무것도 바꾸지 않고 실패한다."""
    from .. import labels
    from ..loop import machine
    config = config if config is not None else load_config()
    s = ws.settings
    out: dict[str, Any] = {"from": s.mode, "mode": s.mode, "changed": False}
    if mode is not None and mode != s.mode:
        if mode not in ("external", "local"):
            raise WorkspaceError(f"전송 모드는 external 또는 local이다: {mode!r}")
        if mode == "external" and not s.allow_external:
            raise WorkspaceError("allow_external = false라 external로 바꿀 수 없다")
        if mode == "local":
            if not s.internal_model:
                raise WorkspaceError("internal_model이 없어 local로 바꿀 수 없다")
            if config.model(s.internal_model).external:
                raise WorkspaceError(f"internal_model {s.internal_model}이 외부 전송 별칭이라 local로 바꿀 수 없다")
        ws.save_settings(s.model_copy(update={"mode": mode}))
        _user_op(ws, "switch", {"mode": mode}, config)
        out.update(mode=mode, changed=True)
    s = ws.settings
    out["input_label"] = labels.for_input(s.mode)
    out["routes"] = ({r: s.internal_model for r in ROLES} if s.mode == "local"
                     else {r: s.model_for(r) for r in ROLES})
    out["warning"] = machine.internal_warning(ws)
    return out


def _sigint(ws: Workspace):
    """Ctrl-C 한 번은 걸음 경계에서 멈춘다(`.stop`). 두 번이면 걸음을 중단한다."""
    import signal
    hits = {"n": 0}

    def handler(signum, frame):  # noqa: ARG001
        hits["n"] += 1
        if hits["n"] == 1:
            ws.stop_flag.touch()
            return
        raise KeyboardInterrupt

    try:
        return signal.signal(signal.SIGINT, handler)
    except ValueError:      # 주 스레드가 아니다(시험)
        return None


def _restore(old) -> None:
    import signal
    if old is not None:
        try:
            signal.signal(signal.SIGINT, old)
        except ValueError:
            pass


def ask(ws: Workspace, text: str, *, file: Path | str | None = None, label: str | None = None, date: str | None = None,
        url: str | None = None, kind: str = "locate", trigger: str | None = None, yes: bool = False,
        steps: int | None = None, config: Config | None = None, make_llm: Any = None, echo: Any = None) -> dict[str, Any]:
    """계기 하나로 실행을 연다. `--file`은 `--label`이 필수다. 입력 글의 표시는 지금 모드가 정한다."""
    from .. import labels
    from ..agenda.schema import NodeKind
    from ..loop import machine
    from . import material
    if not text.strip():
        raise ValueError("계기 글이 비었다")
    if kind not in {k.value for k in NodeKind}:
        raise ValueError(f"모르는 마디 종류다: {kind}")
    if url is not None and file is not None:
        raise ValueError("--file과 --url은 함께 쓰지 않는다. 계기 문서는 하나다")
    doc_id = None
    if url is not None:
        # 조사 전에 받아 적재한다. 받기가 실패하면 실행을 열지 않는다(material.fetch가 오류를 낸다)
        got = material.fetch(ws, url, date=date, config=config)
        doc_id = got["docs"][0]["doc_id"] if got.get("docs") else None
    if file is not None:
        if label is None:
            raise ValueError("--file에는 --label(public|internal)이 필요하다")
        added = material.add(ws, file, date=date or ws.settings.as_of, label=label)
        doc_id = added["docs"][0]["doc_id"] if added.get("docs") else None
    if trigger is not None and trigger not in ("event", "entity", "question", "document"):
        raise ValueError(f"--trigger는 event 또는 entity다: {trigger}")
    ttype = trigger or ("document" if file is not None or url is not None else "question")
    mode = ws.settings.mode                     # 입력한 때의 모드를 한 번 읽는다
    io = _io(config, make_llm, echo)
    ws.settings.check_mode(io.config)
    old = _sigint(ws)
    try:
        return machine.start(ws, io, text=text.strip(), kind=kind, trigger_type=ttype, doc_id=doc_id,
                             label=labels.for_input(mode), yes=yes, max_steps=steps)
    finally:
        _restore(old)


def run(ws: Workspace, *, node: str | None = None, steps: int | None = None, revisit: bool = False,
        config: Config | None = None, make_llm: Any = None, echo: Any = None) -> dict[str, Any]:
    from ..loop import machine
    io = _io(config, make_llm, echo)
    ws.settings.check_mode(io.config)
    old = _sigint(ws)
    try:
        return machine.resume(ws, io, node=node, max_steps=steps, revisit=revisit)
    finally:
        _restore(old)


def stop(ws: Workspace) -> dict[str, Any]:
    """`.stop`을 만든다. 실행은 다음 걸음 경계에서 멈춘다."""
    ws.stop_flag.touch()
    return {"stop_requested": True, "running": ws.run_flag.exists()}


def pending(ws: Workspace) -> dict[str, Any]:
    from ..loop import permissions
    return {"pending": sorted(permissions.waiting(ws), key=lambda r: r["req_id"])}


def _approval_event(ws: Workspace, req_id: str, decision: str, config: Config | None) -> None:
    from .. import runlog
    rids = runlog.run_ids(ws)
    if rids:
        runlog.open_run(ws, rids[-1], config).approval(req_id, decision)


def approve(ws: Workspace, req_id: str | None = None, *, all_: bool = False, pick: int | None = None,
            config: Config | None = None) -> dict[str, Any]:
    """승인한다. `--all`은 원문을 하나씩 봐야 하는 요청(`external_query`의 internal·local, 후보가 있는 `code`)과
    아직 다루지 않는 종류(T08)를 건너뛰고 건너뛴 수를 알린다."""
    from ..loop import permissions
    if config is None:
        config = load_config()
    if all_:
        done, skipped_ids = [], []
        for r in sorted(permissions.waiting(ws), key=lambda r: r["req_id"]):
            if permissions.skip_on_all(ws, r):
                skipped_ids.append(r["req_id"])
                continue
            permissions.decide(ws, r["req_id"], True, config=config)
            _approval_event(ws, r["req_id"], "approved", config)
            done.append(r["req_id"])
        return {"approved": done, "skipped": len(skipped_ids), "skipped_ids": skipped_ids}
    if not req_id:
        raise ValueError("승인할 요청 번호나 --all을 준다")
    out = permissions.decide(ws, req_id, True, pick=pick, config=config)
    _approval_event(ws, req_id, "approved", config)
    return {"approved": [req_id], "skipped": 0, "skipped_ids": [], "nodes": out["nodes"]}


def deny(ws: Workspace, req_id: str, *, config: Config | None = None) -> dict[str, Any]:
    from ..loop import permissions
    out = permissions.decide(ws, req_id, False, config=config)
    _approval_event(ws, req_id, "denied", config)
    return {"denied": req_id, "nodes": out["nodes"]}


def level(ws: Workspace, value: str | None = None, *, config: Config | None = None) -> dict[str, Any]:
    from ..loop import permissions
    s = ws.settings
    if value is None or value == s.permission:
        return {"permission": s.permission, "changed": False}
    if value not in permissions.LEVELS:
        raise WorkspaceError(f"권한 수준은 {', '.join(permissions.LEVELS)} 가운데 하나다: {value!r}")
    ws.save_settings(s.model_copy(update={"permission": value}))
    _user_op(ws, "level", {"permission": value}, config)
    return {"permission": value, "changed": True, "from": s.permission}


def report(ws: Workspace, *, node: str | None = None, config: Config | None = None, make_llm: Any = None,
           echo: Any = None) -> dict[str, Any]:
    from ..loop import machine
    io = _io(config, make_llm, echo)
    machine.acquire(ws)
    try:
        return machine.report_now(ws, io, node=node)
    finally:
        machine.release(ws)


# ---------------------------------------------------------------- T13: 자연어 조작(say)과 내보내기(export)


def _q(s: str) -> str:
    import shlex
    return shlex.quote(s)


def _plan_op(ws: Workspace, op: dict[str, Any], config: Config | None, make_llm: Any) -> tuple[str, Any]:
    """해석한 조작 → (같은 일을 하는 `tele` 명령 한 줄, 그 `ops` 함수 하나를 부르는 호출)."""
    from . import agenda as agenda_ops
    from . import claims, material
    from . import notes as notes_ops
    name, t, text, value = op["op"], op.get("target"), op.get("text"), op.get("value")
    table: dict[str, tuple[str, Any]] = {
        "chat": ("tele --help", lambda: {"guide": guide("help")}),
        "status": ("tele status", lambda: status(ws, config)),
        "agenda_show": (f"tele agenda show {t or ''}".rstrip(), lambda: agenda_ops.show(ws, t)),
        "pending": ("tele pending", lambda: pending(ws)),
        "claim_show": (f"tele claim {t} --tree", lambda: claims.claim_show(ws, t, tree=True)),
        "search": (f"tele search {_q(text or '')}", lambda: material.search(ws, [text])),
        "docs": ("tele docs", lambda: material.docs(ws)),
        "notes": (f"tele notes{' -e ' + t if t else ''}", lambda: notes_ops.listing(ws, t)),
        "ask": (f"tele ask {_q(text or '')}", lambda: ask(ws, text, config=config, make_llm=make_llm)),
        "agenda_add": (f"tele agenda add {_q(text or '')} --kind locate" + (f" --parent {t}" if t else ""),
                       lambda: agenda_ops.add(ws, text, kind="locate", parent=t)),
        "agenda_edit": (f"tele agenda edit {t} --question {_q(text or '')}",
                        lambda: agenda_ops.edit(ws, t, question=text)),
        "agenda_hold": (f"tele agenda hold {t}", lambda: agenda_ops.hold(ws, t)),
        "agenda_drop": (f"tele agenda drop {t}", lambda: agenda_ops.drop(ws, t)),
        "agenda_reopen": (f"tele agenda reopen {t}", lambda: agenda_ops.reopen(ws, t)),
        "watch": (f"tele watch {t}", lambda: agenda_ops.watch(ws, t)),
        "premise": (f"tele premise {_q(text or '')}" + (f" --about {t}" if t else ""),
                    lambda: claims.premise(ws, text, about=t)),
        "set": (f"tele set {t} --value {_q(value or '')}", lambda: claims.set_value(ws, t, value=value)),
        "accept": (f"tele accept {t}" + (f" --reason {_q(text)}" if text else ""),
                   lambda: claims.accept(ws, t, text)),
        "reject": (f"tele reject {t} --reason {_q(text or '')}", lambda: claims.reject(ws, t, text)),
        "approve": (f"tele approve {value}", lambda: approve(ws, value, config=config)),
        "deny": (f"tele deny {value}", lambda: deny(ws, value, config=config)),
        "run": ("tele run", lambda: run(ws, config=config, make_llm=make_llm)),
        "stop": ("tele stop", lambda: stop(ws)),
        "switch": (f"tele switch {value}", lambda: switch(ws, value, config=config)),
        "level": (f"tele level {value}", lambda: level(ws, value, config=config)),
        "report": ("tele report", lambda: report(ws, config=config, make_llm=make_llm)),
        "export": ("tele export --format md", lambda: export(ws, "md", config=config)),
    }
    return table[name]


def say(ws: Workspace, text: str, *, yes: bool = False, confirm: Any = None, focus: str | None = None,
        config: Config | None = None, make_llm: Any = None, echo: Any = None) -> dict[str, Any]:
    """자연어 입력 하나를 조작 하나로 해석해 `tele` 명령 한 줄로 보여 준다. 확인한 뒤에만 실행한다.

    `confirm(command) -> bool`은 터미널에서 묻는 함수다. 없으면(터미널이 아니면) 실행하지 않고 해석만 낸다.
    `yes`는 조회 조작에만 통한다. 장부나 아젠다에 쓰는 조작은 `yes`가 있어도 확인받는다.
    걸음이 실패하면 아무 조작도 하지 않고 실패 사유와 쓸 수 있는 명령 목록을 낸다.
    """
    from ..loop import machine
    from ..steps.interpret import OPS
    if not text or not text.strip():
        raise ValueError("입력 글이 비었다")
    io = _io(config, make_llm, echo)
    mode = ws.settings.mode                     # 한 번만 읽는다: 입력 글의 표시와 관문에 같은 값
    op, res = machine.interpret(ws, io, text.strip(), mode, focus=focus)
    from .. import labels
    out: dict[str, Any] = {"input_label": labels.for_input(mode),
                           "mode": mode, "outcome": res.outcome, "fail_reason": res.fail_reason,
                           "interpreted": op, "command": None, "executed": False, "result": None}
    if op is None:
        out["commands"] = [f"{k}: {v.desc}" for k, v in OPS.items()]
        return out
    command, call = _plan_op(ws, op, io.config, make_llm)
    out["command"] = command
    if op["read"] and yes:
        go = True
    elif confirm is None:
        go = False
    else:
        go = bool(confirm(command))
    if not go:
        out["declined"] = confirm is not None
        return out
    out.update(executed=True, result=run_interpreted(ws, op, text, config=io.config, make_llm=make_llm))
    return out


def command_of(ws: Workspace, op: dict[str, Any]) -> str:
    """해석한 조작을 같은 일을 하는 `tele` 명령 한 줄로."""
    return _plan_op(ws, op, None, None)[0]


def run_interpreted(ws: Workspace, op: dict[str, Any], text: str, *, config: Config | None = None,
                    make_llm: Any = None) -> Any:
    """확인받은 해석 하나를 실행한다: 해당 `ops` 함수 하나를 부르고 `user_op`(`interpreted_from`)를 남긴다.
    권한, 한도, 승인 대기는 명령으로 했을 때와 같다(같은 함수를 부른다)."""
    _, call = _plan_op(ws, op, config, make_llm)
    result = call()
    record_interpreted(ws, op, text, config=config)
    return result


def record_interpreted(ws: Workspace, op: dict[str, Any], text: str, *, config: Config | None = None) -> None:
    """해석해서 실행한 조작의 기록(`user_op`, `interpreted_from`). 대화 화면이 같은 명령을 따로 실행했을 때 쓴다."""
    from .. import runlog
    rids = runlog.run_ids(ws)
    if rids:
        runlog.open_run(ws, rids[-1], config).user_op(op["op"], {k: v for k, v in op.items() if k != "read"},
                                                      interpreted_from=text)


# ---------------------------------------------------------------- 대화 화면: 모델 설정 점검과 오류 풀이


def open_workspace(path: Path | str) -> Workspace:
    """폴더 하나를 워크스페이스로 연다. tele.toml이 없으면 WorkspaceError."""
    from ..workspace import find_workspace
    return find_workspace(explicit=path)


def report_text(report: dict[str, Any]) -> str:
    """보고를 터미널 글로(`tele report`와 같은 모양)."""
    from ..report import render
    return render.to_terminal(report)


def model_aliases(config: Config | None = None) -> list[str]:
    """사용자 설정에 등록된 모델 별칭. 설정을 읽지 못하면 ConfigError."""
    config = config if config is not None else load_config()
    return sorted(config.models)


def model_check(ws: Workspace, config: Config | None = None) -> list[str]:
    """모델을 부르기 전에 네트워크 없이 볼 수 있는 설정 문제를 고칠 방법과 함께 한 줄씩 낸다. 없으면 빈 목록."""
    import os
    import shutil
    try:
        config = config if config is not None else load_config()
    except ConfigError as e:
        return [f"사용자 설정을 읽지 못했다: {e}. 파일: {config_path()}"]
    s = ws.settings
    used = sorted(s.aliases())
    out: list[str] = []
    for a in used:
        if a not in config.models:
            out.append(f"모델 별칭 {a}가 사용자 설정에 없다. tele init --alias {a} --base-url <주소> --model <모델 이름>"
                       f" 으로 등록한다(설정 파일: {config_path()})")
            continue
        if s.mode == "local" and a != s.internal_model:
            continue                    # local에서는 internal_model만 부른다
        conf = config.models[a]
        if conf.adapter == "openai" and conf.api_key_env and not read_key(conf.api_key_env):
            out.append(f"별칭 {a}의 키 환경 변수 {conf.api_key_env}가 비었다. export {conf.api_key_env}=<키> 를 한 뒤 다시 연다")
        if conf.adapter == "claude":
            from ..llm import claude_code
            if not claude_code.available():
                out.append(f"별칭 {a}는 Claude Code를 쓰는데 claude 명령을 찾지 못했다. Claude Code를 설치한 뒤 다시 연다")
            elif claude_code.logged_in() is False:
                out.append(f"별칭 {a}: {claude_code.LOGIN_HINT}")
        if conf.adapter == "command" and conf.command:
            exe = conf.command[0]
            if not (shutil.which(exe) or Path(exe).exists()):
                out.append(f"별칭 {a}의 실행 명령 {exe}를 찾지 못했다. "
                           f"tele init --alias {a} --adapter command --command <실행 파일> --force 로 고친다")
    return out


def root_target_hint(ws: Workspace, root: str) -> dict[str, Any]:
    """뿌리 마디에 대상 개체가 있는가와, 없으면 아젠다의 다른 마디들이 가리킨 개체(겹침 없이, 순서대로).

    뿌리에 대상이 없으면 판단의 중심 개체가 없어 밖에서 찾는 선택지(`find_source`)가 어느 마디에도 오르지 않는다
    (`loop.bounds.may_collect`). 대화 화면은 이것을 보고 사용자에게 대상을 한 번 묻는다. 모델을 부르지 않는다."""
    from ..agenda import store as agenda_store
    from ..notes import store as notes_store
    tree = agenda_store.load(ws)
    node = tree.need(root)
    if node.target.entities or node.target.set is not None:
        return {"has_target": True, "candidates": []}
    seen: list[str] = []
    for n in tree.descendants(root):
        for e in n.target.entities:
            if e not in seen:
                seen.append(e)
    cands = []
    for e in seen:
        row = notes_store.get_entity(ws, e)
        if row is not None:
            cands.append({"entity_id": e, "name": row["name"], "label": row["label"]})
    return {"has_target": False, "candidates": cands}


def connector_check(ws: Workspace | None, config: Config | None = None) -> list[str]:
    """연결 장치의 키 환경 변수 가운데 빈 것을 고칠 방법과 함께 한 줄씩 낸다. 모델 점검과 달리 조사를 막지 않는다.
    키가 없는 장치는 밖에서 찾는 선택지에 오르지 않거나(검색어로 찾는 장치) 찾기가 실패한다."""
    from ..connectors import base as cbase
    from ..connectors import registered
    try:
        config = config if config is not None else load_config()
    except ConfigError:
        return []                       # 설정 문제는 model_check가 알린다
    out: list[str] = []
    with cbase.using(ws, config):
        for conn in registered():
            for name in conn.missing_keys():
                out.append(f"연결 장치 {conn.name}의 키 환경 변수 {name}가 비었다. 이 장치로는 밖에서 찾지 않는다. "
                           f"/key (터미널에서는 tele key {name}) 로 한 번 넣으면 키체인에 저장된다")
    return out


def explain_model_error(alias: str, message: str, config: Config | None = None) -> str:
    """어댑터 오류 글(키와 본문은 들어 있지 않다)을 고칠 방법이 붙은 한 줄로."""
    import re
    conf = None
    try:
        conf = (config if config is not None else load_config()).models.get(alias)
    except ConfigError:
        pass
    env = getattr(conf, "api_key_env", "") or ""
    m = re.search(r"HTTP (\d{3})", message)
    code = int(m.group(1)) if m else None
    if code in (401, 403):
        fix = (f"환경 변수 {env}에 든 키가 맞는지 본다" if env
               else f"tele init --alias {alias} --api-key-env <키가 든 환경 변수 이름> --force 로 키 변수를 적는다")
        shape = key_shape_hint(env) if env else None
        if shape:
            fix += f". {shape}"
        return f"모델 {alias} 인증에 실패했다(HTTP {code}). {fix}"
    if code == 404:
        return (f"모델 {alias}의 주소나 모델 이름이 틀렸다(HTTP 404). "
                f"tele init --alias {alias} --base-url <주소> --model <모델 이름> --force 로 고친다")
    if code == 429:
        return f"모델 {alias}가 요청을 막았다(HTTP 429, 사용량 제한). 잠시 뒤 다시 한다"
    if code is not None:
        return f"모델 {alias}의 서버가 오류를 냈다(HTTP {code}). 잠시 뒤 다시 하거나 서버 상태를 본다"
    if "연결 실패" in message or "시간 초과" in message:
        where = getattr(conf, "base_url", None)
        return (f"모델 {alias}의 서버{f'({where})' if where else ''}에 연결하지 못했다. "
                "서버가 켜져 있는지, base_url이 맞는지 본다")
    if "명령" in message or "종료 코드" in message:
        return f"모델 {alias}의 실행 명령이 실패했다({message.split(': ', 1)[-1]}). 명령을 터미널에서 직접 돌려 본다"
    return f"모델 {alias} 호출이 실패했다({message.split(': ', 1)[-1]})"


class ModelWatch:
    """`make_llm` 자리에 넣는 감시자. 어댑터가 낸 오류 글을 모아 두었다가 `problems()`로 한 줄씩 푼다.

    어댑터는 그대로 쓰고(관문, 기록, 재시도는 같다) 예외만 엿본다. 키와 응답 본문은 오류 글에 없다(llm.base).
    """

    def __init__(self, config: Config | None = None, make_llm: Any = None):
        self.config = config
        self._make = make_llm
        self.errors: list[tuple[str, str]] = []

    def __call__(self, alias: str) -> Any:
        from ..llm.base import make
        inner = self._make(alias) if self._make is not None else make(alias, self.config or load_config())
        return _Watched(inner, self)

    def take(self) -> list[str]:
        """모은 오류를 풀어 낸 줄(같은 줄은 한 번)을 돌려주고 비운다."""
        out: list[str] = []
        for alias, msg in self.errors:
            line = explain_model_error(alias, msg, self.config)
            if line not in out:
                out.append(line)
        self.errors.clear()
        return out


class _Watched:
    def __init__(self, inner: Any, watch: ModelWatch):
        self._inner = inner
        self._watch = watch
        self.alias = inner.alias
        self.external = inner.external

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Any:
        from ..llm.base import LLMError
        try:
            return self._inner.complete(messages, schema)
        except LLMError as e:
            if e.kind == "transport":
                self._watch.errors.append((self.alias, str(e)))
            raise


def _report_files(ws: Workspace) -> list[Path]:
    from .. import ids
    out = []
    for p in ws.reports_dir.glob("rp*.json") if ws.reports_dir.exists() else []:
        try:
            out.append((ids.id_number("report", p.stem), p))
        except ValueError:
            continue
    return [p for _, p in sorted(out)]


def load_report(ws: Workspace, report_id: str | None = None) -> dict[str, Any] | None:
    """지정한 보고 또는 가장 최근 보고. 없으면 None."""
    import json
    files = _report_files(ws)
    if report_id is not None:
        files = [p for p in files if p.stem == report_id]
        if not files:
            raise ValueError(f"없는 보고다: {report_id}")
    if not files:
        return None
    return json.loads(files[-1].read_text(encoding="utf-8"))


def recheck(ws: Workspace, report: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """01의 보고 문장 규칙 1을 다시 본다. 그 사이 대체되었거나 재검토 표시, 기각이 붙은 주장을 가리키는 문장을 뺀다."""
    from ..ledger import store as ledger_store
    view = ledger_store.view(ws)

    def ok(cid: str) -> bool:
        c = view.get(cid)
        if c is None or not view.is_current(cid):
            return False
        st = view.marks_of(cid)
        if st.review_needed or st.rejected:
            return False
        if c.get("kind") == "proposal" and any(view.is_rejected(b) for b in c.get("based_on") or []):
            return False
        return True

    keep = [s for s in report.get("sentences") or [] if all(ok(c) for c in s.get("claims") or [])]
    dropped = len(report.get("sentences") or []) - len(keep)
    used = {c for s in keep for c in s.get("claims") or []}
    ev_all = report.get("evidence") or []
    # 근거는 남은 문장이 가리키는 주장과 그 사슬만 둔다
    by_id = {e["claim_id"]: e for e in ev_all}
    need: list[str] = []
    stack = list(used)
    while stack:
        cid = stack.pop()
        if cid in need or cid not in by_id:
            continue
        need.append(cid)
        stack += list(by_id[cid].get("deps") or [])
    for cid in list(need):
        need += [o for o in by_id[cid].get("conflicts_with") or [] if o in by_id and o not in need]
    ev = [e for e in ev_all if e["claim_id"] in need]
    old = report.get("counts") or {}
    # 버린 문장 수에 더해 터미널 보고와 같은 기준으로 센다(규칙 1로 뺀 문장도 버린 문장이다)
    counts = {**old, "sentences_stale": dropped, "sentences_dropped": int(old.get("sentences_dropped") or 0) + dropped}
    return {**report, "sentences": keep, "evidence": ev, "counts": counts}, dropped


def export(ws: Workspace, format: str = "md", public_only: bool = False, report_id: str | None = None,
           out: Path | str | None = None, *, config: Config | None = None) -> dict[str, Any]:
    """보고를 내보낸다. `synthesize`를 돌리지 않는다. `reports/<id>.json`은 덮어쓰지 않는다.

    `md`는 기본으로 `reports/<id>.md`에 쓴다. `json`과 `--public-only` 결과는 `out`이 없으면 글로만 돌려준다
    (cli가 표준 출력으로 낸다).
    """
    import json
    from ..report import render
    if format not in ("md", "json", "html"):
        raise ValueError(f"--format은 md, json, html 가운데 하나다: {format!r}")
    rep = load_report(ws, report_id)
    if rep is None:
        raise ValueError("내보낼 보고가 없다. tele report를 먼저 한다")
    rep, stale = recheck(ws, rep)
    removed = None
    from ..report.html import render_html
    to_file = {"md": render.render_markdown, "html": render_html}      # 파일로 쓰는 모양
    if format in to_file:
        text = to_file[format](rep, public_only=public_only)
    else:
        if public_only:
            rep, removed = render.public_filter(rep)
            rep = {**rep, "public_only_removed": removed}
        text = json.dumps(rep, ensure_ascii=False, indent=2) + "\n"
    path = None
    if out is not None:
        path = Path(out)
    elif format in to_file and not public_only:
        path = ws.reports_dir / f"{rep['report_id']}.{format}"
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _user_op(ws, "export", {"format": format, "public_only": public_only, "report": rep.get("report_id"),
                            "out": str(path) if path else None}, config)
    return {"report_id": rep.get("report_id"), "format": format, "public_only": public_only,
            "path": str(path) if path else None, "text": None if path else text, "sentences_stale": stale,
            "removed": removed}


def bounds_view(ws: Workspace) -> dict[str, Any]:
    """화면의 경계 보기 재료: 가장 최근 보고의 `bounds`와 글자 그림, 경계 표, 보류된 확장 후보."""
    from ..report import render
    rep = load_report(ws)
    b = (rep or {}).get("bounds") or {}
    md = render.render_markdown(rep).splitlines() if rep else []
    head = []
    for line in md:
        if line.startswith("## "):
            break
        if line.strip() and not line.startswith("- "):
            head.append(line.lstrip("# "))
    return {"report_id": (rep or {}).get("report_id"), "stop_kind": b.get("stop_kind"), "head": head,
            "graph": render.graph_text(b) if b else ["(보고가 없다. tele report를 먼저 한다)"],
            "boundary": list(b.get("boundary") or []), "held_out": list(b.get("held_out") or [])}


# ---------------------------------------------------------------- 대화 화면: 처음 쓰기(설정, 기본 워크스페이스, 안내)

#: 처음 쓰기에서 모델 키가 든 환경 변수의 기본 이름. 키 값은 묻지도 적지도 않는다.
DEFAULT_LLM_KEY_ENV = "TELE_LLM_KEY"
DEFAULT_API_URL = "https://api.openai.com/v1"
DEFAULT_LOCAL_URL = "http://localhost:8000/v1"
#: 처음 쓰기의 공급자 선택지: 이름 → (별칭, 어댑터, 외부 전송)
PROVIDERS = {"api": ("main", "openai", True), "server": ("local", "openai", False), "command": ("local", "command", False)}


def version() -> str:
    from .. import __version__
    return __version__


def needs_setup(config: Config | None = None) -> bool:
    """등록된 모델 별칭이 하나도 없으면 참. 설정 파일이 깨졌으면 ConfigError."""
    config = config if config is not None else load_config()
    return not config.models


def env_name_ok(name: str) -> bool:
    """환경 변수 이름 규칙에 맞는가. 맞지 않으면 키 값을 쓴 것일 수 있어 받지 않는다(값은 어디에도 남기지 않는다)."""
    from ..config import ENV_NAME_RE
    return name == "" or bool(ENV_NAME_RE.match(name))


def env_is_set(name: str) -> bool:
    """그 이름의 키를 읽을 수 있는가(환경 변수, 비었으면 키체인)."""
    return bool(name) and bool(read_key(name))


def store_key(env_name: str, value: str) -> None:
    """키 값을 키체인에 둔다. 값은 설정 파일, 기록, 오류 글에 남기지 않는다.

    이름이 규칙에 맞지 않거나 값이 비면 ValueError, 키체인을 쓸 수 없거나 저장에 실패하면 RuntimeError다."""
    from .. import keystore
    keystore.set(env_name, value)


def key_source(env_name: str) -> str | None:
    """키를 어디서 읽게 되는가: `env`(환경 변수), `keychain`(키체인), 없으면 None."""
    import os
    from .. import keystore
    if not env_name:
        return None
    if (os.environ.get(env_name) or "").strip():
        return "env"
    return "keychain" if keystore.get(env_name) else None


def setup(*, provider: str, base_url: str | None = None, model: str | None = None, command: list[str] | None = None,
          api_key_env: str = "", naver: tuple[str, str] | None = None, dart_key_env: str | None = None,
          path: Path | None = None) -> dict[str, Any]:
    """처음 쓰기: 모델 별칭 하나와 연결 장치의 키 변수 이름을 사용자 설정에 적는다. 키 값은 받지 않는다.

    `provider`: `api`(외부 OpenAI 호환 API), `server`(외부 전송이 아닌 OpenAI 호환 서버), `command`(외부 명령)."""
    if provider not in PROVIDERS:
        raise ConfigError(f"공급자는 {', '.join(PROVIDERS)} 가운데 하나다: {provider!r}")
    alias, adapter, external = PROVIDERS[provider]
    out = init(alias=alias, adapter=adapter, base_url=base_url if adapter == "openai" else None,
               model=model if adapter == "openai" else None, command=command if adapter == "command" else None,
               api_key_env=api_key_env if adapter == "openai" else "", external=external, force=True, path=path)
    path = path or config_path()
    data = load_config(path).model_dump(exclude_none=True)
    if naver is not None:
        data["connectors"]["web"] = {"search": "naver", "id_env": naver[0], "secret_env": naver[1]}
    if dart_key_env:
        data["connectors"]["dart"] = {"api_key_env": dart_key_env}
    save_config(parse_config(data, source="처음 쓰기 설정"), path)
    missing = [n for n in [api_key_env if adapter == "openai" else "", *(naver or ()), dart_key_env or ""]
               if n and not env_is_set(n)]
    return {"config": out["config"], "alias": alias, "external": external, "missing_env": missing}


CLAUDE_ALIAS = "claude"
CLAUDE_MODEL = "sonnet"
DEFAULT_DART_KEY_ENV = "TELE_DART_KEY"


def _usable(config: Config, alias: str) -> bool:
    """그 별칭을 키 입력 없이 지금 부를 수 있는가(네트워크 없이 보는 범위)."""
    conf = config.models.get(alias)
    if conf is None:
        return False
    if conf.adapter == "openai":
        return not conf.api_key_env or bool(read_key(conf.api_key_env))
    if conf.adapter == "claude":
        from ..llm import claude_code
        return claude_code.available()
    return True


def autoconnect(ws: Workspace | None = None, *, path: Path | None = None) -> dict[str, Any]:
    """설치된 Claude Code를 찾아 모델로 잇는다. 키를 묻지 않는다.

    - 등록된 모델이 없거나, 워크스페이스가 쓰는 외부 별칭을 지금 부를 수 없으면(키 없음) `claude` 별칭을 사용자 설정에
      더한다. 워크스페이스가 있으면 그 `model`을 `claude`로 바꾸고 외부 전송 역할 지정을 지운다(`internal_model`은 둔다).
    - DART 연결 장치의 키 변수 이름이 설정에 없으면 기본 이름을 적는다(값은 적지 않는다).
    돌려주는 것: `added`(별칭을 더했는가), `switched`(워크스페이스 모델을 바꿨는가), `logged_in`(True/False/None),
    `available`(claude 명령이 있는가)."""
    from ..llm import claude_code
    out: dict[str, Any] = {"added": False, "switched": False, "logged_in": None,
                           "available": claude_code.available()}
    path = path or config_path()
    config = load_config(path)
    data = config.model_dump(exclude_none=True)
    changed = False
    if not (data.get("connectors") or {}).get("dart"):
        data.setdefault("connectors", {})["dart"] = {"api_key_env": DEFAULT_DART_KEY_ENV}
        changed = True
    used = sorted(ws.settings.aliases()) if ws is not None else sorted(config.models)
    broken = (not config.models) or any(a != (ws.settings.internal_model if ws is not None else None)
                                        and not _usable(config, a) for a in used)
    if out["available"] and broken:
        if CLAUDE_ALIAS not in config.models:
            data["models"][CLAUDE_ALIAS] = {"adapter": "claude", "model": CLAUDE_MODEL, "external": True,
                                            "api_key_env": "", "max_input_tokens": 60000}
            out["added"] = changed = True
        if ws is not None and ws.settings.model != CLAUDE_ALIAS and ws.settings.allow_external:
            s = ws.settings
            roles = {r: a for r, a in (s.roles or {}).items()
                     if a in config.models and not config.models[a].external}
            ws.save_settings(s.model_copy(update={"model": CLAUDE_ALIAS, "roles": roles}))
            out["switched"] = True
    if changed:
        save_config(parse_config(data, source="Claude Code 연결"), path)
    final = load_config(path)
    uses_claude = (ws is not None and any(final.models.get(a) and final.models[a].adapter == "claude"
                                          for a in ws.settings.aliases())) or \
                  (ws is None and CLAUDE_ALIAS in final.models)
    if out["available"] and uses_claude:
        out["logged_in"] = claude_code.logged_in()
    return out


def dart_key_env(config: Config | None = None) -> str:
    """DART 키를 읽는 환경 변수(키체인 항목)의 이름."""
    config = config if config is not None else load_config()
    c = (config.model_dump(exclude_none=True).get("connectors") or {}).get("dart") or {}
    return c.get("api_key_env") or DEFAULT_DART_KEY_ENV


def key_shape_hint(env_name: str) -> str | None:
    """키 값의 모양만 본다(앞뒤 공백, 끝의 `$`·따옴표). 값은 내보내지 않고 길이와 붙은 글자의 종류만 말한다."""
    import os
    # 모양은 환경 변수의 값만 본다. 키체인의 값은 넣을 때 앞뒤 공백을 지운다.
    v = os.environ.get(env_name or "") or ""
    if not v:
        return None
    probs = []
    if v != v.strip():
        probs.append("앞뒤에 공백이나 줄바꿈")
    s = v.strip()
    if s and s[-1] in "$'\"`\\":
        probs.append(f"끝에 {s[-1]!r} 글자")
    if s and s[0] in "'\"`":
        probs.append("앞에 따옴표")
    if not probs:
        return None
    return (f"환경 변수 {env_name}의 값(길이 {len(v)})에 {', '.join(probs)}가 붙어 있다. "
            f"export {env_name}='<키>' 로 다시 넣는다")


def default_workspace_path() -> Path:
    """워크스페이스 밖에서 `tele`을 열 때 쓰는 기본 워크스페이스: `$XDG_DATA_HOME/telescope-cli/default`
    (없으면 `~/.local/share/telescope-cli/default`)."""
    import os
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "telescope-cli" / "default"


def _default_aliases(config: Config) -> tuple[str, str | None]:
    """기본 모델(외부 전송 별칭이 있으면 그것, 없으면 첫 별칭)과 내부 자료용 별칭(외부 전송이 아닌 첫 별칭)."""
    names = sorted(config.models)
    if not names:
        raise ConfigError("등록된 모델이 없다")
    ext = [a for a in names if config.models[a].external]
    local = [a for a in names if not config.models[a].external]
    model = (ext or names)[0]
    return model, (None if not config.models[model].external else (local[0] if local else None))


def quick_workspace(folder: Path | str, *, config: Config | None = None) -> dict[str, Any]:
    """대화 화면의 `/new`와 기본 워크스페이스: 묻지 않고 만든다(기준 시점 오늘, 전송 모드 external, 권한 수준 collect)."""
    config = config if config is not None else load_config()
    model, internal = _default_aliases(config)
    out = new(folder, model=model, mode="external", internal_model=internal, config=config)
    ws = open_workspace(out["workspace"])
    level(ws, "collect", config=config)
    return {**out, "permission": "collect"}


def default_workspace(config: Config | None = None) -> dict[str, Any]:
    """기본 워크스페이스를 열거나(없으면) 만든다. 이미 있으면 기준 시점을 오늘로 앞당긴다(뒤로는 옮기지 않는다)."""
    path = default_workspace_path()
    created, moved = False, None
    if not (path / "tele.toml").exists():
        quick_workspace(path, config=config)
        created = True
    ws = open_workspace(path)
    s = ws.settings
    today = dt.date.today().isoformat()
    if s.as_of < today:
        ws.save_settings(s.model_copy(update={"as_of": today}))
        _user_op(ws, "as_of", {"from": s.as_of, "to": today}, config)
        moved = s.as_of
    return {"workspace": str(ws.root), "created": created, "as_of_from": moved}


def header(ws: Workspace, config: Config | None = None) -> dict[str, Any]:
    """대화 화면 머리 패널의 재료. 모델을 부르지 않는다."""
    s = ws.settings
    home = str(Path.home())
    where = str(ws.root)
    return {"version": version(), "workspace": "~" + where[len(home):] if where.startswith(home + "/") else where,
            "mode": s.mode, "permission": s.permission,
            "as_of": s.as_of, "model": s.model_for("investigate"), "internal_model": s.internal_model}


def last_run(ws: Workspace) -> dict[str, Any] | None:
    """시작 화면의 "지난 조사": 루프를 돈 마지막 실행의 멈춤 종류와 이유, 답하지 못한 마디 수. 모델을 부르지 않는다."""
    from .. import runlog
    rid = runlog.last_loop_run(ws)
    if rid is None:
        return None
    ends = runlog.events(ws, rid, "run_end")
    end = ends[-1] if ends else {}
    starts = runlog.events(ws, rid, "run_start")
    root = starts[0].get("root") if starts else None
    # 보고의 "답하지 못한 질문"과 같은 규칙: 그 실행의 뿌리 나무에서 answered가 아닌 마디
    nodes = jsonl.fold_last(jsonl.read(ws.agenda_file), "node_id")
    kids: dict[str, list[str]] = {}
    for n in nodes.values():
        if n.get("parent"):
            kids.setdefault(n["parent"], []).append(n["node_id"])
    tree, todo = [], [root] if root in nodes else []
    while todo:
        nid = todo.pop()
        tree.append(nid)
        todo.extend(kids.get(nid, []))
    unanswered = sum(1 for nid in tree if nodes[nid].get("status") != "answered")
    from ..report.render import STOP_KIND_KO
    return {"run_id": rid, "finished": bool(ends), "stop_kind": end.get("stop_kind"),
            "stop_kind_ko": STOP_KIND_KO.get(end.get("stop_kind") or "", end.get("stop_kind")),
            "stop_reason": end.get("stop_reason"), "unanswered": unanswered}


def usage_line(ws: Workspace, config: Config | None = None) -> dict[str, Any]:
    """상태 줄의 재료: 모드, 권한, 마지막 실행의 호출·수집 사용량과 한도, 승인 대기 수."""
    st = status(ws, config)
    u = st.get("usage") or {}
    lim = st.get("limits") or {}
    return {"mode": st["mode"], "permission": st["permission"], "pending": st["pending"],
            "calls": u.get("model_calls", 0), "max_calls": lim.get("max_model_calls"),
            "fetched": u.get("fetch", 0), "max_fetch": lim.get("max_fetch"), "stage": st.get("stage")}


def bulk_ok(ws: Workspace, request: dict[str, Any]) -> bool:
    """`tele approve --all`이 한꺼번에 승인할 수 있는 요청인가(원문을 하나씩 봐야 하는 것은 아니다)."""
    from ..loop import permissions
    return not permissions.skip_on_all(ws, request)


def report_head(report: dict[str, Any]) -> dict[str, Any]:
    """보고 첫머리의 재료: 멈춤 종류와 그 글, 기준선·남은 영향 줄, 집계. 글은 보고 렌더러와 같다."""
    from ..report import render
    b = report.get("bounds") or {}
    head = render._bounds_head(b, False, {}, render._root_node(report))   # "# 멈춤: …", "", 나머지 줄
    c = report.get("counts") or {}
    kind = b.get("stop_kind")
    return {"stop_kind": kind, "title": "멈춤: " + render.stop_kind_text(kind, render._root_node(report)),
            "lines": [line for line in head[2:] if line.strip()],
            "counts": {"unanswered": len(report.get("unanswered") or []), "steps_failed": c.get("steps_failed", 0),
                       "rejected": c.get("rejected", 0), "dropped": c.get("sentences_dropped", 0),
                       "boundary": len(b.get("boundary") or [])}}


#: 그냥 쓴 글 가운데 코드가 모델 없이 안내로 답하는 것(인사, 사용법). 이 글은 장부와 아젠다에 닿지 않는다.
#: 글 전체가 아래 낱말과 같을 때만 고른다. "감사보고서", "하이가나"처럼 앞머리만 같은 질문은 해석 걸음으로 간다.
_GREET = frozenset({"안녕", "안녕하세요", "안녕하십니까", "반가워", "반가워요", "반갑습니다", "고마워", "고마워요",
                    "고맙습니다", "감사합니다", "감사해요", "ㅎㅇ", "하이", "hello", "hi", "hey", "thanks",
                    "thank you", "good morning"})
#: 사용법 묻기는 글이 이 말로 시작하고 뒤에 짧은 어미만 붙을 때다(`뭘 할 수 있어`, `넌 누구야`).
_HELP = ("뭘 할 수 있", "뭐 할 수 있", "무엇을 할 수 있", "뭘 할 줄", "사용법", "어떻게 사용", "어떻게 물어",
         "도움말", "help", "what can you do", "넌 뭐", "너는 뭐", "넌 누구", "너는 누구", "당신은 누구")
_HELP_TAILS = frozenset({"알려줘", "알려 줘", "좀 알려줘", "보여줘", "보여 줘", "알려주세요", "알려 주세요"})


def small_talk(text: str) -> str | None:
    """인사(`greet`)나 사용법 묻기(`help`)면 그 종류, 아니면 None. 규칙만 쓰고 글 전체가 맞을 때만 고른다.
    나머지는 해석 걸음(`chat` 조작이 있다)에 넘긴다."""
    t = " ".join(text.strip().lower().split()).rstrip("!?.~ ")
    if not t or len(t) > 25:
        return None
    if t in _GREET:
        return "greet"
    for h in _HELP:
        if t.startswith(h):
            rest = t[len(h):]
            # 띄어쓰기 없는 짧은 어미(어, 야, 나요…)나 정해진 꼬리만 받는다. "help desk 매출"은 받지 않는다
            if (len(rest) <= 4 and " " not in rest) or rest.strip() in _HELP_TAILS:
                return "help"
    return None


def guide(kind: str = "help") -> list[str]:
    """안내 글(되묻기·사용 안내는 장부의 대상이 아니다. 00). 회사나 사실에 관한 내용은 넣지 않는다."""
    lines = []
    if kind == "greet":
        lines.append("안녕하세요. 공시·IR·뉴스와 넣어 준 자료를 찾아 읽고, 근거 번호가 붙은 답을 드립니다.")
    lines += [
        "이렇게 물으면 된다:",
        "  · <회사>의 최근 분기 매출과 영업이익은 얼마인가",
        "  · <회사>의 주요 매출처는 어디이고 비중은 얼마인가",
        "  · <회사>의 차입 약정 조건을 지금 수치에 대면 여유가 얼마인가",
        "질문을 쓰면 질문 나무(아젠다)를 보이고, Enter 한 번이면 조사해 근거가 붙은 보고를 낸다.",
        "사실은 저장한 원문에서만 가져온다. 모델이 기억으로 아는 내용은 답으로 내지 않는다.",
        "/add <파일>로 내부 자료를 넣고, /help로 명령을 본다.",
    ]
    return lines


def _report_body(report: dict[str, Any]) -> list[str]:
    """화면용 본문: 첫머리(멈춤, 기준선)와 출처 정보 목록(보고 번호, 모델 별칭, 프롬프트 해시)을 빼고,
    내용이 "(없음)"뿐인 절을 뺀다.
    빠진 것은 모두 보고 파일과 `/export md`에 그대로 있다. 글은 고치지 않고 줄을 고르기만 한다."""
    from ..report import render
    lines = render.render_markdown(report).splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("## ")), len(lines))
    out: list[str] = []
    section: list[str] = []

    def flush() -> None:
        body = [line.strip() for line in section[1:] if line.strip()]
        # 근거 절은 남긴다: 불일치 상대, 산식과 입력, 추정의 전제·반증 범위가 거기에만 있다
        if section and not all(b.startswith("(") and b.endswith(")") for b in body):
            out.extend(section)

    for line in lines[start:]:
        if line.startswith("## "):
            flush()
            section = [line]
        else:
            section.append(line)
    flush()
    return out


def report_markdown(report: dict[str, Any], *, body_only: bool = False) -> str:
    """보고를 Markdown 글로(`tele export`와 같은 모양). 화면이 꾸며 보일 때 쓴다.
    `body_only`면 첫머리(멈춤 종류, 기준선, 남은 영향)를 뺀다. 화면이 그것을 `report_head`로 따로 그린다."""
    from ..report import render
    if body_only:
        return "\n".join(line + "  " if line.strip() else line for line in _report_body(report))
    # 줄 끝에 두 칸을 붙여 줄바꿈을 지킨다(Markdown은 홑 줄바꿈을 이어 붙인다). 글자는 바꾸지 않는다
    return "\n".join(line + "  " if line.strip() else line for line in render.render_markdown(report).splitlines())
