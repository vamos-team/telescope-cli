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
    code, text, calls = _chat(env, {"op": "ask", "text": Q}, [Q, ""])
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
    from telescope_cli.config import save_config
    env = loop_env(tmp_path)
    save_config(env.config)
    r = CliRunner().invoke(app, ["--workspace", str(env.ws.root)], input="/mode\n/quit\n")
    assert r.exit_code == 0, r.output
    assert "[external] w ›" in r.output and "전송 모드: external" in r.output
    # 모델이 없고 처음 설정을 끝내지 않으면(EOF) 아무것도 적지 않고 끝난다
    save_config(type(env.config)())
    monkeypatch.chdir(tmp_path)
    r = CliRunner().invoke(app, ["chat"], input="")
    assert r.exit_code == 1 and "처음 설정" in r.output and "설정을 끝내지 않았다" in r.output


def test_question_without_root_target_asks_for_it_once(tmp_path):
    """뿌리 마디에 대상이 없으면 조사 전에 중심 대상을 한 번 묻고 `agenda edit --target`으로 적는다."""
    env = loop_env(tmp_path)
    code, text, calls = _chat(env, {"op": "ask", "text": Q}, [Q, "가상회사"])
    assert code == 0
    root = agenda_store.load(env.ws).roots()[-1].node_id
    assert "중심 대상" in text
    assert ["agenda", "edit", root, "--target", "가상회사"] in calls
    # '-'면 묻기만 하고 고치지 않는다
    _, text, calls = _chat(env, {"op": "ask", "text": Q}, [Q, "-"])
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


# ---------------------------------------------------------------- 처음 쓰기(LLM CLI처럼 바로 뜬다)


def _feed(inputs: list[str]):
    it = iter(inputs)
    out: list[str] = []

    def read(prompt: str) -> str:
        out.append(prompt)
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None
    return read, out


