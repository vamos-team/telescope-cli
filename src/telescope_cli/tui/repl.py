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
    ("/view", "가장 최근 보고를 결과 화면(표, 근거, 관계망)으로 브라우저에 연다"),
    ("/key", "DART 키를 한 번 넣어 키체인에 둔다"),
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

#: `/`만 치면 보이는 명령 목록(자주 쓰는 것). 전체는 `/help`.
PALETTE: tuple[tuple[str, str], ...] = (
    ("/agenda", "질문 나무 보기 · 고치기"),
    ("/run", "이어서 조사 (--revisit 멈춘 질문 다시)"),
    ("/report", "근거 붙은 보고 · /view 로 결과 화면"),
    ("/pending", "승인 대기 · 나갈 검색어 원문"),
    ("/claim", "주장 펼쳐 보기 · 근거 사슬 (--tree)"),
    ("/bound", "멈춤 기준 · M PM CT · 경계 표"),
    ("/notes", "관계망 · /path 두 개체 사이의 경로"),
    ("/add", "자료 넣기 (--date --label)"),
    ("/mode", "전송 모드 external ↔ local"),
    ("/status", "모드, 단계, 한도 사용량"),
    ("/help", "명령 전체"),
)

#: Tab으로 완성할 `/` 명령 이름.
COMMANDS: tuple[str, ...] = tuple(sorted({
    "ask", "run", "status", "report", "agenda", "pending", "approve", "deny", "claim", "notes", "path", "bound",
    "add", "fetch", "new", "open", "mode", "level", "export", "search", "docs", "show", "premise", "set",
    "whatif", "accept", "reject", "watch", "scope", "verify", "stop", "help", "quit"}))

STATUS_STYLE = {"answered": ("답함", "green"), "open": ("열림", "blue"), "hold": ("보류", "yellow"),
                "limit": ("멈춤", "bright_black"), "not_found": ("못 찾음", "bright_black")}

STOP_KIND_STYLE = {"answered": "white on green", "bounded": "white on blue", "frontier": "white on dark_cyan",
                   "budget": "white on dark_orange3", "waiting": "black on yellow", "user": "black on yellow"}


def step_icon(line: str) -> tuple[str, str]:
    """진행 줄 하나의 표시(글자, 색). 줄 글만 보고 정한다. 꾸밈일 뿐 판정에는 쓰지 않는다."""
    if "실패" in line or "오류" in line:
        return "✗", "red"
    if "승인" in line and ("대기" in line or "기다" in line):
        return "⏸", "yellow"
    if "cut" in line or "페이드" in line or "뺀 선택지" in line or "막혀" in line:
        return "✂", "bright_black"
    if "1단계 끝" in line or "다시 찾기" in line or "식별자" in line:
        return "·", "bright_black"
    return "✓", "green"


