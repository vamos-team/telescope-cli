"""줄 단위 대화 화면(`tele`, `tele chat`). 03의 U18(2026-12-07 사용자가 정했다: 대화형 화면을 둔다).

- 처음 쓰면(등록된 모델이 없으면) 화면 안에서 모델 하나와 키 변수 이름을 묻고 설정을 적는다(키 값은 묻지 않는다).
  워크스페이스 밖에서 열면 묻지 않고 기본 워크스페이스(`ops.session.default_workspace_path`)를 연다.
- 인사나 사용법을 묻는 글은 안내로 답한다(장부와 아젠다에 닿지 않는다). 사실을 묻는 질문은 조사로만 답한다.
- 터미널이면 rich로 꾸민다(머리 패널, 도는 표시, 보고 Markdown). 터미널이 아니면 글 줄만 낸다.

- 그냥 쓴 글은 자연어다. `interpret` 걸음(`ops.session.say`)으로 해석해 같은 일을 하는 `tele` 명령 한 줄을 보이고,
  장부나 아젠다에 쓰는 조작은 확인(y/N)받은 뒤에만 실행한다. 새 질문이면 아젠다 초안을 보이고 확정이나 고치기를
  받은 뒤 조사하고, 걸음마다의 진행 줄과 보고를 낸다. 조사 뒤에는 승인 대기를 하나씩 보이고 키 하나로 승인한다.
- `/`로 시작하는 줄은 명령이다. 하위 명령과 일대일이고(`dispatch`가 같은 `tele` 하위 명령을 부른다),
  조사를 도는 `/ask`, `/run`, `/report`, `/pending`만 이 모듈이 `ops.session`을 직접 부른다.
- 로직을 두지 않는다. 장부, 아젠다, 승인, 모델 호출은 모두 `ops` 함수가 한다.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
from pathlib import Path
from typing import Any, Callable

from ..ops import session

Workspace = Any   # ops.session.open_workspace가 돌려주는 워크스페이스. tui는 ops만 불러온다

Dispatch = Callable[[list[str]], Any]

STOP_KO = {
    "all_closed": "모든 질문을 다뤘다",
    "limit_calls": "모델 호출 한도에 닿았다",
    "limit_fetch": "수집 한도에 닿았다",
    "limit_cost": "비용 한도에 닿았다",
    "no_new_claims": "새 근거가 더 나오지 않았다",
    "waiting_user": "승인이나 답을 기다린다",
    "user_stop": "사용자가 멈췄다",
}

KIND_KO = {"fetch": "자료 받기", "external_query": "외부로 나갈 검색어", "branch": "가지 추가",
           "question": "질문", "code": "식별자 고르기"}

YES = {"y", "yes", "예", "네", "ㅇ", "ㅛ"}

#: (명령, 설명). `/help`가 보인다. 대응하는 하위 명령은 `_SLASH`에 있다.
HELP: tuple[tuple[str, str], ...] = (
    ("(그냥 쓴 글)", "자연어. 질문이면 조사를 열고, 조작이면 해석한 명령을 보인 뒤 실행한다"),
    ("/ask <질문>", "해석 없이 바로 질문으로 조사를 연다"),
    ("/run [--revisit] [--node A] [--steps N]", "멈춘 조사를 이어 간다"),
    ("/status", "현재 모드, 단계, 한도 사용량"),
    ("/report", "현재 상태로 보고를 만든다"),
    ("/agenda [show|add|edit|hold|drop|reopen|move …]", "아젠다(질문 나무)를 보고 고친다"),
    ("/pending", "승인 대기를 하나씩 보이고 키 하나로 승인·거절한다"),
    ("/approve <요청|--all> [--pick n]", "승인한다"),
    ("/deny <요청>", "거절한다"),
    ("/claim <주장> [--tree]", "주장의 인용, 산식, 기댄 사슬"),
    ("/notes [이름]", "관계 노트(이름을 주면 그 개체의 이웃)"),
    ("/path <a> <b>", "두 개체 사이의 경로와 근거"),
    ("/bound [show|entity|base|set|off|whatif …]", "중요성 기준선"),
    ("/add <파일> --date YYYY-MM-DD --label public|internal", "자료를 넣는다"),
    ("/fetch <주소|출처의 식별자>", "자료를 받는다"),
    ("/new <폴더>", "새 워크스페이스를 만들어 옮긴다(기준 시점 오늘, external, collect)"),
    ("/open <폴더>", "다른 워크스페이스로 옮긴다"),
    ("/mode [external|local]", "전송 모드를 보이거나 바꾼다"),
    ("/level [ask|collect|auto]", "권한 수준을 보이거나 바꾼다"),
    ("/export [md|json]", "마지막 보고를 파일로 내보낸다"),
    ("/search, /docs, /show, /premise, /set …", "그 밖의 tele 하위 명령도 /이름 으로 그대로 쓴다"),
    ("/help", "이 목록"),
    ("/quit", "끝낸다(Ctrl-D도 같다)"),
)


EXIT_WORDS = frozenset({"exit", "quit", "q", ":q", "bye", "종료", "끝", "나가기"})
"""슬래시 없이 쳐도 대화 화면을 끝내는 낱말. 모델에 보내지 않는다."""


def _plain_query(d: dict[str, Any]) -> str:
    """승인 대기의 나갈 검색어를 사람이 읽는 글로. JSON 원문(예전 줄)이면 연결 장치와 검색어를 꺼내 보인다."""
    q = d.get("query")
    if isinstance(q, str) and q.lstrip().startswith("{"):
        try:
            o = json.loads(q)
        except ValueError:
            return q
        parts = [f"{o.get('connector') or '-'}: " + (" / ".join(o.get("queries") or []) or "(검색어 없음)")]
        if o.get("codes"):
            parts.append("식별자 " + ", ".join(f"{k}={v}" for k, v in sorted(o["codes"].items())))
        if o.get("period"):
            parts.append(f"기간 {o['period']}")
        q = " | ".join(parts)
    nodes = d.get("nodes") or []
    return str(q) + (f"  (같은 검색어를 기다리는 마디 {', '.join(nodes)})" if nodes else "")


def _slash_argv(name: str, args: list[str]) -> list[str] | None:
    """`/이름 인자…` → `tele` 하위 명령의 인자. 이 모듈이 직접 다루는 명령은 None."""
    if name in ("ask", "run", "report", "pending", "help", "quit", "exit", "q", "new", "open"):
        return None
    if name == "agenda":
        return ["agenda", *(args or ["show"])]
    if name == "notes":
        if args and args[0] in ("code", "path", "alias"):
            return ["notes", *args]
        return ["notes", *(["-e", args[0], *args[1:]] if args and not args[0].startswith("-") else args)]
    if name == "path":
        return ["notes", "path", *args]
    if name == "mode":
        return ["switch", *args]
    if name == "export":
        if args and not args[0].startswith("-"):
            return ["export", "--format", args[0], *args[1:]]
        return ["export", *args]
    return [name, *args]


class Chat:
    """대화 화면 하나. `read(prompt) -> str`(EOF면 EOFError), `write(line)`을 받아 시험에서 바꿔 끼운다."""

    def __init__(self, ws: Workspace | None, *, dispatch: Dispatch, read: Callable[[str], str] = input,
                 write: Callable[[str], None] = print, config: Any = None, make_llm: Any = None,
                 console: Any = None):
        self.ws = ws
        self.dispatch = dispatch
        self.read = read
        self.write = write
        self.config = config
        self.make_llm = make_llm
        self.console = console          # rich Console. None이면 글 줄만 낸다(시험, 파이프)

    # ------------------------------------------------------------ 꾸밈(터미널이면 rich, 아니면 글 줄)

    def say(self, line: str, style: str | None = None) -> None:
        if self.console is not None and style:
            self.console.print(line, style=style, markup=False, highlight=False)
        else:
            self.write(line)

    def progress(self, line: str) -> None:
        self.say(f"  · {line}" if self.console is not None else line, "dim")

    def busy(self, msg: str) -> Any:
        if self.console is None:
            return contextlib.nullcontext()
        return self.console.status(msg, spinner="dots")

    def guide(self, kind: str) -> None:
        lines = session.guide(kind)
        if self.console is not None:
            from rich.panel import Panel
            self.console.print(Panel("\n".join(lines), title="안내", title_align="left", border_style="cyan",
                                     expand=False), markup=False, highlight=False)
        else:
            for line in lines:
                self.write(f"안내: {line}")

    def show_report_body(self, report: dict[str, Any]) -> None:
        if self.console is not None:
            from rich.markdown import Markdown
            self.console.rule("보고")
            self.console.print(Markdown(session.report_markdown(report)))
        else:
            self.write(session.report_text(report))

    # ------------------------------------------------------------ 입출력 도움

    def ask_line(self, prompt: str, default: str | None = None, *, strict: bool = False) -> str:
        """`strict`면 EOF(Ctrl-D)를 그대로 올려 처음 설정을 끝내지 않고 멈추게 한다."""
        try:
            got = self.read(prompt + (f" [{default}]" if default else "") + " ").strip()
        except EOFError:
            if strict:
                raise
            got = ""
        return got or (default or "")

    def confirm(self, prompt: str, default: bool = False) -> bool:
        hint = "[Y/n]" if default else "[y/N]"
        try:
            got = self.read(f"{prompt} {hint} ").strip().lower()
        except EOFError:
            return False
        if not got:
            return default
        return got in YES

    def prompt(self) -> str:
        try:
            mode = self.ws.settings.mode if self.ws else "-"
        except Exception:  # noqa: BLE001 - 설정이 깨졌어도 화면은 뜬다
            mode = "?"
        return f"[{mode}] {self.ws.root.name if self.ws else '-'} › "

    def _watch(self) -> session.ModelWatch:
        return session.ModelWatch(self.config, self.make_llm)

    def _model_ready(self) -> bool:
        """모델을 부르기 전 설정 점검. 문제가 있으면 고칠 방법을 한 줄씩 보이고 False."""
        problems = session.model_check(self.ws, self.config)
        for p in problems:
            self.say(f"모델 설정 문제: {p}", "yellow")
        return not problems

    def _model_errors(self, watch: session.ModelWatch) -> bool:
        lines = watch.take()
        for line in lines:
            self.say(f"모델 문제: {line}", "red")
        return bool(lines)

    # ------------------------------------------------------------ 시작

    def ensure_config(self) -> bool:
        """등록된 모델이 없으면 처음 설정을 한다. 설정 파일이 깨졌으면 고칠 곳을 보이고 False."""
        try:
            if not session.needs_setup(self.config):
                return True
        except ValueError as e:
            self.say(f"사용자 설정을 읽지 못했다: {e}", "red")
            return False
        try:
            return self.onboard()
        except EOFError:
            self.write("")
            self.say("설정을 끝내지 않았다. 다시 tele 을 치면 이어서 묻는다", "yellow")
            return False

    def _ask_env(self, prompt: str, default: str) -> str:
        """환경 변수 이름 하나. 이름 규칙에 맞지 않으면(키 값을 붙여 넣었을 수 있다) 받지 않고 기록에서도 지운다."""
        for _ in range(3):
            got = self.ask_line(prompt, default or "-", strict=True)
            if got == "-":
                return ""
            if session.env_name_ok(got):
                return got
            _forget_last_history()
            self.say("  환경 변수 이름(영문 대문자, 숫자, _)만 적는다. 키 값은 여기에 쓰지 않고 export로 넣는다", "yellow")
        return default

    def onboard(self) -> bool:
        if self.console is not None:
            from rich.panel import Panel
            self.console.print(Panel(
                "처음 쓰는 것 같다. 모델 하나만 정하면 바로 질문할 수 있다.\n"
                "Enter는 [ ] 안의 기본값이다. 키 값은 묻지 않는다. 키가 든 환경 변수의 이름만 적는다.",
                title=f"telescope-cli {session.version()} · 처음 설정", title_align="left", border_style="cyan",
                expand=False), markup=False, highlight=False)
        else:
            self.write(f"telescope-cli {session.version()} 처음 설정. 키 값은 묻지 않는다(환경 변수 이름만 적는다)")
        self.write("  1) OpenAI 호환 API(외부 전송)   2) 사내·로컬 OpenAI 호환 서버   3) 외부 명령(표준 입력 → 표준 출력)")
        provider = None
        while provider is None:
            provider = {"1": "api", "2": "server", "3": "command"}.get(self.ask_line("어느 쪽을 쓸까?", "1", strict=True))
        base_url = model = None
        command: list[str] | None = None
        key_env = ""
        if provider == "command":
            while not command:
                try:
                    command = shlex.split(self.ask_line("실행 명령(예: my-model --stdin)", strict=True))
                except ValueError:
                    command = None
        else:
            api = provider == "api"
            base_url = self.ask_line("API 주소", session.DEFAULT_API_URL if api else session.DEFAULT_LOCAL_URL,
                                     strict=True)
            while not model:
                model = self.ask_line("모델 이름", "gpt-4o-mini" if api else None, strict=True)
            key_env = self._ask_env("키가 든 환경 변수 이름(-=키 없음)", session.DEFAULT_LLM_KEY_ENV if api else "")
        naver = None
        if self.confirm("웹·뉴스 검색에 네이버 검색 API를 쓸까?", default=False):
            naver = (self._ask_env("  Client ID가 든 환경 변수", "TELE_NAVER_ID"),
                     self._ask_env("  Client Secret이 든 환경 변수", "TELE_NAVER_SECRET"))
            if not all(naver):
                naver = None
        dart = self._ask_env("DART 공시 키가 든 환경 변수(-=쓰지 않음)", "TELE_DART_KEY")
        try:
            out = session.setup(provider=provider, base_url=base_url, model=model, command=command,
                                api_key_env=key_env, naver=naver, dart_key_env=dart or None)
        except ValueError as e:
            self.say(f"설정을 적지 못했다: {e}", "red")
            return False
        self.config = None                       # 새로 적은 설정을 다시 읽는다
        self.say(f"설정을 적었다: {out['config']} (모델 별칭 {out['alias']})", "green")
        for name in out["missing_env"]:
            self.say(f"  {name}가 비었다. 터미널에서 export {name}=<키> 를 한 뒤 tele 을 다시 연다", "yellow")
        if key_env and key_env in out["missing_env"]:
            self.say("  키를 넣기 전에도 /help, /add, /docs, /status 같은 둘러보기는 된다", "yellow")
        return True

    def open_default(self) -> Workspace | None:
        """워크스페이스 밖에서 열었을 때: 묻지 않고 기본 워크스페이스를 열거나 만든다."""
        try:
            out = session.default_workspace(self.config)
        except ValueError as e:
            self.say(f"기본 워크스페이스를 열지 못했다: {e}", "red")
            return None
        if out["created"]:
            self.say(f"기본 워크스페이스를 만들었다: {out['workspace']}  (/new <폴더>로 조사 건마다 따로 둘 수 있다)",
                     "green")
        elif out["as_of_from"]:
            self.say(f"기준 시점을 {out['as_of_from']}에서 오늘로 옮겼다", "dim")
        return session.open_workspace(out["workspace"])

    def switch_workspace(self, name: str, args: list[str]) -> None:
        if not args:
            self.write(f"/{name} 뒤에 폴더를 쓴다")
            return
        try:
            if name == "new":
                out = session.quick_workspace(args[0], config=self.config)
                ws = session.open_workspace(out["workspace"])
            else:
                ws = session.open_workspace(args[0])
        except ValueError as e:
            self.say(f"오류: {e}", "red")
            return
        self.ws = ws
        self.banner()

    def banner(self) -> None:
        h = session.header(self.ws, self.config)
        tips = ["질문을 그냥 쓴다. 예: <회사>의 최근 분기 매출은 얼마인가",
                "/help 명령 · /add <파일> 자료 넣기 · /new <폴더> 새 워크스페이스 · exit 끝",
                "조사 중 Ctrl-C 한 번=다음 걸음에서 멈춤, 두 번=걸음 중단"]
        rows = [("모델", f"{h['model']}" + (f" (내부 자료: {h['internal_model']})" if h["internal_model"]
                                          and h["internal_model"] != h["model"] else "")),
                ("워크스페이스", h["workspace"]), ("전송 모드", h["mode"]), ("권한 수준", h["permission"]),
                ("기준 시점", h["as_of"])]
        if self.console is not None:
            from rich.panel import Panel
            from rich.table import Table
            from rich.text import Text
            t = Table.grid(padding=(0, 2))
            t.add_column(style="bold cyan")
            t.add_column()
            for k, v in rows:
                t.add_row(k, Text(v))
            t.add_row("", "")
            for tip in tips:
                t.add_row("", Text(tip, style="dim"))
            self.console.print(Panel(t, title=f"telescope-cli {h['version']}", title_align="left",
                                     border_style="cyan", expand=False))
        else:
            self.write(f"telescope-cli {h['version']} 대화 화면  워크스페이스 {h['workspace']}")
            self.write(f"모델 {rows[0][1]}  전송 모드 {h['mode']}  기준 시점 {h['as_of']}  권한 수준 {h['permission']}")
            self.write("질문을 그냥 쓰면 된다. /help 명령 목록, exit 끝. 조사 중 Ctrl-C 한 번=다음 걸음에서 멈춤, 두 번=걸음 중단")
        self._model_ready()
        for line in session.connector_check(self.ws, self.config):
            self.say(f"연결 장치 설정: {line}", "yellow")
        n = len(session.pending(self.ws)["pending"])
        if n:
            self.say(f"승인 대기 {n}건이 있다. /pending으로 본다", "yellow")

    def run(self) -> int:
        if not self.ensure_config():
            return 1
        if self.ws is None:
            self.ws = self.open_default()
            if self.ws is None:
                return 1
        self.banner()
        while True:
            try:
                line = self.read(self.prompt())
            except EOFError:
                self.write("")
                return 0
            except KeyboardInterrupt:
                self.write("")
                continue
            line = line.strip()
            if not line:
                continue
            if line.lower() in EXIT_WORDS:
                return 0
            try:
                if line.startswith("/"):
                    if self.slash(line[1:]) == "quit":
                        return 0
                else:
                    self.natural(line)
            except KeyboardInterrupt:
                self.write("중단했다")
            except EOFError:
                return 0
            except Exception as e:  # noqa: BLE001 - 한 줄의 실패로 화면을 닫지 않는다
                self.say(f"오류: {e}", "red")

    # ------------------------------------------------------------ 명령

    def slash(self, rest: str) -> str | None:
        try:
            parts = shlex.split(rest)
        except ValueError as e:
            self.write(f"명령을 읽지 못했다: {e}")
            return None
        if not parts:
            return None
        name, args = parts[0], parts[1:]
        if name in ("quit", "exit", "q"):
            return "quit"
        if name == "help":
            for cmd, desc in HELP:
                self.write(f"  {cmd:<52} {desc}")
            return None
        if name == "chat":
            self.write("이미 대화 화면이다")
            return None
        if name in ("new", "open"):
            self.switch_workspace(name, args)
            return None
        if name == "ask":
            text = " ".join(args).strip()
            if not text:
                self.write("/ask 뒤에 질문을 쓴다")
            else:
                self.ask_flow(text)
            return None
        if name == "run":
            kw: dict[str, Any] = {}
            it = iter(args)
            for a in it:
                if a == "--revisit":
                    kw["revisit"] = True
                elif a == "--node":
                    kw["node"] = next(it, None)
                elif a == "--steps":
                    kw["steps"] = int(next(it, "0")) or None
            self.run_flow(**kw)
            return None
        if name == "report":
            self.report_flow()
            return None
        if name == "pending":
            self.pending_flow(quiet=False)
            return None
        argv = _slash_argv(name, args)
        if argv is not None:
            self.dispatch(argv)
        return None

    # ------------------------------------------------------------ 자연어

    def natural(self, text: str) -> None:
        kind = session.small_talk(text)
        if kind is not None:                     # 인사와 사용법은 코드가 안내로 답한다. 모델도 장부도 쓰지 않는다
            self.guide(kind)
            return
        if not self._model_ready():
            self.say("모델을 부를 수 없어 질문을 해석하지 않았다. /help의 명령은 그대로 쓸 수 있다", "yellow")
            return
        watch = self._watch()
        with self.busy("생각하는 중…"):
            out = session.say(self.ws, text, confirm=None, config=self.config, make_llm=watch)
        op = out.get("interpreted")
        if op is None:
            if self._model_errors(watch):
                return
            self.say(f"해석하지 못했다({out.get('fail_reason') or out.get('outcome')}). 아무것도 하지 않았다", "yellow")
            if self.confirm("이 글을 새 질문으로 조사할까?"):
                self.ask_flow(text)
            else:
                self.write("/help로 쓸 수 있는 명령을 본다")
            return
        name = op["op"]
        if name == "chat":
            self.guide("help")
            return
        cmd = out["command"]
        self.say(f"해석: {cmd}", "dim")
        if name == "ask":                        # 질문은 아젠다 초안에서 한 번만 확인받는다
            session.record_interpreted(self.ws, op, text, config=self.config)
            self.ask_flow(op.get("text") or text)
            return
        if not op.get("read") and not self.confirm("실행할까?"):
            self.write("실행하지 않았다")
            return
        session.record_interpreted(self.ws, op, text, config=self.config)
        if name == "run":
            self.run_flow()
        elif name == "report":
            self.report_flow()
        elif name == "pending":
            self.pending_flow(quiet=False)
        else:
            self.dispatch(shlex.split(cmd)[1:])

    # ------------------------------------------------------------ 조사

    def ask_flow(self, text: str) -> None:
        if not self._model_ready():
            return
        watch = self._watch()
        try:
            with self.busy("질문 나무를 세우는 중…"):
                out = session.ask(self.ws, text, yes=False, config=self.config, make_llm=watch, echo=self.progress)
        except Exception as e:  # noqa: BLE001 - ValueError, RunBusy 등
            self.say(f"오류: {e}", "red")
            return
        self._model_errors(watch)
        for c in out.get("recall") or []:
            self.write(f"이미 아는 것: {c['claim_id']} {c['kind']} 발행일 {c.get('published_date') or '-'}"
                       + (f" ({c['note']})" if c.get("note") else ""))
        if out.get("stage") != "review":
            self.show_result(out, watch)
            return
        root = out["root"]
        self.say("아젠다 초안:", "bold")
        while True:
            self.dispatch(["agenda", "show", root])
            hint = self._target_hint(root)
            need = hint is not None and not hint["has_target"]
            cands = (hint or {}).get("candidates") or []
            tip = "Enter=조사 시작 · e=아젠다 고치기 · n=나중에"
            if need:
                if cands:
                    self.write("하위 질문이 가리킨 개체: " + ", ".join(f"{c['entity_id']} {c['name']}" for c in cands))
                self.write("중심 대상(회사 등)이 아직 없다. 정하지 않으면 공시와 웹·뉴스를 밖에서 찾지 않는다")
                tip += " · 대상 이름(또는 개체 번호)을 쓰면 중심 대상으로 정하고 시작"
            ans = self.ask_line(tip, "")
            low = ans.lower()
            if low.startswith("e") and len(low) <= 4 or low == "ㄷ":
                self.edit_agenda()
                continue
            if low in ("n", "no", "ㅜ", "나중에", "아니"):
                self.write("아젠다를 남겨 두었다. /run으로 확정하고 조사한다")
                return
            if need:
                target = "" if low in ("", *YES) else ans
                if not target and len(cands) == 1:
                    target = cands[0]["entity_id"]
                if target and target != "-":
                    self.dispatch(["agenda", "edit", root, "--target", target])
                else:
                    self.write(f"중심 대상 없이 조사한다. 나중에 /agenda edit {root} --target <이름> 으로 정할 수 있다")
            break
        self.run_flow()

    def _target_hint(self, root: str) -> dict[str, Any] | None:
        """뿌리 마디에 대상 개체가 없으면 대상을 한 번 받는다. 대상이 없으면 공시와 웹·뉴스를 밖에서 찾지 않는다."""
        try:
            return session.root_target_hint(self.ws, root)
        except Exception:  # noqa: BLE001 - 묻기는 덤이다. 실패해도 조사는 연다
            return None

    def edit_agenda(self) -> None:
        self.write("아젠다를 고친다. 빈 줄이면 끝. 예: drop a0003 | hold a0002 | edit a0002 --question \"새 질문\" "
                   "| add \"새 질문\" --kind value --parent a0001")
        while True:
            try:
                line = self.read("아젠다 › ").strip()
            except EOFError:
                return
            if not line:
                return
            try:
                self.dispatch(["agenda", *shlex.split(line)])
            except ValueError as e:
                self.write(f"명령을 읽지 못했다: {e}")

    def run_flow(self, **kw: Any) -> None:
        if not self._model_ready():
            return
        watch = self._watch()
        self.say("조사를 진행한다. Ctrl-C 한 번=다음 걸음에서 멈춤, 두 번=걸음 중단", "dim")
        try:
            with self.busy("조사하는 중…"):
                out = session.run(self.ws, config=self.config, make_llm=watch, echo=self.progress, **kw)
        except Exception as e:  # noqa: BLE001 - ValueError, RunBusy
            self.say(f"오류: {e}", "red")
            return
        self.show_result(out, watch)

    def show_result(self, out: dict[str, Any], watch: session.ModelWatch) -> None:
        self._model_errors(watch)
        why = out.get("stop_reason")
        self.say(f"멈춘 이유: {STOP_KO.get(why, why)}", "bold")
        if out.get("report"):
            self.show_report_body(out["report"])
            self.say(f"보고 파일: reports/{out['report']['report_id']}.json  (/export로 Markdown을 만든다)", "dim")
        if self.pending_flow(quiet=True) and self.confirm("승인한 것으로 조사를 이어 갈까?", default=True):
            self.run_flow()

    def report_flow(self) -> None:
        if not self._model_ready():
            return
        watch = self._watch()
        try:
            with self.busy("보고를 쓰는 중…"):
                out = session.report(self.ws, config=self.config, make_llm=watch, echo=self.progress)
        except Exception as e:  # noqa: BLE001
            self.say(f"오류: {e}", "red")
            return
        self._model_errors(watch)
        self.show_report_body(out)
        self.write(f"보고 파일: reports/{out['report_id']}.json")

    # ------------------------------------------------------------ 승인

    def _describe(self, r: dict[str, Any]) -> str:
        d = r.get("detail") or {}
        kind = r.get("kind")
        if kind == "fetch":
            body = f"{d.get('title') or d.get('ref')} ({d.get('connector')}{', ' + d['entity'] if d.get('entity') else ''})"
        elif kind == "external_query":
            # 나갈 인자의 원문(연결 장치: 검색어 / 검색어 | 식별자 | 기간). 예전 줄의 JSON 원문도 풀어 보인다
            body = _plain_query(d)
        elif kind == "branch":
            body = f"{d.get('parent')} 밑에 [{d.get('kind')}] {d.get('question')}"
        elif kind == "question":
            body = str(d.get("text"))
        elif kind == "code":
            body = (f"개체 {d.get('entity') or ', '.join(d.get('entities') or [])}"
                    + (" 의 후보 목록 받기" if d.get("need") == "list" else ""))
        else:
            body = json.dumps(d, ensure_ascii=False)[:200]
        node = f" 마디 {r['node_id']}" if r.get("node_id") else ""
        return f"[{r['req_id']}] {KIND_KO.get(kind, kind)}{node}: {body}"

    def pending_flow(self, *, quiet: bool) -> int:
        """승인 대기를 하나씩 보이고 y/n/Enter로 정한다. 승인한 수를 돌려준다."""
        rows = session.pending(self.ws)["pending"]
        if not rows:
            if not quiet:
                self.write("승인 대기가 없다")
            return 0
        self.write(f"승인 대기 {len(rows)}건. y=승인, n=거절, Enter=건너뛰기, q=그만")
        approved = 0
        for r in rows:
            self.write(self._describe(r))
            d = r.get("detail") or {}
            cands = d.get("candidates") or []
            if r.get("kind") == "question":
                self.write("  (질문에는 답을 /premise 로 적거나 마디를 고친다. 여기서는 건너뛴다)")
                continue
            if r.get("kind") == "code" and cands:
                for i, c in enumerate(cands, 1):
                    self.write(f"  {i}. {c.get('name')} {c.get('key')}={c.get('value')}")
                ans = self.ask_line("  고를 후보 번호(n=모두 거절, Enter=건너뛰기, q=그만)", "").lower()
                if ans == "q":
                    break
                if ans.isdigit():
                    approved += self._decide(r["req_id"], True, pick=int(ans))
                elif ans in ("n", "ㅜ"):
                    self._decide(r["req_id"], False)
                continue
            ans = self.ask_line("  승인할까?", "").lower()
            if ans == "q":
                break
            if ans in YES:
                approved += self._decide(r["req_id"], True)
            elif ans in ("n", "no", "ㅜ", "아니"):
                self._decide(r["req_id"], False)
        return approved

    def _decide(self, req_id: str, ok: bool, pick: int | None = None) -> int:
        try:
            if ok:
                session.approve(self.ws, req_id, pick=pick, config=self.config)
            else:
                session.deny(self.ws, req_id, config=self.config)
        except Exception as e:  # noqa: BLE001
            self.write(f"  오류: {e}")
            return 0
        self.write(f"  {'승인' if ok else '거절'}: {req_id}")
        return 1 if ok else 0


def _forget_last_history() -> None:
    """방금 받은 줄을 줄 기록에서 지운다(키 값을 붙여 넣었을 수 있는 줄이 기록 파일에 남지 않게)."""
    try:
        import readline
        n = readline.get_current_history_length()
        if n:
            readline.remove_history_item(n - 1)
    except (ImportError, ValueError, AttributeError):  # pragma: no cover - readline이 없는 환경
        pass


def readline_input(history: Path | None = None) -> Callable[[str], str]:
    """터미널이면 readline으로 줄 편집과 기록을 켠 `input`을 돌려준다."""
    try:
        import readline
    except ImportError:  # pragma: no cover - readline이 없는 환경
        return input
    if history is not None:
        try:
            history.parent.mkdir(parents=True, exist_ok=True)
            if history.exists():
                readline.read_history_file(str(history))
            readline.set_history_length(1000)
            import atexit
            atexit.register(lambda: _save_history(readline, history))
        except OSError:
            pass
    return input


def _save_history(readline: Any, path: Path) -> None:
    try:
        readline.write_history_file(str(path))
    except OSError:
        pass


def default_history() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "telescope-cli" / "chat_history"


__all__ = ["Chat", "HELP", "default_history", "readline_input"]
