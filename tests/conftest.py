from __future__ import annotations

from pathlib import Path

import pytest

from telescope_cli.config import Config, parse_config

FAKE_KEY = "sk-test-FAKE-0123456789abcdef"
KEY_ENV = "TELE_TEST_FAKE_KEY"


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """테스트마다 사용자 설정을 임시 경로로 돌린다. 실제 ~/.config는 건드리지 않는다."""
    path = tmp_path / "cfg" / "config.toml"
    monkeypatch.setenv("TELE_CONFIG", str(path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))   # 기본 워크스페이스도 임시 경로로
    return path


@pytest.fixture(autouse=True)
def _no_keychain(monkeypatch: pytest.MonkeyPatch) -> None:
    """테스트는 실제 키체인에 닿지 않는다. 기억한 조회 결과도 테스트마다 비운다."""
    from telescope_cli import keystore
    monkeypatch.setenv("TELE_NO_KEYCHAIN", "1")
    monkeypatch.setenv("TELE_NO_AUTOCONNECT", "1")      # 테스트는 이 컴퓨터의 Claude Code를 찾아 잇지 않는다
    keystore.clear_cache()


@pytest.fixture
def config_path(_isolated_config: Path) -> Path:
    return _isolated_config


@pytest.fixture
def fake_key(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    return FAKE_KEY


@pytest.fixture
def config() -> Config:
    return parse_config(
        {
            "models": {
                "local-a": {"adapter": "openai", "base_url": "http://localhost:8000/v1", "model": "m"},
                "api-a": {
                    "adapter": "openai", "base_url": "https://api.example.invalid/v1", "model": "big",
                    "external": True, "api_key_env": KEY_ENV,
                },
            },
            "connectors": {"dart": {"api_key_env": "TELE_TEST_DART_KEY"}},
        }
    )


FIXTURES = Path(__file__).parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture
def ws(tmp_path: Path):
    from telescope_cli.workspace import create_workspace
    return create_workspace(tmp_path / "w", as_of="2026-12-05", model="local-a", internal_model="local-a")


@pytest.fixture
def ingest_fixture(ws):
    """지어낸 자료 하나를 적재하고 IngestResult를 돌려준다."""
    from telescope_cli.ingest import store

    def _ingest(name: str, *, fmt: str = "xml_generic", date: str = "2026-11-28", label: str = "public", **kw):
        return store.ingest(ws, fixture_bytes(name), connector="local", fmt=fmt, ext="xml", title=name,
                            label=label, published_date=date, ref=name, **kw)

    return _ingest


# ---- 장부 테스트의 도움 ----


@pytest.fixture
def basic_doc(ingest_fixture) -> str:
    return ingest_fixture("generic_basic.xml").doc_id


@pytest.fixture
def table_doc(ingest_fixture) -> str:
    return ingest_fixture("generic_table.xml").doc_id


@pytest.fixture
def counter_call(ws):
    """반증 탐색 호출 기록 한 줄을 쓰고 번호를 돌려준다(도구 호출 기록은 T06이 쓴다. 테스트만 직접 쓴다)."""
    from telescope_cli import jsonl

    def _make(purpose: str = "counter", query_label: str = "public") -> str:
        n = len(jsonl.read(ws.calls_file)) + 1
        call_id = f"k{n:06d}"
        jsonl.append(ws.calls_file, {"call_id": call_id, "action": "search", "purpose": purpose,
                                      "query_label": query_label, "ok": True})
        return call_id

    return _make


@pytest.fixture
def step_ctx(ws):
    """실행 기록에 걸음 한 줄을 쓰고 그 걸음의 Ctx를 돌려준다."""
    from telescope_cli import jsonl
    from telescope_cli.ledger.schema import Ctx

    def _make(label: str, n: int = 1, node_id: str | None = None) -> Ctx:
        run_id, step_id = "r-0001", f"r-0001:{n:04d}"
        jsonl.append(ws.run_file(run_id), {"event": "step", "step_id": step_id, "type": "estimate", "label": label})
        return Ctx(node_id=node_id, run_id=run_id, step_id=step_id, model="local-a", prompt_hash="3f9c1a",
                   bundle_label=label)

    return _make


@pytest.fixture
def raw_claim(ws):
    """확인 길이 아직 없는 종류(대응, 계산, 부재)의 줄을 `claims.jsonl`에 직접 쓴다(T04 테스트의 준비용).

    모양은 02의 저장 모양을 지킨다. 장부를 일부러 고치는 것이 아니라 T09·T10이 쓸 줄을 미리 흉내 낸다.
    """
    from telescope_cli import jsonl

    def _make(kind: str, *, node_id=None, subject=None, period=None, deps=(), **fields):
        n = len(jsonl.read(ws.claims_file)) + 1
        rec = {"claim_id": f"c{n:06d}", "kind": kind, "node_id": node_id, "subject": subject, "item": None,
               "period": period, "published_date": "2026-11-28", "label": "public", "assumed": False,
               "deps": list(deps), "supersedes": None, "call_id": None, "run_id": None, "step_id": None,
               "model": None, "prompt_hash": None}
        if kind == "match":
            rec.update(left=deps[0], right=deps[1], decision="confirmed", rejected_candidates=[],
                       criteria=[{"name": "amount", "result": "match", "detail": ""}])
        elif kind == "calc":
            rec.update(expr="a", inputs={"a": deps[0]} if deps else {}, test=None, aligned=True,
                       result={"value": "1", "unit": "원", "scale": "1", "currency": "KRW", "basis": None,
                               "period": period})
        elif kind == "absence":
            rec.update(type="not_found", calls=[], structural_basis=None, scope_text="범위", corpus_rev="1-00000000")
        rec.update(fields)
        jsonl.append(ws.claims_file, rec)
        return rec["claim_id"]

    return _make


# ---- 모델과 관문 테스트의 도움 ----

PROMPTS = FIXTURES / "prompts"


@pytest.fixture
def gate_config() -> Config:
    """내부 별칭 둘(local-a, local-b), 외부 전송 별칭 하나(api-a), 외부 전송인 내부 후보(api-b)."""
    return parse_config({"models": {
        "local-a": {"adapter": "openai", "base_url": "http://localhost:8000/v1", "model": "m", "prompts": "t",
                    "max_input_tokens": 8000},
        "local-b": {"adapter": "openai", "base_url": "http://localhost:8001/v1", "model": "m", "prompts": "t"},
        "api-a": {"adapter": "openai", "base_url": "https://api.example.invalid/v1", "model": "big",
                  "external": True, "prompts": "t"},
        "api-b": {"adapter": "openai", "base_url": "https://api2.example.invalid/v1", "model": "big",
                  "external": True, "prompts": "t"},
    }})


def make_settings(**kw):
    from telescope_cli.workspace import parse_settings
    data = {"as_of": "2026-12-05", "allow_external": True, "mode": "external", "model": "api-a",
            "internal_model": "local-a", "roles": {}}
    data.update(kw)
    return parse_settings(data, source="시험 설정")


@pytest.fixture
def gate_ws(tmp_path: Path, gate_config):
    """역할의 별칭이 외부 전송(api-a)이고 internal_model이 local-a인 워크스페이스."""
    from telescope_cli.workspace import create_workspace
    return create_workspace(tmp_path / "g", as_of="2026-12-05", model="api-a", internal_model="local-a",
                            config=gate_config)
