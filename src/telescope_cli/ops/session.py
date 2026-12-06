"""세션 조작: init, new, status. (switch는 T07에서 더한다.)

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
    """사용자 설정에 모델 별칭 하나를 더한다. 파일이 없으면 만든다. 키는 묻지 않는다."""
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


def status(ws: Workspace) -> dict[str, Any]:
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
    }
