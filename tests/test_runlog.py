from __future__ import annotations

from pathlib import Path

import pytest

from telescope_cli import jsonl
from telescope_cli.config import Config
from telescope_cli.runlog import SecretLeakError, start_run
from telescope_cli.workspace import Workspace, create_workspace


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    return create_workspace(tmp_path / "w", as_of="2026-12-05", model="local-a", internal_model="local-a")


def _start(ws: Workspace, config: Config):
    return start_run(ws, root="a0001", roles={"agenda": "local-a"}, prompt_hashes={"plan": "3f9c1a"}, config=config)


def test_run_id_increments_and_first_line(ws: Workspace, config: Config) -> None:
    r1 = _start(ws, config)
    r2 = _start(ws, config)
    assert (r1.run_id, r2.run_id) == ("r-0001", "r-0002")
    first = jsonl.read(r1.path)[0]
    assert first["event"] == "run_start" and first["run_id"] == "r-0001"
    assert first["mode"] == "external" and first["as_of"] == "2026-12-05" and first["permission"] == "ask"
    assert first["limits"]["max_fetch"] == 30 and first["resumed_from"] is None


def test_stage_and_end(ws: Workspace, config: Config) -> None:
    run = _start(ws, config)
    run.stage("intake", "recall", "new_trigger")
    run.end("all_closed", {"steps": 0}, cost="0.000", seconds=1.5)
    events = [r["event"] for r in jsonl.read(run.path)]
    assert events == ["run_start", "stage", "run_end"]
    assert jsonl.read(run.path)[-1]["cost"] == "0"


def test_bad_stop_reason_and_stage(ws: Workspace, config: Config) -> None:
    run = _start(ws, config)
    with pytest.raises(ValueError):
        run.end("bored", {})
    with pytest.raises(ValueError):
        run.stage("intake", "dancing", "x")
    with pytest.raises(ValueError):
        run.event("gossip", text="x")
    with pytest.raises(ValueError):
        run.event("run_start")


def test_other_events_pass_through(ws: Workspace, config: Config) -> None:
    run = _start(ws, config)
    run.event("mode", **{"from": "external", "to": "local"})
    assert jsonl.read(run.path)[-1]["event"] == "mode"


def test_secret_in_event_refused(ws: Workspace, config: Config, fake_key: str) -> None:
    run = _start(ws, config)
    with pytest.raises(SecretLeakError) as e:
        run.event("step", messages=[{"role": "user", "content": f"Bearer {fake_key}"}])
    assert fake_key not in str(e.value)
    assert fake_key not in run.path.read_text()
    with pytest.raises(SecretLeakError):
        run.event("user_op", args={"nested": [{"deep": fake_key}]})


def test_secret_in_start_refused(ws: Workspace, config: Config, fake_key: str) -> None:
    with pytest.raises(SecretLeakError):
        start_run(ws, root=None, roles={}, prompt_hashes={"x": fake_key}, config=config)
