"""세션 조작: init, new, status, switch, ask, run, stop, pending, approve, deny, level, report.

함수는 출력하지 않고 결과를 dict로 돌려준다. 출력은 cli가 한다.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from pathlib import Path
from typing import Any

from .. import jsonl
from ..config import Config, ConfigError, ModelAlias, config_path, load_config, parse_config, save_config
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
        rid = rids[-1]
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
    from .. import runlog
    _, call = _plan_op(ws, op, config, make_llm)
    result = call()
    rids = runlog.run_ids(ws)
    if rids:
        runlog.open_run(ws, rids[-1], config).user_op(op["op"], {k: v for k, v in op.items() if k != "read"},
                                                      interpreted_from=text)
    return result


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
    counts = {**(report.get("counts") or {}), "sentences_stale": dropped}
    return {**report, "sentences": keep, "evidence": ev, "counts": counts}, dropped


def export(ws: Workspace, format: str = "md", public_only: bool = False, report_id: str | None = None,
           out: Path | str | None = None, *, config: Config | None = None) -> dict[str, Any]:
    """보고를 내보낸다. `synthesize`를 돌리지 않는다. `reports/<id>.json`은 덮어쓰지 않는다.

    `md`는 기본으로 `reports/<id>.md`에 쓴다. `json`과 `--public-only` 결과는 `out`이 없으면 글로만 돌려준다
    (cli가 표준 출력으로 낸다).
    """
    import json
    from ..report import render
    if format not in ("md", "json"):
        raise ValueError(f"--format은 md 또는 json이다: {format!r}")
    rep = load_report(ws, report_id)
    if rep is None:
        raise ValueError("내보낼 보고가 없다. tele report를 먼저 한다")
    rep, stale = recheck(ws, rep)
    removed = None
    if format == "md":
        text = render.render_markdown(rep, public_only=public_only)
    else:
        if public_only:
            rep, removed = render.public_filter(rep)
            rep = {**rep, "public_only_removed": removed}
        text = json.dumps(rep, ensure_ascii=False, indent=2) + "\n"
    path = None
    if out is not None:
        path = Path(out)
    elif format == "md" and not public_only:
        path = ws.reports_dir / f"{rep['report_id']}.md"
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
