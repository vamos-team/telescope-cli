"""대화 화면(`tele`, `tele chat`): 자연어 → 해석 → 확인 → 실행, 질문 → 아젠다 → 조사 → 보고, 승인 키, 모델 오류 한 줄.

가짜 모델과 가짜 입력만 쓴다. `/명령`의 실제 실행(하위 명령 호출)은 기록용 `dispatch`로 바꿔 끼운다.
"""

from __future__ import annotations

from typing import Any

from typer.testing import CliRunner

from telescope_cli.agenda import store as agenda_store
from telescope_cli.cli import app
from telescope_cli.ledger import store as ledger_store
from telescope_cli.llm.base import LLMError
from telescope_cli.loop import permissions
from telescope_cli.ops import session
from telescope_cli.tui.repl import Chat, _slash_argv
from tests.loopenv import Brain, loop_env

Q = "A사의 매출은 어디에 적혀 있나"


class ChatBrain(Brain):
    """interpret에는 정해 둔 조작을 낸다."""

    def __init__(self, op: dict[str, Any], **kw: Any):
        super().__init__(**kw)
        self.op = op

    def _next(self) -> Any:
        if (self.schemas[-1] or {}).get("title") == "InterpretOut":
            self.titles.append("InterpretOut")
            return self.op
        return super()._next()


def _chat(env, op: dict[str, Any], inputs: list[str], llms: dict[str, Any] | None = None):
    if llms is None:
        llms = {"api-a": ChatBrain(op, alias="api-a", external=True),
                "local-a": ChatBrain(op, alias="local-a", external=False)}
    feed = iter(inputs)
    out: list[str] = []
    calls: list[list[str]] = []

    def read(prompt: str) -> str:
        out.append(prompt)
        try:
            return next(feed)
        except StopIteration:
            raise EOFError from None

    chat = Chat(env.ws, dispatch=calls.append, read=read, write=out.append, config=env.config,
                make_llm=lambda a: llms[a])
    code = chat.run()
    return code, "\n".join(out), calls


def test_question_runs_through_agenda_to_report(tmp_path):
    env = loop_env(tmp_path)
    code, text, calls = _chat(env, {"op": "ask", "text": Q}, [Q, "y", ""])
    assert code == 0
    assert f"해석: tele ask '{Q}'" in text
    root = agenda_store.load(env.ws).roots()[-1].node_id
    assert ["agenda", "show", root] in calls          # 초안을 보이고 확인을 받았다
    assert "멈춘 이유:" in text and "보고 파일: reports/rp" in text
    assert ledger_store.view(env.ws).current()        # 조사가 실제로 돌아 장부에 주장이 있다


def test_write_op_waits_for_confirm(tmp_path):
    env = loop_env(tmp_path)
    root = session.ask(env.ws, Q, config=env.config,
                       make_llm=lambda a: Brain(alias=a, external=a == "api-a"))["root"]
    op = {"op": "agenda_hold", "target": "A1"}
    _, text, calls = _chat(env, op, ["첫 질문은 보류해 줘", "n"])
    assert "해석: tele agenda hold" in text and "실행하지 않았다" in text and calls == []
    _, _, calls = _chat(env, op, ["첫 질문은 보류해 줘", "y"])
    assert calls and calls[-1][:2] == ["agenda", "hold"]
    assert root  # 아젠다가 있는 상태에서 해석했다


def test_pending_keypress(tmp_path):
    env = loop_env(tmp_path)
    a = permissions.enqueue(env.ws, {"kind": "fetch", "detail": {"connector": "local", "title": "문서 하나", "ref": "x"},
                                     "label": "public", "node_id": None})
    b = permissions.enqueue(env.ws, {"kind": "fetch", "detail": {"connector": "local", "title": "문서 둘", "ref": "y"},
                                     "label": "public", "node_id": None})
    c = permissions.enqueue(env.ws, {"kind": "fetch", "detail": {"connector": "local", "title": "문서 셋", "ref": "z"},
                                     "label": "public", "node_id": None})
    _, text, _ = _chat(env, {"op": "status"}, ["/pending", "y", "n", ""])
    st = {k: v["status"] for k, v in permissions.fold(env.ws).items()}
    assert st == {a: "approved", b: "denied", c: "pending"}
    assert "승인 대기 3건" in text and "문서 하나" in text


