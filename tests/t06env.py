"""T06 테스트의 공통 준비: 지어낸 공시 하나, 표지 문자열을 심은 내부 자료 하나, 기준 시점 이후 문서 하나.

역할의 별칭은 외부 전송(api-a)이고 internal_model은 local-a(없앨 수 있다)다. 프롬프트는 레포의 `prompts/default`다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telescope_cli import jsonl
from telescope_cli.agenda import store as agenda_store
from telescope_cli.config import Config, parse_config
from telescope_cli.notes import resolve
from telescope_cli.notes import store as notes_store
from telescope_cli.ops import material
from telescope_cli.steps.base import StepCtx
from telescope_cli.workspace import Workspace, create_workspace
from tests.fakes import CapturingAdapter

FIX = Path(__file__).parent / "fixtures" / "actions"
#: 내부 자료의 본문, 제목, 수치, 내부 자료에만 나오는 이름, 파일 이름, internal 별칭에 심은 표지.
CANARIES = ["ZQXCANARYTITLE", "ZQXCANARYSECTION", "ZQXCANARYBODY", "ZQXCANARYNAME", "987,654,321",
            "zqxcanaryfile", "ZQXALIAS"]


def t06_config() -> Config:
    return parse_config({"models": {
        "local-a": {"adapter": "openai", "base_url": "http://localhost:8000/v1", "model": "m",
                    "max_input_tokens": 16000},
        "api-a": {"adapter": "openai", "base_url": "https://api.example.invalid/v1", "model": "big",
                  "external": True, "max_input_tokens": 16000},
    }})


@dataclass
class Env:
    ws: Workspace
    config: Config
    pub_doc: str
    int_doc: str
    later_doc: str
    ent_a: str          # public 개체(internal 별칭 ZQXALIAS를 가진다)
    ent_x: str          # internal 개체(내부 자료에만 나오는 이름)


def make_env(tmp_path: Path, *, internal_model: str | None = "local-a", name: str = "w") -> Env:
    cfg = t06_config()
    ws = create_workspace(tmp_path / name, as_of="2026-12-05", model="api-a", internal_model=internal_model, config=cfg)
    pub = material.add(ws, FIX / "disclosure.xml", date="2026-11-14", label="public", entity="A사", fmt="xml_dart")
    intd = material.add(ws, FIX / "zqxcanaryfile_internal.xml", date="2026-11-20", label="internal")
    later = material.add(ws, FIX / "later.xml", date="2026-12-20", label="public")
    ent_a = pub["entity_id"]
    notes_store.set_alias(ws, "ZQXALIAS", ent_a, "internal")
    ent_x = resolve.ensure(ws, "ZQXCANARYNAME", "company", None, "internal")
    return Env(ws, cfg, pub["docs"][0]["doc_id"], intd["docs"][0]["doc_id"], later["docs"][0]["doc_id"], ent_a, ent_x)


def node(env: Env, question: str, *, parent: str | None = None, label: str = "public", kind: str = "locate",
         target: dict[str, Any] | None = None):
    trigger = {"type": "question", "text": question, "doc_id": None} if parent is None else None
    return agenda_store.add_node(env.ws, parent=parent, kind=kind, question=question, target=target or {},
                                 origin="user", label=label, approved=True, trigger=trigger)


def step_ctx(env: Env, llms: dict[str, Any], mode: str = "external", **kw: Any) -> StepCtx:
    return StepCtx(ws=env.ws, config=env.config, settings=env.ws.settings, mode=mode, run_id="r-0001",
                   step_id="r-0001:0001", make_llm=lambda alias: llms[alias], **kw)


def adapters(ext_reply: Any, int_reply: Any = None) -> tuple[CapturingAdapter, CapturingAdapter, dict[str, Any]]:
    ext = CapturingAdapter(True, ext_reply, alias="api-a")
    loc = CapturingAdapter(False, int_reply if int_reply is not None else ext_reply, alias="local-a")
    return ext, loc, {"api-a": ext, "local-a": loc}


def snapshot(ws: Workspace) -> dict[str, bytes]:
    """워크스페이스의 모든 파일 내용(걸음과 행동이 파일을 쓰지 않는지 볼 때)."""
    return {str(p.relative_to(ws.root)): p.read_bytes() for p in sorted(ws.root.rglob("*")) if p.is_file()}


def log_search(env: Env, node_id: str, results: list[str], *, purpose: str = "find", query: str = "매출",
               query_label: str = "public") -> str:
    """시험 준비용 탐색 기록 한 줄(registry.log_call로 쓴다)."""
    from telescope_cli.actions import registry
    from telescope_cli.search import catalog
    return registry.log_call(env.ws, {
        "action": "search", "purpose": purpose, "signature": "00000000", "args": {"queries": [query], "purpose": purpose},
        "hits": [{"query": query, "count": len(results)}], "results": results, "read": None, "follow": None,
        "external": False, "query_label": query_label, "approved": "n/a", "corpus_rev": catalog.corpus_rev(env.ws),
        "ok": True, "error": None, "seconds": 0.0, "node_id": node_id, "run_id": "r-0001", "step_id": None})


__all__ = ["CANARIES", "Env", "FIX", "adapters", "jsonl", "log_search", "make_env", "node", "snapshot", "step_ctx",
           "t06_config"]


def set_limit(ws: Workspace, **kw: Any) -> None:
    """tele.toml의 [limits]를 고친다(시험용)."""
    s = ws.settings
    ws.save_settings(s.model_copy(update={"limits": s.limits.model_copy(update=kw)}))


def add_fact(env: Env, node_id: str, loc: str, subject: str | None = None, nature: str = "actual") -> str:
    """손으로 사실 하나(시험 준비용)."""
    from telescope_cli.ledger import store as ledger_store
    from telescope_cli.ledger.schema import Ctx
    res = ledger_store.append(env.ws, {"kind": "fact", "subject": subject, "loc": loc, "speaker": "party",
                                       "nature": nature}, Ctx(node_id=node_id))
    assert getattr(res, "claim_id", None), res
    return res.claim_id


def internal_tree(env: Env):
    """internal 뿌리(표지 질문 글) 아래 public 자식. 뿌리에 internal 사실이, 자식의 대상은 A사."""
    root = node(env, "ZQXROOTQ 내부 검토 질문", label="internal")
    child = node(env, "A사의 매출은 얼마인가", parent=root.node_id, target={"entities": [env.ent_a]})
    add_fact(env, root.node_id, f"{env.int_doc}#s0002.u001", subject=env.ent_x)
    return root, child


CANARIES.append("ZQXROOTQ")