def tree_lines(nodes: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """`ops.agenda.show`의 마디(나무 순서)를 ├─ └─ 줄로. (앞머리, 마디)의 목록."""
    by_parent: dict[str | None, list[dict[str, Any]]] = {}
    ids = {n["node_id"] for n in nodes}
    for n in nodes:
        by_parent.setdefault(n["parent"] if n["parent"] in ids else None, []).append(n)
    out: list[tuple[str, dict[str, Any]]] = []

    def walk(n: dict[str, Any], prefix: str, last: bool, top: bool) -> None:
        out.append(("" if top else prefix + ("└─ " if last else "├─ "), n))
        kids = by_parent.get(n["node_id"], [])
        child_prefix = "" if top else prefix + ("   " if last else "│  ")
        for i, k in enumerate(kids):
            walk(k, child_prefix, i == len(kids) - 1, False)

    for r in by_parent.get(None, []):
        walk(r, "", True, True)
    return out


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
                 console: Any = None, auto: bool = False, read_secret: Callable[[str], str] | None = None):
        self.ws = ws
        self.auto = auto                # 설치된 Claude Code를 찾아 잇고 DART 키를 한 번 받는다(cli만 켠다)
        self.read_secret = read_secret  # 화면에 보이지 않게 한 줄 받기. None이면 키를 묻지 않는다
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
        if self.console is None:
            self.write(line)
            return
        from rich.text import Text
        body = line
        if body.startswith("[") and "] " in body:          # 모드는 상태 줄에 있다
            body = body.split("] ", 1)[1]
        icon, color = step_icon(body)
        node, _, rest = body.partition(" ")
        t = Text("  ")
        t.append(icon, style=color)
        if node[:1] == "a" and node[1:5].isdigit():
            t.append(f" {node} ", style="bright_black")
            t.append(rest)
        else:
            t.append(f" {body}")
        self.console.print(t)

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
        if self.console is None:
            self.write(session.report_text(report))
            return
        from rich.markdown import Markdown
        from rich.panel import Panel
        from rich.text import Text
        h = session.report_head(report)
        t = Text()
        t.append(f" {h['stop_kind'] or '-'} ", style=STOP_KIND_STYLE.get(h["stop_kind"], "reverse"))
        t.append(f"  {h['title']}", style="bold")
        for line in h["lines"]:
            t.append(f"\n{line}", style="bright_black")
        c = h["counts"]
        t.append(f"\n답하지 못한 질문 {c['unanswered']} · 걸음 실패 {c['steps_failed']} · 대조 탈락 {c['rejected']}"
                 f" · 버린 문장 {c['dropped']} · 경계 {c['boundary']} (/bound)", style="bright_black")
        self.console.print(Panel(t, title="보고", title_align="left", border_style="bright_black"))
        self.console.print(Markdown(session.report_markdown(report, body_only=True)))
        self.say("주장 번호는 /claim c000001 --tree · 파일로는 /export md · 멈춘 질문은 /run --revisit", "dim")

    def status_line(self) -> None:
        """조사·보고 뒤의 상태 줄(모드, 사용량, 승인 대기). 터미널일 때만."""
        if self.console is None or self.ws is None:
            return
        try:
            u = session.usage_line(self.ws, self.config)
        except Exception:  # noqa: BLE001 - 상태 줄은 덤이다
            return
        from rich.text import Text
        t = Text()
        ext = u["mode"] == "external"
        t.append(f"● {u['mode']}", style="blue" if ext else "green")
        t.append(" 공개 자료만 밖으로" if ext else " 모든 호출이 사내 모델로", style="bright_black")
        t.append(f" · 권한 {u['permission']} · 호출 {u['calls']}/{u['max_calls']} · 수집 {u['fetched']}/{u['max_fetch']}",
                 style="bright_black")
        if u["pending"]:
            t.append(f" · 승인 대기 {u['pending']} (/pending)", style="yellow")
        self.console.print(t)

    def palette(self) -> None:
        if self.console is None:
            for cmd, desc in PALETTE:
                self.write(f"  {cmd:<10} {desc}")
            return
        from rich.table import Table
        t = Table.grid(padding=(0, 3))
        t.add_column(style="cyan")
        t.add_column(style="bright_black")
        for cmd, desc in PALETTE:
            t.add_row(cmd, desc)
        self.console.print(t)
        self.say("Tab으로 명령 이름을 완성한다", "dim")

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
        name = self.ws.root.name if self.ws else "-"
        if self.console is None or _LIBEDIT:      # libedit은 \001 \002 안의 색을 글 앞으로 몰아 낸다
            return f"[{mode}] {name} › "
        # 색 글자를 \001 \002로 감싸 readline이 줄 길이를 바로 센다
        color = "34" if mode == "external" else "32"
        return f"\001\033[{color}m\002● {mode}\001\033[0m\002 {name} \001\033[38;5;173m\002›\001\033[0m\002 "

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
        try:
            st = session.status(self.ws, self.config)
            last = session.last_run(self.ws)
        except Exception as e:  # noqa: BLE001 - 기록이 깨졌어도 화면은 연다
            self.say(f"워크스페이스 기록을 읽지 못했다: {e}. /status 나 tele verify 로 본다", "yellow")
            st, last = {"documents": "?", "claims": "?"}, None
        model = h["model"] + (f" (내부 자료: {h['internal_model']})" if h["internal_model"]
                              and h["internal_model"] != h["model"] else "")
        if last is None:
            past = "아직 없다"
        else:
            past = (f"{last['run_id']} · " + (f"{last['stop_kind_ko']}로 멈춤 ({last['stop_kind']})" if last["stop_kind"] else "끝나지 않음")
                    + f" · 답하지 못한 질문 {last['unanswered']}")
        if self.console is not None:
            from rich.panel import Panel
            from rich.table import Table
            from rich.text import Text
            left = Text()
            left.append(f"✻ telescope-cli {h['version']}\n", style="bold color(173)")
            left.append("근거 붙은 재무·공시 조사\n\n", style="bold")
            left.append(f"{model} · {h['mode']} · {h['permission']}\n기준 시점 {h['as_of']}\n", style="bright_black")
            left.append(f"{h['workspace']}\n문서 {st['documents']} · 주장 {st['claims']}", style="bright_black")
            right = Text()
            right.append("시작하기\n", style="color(173)")
            right.append("질문을 그냥 쓴다 — 질문 나무를 보이고 Enter 한 번이면 조사한다\n")
            right.append("/add", style="cyan")
            right.append(" 파일 · ")
            right.append("/fetch", style="cyan")
            right.append(" 주소 — 자료 넣기\n")
            right.append("/", style="cyan")
            right.append(" 명령 목록 · ")
            right.append("/mode local", style="cyan")
            right.append(" 내부 자료는 사내 모델로만 · exit 끝\n")
            right.append("조사 중 Ctrl-C 한 번=다음 걸음에서 멈춤, 두 번=걸음 중단\n\n", style="bright_black")
            right.append("지난 조사\n", style="color(173)")
            right.append(past, style="bright_black")
            if last is not None and last["unanswered"]:
                right.append(" → ", style="bright_black")
                right.append("/run --revisit", style="cyan")
            grid = Table.grid(padding=(0, 3))
            grid.add_column(min_width=30, max_width=44)
            grid.add_column()
            grid.add_row(left, right)
            self.console.print(Panel(grid, border_style="color(173)", expand=False))
        else:
            self.write(f"telescope-cli {h['version']} 대화 화면  워크스페이스 {h['workspace']}")
            self.write(f"모델 {model}  전송 모드 {h['mode']}  기준 시점 {h['as_of']}  권한 수준 {h['permission']}")
            self.write(f"문서 {st['documents']} · 주장 {st['claims']} · 지난 조사 {past}")
            self.write("질문을 그냥 쓰면 된다. / 명령 목록, /help 전체, exit 끝. 조사 중 Ctrl-C 한 번=다음 걸음에서 멈춤, 두 번=걸음 중단")
        self._model_ready()
        for line in session.connector_check(self.ws, self.config):
            self.say(f"! {line}" if self.console is not None else f"연결 장치 설정: {line}", "yellow")
        n = len(session.pending(self.ws)["pending"])
        if n:
            self.say(f"승인 대기 {n}건이 있다. /pending으로 본다", "yellow")

    def connect(self) -> None:
        """키를 묻지 않고 설치된 Claude Code를 모델로 잇는다. DART 키는 없을 때 한 번만 받아 키체인에 둔다."""
        try:
            out = session.autoconnect(self.ws)
        except Exception as e:  # noqa: BLE001 - 연결 실패로 화면을 막지 않는다
            self.say(f"Claude Code 연결을 건너뛰었다: {e}", "yellow")
            return
        self.config = None
        if out["switched"] or out["added"]:
            self.say("모델: 이 컴퓨터의 Claude Code에 연결했다(키 입력 없음)", "green")

    def ask_dart_key(self) -> None:
        if self.read_secret is None:
            return
        try:
            name = session.dart_key_env()
            if session.env_is_set(name):
                return
            self.write("DART 공시 키가 없다. 한 번만 넣으면 이 컴퓨터의 키체인에 저장되어 다시 묻지 않는다.")
            self.write("  (키는 opendart.fss.or.kr 에서 무료로 받는다. 입력은 화면에 보이지 않는다. Enter=건너뛰기)")
            value = self.read_secret("DART 키: ").strip()
            if not value:
                self.say("  DART 키 없이 연다. 공시를 밖에서 찾지 못한다. 나중에 /key 로 넣는다", "yellow")
                return
            session.store_key(name, value)
            self.say("  저장했다", "green")
        except (EOFError, KeyboardInterrupt):
            self.write("")
        except Exception as e:  # noqa: BLE001
            self.say(f"  키를 저장하지 못했다: {e}", "red")

    def view_flow(self) -> None:
        """가장 최근 보고를 결과 화면(HTML)으로 만들어 브라우저로 연다."""
        try:
            res = session.export(self.ws, "html", config=self.config)
        except ValueError as e:
            self.say(f"오류: {e}", "red")
            return
        self.write(f"결과 화면: {res['path']}")
        if self.console is not None and res["path"]:
            import webbrowser
            webbrowser.open(Path(res["path"]).resolve().as_uri())

    def run(self) -> int:
        if self.auto and self.ws is None:
            self.connect()              # 등록된 모델이 없을 때 처음 설정을 묻지 않게 먼저 잇는다
        if not self.ensure_config():
            return 1
        if self.ws is None:
            self.ws = self.open_default()
            if self.ws is None:
                return 1
        if self.auto:
            self.connect()
            self.ask_dart_key()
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
            if line in ("/", "/?"):
                self.palette()
                continue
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
        if name == "view":
            self.view_flow()
            return None
        if name == "key":
            if self.read_secret is None:
                self.write("이 화면에서는 키를 받을 수 없다. 터미널에서 tele key 를 실행한다")
            else:
                import os
                name_ = session.dart_key_env()
                if os.environ.get(name_):
                    self.write(f"환경 변수 {name_}가 이미 있다. 그 값을 쓴다")
                else:
                    value = self.read_secret("DART 키(화면에 보이지 않는다): ").strip()
                    if value:
                        session.store_key(name_, value)
                        self.say("저장했다", "green")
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
        while True:
            self.show_tree(root)
            hint = self._target_hint(root)
            need = hint is not None and not hint["has_target"]
            cands = (hint or {}).get("candidates") or []
            tip = "Enter=조사 시작 · e=고치기 · d <마디>=빼기 · h <마디>=보류 · +<질문>=가지 더하기 · n=나중에"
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
            if low in ("n", "no", "ㅜ", "q", "나중에", "아니"):
                self.write("아젠다를 남겨 두었다. /run으로 확정하고 조사한다")
                return
            quick = self._tree_key(ans, root)
            if quick is not None:
                if quick:
                    self.dispatch(quick)
                continue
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

    def _tree_key(self, ans: str, root: str) -> list[str] | None:
        """초안 화면의 짧은 키. `d a0003`(빼기), `h a0003`(보류), `+질문`(뿌리 밑에 더하기).
        키가 아니면 None(대상 이름 등으로 읽는다), 키인데 인자가 빠졌으면 빈 목록(안내만 하고 다시 묻는다).
        `d`·`h`는 뒤가 마디 번호일 때만 키로 본다. 그래야 "D 램" 같은 대상 이름을 그대로 받는다."""
        text = ans.strip()
        if text.startswith("+"):
            q = text[1:].strip()
            if not q:
                self.write("+ 뒤에 더할 질문을 쓴다. 예: +계약 상대방은 누구인가")
                return []
            return ["agenda", "add", q, "--kind", "value", "--parent", root]
        head, _, rest = text.partition(" ")
        rest = rest.strip().lower()
        if head.lower() in ("d", "h"):
            if not rest:
                self.write(f"{head} 뒤에 마디 번호를 쓴다. 예: {head} a0003")
                return []
            if rest[:1] == "a" and rest[1:].isdigit():
                return ["agenda", "drop" if head.lower() == "d" else "hold", rest]
        return None

    def show_tree(self, root: str) -> None:
        """아젠다 초안을 ├─ └─ 나무로 보인다. 터미널이 아니면 `tele agenda show`와 같은 줄을 낸다."""
        if self.console is None:
            self.dispatch(["agenda", "show", root])
            return
        from rich.panel import Panel
        from rich.text import Text
        from ..ops import agenda as agenda_ops
        try:
            out = agenda_ops.show(self.ws, root)
        except ValueError as e:
            self.say(f"오류: {e}", "red")
            return
        nodes = out["nodes"]
        t = Text()
        for i, (prefix, n) in enumerate(tree_lines(nodes)):
            if i:
                t.append("\n")
            label, color = STATUS_STYLE.get(n["status"], (n["status"], "white"))
            t.append(prefix, style="bright_black")
            t.append(f"{n['node_id']} ", style="bright_black")
            t.append(f"{n['kind']:<9}", style="cyan")
            t.append(n["question"], style="bright_black" if n.get("origin") == "code" else None)
            if n.get("origin") == "code":
                t.append("  (코드)", style="bright_black")
            if n["status"] != "open":
                t.append(f"  [{label}]", style=color)
            if n.get("watched"):
                t.append("  ★", style="yellow")
        depth = max((int(n.get("indent") or 0) for n in nodes), default=0)
        self.console.print(Panel(t, title=f"질문 나무 초안 · 마디 {len(nodes)} · 깊이 {depth}", title_align="left",
                                 border_style="bright_black"))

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
        self.status_line()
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
        self.write(f"보고 파일: reports/{out['report_id']}.json   ·   /view 로 결과 화면을 브라우저에 연다")
        self.status_line()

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

    def _box(self, r: dict[str, Any], i: int, total: int, keys: str) -> None:
        """승인 요청 하나를 상자로(터미널), 아니면 글 줄로."""
        if self.console is None:
            self.write(self._describe(r))
            return
        from rich.panel import Panel
        from rich.text import Text
        kind = r.get("kind")
        d = r.get("detail") or {}
        body = self._describe(r).split(": ", 1)[-1]
        t = Text(body, style="bold")
        meta = [f"표시 {r.get('label') or '-'}"]
        if r.get("node_id"):
            meta.append(f"마디 {r['node_id']}")
        if kind == "external_query":
            meta.append("승인하면 한도 안에서 바로 찾는다")
        elif kind == "fetch" and d.get("url"):
            meta.append(str(d["url"]))
        t.append("\n" + " · ".join(meta), style="bright_black")
        t.append("\n" + keys)
        from rich.markup import escape
        self.console.print(Panel(t, title=escape(f"승인 {i}/{total} · {KIND_KO.get(kind, kind)} [{r['req_id']}]"),
                                 title_align="left", border_style="yellow"))

    def pending_flow(self, *, quiet: bool) -> int:
        """승인 대기를 하나씩 보이고 키로 정한다. 승인한 수를 돌려준다.
        y=승인, n=거절, Enter=나중에, q=그만, a=이 요청과 남은 같은 종류 가운데 한꺼번에 승인해도 되는 것
        (`tele approve --all`이 건너뛰지 않는 것: internal이거나 local 모드의 검색어, 후보 고르기는 빼고)을 모두 승인."""
        rows = session.pending(self.ws)["pending"]
        if not rows:
            if not quiet:
                self.write("승인 대기가 없다")
            return 0
        if self.console is None:
            self.write(f"승인 대기 {len(rows)}건. y=승인, n=거절, Enter=건너뛰기, a=남은 같은 종류 모두 승인, q=그만")
        approved = 0
        bulk: set[str] = set()                 # a로 한꺼번에 승인하기로 한 종류
        for i, r in enumerate(rows, 1):
            kind = r.get("kind")
            d = r.get("detail") or {}
            cands = d.get("candidates") or []
            can_bulk = kind in ("fetch", "external_query") and session.bulk_ok(self.ws, r)
            if kind in bulk and can_bulk:
                approved += self._decide(r["req_id"], True)
                continue
            if kind == "question":
                self._box(r, i, len(rows), "질문에는 답을 /premise 로 적거나 마디를 고친다. 여기서는 건너뛴다")
                continue
            if kind == "code" and cands:
                self._box(r, i, len(rows), "후보 번호를 쓴다 · n 모두 거절 · Enter 나중에 · q 그만")
                for j, c in enumerate(cands, 1):
                    self.write(f"  {j}. {c.get('name')} {c.get('key')}={c.get('value')}")
                ans = self.ask_line("  고를 후보 번호", "").lower()
                if ans == "q":
                    break
                if ans.isdigit():
                    approved += self._decide(r["req_id"], True, pick=int(ans))
                elif ans in ("n", "ㅜ"):
                    self._decide(r["req_id"], False)
                continue
            keys = "y 승인 · n 거절 · Enter 나중에 · q 그만"
            if can_bulk:
                keys += " · a 남은 같은 종류도 모두 승인"
            self._box(r, i, len(rows), keys)
            ans = self.ask_line("  승인할까?", "").lower()
            if ans == "q":
                break
            if ans == "a" and can_bulk:
                bulk.add(kind)
                approved += self._decide(r["req_id"], True)
            elif ans in YES:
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
    global _LIBEDIT
    _LIBEDIT = "libedit" in (getattr(readline, "__doc__", "") or "")
    _install_completion(readline)
    return input


