"""터미널 화면(T13 요구 6). 세 칸(아젠다 나무, 대화와 진행, 주장과 근거 또는 경계 보기)과 상태 줄.

이 모듈은 `ops`의 함수만 부른다. 화면에서 되는 일은 모두 명령으로도 된다. 조사 실행은 화면을 막지 않는 작업(스레드)으로
돌리고, 걸음 경계마다(진행 줄이 올 때마다) `ops`의 조회 함수를 다시 불러 그린다. 조사 중의 입력은 `ops`로 바로 넘기고,
반영은 다음 걸음 경계에서 일어난다(루프가 파일을 다시 읽는다).
"""

from __future__ import annotations

import shlex
from typing import Any, Callable

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from ..ops import agenda as agenda_ops
from ..ops import claims as claims_ops
from ..ops import session
from . import panes
from .keys import KEYS, help_lines


class TeleApp(App):
    CSS = """
    #status { height: 1; background: $accent; color: $text; }
    #body { height: 1fr; }
    #nodes { width: 1fr; }
    #middle { width: 1fr; }
    #right { width: 1fr; }
    #log { height: 1fr; }
    #pending { height: auto; max-height: 8; }
    #claims { height: 1fr; }
    #detail { height: 1fr; }
    """
    BINDINGS = [Binding(k, act, desc, show=False) for k, act, desc, _ in KEYS if k not in ("tab", "enter")]

    def __init__(self, ws: Any, *, config: Any = None, make_llm: Callable[[str], Any] | None = None) -> None:
        super().__init__()
        self.ws = ws
        self.config = config
        self.make_llm = make_llm
        self.node_ids: list[str] = []
        self.node_rows: dict[str, dict[str, Any]] = {}
        self.claim_ids: list[str] = []
        self.pending_ids: list[str] = []
        self.held: list[str] = []
        self.bounds_mode = False
        self.running = False
        self.prompt: tuple[str, Any] | None = None       # 입력 줄이 받을 글(마디 질문, 전제, 기각 이유)
        self.confirm: tuple[str, Any] | None = None      # y/n으로 확인받을 것(해석한 명령, 모드 바꾸기)
        self.status_text = ""

    # ---------------------------------------------------------------- 그리기

    def compose(self) -> ComposeResult:
        yield Static("", id="status")
        with Horizontal(id="body"):
            yield OptionList(id="nodes")
            with Vertical(id="middle"):
                yield RichLog(id="log", wrap=True, markup=False)
                yield OptionList(id="pending")
                yield Input(placeholder="질문이나 /명령", id="cmd")
            with Vertical(id="right"):
                yield OptionList(id="claims")
                yield Static("", id="detail")

    def on_mount(self) -> None:
        self.refresh_all()
        self.query_one("#nodes", OptionList).focus()

    def say_line(self, line: str) -> None:
        self.query_one("#log", RichLog).write(line)

    def refresh_all(self) -> None:
        st = session.status(self.ws, self.config)
        self.status_text = panes.status_line(st, self.running)
        self.query_one("#status", Static).update(self.status_text)
        nodes = self.query_one("#nodes", OptionList)
        keep = nodes.highlighted
        rows = agenda_ops.show(self.ws)["nodes"]
        self.node_ids = [r["node_id"] for r in rows]
        self.node_rows = {r["node_id"]: r for r in rows}
        nodes.clear_options()
        nodes.add_options([Option(panes.node_line(r)) for r in rows])
        if rows:
            nodes.highlighted = min(keep or 0, len(rows) - 1)
        pend = session.pending(self.ws)["pending"]
        self.pending_ids = [r["req_id"] for r in pend]
        pl = self.query_one("#pending", OptionList)
        pl.clear_options()
        pl.add_options([Option(panes.pending_line(r)) for r in pend])
        if pend:
            pl.highlighted = 0
        self.refresh_right()

    def refresh_right(self) -> None:
        cl = self.query_one("#claims", OptionList)
        detail = self.query_one("#detail", Static)
        cl.clear_options()
        if self.bounds_mode:
            v = session.bounds_view(self.ws)
            self.held = list(v.get("held_out") or [])
            self.claim_ids = []
            cl.add_options([Option(f"살리기: {c}") for c in self.held])
            detail.update(panes.bounds_text(v))
            return
        node = self.selected_node()
        rows = claims_ops.node_claims(self.ws, node)["claims"] if node else []
        self.claim_ids = [r["claim_id"] for r in rows]
        cl.add_options([Option(panes.claim_line(r)) for r in rows])
        detail.update("")

    # ---------------------------------------------------------------- 고른 것

    def selected_node(self) -> str | None:
        i = self.query_one("#nodes", OptionList).highlighted
        return self.node_ids[i] if i is not None and 0 <= i < len(self.node_ids) else None

    def selected_claim(self) -> str | None:
        i = self.query_one("#claims", OptionList).highlighted
        return self.claim_ids[i] if i is not None and 0 <= i < len(self.claim_ids) else None

    def selected_pending(self) -> str | None:
        i = self.query_one("#pending", OptionList).highlighted
        return self.pending_ids[i] if i is not None and 0 <= i < len(self.pending_ids) else None

    def focused_id(self) -> str | None:
        return self.focused.id if self.focused is not None else None

    # ---------------------------------------------------------------- 조작 한 번(오류는 대화 칸에)

    def call(self, label: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            out = fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001 - 거부 이유를 그대로 보인다
            self.say_line(f"{label} 실패: {e}")
            self.refresh_all()
            return None
        self.say_line(f"{label}: 했다")
        self.refresh_all()
        return out

    def ask_input(self, kind: str, hint: str, ctx: Any = None) -> None:
        self.prompt = (kind, ctx)
        inp = self.query_one("#cmd", Input)
        inp.placeholder = hint
        inp.value = ""
        inp.focus()
        self.say_line(hint)

    # ---------------------------------------------------------------- 단축키

    def action_node_add(self) -> None:
        self.ask_input("add", "새 마디의 질문을 적고 Enter", self.selected_node())

    def action_node_edit(self) -> None:
        n = self.selected_node()
        if n:
            self.ask_input("edit", f"{n}의 새 질문을 적고 Enter", n)

    def action_node_hold(self) -> None:
        if n := self.selected_node():
            self.call(f"보류 {n}", agenda_ops.hold, self.ws, n)

    def action_node_drop(self) -> None:
        if n := self.selected_node():
            self.call(f"뺌 {n}", agenda_ops.drop, self.ws, n)

    def action_node_reopen(self) -> None:
        if n := self.selected_node():
            self.call(f"다시 엶 {n}", agenda_ops.reopen, self.ws, n)

    def action_watch(self) -> None:
        if n := self.selected_node():
            off = bool(self.node_rows.get(n, {}).get("watched"))
            self.call(f"지켜보기{' 끔' if off else ''} {n}", agenda_ops.watch, self.ws, n, off=off)

    def action_premise(self) -> None:
        self.ask_input("premise", "사용자 전제를 적고 Enter", self.selected_claim())

    def action_yes(self) -> None:
        if self.confirm is not None:
            kind, ctx = self.confirm
            self.confirm = None
            if kind == "switch":
                self.call(f"모드를 {ctx}로", session.switch, self.ws, ctx, config=self.config)
            elif kind == "say":
                op, text = ctx
                self.call(f"실행 {session.command_of(self.ws, op)}", session.run_interpreted, self.ws, op, text,
                          config=self.config, make_llm=self.make_llm)
            return
        if self.focused_id() == "pending" and (req := self.selected_pending()):
            self.call(f"승인 {req}", session.approve, self.ws, req, config=self.config)
        elif self.focused_id() == "claims" and (c := self.selected_claim()):
            self.call(f"받아들임 {c}", claims_ops.accept, self.ws, c)

    def action_no(self) -> None:
        if self.confirm is not None:
            self.confirm = None
            self.say_line("취소했다. 아무것도 하지 않았다")
            return
        if self.focused_id() == "pending" and (req := self.selected_pending()):
            self.call(f"거절 {req}", session.deny, self.ws, req, config=self.config)
        elif self.focused_id() == "claims" and (c := self.selected_claim()):
            self.ask_input("reject", f"{c}를 기각하는 이유를 적고 Enter", c)

    def action_run(self) -> None:
        if self.running:
            self.say_line("조사가 이미 돌고 있다")
            return
        self.running = True
        self.refresh_all()
        self.run_worker(self._investigate, thread=True, exclusive=True, group="run")

    def _investigate(self) -> None:
        def echo(line: str) -> None:
            self.call_from_thread(self._step_line, line)
        try:
            out = session.run(self.ws, config=self.config, make_llm=self.make_llm, echo=echo)
            msg = f"조사가 멈췄다: {out.get('stop_reason')}"
        except Exception as e:  # noqa: BLE001
            msg = f"조사 실패: {e}"
        self.call_from_thread(self._run_done, msg)

    def _step_line(self, line: str) -> None:
        self.say_line(line)
        self.refresh_all()          # 걸음 경계마다 다시 읽어 그린다

    def _run_done(self, msg: str) -> None:
        self.running = False
        self.say_line(msg)
        self.refresh_all()

    def action_stop(self) -> None:
        self.call("멈춤 요청", session.stop, self.ws)

    def action_switch(self) -> None:
        cur = session.switch(self.ws, None, config=self.config)["mode"]
        to = "local" if cur == "external" else "external"
        self.confirm = ("switch", to)
        self.say_line(f"전송 모드를 {cur}에서 {to}로 바꿀까? y/n")

    def action_export(self) -> None:
        out = self.call("내보내기", session.export, self.ws, "md", config=self.config)
        if out:
            self.say_line(f"내보냄: {out['path']}")

    def action_toggle_bounds(self) -> None:
        self.bounds_mode = not self.bounds_mode
        self.refresh_right()

    def action_command(self) -> None:
        self.ask_input("slash", "명령을 적고 Enter(예: switch local, agenda hold a0002)")

    def action_help(self) -> None:
        for line in help_lines():
            self.say_line(line)

    # ---------------------------------------------------------------- 목록 선택과 입력 줄

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id == "nodes" and not self.bounds_mode:
            self.refresh_right()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        lid = event.option_list.id
        if lid == "claims" and self.bounds_mode:
            i = event.option_index
            if 0 <= i < len(self.held):
                self.call(f"살림 {self.held[i]}", agenda_ops.add_cut, self.ws, self.held[i])
        elif lid == "claims":
            c = self.selected_claim()
            if c:
                out = self.call(f"펼침 {c}", claims_ops.claim_show, self.ws, c, tree=True)
                if out:
                    self.query_one("#detail", Static).update(panes.claim_detail(out))
        elif lid == "nodes":
            self.query_one("#claims", OptionList).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        event.input.placeholder = "질문이나 /명령"
        if self.prompt is not None:
            kind, ctx = self.prompt
            self.prompt = None
            if not text:
                self.say_line("비어 있어 하지 않았다")
            elif kind == "add":
                self.call("마디 추가", agenda_ops.add, self.ws, text, kind="locate", parent=ctx)
            elif kind == "edit":
                self.call(f"고침 {ctx}", agenda_ops.edit, self.ws, ctx, question=text)
            elif kind == "premise":
                self.call("전제", claims_ops.premise, self.ws, text, about=ctx)
            elif kind == "slash":
                self.slash(text.lstrip("/"))
                return
            elif kind == "reject":
                self.call(f"기각 {ctx}", claims_ops.reject, self.ws, ctx, text)
            self.query_one("#nodes", OptionList).focus()
            return
        if not text:
            return
        if text.startswith("/"):
            self.slash(text[1:])
        else:
            self.natural(text)

    def natural(self, text: str) -> None:
        """자연어는 `say`로 보낸다. 해석한 명령을 보이고 y로 확인받은 뒤에만 실행한다."""
        try:
            out = session.say(self.ws, text, focus=self.selected_node(), config=self.config,
                              make_llm=self.make_llm)
        except Exception as e:  # noqa: BLE001
            self.say_line(f"해석 실패: {e}")
            return
        if out["interpreted"] is None:
            self.say_line(f"해석하지 못했다({out['fail_reason']}). 아무것도 하지 않았다. ?로 단축키, /로 명령")
            return
        self.confirm = ("say", (out["interpreted"], text))
        self.say_line(f"해석한 명령: {out['command']}  실행할까? y/n")
        self.query_one("#nodes", OptionList).focus()

    def slash(self, line: str) -> None:
        """하위 명령. 이름과 인자는 cli.py와 같다(자주 쓰는 것만 받는다)."""
        try:
            argv = shlex.split(line)
        except ValueError as e:
            self.say_line(f"명령을 읽지 못했다: {e}")
            return
        if not argv:
            return
        pos, opts = _parse(argv[1:])
        cmd = argv[0]
        if cmd == "agenda" and pos:
            cmd, pos = f"agenda {pos[0]}", pos[1:]
        one = pos[0] if pos else None
        table: dict[str, tuple[Callable[..., Any], list[Any], dict[str, Any]]] = {
            "switch": (session.switch, [self.ws, one], {"config": self.config}),
            "level": (session.level, [self.ws, one], {"config": self.config}),
            "status": (session.status, [self.ws, self.config], {}),
            "stop": (session.stop, [self.ws], {}),
            "pending": (session.pending, [self.ws], {}),
            "approve": (session.approve, [self.ws, one],
                        {"all_": bool(opts.get("all")), "config": self.config,
                         "pick": int(opts["pick"]) if opts.get("pick") else None}),
            "deny": (session.deny, [self.ws, one], {"config": self.config}),
            "export": (session.export, [self.ws, opts.get("format", "md")],
                       {"public_only": bool(opts.get("public-only")), "report_id": opts.get("report"),
                        "out": opts.get("out"), "config": self.config}),
            "watch": (agenda_ops.watch, [self.ws, one], {"off": bool(opts.get("off"))}),
            "premise": (claims_ops.premise, [self.ws, one], {"about": opts.get("about")}),
            "accept": (claims_ops.accept, [self.ws, one], {"reason": opts.get("reason")}),
            "reject": (claims_ops.reject, [self.ws, one, opts.get("reason")], {}),
            "claim": (claims_ops.claim_show, [self.ws, one], {"tree": bool(opts.get("tree"))}),
            "agenda hold": (agenda_ops.hold, [self.ws, one], {}),
            "agenda drop": (agenda_ops.drop, [self.ws, one], {}),
            "agenda reopen": (agenda_ops.reopen, [self.ws, one], {}),
            "agenda edit": (agenda_ops.edit, [self.ws, one], {"question": opts.get("question")}),
            "agenda add": ((agenda_ops.add_cut, [self.ws, opts["cut"]], {}) if opts.get("cut") else
                           (agenda_ops.add, [self.ws, one], {"kind": opts.get("kind", "locate"),
                                                             "parent": opts.get("parent")})),
            "agenda show": (agenda_ops.show, [self.ws, one], {}),
        }
        if cmd == "run":
            self.action_run()
            return
        if cmd not in table:
            self.say_line(f"화면에서 받지 않는 명령이다: {cmd}. 터미널에서 tele {line}로 한다")
            return
        fn, args, kw = table[cmd]
        out = self.call(f"/{line}", fn, *args, **kw)
        if cmd == "switch" and out and out.get("warning"):
            self.say_line(out["warning"])


def _parse(args: list[str]) -> tuple[list[str], dict[str, Any]]:
    pos: list[str] = []
    opts: dict[str, Any] = {}
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("--"):
            key = a[2:]
            if i + 1 < len(args) and not args[i + 1].startswith("--") and key not in (
                    "all", "off", "tree", "public-only", "yes"):
                opts[key] = args[i + 1]
                i += 2
                continue
            opts[key] = True
        else:
            pos.append(a)
        i += 1
    return pos, opts


__all__ = ["TeleApp"]