def test_model_problems_are_one_line(tmp_path, monkeypatch):
    env = loop_env(tmp_path)

    class Refuses(Brain):
        def complete(self, messages, schema):
            raise LLMError("transport", f"{self.alias}: HTTP 401")

    llms = {"api-a": Refuses(alias="api-a", external=True), "local-a": Refuses(alias="local-a", external=False)}
    _, text, _ = _chat(env, {"op": "status"}, ["지금 상태는"], llms)
    assert "모델 문제: 모델 api-a 인증에 실패했다(HTTP 401)" in text and "Traceback" not in text
    # 키 변수가 빈 별칭은 부르기 전에 막는다
    cfg = env.config.model_copy(deep=True)
    cfg.models["api-a"].api_key_env = "TELE_TEST_CHAT_NOKEY"
    monkeypatch.delenv("TELE_TEST_CHAT_NOKEY", raising=False)
    probs = session.model_check(env.ws, cfg)
    assert probs == ["별칭 api-a의 키 환경 변수 TELE_TEST_CHAT_NOKEY가 비었다. export TELE_TEST_CHAT_NOKEY=<키> 를 한 뒤 다시 연다"]


def test_slash_commands_map_to_subcommands():
    assert _slash_argv("mode", ["local"]) == ["switch", "local"]
    assert _slash_argv("notes", ["A사"]) == ["notes", "-e", "A사"]
    assert _slash_argv("path", ["a", "b"]) == ["notes", "path", "a", "b"]
    assert _slash_argv("notes", ["code", "e000002"]) == ["notes", "code", "e000002"]
    assert _slash_argv("notes", ["path", "e000001", "e000002"]) == ["notes", "path", "e000001", "e000002"]
    assert _slash_argv("notes", ["alias"]) == ["notes", "alias"]
    assert _slash_argv("export", ["md"]) == ["export", "--format", "md"]
    assert _slash_argv("agenda", []) == ["agenda", "show"]
    assert _slash_argv("approve", ["p000001", "--pick", "2"]) == ["approve", "p000001", "--pick", "2"]
    assert _slash_argv("run", []) is None and _slash_argv("ask", ["q"]) is None


def test_bare_tele_opens_chat(tmp_path, monkeypatch):
    env = loop_env(tmp_path)
    r = CliRunner().invoke(app, ["--workspace", str(env.ws.root)], input="/mode\n/quit\n")
    assert r.exit_code == 0, r.output
    assert "[external] w ›" in r.output and "전송 모드: external" in r.output
    # 워크스페이스 밖이고 모델이 없으면 tele init을 알려 주고 끝난다
    monkeypatch.chdir(tmp_path)
    r = CliRunner().invoke(app, ["chat"], input="")
    assert r.exit_code == 1 and "tele init --alias" in r.output


def test_question_without_root_target_asks_for_it_once(tmp_path):
    """뿌리 마디에 대상이 없으면 조사 전에 중심 대상을 한 번 묻고 `agenda edit --target`으로 적는다."""
    env = loop_env(tmp_path)
    code, text, calls = _chat(env, {"op": "ask", "text": Q}, [Q, "y", "", "가상회사"])
    assert code == 0
    root = agenda_store.load(env.ws).roots()[-1].node_id
    assert "중심 대상" in text
    assert ["agenda", "edit", root, "--target", "가상회사"] in calls
    # '-'면 묻기만 하고 고치지 않는다
    _, text, calls = _chat(env, {"op": "ask", "text": Q}, [Q, "y", "", "-"])
    assert not [c for c in calls if c[:2] == ["agenda", "edit"]]


def test_root_target_hint_reports_target(tmp_path):
    env = loop_env(tmp_path)
    root = session.ask(env.ws, Q, config=env.config,
                       make_llm=lambda a: Brain(alias=a, external=a == "api-a"))["root"]
    assert session.root_target_hint(env.ws, root)["has_target"] is False
    from telescope_cli.ops import agenda as agenda_ops
    agenda_ops.edit(env.ws, root, target="가상회사")
    assert session.root_target_hint(env.ws, root) == {"has_target": True, "candidates": []}


def test_plain_exit_words_quit_without_model(tmp_path):
    env = loop_env(tmp_path)
    for word in ("exit", "종료", "Quit"):
        llms = {"api-a": ChatBrain({"op": "status"}, alias="api-a", external=True),
                "local-a": ChatBrain({"op": "status"}, alias="local-a", external=False)}
        code, text, _ = _chat(env, {"op": "status"}, [word, "안 읽힌다"], llms=llms)
        assert code == 0
        assert "해석:" not in text
        assert not llms["api-a"].titles and not llms["local-a"].titles