def test_first_run_onboarding_writes_config_without_key(tmp_path, monkeypatch, config_path):
    """모델이 없으면 화면 안에서 묻고 설정을 적는다. 키 값은 받지 않고 이름만 적는다. 워크스페이스는 기본 자리에 만든다."""
    from telescope_cli.config import load_config
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("TELE_LLM_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    # 1(API), 주소·모델 기본값, 키 변수 칸에 키처럼 보이는 글 → 거부 → 이름, 네이버 n, DART 기본값, 그다음 끝
    read, out = _feed(["1", "", "", "sk-FAKE-not-a-name", "TELE_LLM_KEY", "n", "", "exit"])
    chat = Chat(None, dispatch=lambda argv: None, read=read, write=out.append)
    assert chat.run() == 0
    text = "\n".join(out)
    raw = config_path.read_text(encoding="utf-8")
    assert "sk-FAKE" not in raw and "sk-FAKE" not in text
    cfg = load_config()
    assert cfg.models["main"].api_key_env == "TELE_LLM_KEY" and cfg.models["main"].external
    assert cfg.models["main"].base_url == session.DEFAULT_API_URL
    assert cfg.connectors["dart"]["api_key_env"] == "TELE_DART_KEY"
    assert "export TELE_LLM_KEY=<키>" in text                      # 비었으면 무엇을 export할지 알려 주고 이어 간다
    home = tmp_path / "data" / "telescope-cli" / "default"
    assert (home / "tele.toml").exists() and str(home) in text     # 기본 워크스페이스를 묻지 않고 만들었다
    s = session.open_workspace(home).settings
    assert (s.mode, s.permission, s.model) == ("external", "collect", "main")


def test_default_workspace_is_reused(tmp_path, monkeypatch, config):
    from telescope_cli.config import save_config
    save_config(config)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    a = session.default_workspace()
    b = session.default_workspace()
    assert a["created"] and not b["created"] and a["workspace"] == b["workspace"]
    ws = session.open_workspace(a["workspace"])
    assert ws.settings.model == "api-a" and ws.settings.internal_model == "local-a"


def test_greeting_gets_guide_without_model_or_ledger(tmp_path):
    env = loop_env(tmp_path)
    llms = {"api-a": ChatBrain({"op": "status"}, alias="api-a", external=True),
            "local-a": ChatBrain({"op": "status"}, alias="local-a", external=False)}
    before = env.ws.claims_file.read_text() if env.ws.claims_file.exists() else ""
    code, text, calls = _chat(env, {"op": "status"}, ["안녕", "뭘 할 수 있어?"], llms=llms)
    assert code == 0 and "안내:" in text and "근거" in text
    assert not llms["api-a"].titles and not llms["local-a"].titles and calls == []
    assert (env.ws.claims_file.read_text() if env.ws.claims_file.exists() else "") == before
    assert not agenda_store.load(env.ws).roots()
    # 모델이 chat으로 고른 글도 안내만 낸다
    _, text, calls = _chat(env, {"op": "chat"}, ["이건 어떻게 쓰는 거지"])
    assert "안내:" in text and calls == [] and not agenda_store.load(env.ws).roots()


def test_company_question_starts_research_with_one_confirm(tmp_path):
    env = loop_env(tmp_path)
    code, text, calls = _chat(env, {"op": "ask", "text": Q}, [Q, ""])
    assert code == 0
    assert "[Y/n]" not in text and "[y/N]" not in text            # 따로 묻는 확인 없이 초안 → Enter 한 번
    assert "멈춘 이유:" in text and ledger_store.view(env.ws).current()


def test_key_shape_hint_never_prints_key(monkeypatch):
    monkeypatch.setenv("TELE_TEST_SHAPE", "sk-FAKE-abc$")
    hint = session.key_shape_hint("TELE_TEST_SHAPE")
    assert hint and "'$'" in hint and "sk-FAKE" not in hint and "길이 12" in hint
    monkeypatch.setenv("TELE_TEST_SHAPE", "sk-FAKE-abc")
    assert session.key_shape_hint("TELE_TEST_SHAPE") is None


def test_small_talk_matches_whole_text_only():
    for t in ["안녕", "안녕하세요!", "감사합니다", "hi"]:
        assert session.small_talk(t) == "greet", t
    for t in ["뭘 할 수 있어?", "사용법 알려줘", "넌 누구야", "도움말"]:
        assert session.small_talk(t) == "help", t
    # 앞머리만 인사·사용법과 같은 질문은 해석 걸음으로 간다
    for t in ["감사보고서 의견은?", "감사의견은 무엇인가", "감사인은 누구인가", "하이가나 매출은?",
              "R&D 예산은 어떻게 써야 하나", "help desk 매출"]:
        assert session.small_talk(t) is None, t


# ---------------------------------------------------------------- 터미널 화면(시작 상자, / 목록, 나무, 승인 상자, 보고 머리)


def test_slash_alone_shows_palette_and_completion():
    from telescope_cli.tui.repl import PALETTE, complete_slash
    assert ("/agenda", "질문 나무 보기 · 고치기") in PALETTE
    assert complete_slash("/ag", "/ag") == ["/agenda"]
    assert complete_slash("/re", "/re") == ["/reject", "/report"]
    assert complete_slash("x", "/agenda x") == []           # 인자 자리는 완성하지 않는다
    assert complete_slash("ab", "ab") == []


def test_palette_line_needs_no_model(tmp_path):
    env = loop_env(tmp_path)
    llms = {"api-a": ChatBrain({"op": "status"}, alias="api-a", external=True),
            "local-a": ChatBrain({"op": "status"}, alias="local-a", external=False)}
    code, text, calls = _chat(env, {"op": "status"}, ["/"], llms)
    assert code == 0 and "/pending" in text and calls == [] and not llms["api-a"].titles
    assert "지난 조사 아직 없다" in text and "문서 3 · 주장 0" in text


def test_tree_lines_draw_branches():
    from telescope_cli.tui.repl import tree_lines
    nodes = [{"node_id": "a0001", "parent": None}, {"node_id": "a0002", "parent": "a0001"},
             {"node_id": "a0004", "parent": "a0002"}, {"node_id": "a0003", "parent": "a0001"}]
    got = [(p, n["node_id"]) for p, n in tree_lines(nodes)]
    assert got == [("", "a0001"), ("├─ ", "a0002"), ("│  └─ ", "a0004"), ("└─ ", "a0003")]


def test_draft_keys_drop_and_add(tmp_path):
    env = loop_env(tmp_path)
    code, text, calls = _chat(env, {"op": "ask", "text": Q}, [Q, "d a0002", "d", "H A0004", "+계약 상대방은 누구인가", "+", "n"])
    root = agenda_store.load(env.ws).roots()[-1].node_id
    assert ["agenda", "drop", "a0002"] in calls
    assert ["agenda", "add", "계약 상대방은 누구인가", "--kind", "value", "--parent", root] in calls
    assert ["agenda", "hold", "a0004"] in calls
    assert not [c for c in calls if c[:2] == ["agenda", "edit"]]        # 키는 대상 이름으로 읽지 않는다
    assert "d 뒤에 마디 번호를 쓴다" in text and "+ 뒤에 더할 질문을 쓴다" in text and "아젠다를 남겨 두었다" in text
    # 마디 번호가 아니면 키가 아니다: "D 램"은 중심 대상 이름으로 받는다
    _, _, calls = _chat(env, {"op": "ask", "text": Q}, [Q, "D 램"])
    root2 = agenda_store.load(env.ws).roots()[-1].node_id
    assert ["agenda", "edit", root2, "--target", "D 램"] in calls


def test_step_icon():
    from telescope_cli.tui.repl import step_icon
    assert step_icon("a0004 read: 주장 +1, 탈락 0")[0] == "✓"
    assert step_icon("a0004 find_source: 주장 +0, 탈락 0 | 실패: HTTP 500")[0] == "✗"
    assert step_icon("1단계 끝: 신호 있는 가지 1/2")[0] == "·"


def test_pending_a_key_approves_same_kind_but_not_internal(tmp_path):
    env = loop_env(tmp_path)
    q1 = permissions.enqueue(env.ws, {"kind": "external_query", "detail": {"query": "web: 가 / 나"},
                                      "label": "public", "node_id": None})
    q2 = permissions.enqueue(env.ws, {"kind": "external_query", "detail": {"query": "web: 다"},
                                      "label": "internal", "node_id": None})
    q3 = permissions.enqueue(env.ws, {"kind": "external_query", "detail": {"query": "web: 라"},
                                      "label": "public", "node_id": None})
    f1 = permissions.enqueue(env.ws, {"kind": "fetch", "detail": {"connector": "local", "title": "문서", "ref": "x"},
                                      "label": "public", "node_id": None})
    _, text, _ = _chat(env, {"op": "status"}, ["/pending", "a", "", ""])
    st = {k: v["status"] for k, v in permissions.fold(env.ws).items()}
    # a는 같은 종류(검색어)의 public만 한꺼번에. internal 검색어와 다른 종류(받기)는 따로 묻는다
    assert st == {q1: "approved", q2: "pending", q3: "approved", f1: "pending"}
    assert "a=남은 같은 종류 모두 승인" in text


def test_report_head_and_screen_body(tmp_path):
    env = loop_env(tmp_path)
    mk = lambda a: Brain(alias=a, external=a == "api-a")
    session.ask(env.ws, Q, yes=True, config=env.config, make_llm=mk)
    rep = session.report(env.ws, config=env.config, make_llm=mk)
    head = session.report_head(rep)
    assert head["title"].startswith("멈춤: ") and head["stop_kind"] in ("answered", "frontier", "budget")
    assert any("남은 영향" in line for line in head["lines"])
    body = session.report_markdown(rep, body_only=True)
    full = session.report_markdown(rep)
    assert body.startswith("## 아젠다와 문장") and "# 멈춤" not in body and "## 근거" in body
    assert "프롬프트 해시" in full and "프롬프트 해시" not in body and "(경계 없음)" in full and "(경계 없음)" not in body
    assert "c000001" in body                                   # 문장과 인용 줄은 남는다
    last = session.last_run(env.ws)
    assert last and last["stop_kind"] == head["stop_kind"] and last["stop_kind_ko"]
    assert last["unanswered"] == head["counts"]["unanswered"]        # 보고와 같은 규칙
