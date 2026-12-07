"""T07 테스트의 공통 준비: 묶음 글을 보고 답하는 가짜 모델(`Brain`)과 워크스페이스.

자료는 `tests/fixtures/actions`의 지어낸 공시와 표지 문자열을 심은 내부 자료를 쓴다(t06env). 네트워크와 실제
모델은 쓰지 않는다.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from telescope_cli.loop.machine import LoopIO
from tests.fakes import FakeLLM
from tests.t06env import CANARIES, Env, make_env, set_limit

_OPT = re.compile(r"^\[(O\d+)\] (\w+)", re.M)
_UNIT = re.compile(r"^\[(L\d+)\] (.*)$", re.M)
_CLAIM = re.compile(r"\[(C\d+)\]")


class Brain(FakeLLM):
    """스키마 제목으로 걸음을 알아보고 정해 둔 방침대로 답한다.

    - plan: 하위 질문 `children`(기본 하나)
    - choose: `prefer` 순서로 선택지를 고른다(검색어 빈칸은 `queries`로 채운다)
    - extract: `pick_word`가 든 첫 문장
    - synthesize: 받은 주장 번호 하나로 `{C1.value}` 없이 `{E?}` 없는 문장 하나
    """

    def __init__(self, *, alias: str, external: bool, children: list[dict[str, Any]] | None = None,
                 prefer: tuple[str, ...] = ("read", "search", "propose_close"), queries: list[str] | None = None,
                 pick_word: str = "매출", synth: bool = True, fail: set[str] | None = None):
        super().__init__([], alias=alias, external=external)
        self.children = children if children is not None else [{"kind": "locate", "question": "A사의 매출 위치는 어디인가"}]
        self.prefer = prefer
        self.queries = queries or ["매출", "매출액"]
        self.pick_word = pick_word
        self.synth = synth
        self.fail = fail or set()
        self.titles: list[str] = []
        self.rel_type = "supplies"

    @property
    def text(self) -> str:
        return "\n".join(m["content"] for call in self.received for m in call)

    def _next(self) -> Any:
        title = (self.schemas[-1] or {}).get("title", "")
        self.titles.append(title)
        user = self.received[-1][-1]["content"]
        if title in self.fail:
            return "not json"
        if title == "PlanOut":
            return {"children": self.children}
        if title == "ChooseOut":
            opts = _OPT.findall(user)
            for want in self.prefer:
                for h, act in opts:
                    if act == want:
                        out: dict[str, Any] = {"option": h, "reason": "r"}
                        if act == "search":
                            out["queries"] = self.queries
                        if act == "propose_close":
                            out["kind"] = "answered"
                        return out
            return {"option": opts[0][0], "reason": "r"} if opts else {"option": "O1", "reason": "r"}
        if title == "ExtractOut":
            for h, line in _UNIT.findall(user):
                if self.pick_word in line:
                    return {"picks": [{"units": [h], "speaker": "party", "nature": "actual"}]}
            return {"picks": [], "none": True}
        if title == "RelateOut":
            es = re.findall(r"\[(E\d+)\]", user)
            if len(es) < 2:
                return {"type": "none"}
            return {"type": self.rel_type, "src": es[0], "dst": es[1], "attrs": []}
        if title == "ResolveOut":
            es = re.findall(r"\[(E\d+)\]", user)
            return {"pick": es[0] if es else "new", "type": "company"}
        if title == "SynthOut":
            cs = _CLAIM.findall(user)
            if not self.synth or not cs:
                return {"sentences": []}
            return {"sentences": [{"text": f"{{{cs[0]}.quote}}", "claims": [cs[0]], "tag": "fact"}]}
        return {}


def brains(**kw: Any) -> tuple[Brain, Brain, dict[str, Any]]:
    ext = Brain(alias="api-a", external=True, **kw)
    loc = Brain(alias="local-a", external=False, **kw)
    return ext, loc, {"api-a": ext, "local-a": loc}


def io_for(env: Env, llms: dict[str, Any], lines: list[str] | None = None) -> LoopIO:
    return LoopIO(config=env.config, make_llm=lambda a: llms[a],
                  echo=(lines.append if lines is not None else None))


def loop_env(tmp_path: Path, **kw: Any) -> Env:
    env = make_env(tmp_path, **kw)
    set_limit(env.ws, max_model_calls=80, node_steps=6, idle_node=3, idle_run=8)
    return env


__all__ = ["Brain", "CANARIES", "brains", "io_for", "loop_env"]