_LIBEDIT = False
"""줄 편집이 libedit(macOS 기본)인가. 그러면 프롬프트에 색을 넣지 않는다."""


def complete_slash(text: str, line: str) -> list[str]:
    """줄 맨 앞의 `/이름`만 완성한다. 인자 자리는 완성하지 않는다."""
    if not line.startswith("/") or " " in line:
        return []
    stem = line[1:]
    return ["/" + c for c in COMMANDS if c.startswith(stem)] if text.startswith("/") else \
        [c for c in COMMANDS if c.startswith(stem)]


def _install_completion(readline: Any) -> None:
    def completer(text: str, state: int) -> str | None:
        try:
            hits = complete_slash(text, readline.get_line_buffer())
        except Exception:  # noqa: BLE001 - 완성은 덤이다
            return None
        return hits[state] if state < len(hits) else None

    try:
        readline.set_completer(completer)
        readline.set_completer_delims(" \t\n")
        if "libedit" in (getattr(readline, "__doc__", "") or ""):   # macOS 기본 파이썬
            readline.parse_and_bind("bind ^I rl_complete")
        else:
            readline.parse_and_bind("tab: complete")
    except Exception:  # noqa: BLE001 - pragma: no cover
        pass


def _save_history(readline: Any, path: Path) -> None:
    try:
        readline.write_history_file(str(path))
    except OSError:
        pass


def default_history() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "telescope-cli" / "chat_history"


__all__ = ["Chat", "COMMANDS", "HELP", "PALETTE", "complete_slash", "default_history", "readline_input", "step_icon", "tree_lines"]
