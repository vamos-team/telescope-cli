"""줄 단위 대화 화면(`tele`, `tele chat`). 03의 U18(2026-12-07 사용자가 정했다: 대화형 화면을 둔다).

- 그냥 쓴 글은 자연어다. `interpret` 걸음(`ops.session.say`)으로 해석해 같은 일을 하는 `tele` 명령 한 줄을 보이고,
  장부나 아젠다에 쓰는 조작은 확인(y/N)받은 뒤에만 실행한다. 새 질문이면 아젠다 초안을 보이고 확정이나 고치기를
  받은 뒤 조사하고, 걸음마다의 진행 줄과 보고를 낸다. 조사 뒤에는 승인 대기를 하나씩 보이고 키 하나로 승인한다.
- `/`로 시작하는 줄은 명령이다. 하위 명령과 일대일이고(`dispatch`가 같은 `tele` 하위 명령을 부른다),
  조사를 도는 `/ask`, `/run`, `/report`, `/pending`만 이 모듈이 `ops.session`을 직접 부른다.
- 로직을 두지 않는다. 장부, 아젠다, 승인, 모델 호출은 모두 `ops` 함수가 한다.
"""

from __future__ import annotations

import datetime as dt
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
    if name in ("ask", "run", "report", "pending", "help", "quit", "exit", "q"):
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
                 write: Callable[[str], None] = print, config: Any = None, make_llm: Any = None):
        self.ws = ws
        self.dispatch = dispatch
        self.read = read
        self.write = write
        self.config = config
        self.make_llm = make_llm

    # ------------------------------------------------------------ 입출력 도움

    def ask_line(self, prompt: str, default: str | None = None) -> str:
        try:
            got = self.read(prompt + (f" [{default}]" if default else "") + " ").strip()
        except EOFError:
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
            self.write(f"모델 설정 문제: {p}")
        return not problems

    def _model_errors(self, watch: session.ModelWatch) -> bool:
        lines = watch.take()
        for line in lines:
            self.write(f"모델 문제: {line}")
        return bool(lines)

    # ------------------------------------------------------------ 시작

    def setup_workspace(self) -> Workspace | None:
        """워크스페이스 밖에서 열었을 때 `tele new`를 묻는다."""
        try:
            aliases = session.model_aliases(self.config)
        except ValueError as e:
            self.write(f"사용자 설정을 읽지 못했다: {e}")
            return None
        if not aliases:
            self.write("등록된 모델이 없다. 먼저 모델을 등록한다:")
            self.write("  tele init --alias <별칭> --base-url <주소> --model <모델 이름> [--api-key-env <키 변수 이름>] [--external]")
            return None
        self.write(f"{Path.cwd()}와 그 위 폴더에 워크스페이스(tele.toml)가 없다.")
        if not self.confirm("새 워크스페이스를 만들까?", default=True):
            return None
        folder = self.ask_line("폴더", "telescope-ws")
        as_of = self.ask_line("기준 시점(이후 발행 자료는 근거로 쓰지 않는다) YYYY-MM-DD", dt.date.today().isoformat())
        model = aliases[0] if len(aliases) == 1 else self.ask_line(f"기본 모델 별칭({', '.join(aliases)})", aliases[0])
        internal = None
        if len(aliases) > 1:
            internal = self.ask_line("내부 자료를 읽을 온프레미스 별칭(없으면 Enter)", "") or None
        mode = self.ask_line("전송 모드(external: 외부 모델 사용 / local: 온프레미스만)", "external")
        try:
            out = session.new(folder, as_of=as_of, model=model, mode=mode, internal_model=internal, config=self.config)
        except ValueError as e:
            self.write(f"만들지 못했다: {e}")
            return None
        self.write(f"워크스페이스를 만들었다: {out['workspace']} (전송 모드 {out['mode']}, 기준 시점 {out['as_of']})")
        return session.open_workspace(out["workspace"])

    def banner(self) -> None:
        s = self.ws.settings
        self.write(f"telescope-cli 대화 화면  워크스페이스 {self.ws.root}")
        self.write(f"전송 모드 {s.mode}  기준 시점 {s.as_of}  권한 수준 {s.permission}")
        self.write("질문을 그냥 쓰면 된다. /help 명령 목록, /quit 끝. 조사 중 Ctrl-C 한 번=다음 걸음에서 멈춤, 두 번=걸음 중단")
        self._model_ready()
        for line in session.connector_check(self.ws, self.config):
            self.write(f"연결 장치 설정: {line}")
        n = len(session.pending(self.ws)["pending"])
        if n:
            self.write(f"승인 대기 {n}건이 있다. /pending으로 본다")

    def run(self) -> int:
        if self.ws is None:
            self.ws = self.setup_workspace()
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
                self.write(f"오류: {e}")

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
        if not self._model_ready():
            return
        watch = self._watch()
        out = session.say(self.ws, text, confirm=None, config=self.config, make_llm=watch)
        op = out.get("interpreted")
        if op is None:
            if self._model_errors(watch):
                return
            self.write(f"해석하지 못했다({out.get('fail_reason') or out.get('outcome')}). 아무것도 하지 않았다")
            if self.confirm("이 글을 새 질문으로 조사할까?"):
                self.ask_flow(text)
            else:
                self.write("/help로 쓸 수 있는 명령을 본다")
            return
        cmd = out["command"]
        self.write(f"해석: {cmd}")
        name = op["op"]
        if name == "ask":
            if self.confirm("이 질문으로 조사를 시작할까?", default=True):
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
            out = session.ask(self.ws, text, yes=False, config=self.config, make_llm=watch, echo=self.write)
        except ValueError as e:
            self.write(f"오류: {e}")
            return
        except Exception as e:  # noqa: BLE001 - RunBusy 등
            self.write(f"오류: {e}")
            return
        self._model_errors(watch)
        for c in out.get("recall") or []:
            self.write(f"이미 아는 것: {c['claim_id']} {c['kind']} 발행일 {c.get('published_date') or '-'}"
                       + (f" ({c['note']})" if c.get("note") else ""))
        if out.get("stage") != "review":
            self.show_result(out, watch)
            return
        root = out["root"]
        self.write("아젠다 초안:")
        while True:
            self.dispatch(["agenda", "show", root])
            ans = self.ask_line("조사를 시작할까? (Enter=시작 / e=아젠다 고치기 / n=나중에)", "").lower()
            if ans in ("", *YES):
                self.ask_root_target(root)
                break
            if ans.startswith("e") or ans == "ㄷ":
                self.edit_agenda()
                continue
            self.write("아젠다를 남겨 두었다. /run으로 확정하고 조사한다")
            return
        self.run_flow()

    def ask_root_target(self, root: str) -> None:
        """뿌리 마디에 대상 개체가 없으면 한 번 묻는다. 대상이 없으면 공시와 웹·뉴스를 밖에서 찾지 않는다."""
        try:
            hint = session.root_target_hint(self.ws, root)
        except Exception:  # noqa: BLE001 - 묻기는 덤이다. 실패해도 조사는 연다
            return
        if hint["has_target"]:
            return
        cands = hint["candidates"]
        default = cands[0]["entity_id"] if len(cands) == 1 else ""
        if cands:
            self.write("하위 질문이 가리킨 개체: " + ", ".join(f"{c['entity_id']} {c['name']}" for c in cands))
        self.write("질문의 중심 대상(회사 등)이 정해지지 않았다. 정하지 않으면 공시와 웹·뉴스를 밖에서 찾지 않는다")
        ans = self.ask_line("중심 대상(개체 번호 또는 이름, -=정하지 않음)", default)
        if not ans or ans == "-":
            self.write("중심 대상 없이 조사한다. 나중에 /agenda edit " + root + " --target <이름> 으로 정할 수 있다")
            return
        self.dispatch(["agenda", "edit", root, "--target", ans])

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
        self.write("조사를 진행한다. Ctrl-C 한 번=다음 걸음에서 멈춤, 두 번=걸음 중단")
        try:
            out = session.run(self.ws, config=self.config, make_llm=watch, echo=self.write, **kw)
        except Exception as e:  # noqa: BLE001 - ValueError, RunBusy
            self.write(f"오류: {e}")
            return
        self.show_result(out, watch)

    def show_result(self, out: dict[str, Any], watch: session.ModelWatch) -> None:
        self._model_errors(watch)
        why = out.get("stop_reason")
        self.write(f"멈춘 이유: {STOP_KO.get(why, why)}")
        if out.get("report"):
            self.write(session.report_text(out["report"]))
            self.write(f"보고 파일: reports/{out['report']['report_id']}.json  (/export로 Markdown을 만든다)")
        if self.pending_flow(quiet=True) and self.confirm("승인한 것으로 조사를 이어 갈까?", default=True):
            self.run_flow()

    def report_flow(self) -> None:
        if not self._model_ready():
            return
        watch = self._watch()
        try:
            out = session.report(self.ws, config=self.config, make_llm=watch, echo=self.write)
        except Exception as e:  # noqa: BLE001
            self.write(f"오류: {e}")
            return
        self._model_errors(watch)
        self.write(session.report_text(out))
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
