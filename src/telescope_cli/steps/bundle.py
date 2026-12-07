"""문맥 묶음, 가림 보기, 번호표, 예산과 나누기(01의 "문맥 조립", 02의 "번호표", "가림 보기").

묶음의 항목은 모두 표시를 가진다. 표시 없는 글은 묶음에 넣을 수 없다.
모델에게 보이는 글에는 번호표의 번호만 있고, 실제 식별자(`doc_id`, 위치 문자열)는 없다.
이 모듈은 파일을 쓰지 않는다.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .. import ids, labels
from ..config import ConfigError, ModelAlias
from ..ingest import shape
from ..workspace import Workspace

# ---------------------------------------------------------------- 가림 카드

CARD_KINDS = (
    "document", "section", "table", "entity", "node",
    "fact", "match", "absence", "calc", "estimate", "proposal", "premise",
)
_SIZE_KEYS = ("sections", "units", "rows")
_SIZE_KO = {"sections": "구역", "units": "문장", "rows": "행"}
_PUBLISHED_RE = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_STATUS_RE = re.compile(r"[a-z_]{1,32}")
_COUNT_KEY_RE = re.compile(r"[a-z_]{1,32}")


def mask_card(handle: str, kind: str, *, size: dict[str, int] | None = None, status: str | None = None,
              counts: dict[str, int] | None = None, published: str | None = None) -> dict[str, Any]:
    """02의 필드만 가진 가림 카드. 본문, 인용, 값, 제목, 이름, 질문을 받는 인자는 없다."""
    if not HANDLE_RE.fullmatch(handle or ""):
        raise ValueError(f"번호표의 번호가 아니다: {handle!r}")
    if kind not in CARD_KINDS:
        raise ValueError(f"가림 카드의 종류가 아니다: {kind!r}")
    if size is not None:
        if not isinstance(size, dict) or set(size) - set(_SIZE_KEYS):
            raise ValueError(f"size는 {', '.join(_SIZE_KEYS)}만 가진다")
        for k, v in size.items():
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise ValueError(f"size.{k}는 0 이상의 정수다")
    if status is not None and not _STATUS_RE.fullmatch(status):
        raise ValueError(f"status는 상태나 표시의 이름만 받는다: {status!r}")
    if counts is not None:
        if not isinstance(counts, dict):
            raise ValueError("counts는 종류별 수다")
        for k, v in counts.items():
            if not isinstance(k, str) or not _COUNT_KEY_RE.fullmatch(k):
                raise ValueError(f"counts의 열쇠는 종류 이름만 받는다: {k!r}")
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise ValueError(f"counts.{k}는 0 이상의 정수다")
    if published is not None and not _PUBLISHED_RE.fullmatch(published):
        raise ValueError(f"published는 YYYY-MM만 받는다: {published!r}")
    return {"handle": handle, "masked": True, "kind": kind, "size": dict(size) if size is not None else None,
            "status": status, "counts": dict(counts) if counts is not None else None, "published": published}


def card_line(card: dict[str, Any]) -> str:
    """모델에게 보일 한 줄. 예: `[D2] 가림 | document | 구역 12, 문장 240, 행 36 | 2026-11`."""
    parts = [f"[{card['handle']}] 가림", card["kind"]]
    size = card.get("size")
    if size:
        parts.append(", ".join(f"{_SIZE_KO[k]} {size[k]}" for k in _SIZE_KEYS if k in size))
    if card.get("status"):
        parts.append(f"상태 {card['status']}")
    counts = card.get("counts")
    if counts:
        parts.append(", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if card.get("published"):
        parts.append(card["published"])
    return " | ".join(parts)


# ---------------------------------------------------------------- 번호표

PREFIXES = ("L", "R", "K", "H", "S", "D", "C", "E", "A", "F", "O")
HANDLE_RE = re.compile(r"(?:L|R|K|H|S|D|C|E|A|F|O)[1-9]\d*")
_COMPOUND_RE = re.compile(r"(?P<a>[LRH][1-9]\d*)\.(?P<b>n[1-9]\d*|K[1-9]\d*)")
_TOKEN_RE = re.compile(r"(?P<l>L[1-9]\d*)\.t(?P<a>[1-9]\d*)(?:-t(?P<b>[1-9]\d*))?")


class Handles:
    """그 호출 안에서만 통하는 짧은 번호. 같은 실제 식별자에는 같은 번호를 준다."""

    def __init__(self) -> None:
        self._real: dict[str, str] = {}
        self._by_real: dict[tuple[str, str], str] = {}
        self._next: dict[str, int] = {}
        self._numbers: dict[str, set[str]] = {}
        self._tokens: dict[str, tuple[str, list[tuple[int, int]]]] = {}

    def add_numbers(self, handle: str, numbers: Iterable[str]) -> None:
        """문장 번호(`L…`)에 그 문장의 수치 토큰(`n1`…)을 올린다. 올린 토큰만 `L4.n1`로 풀린다."""
        if not handle.startswith("L") or handle not in self._real:
            raise ValueError(f"문장 번호가 아니다: {handle!r}")
        self._numbers.setdefault(handle, set()).update(numbers)

    def add_tokens(self, handle: str, text: str, spans: Iterable[tuple[int, int]]) -> None:
        """문장 번호에 그 문장의 명사 토큰(`t1`…)을 올린다. `text`는 문장의 원문, `spans`는 그 안의 글자 위치다."""
        if not handle.startswith("L") or handle not in self._real:
            raise ValueError(f"문장 번호가 아니다: {handle!r}")
        self._tokens[handle] = (text, list(spans))

    def token_text(self, ref: str) -> tuple[str, str] | None:
        """`L4.t1` 또는 `L4.t1-t3` → (문장 번호, 원문에서 자른 글자). 번호표에 없거나 범위가 틀리면 None."""
        m = _TOKEN_RE.fullmatch((ref or "").strip()) if isinstance(ref, str) else None
        if not m or m.group("l") not in self._tokens:
            return None
        text, spans = self._tokens[m.group("l")]
        a = int(m.group("a"))
        b = int(m.group("b") or a)
        if not (1 <= a <= b <= len(spans)):
            return None
        return m.group("l"), text[spans[a - 1][0]:spans[b - 1][1]]

    def tokens_of(self, handle: str) -> list[str]:
        text, spans = self._tokens.get(handle, ("", []))
        return [text[s:e] for s, e in spans]

    def issue(self, prefix: str, real_id: str) -> str:
        if prefix not in PREFIXES:
            raise ValueError(f"번호표의 머리글자가 아니다: {prefix!r}")
        if not isinstance(real_id, str) or not real_id:
            raise ValueError("실제 식별자가 비었다")
        key = (prefix, real_id)
        if key in self._by_real:
            return self._by_real[key]
        n = self._next.get(prefix, 0) + 1
        self._next[prefix] = n
        handle = f"{prefix}{n}"
        self._real[handle] = real_id
        self._by_real[key] = handle
        return handle

    def __contains__(self, handle: object) -> bool:
        return isinstance(handle, str) and self.resolve(handle) is not None

    def resolve(self, handle: str) -> str | None:
        """번호 → 실제 식별자. 겹친 번호(`L4.n1`, `R4.K2`, `H1.K2`)는 위치 문자열로 되돌린다. 없으면 None."""
        if not isinstance(handle, str):
            return None
        handle = handle.strip()
        if handle in self._real:
            return self._real[handle]
        m = _COMPOUND_RE.fullmatch(handle)
        if not m:
            return None
        a, b = m.group("a"), m.group("b")
        base = self._real.get(a)
        if base is None:
            return None
        try:
            if a[0] == "L" and b[0] == "n":
                if b not in self._numbers.get(a, ()):
                    return None
                loc = ids.parse_loc(base)
                if loc.kind != "unit":
                    return None
                return ids.format_loc(ids.Loc(loc.doc_id, loc.section, unit=loc.unit, number=b))
            if a[0] in "RH" and b[0] == "K":
                col = self._real.get(b)
                if col is None:
                    return None
                cl = ids.parse_loc(col)
                if cl.kind != "col":
                    return None
                if a[0] == "R":
                    rl = ids.parse_loc(base)
                    if rl.kind != "row" or (rl.doc_id, rl.section) != (cl.doc_id, cl.section):
                        return None
                    return ids.format_loc(ids.Loc(rl.doc_id, rl.section, row=rl.row, col=cl.col))
                doc, _, tail = base.partition("#")
                sec, _, hdr = tail.partition(".")
                if (doc, sec) != (cl.doc_id, cl.section):
                    return None
                return ids.format_loc(ids.Loc(doc, sec, header=hdr, col=cl.col))
        except ValueError:
            return None
        return None

    def as_dict(self) -> dict[str, str]:
        return dict(self._real)

    def __len__(self) -> int:
        return len(self._real)


# ---------------------------------------------------------------- 묶음


@dataclass(frozen=True)
class Item:
    text: str
    label: str
    handle: str | None = None
    card: dict[str, Any] | None = None
    masked_text: str | None = None


@dataclass
class Bundle:
    """걸음 하나에 넣을 글. `add`로만 채운다. `focus_label`은 걸음의 대상 항목의 표시다(걸음의 `build`가 정한다)."""

    handles: Handles = field(default_factory=Handles)
    focus_label: str | None = None
    masked_count: int = 0
    is_masked: bool = False
    _items: list[Item] = field(default_factory=list)
    #: 걸음 모듈이 뜻 검사와 `to_requests`에 쓸 것(모델에게 보이지 않는다).
    meta: dict[str, Any] = field(default_factory=dict)

    def add(self, text: str, label: str | None, handle: str | None = None,
            card: dict[str, Any] | None = None, masked_text: str | None = None) -> Item:
        """`masked_text`는 카드 한 줄 대신 가림 보기에 넣을 내용 없는 줄이다(선택지, 행동 결과 한 줄).

        부르는 쪽이 그 줄에 본문, 이름, 검색어, 값을 넣지 않을 책임을 진다. 가림 보기에서는 `public`으로 들어간다.
        """
        if label is None:
            raise ValueError("표시 없는 글은 묶음에 넣을 수 없다")
        labels.check(label)
        if not isinstance(text, str):
            raise ValueError("묶음의 글은 문자열이다")
        if handle is not None and handle not in self.handles:
            raise ValueError(f"번호표에 없는 번호다: {handle!r}")
        if card is not None:
            if not isinstance(card, dict) or not card.get("masked") or card.get("kind") not in CARD_KINDS:
                raise ValueError("card는 mask_card로 만든 가림 카드다")
            if handle is not None and card.get("handle") != handle:
                raise ValueError("가림 카드의 번호가 항목의 번호와 다르다")
        item = Item(text=text, label=label, handle=handle, card=card, masked_text=masked_text)
        self._items.append(item)
        return item

    @property
    def items(self) -> tuple[Item, ...]:
        return tuple(self._items)

    @property
    def label(self) -> str:
        """항목 중 하나라도 internal이면 internal. 빈 묶음은 보낼 글이 없으므로 public이다."""
        if not self._items:
            return labels.PUBLIC
        return labels.merge(i.label for i in self._items)

    def text(self) -> str:
        return "\n".join(i.text for i in self._items)

    def has(self, handle: str) -> bool:
        """그 번호의 항목이 이미 들어 있는가(카드를 두 번 넣지 않게)."""
        return any(i.handle == handle for i in self._items)

    def masked_view(self) -> "Bundle":
        """internal 항목을 가림 카드 한 줄로 바꾼 새 묶음. 카드가 없는 internal 항목은 뺀다. 원래 묶음은 그대로다."""
        view = Bundle(handles=self.handles, focus_label=self.focus_label, is_masked=True)
        count = 0
        for i in self._items:
            if i.label == labels.PUBLIC:
                view._items.append(i)
            elif i.masked_text is not None:
                view._items.append(Item(text=i.masked_text, label=labels.PUBLIC, handle=i.handle, card=i.card))
                count += 1
            elif i.card is not None:
                view._items.append(Item(text=card_line(i.card), label=labels.PUBLIC, handle=i.handle, card=i.card))
                count += 1
            else:
                count += 1
        view.masked_count = count
        return view


# ---------------------------------------------------------------- 문장과 행에 번호 붙이기


def _split_doc(loc: str) -> ids.Loc:
    parsed = ids.parse_loc(loc)
    if parsed.kind != "section":
        raise ValueError(f"구역의 위치가 아니다: {loc!r}")
    return parsed


def unit_line(text: str, unit: dict[str, Any], handle: str) -> str:
    """`[L4] 당기 매출은 1,200{n1}억원이다.` 수치 토큰은 원문 표기 바로 뒤에 `{n1}`을 끼운다."""
    start, end = unit["start"], unit["end"]
    pieces: list[str] = []
    cur = start
    for num in sorted(unit.get("numbers") or [], key=lambda n: n["start"]):
        if num["start"] < cur or num["end"] > end:
            continue
        pieces.append(text[cur:num["end"]])
        pieces.append("{" + num["n"] + "}")
        cur = num["end"]
    pieces.append(text[cur:end])
    return f"[{handle}] " + "".join(pieces).strip()


def number_units(ws: Workspace, section_loc: str, handles: Handles) -> list[tuple[str, str]]:
    """구역의 문장 단위마다 (번호, 보일 줄). 표 구역이면 표 설명과 주석의 문장이다."""
    loc = _split_doc(section_loc)
    text = shape.load_text(ws, loc.doc_id, loc.section)
    out = []
    for u in shape.load_units(ws, loc.doc_id, loc.section):
        real = ids.format_loc(ids.Loc(loc.doc_id, loc.section, unit=u["unit_id"]))
        h = handles.issue("L", real)
        handles.add_numbers(h, (n["n"] for n in u.get("numbers") or []))
        out.append((h, unit_line(text, u, h)))
    return out


@dataclass(frozen=True)
class TRow:
    """번호를 붙인 표의 행 하나. `first`는 첫 열의 글, `cols`는 나머지 열의 (번호, 글)."""

    handle: str
    first: str
    cols: tuple[tuple[str, str], ...]

    def line(self, keep: Iterable[str] | None = None) -> str:
        keep_set = None if keep is None else set(keep)
        cells = [f"{k}: {v}" for k, v in self.cols if keep_set is None or k in keep_set]
        return " | ".join([f"[{self.handle}] {self.first}", *cells])


@dataclass(frozen=True)
class NumberedTable:
    caption: tuple[tuple[str, str], ...]
    header: tuple[TRow, ...]
    rows: tuple[TRow, ...]
    first_col: str | None

    def lines(self) -> list[str]:
        return [*(line for _, line in self.caption), *(h.line() for h in self.header), *(r.line() for r in self.rows)]


def number_rows(ws: Workspace, table_loc: str, handles: Handles) -> NumberedTable:
    """표의 머리행과 행에 번호를 붙인다. `[R4] 매출액 | K2: 1,234 | K3: 1,100`. 첫 열은 행의 이름으로 보인다."""
    loc = _split_doc(table_loc)
    tbl = shape.load_table(ws, loc.doc_id, loc.section)
    if tbl is None:
        raise shape.LocError(f"표 구역이 아니다: {table_loc}")
    caption = tuple(number_units(ws, table_loc, handles))

    def col_handle(c: str) -> str:
        return handles.issue("K", ids.format_loc(ids.Loc(loc.doc_id, loc.section, col=c)))

    def to_row(prefix: str, real: str, cells: list[dict[str, Any]]) -> TRow:
        h = handles.issue(prefix, real)
        first = ""
        cols = []
        for i, cell in enumerate(cells):
            k = col_handle(cell["c"])
            if i == 0:
                first = str(cell.get("raw") or "")
            else:
                cols.append((k, str(cell.get("raw") or "")))
        return TRow(h, first, tuple(cols))

    base = f"{loc.doc_id}#{loc.section}"
    header = tuple(to_row("H", f"{base}.{h['h']}", h.get("cells") or []) for h in tbl["header"])
    rows = tuple(
        to_row("R", ids.format_loc(ids.Loc(loc.doc_id, loc.section, row=r["r"])), r.get("cells") or [])
        for r in tbl["rows"]
    )
    first_cells = (tbl["rows"] or tbl["header"] or [{}])[0].get("cells") or []
    first_col = col_handle(first_cells[0]["c"]) if first_cells else None
    return NumberedTable(caption=caption, header=header, rows=rows, first_col=first_col)


# ---------------------------------------------------------------- 예산


PROMPT_SHARE = 0.25
CARD_SHARE = 0.10
BODY_SHARE = 0.55
RESERVE_SHARE = 0.10
OVERLAP = 2


@dataclass(frozen=True)
class Budget:
    """글자 수로 바꾼 예산. `body`는 본문에 쓸 수 있는 글자 수다(55% 이상)."""

    total: int
    prompt: int
    card: int
    body: int
    reserve: int


def budget(alias: ModelAlias, prompt_text: str) -> Budget:
    """01의 배분. 프롬프트와 스키마가 25%를 넘으면 ConfigError(실행 전에 설정 오류로 거부)."""
    total = int(math.floor(alias.max_input_tokens * alias.chars_per_token))
    prompt_cap = int(math.floor(total * PROMPT_SHARE))
    if len(prompt_text) > prompt_cap:
        raise ConfigError(
            f"프롬프트와 스키마가 입력 상한의 25%를 넘는다({len(prompt_text)}자 > {prompt_cap}자). "
            "별칭의 max_input_tokens를 늘리거나 더 짧은 프롬프트 묶음을 쓴다"
        )
    card = int(math.floor(total * CARD_SHARE))
    reserve = int(math.ceil(total * RESERVE_SHARE))
    body = total - len(prompt_text) - card - reserve
    return Budget(total=total, prompt=len(prompt_text), card=card, body=body, reserve=reserve)


# ---------------------------------------------------------------- 나누기


def split_units(units: list[Any], body_chars: int, *, head: str = "", size: Callable[[Any], int] | None = None
                ) -> list[list[Any]]:
    """문장 경계에서만 자른다. 조각 사이에 2문장을 겹친다. `head`는 조각마다 다시 넣을 머리 글이다.

    한 문장이 혼자 예산을 넘으면 그 문장만 담은 조각이 된다(문장 안에서 자르지 않는다. 관문이 크기를 본다).
    """
    if body_chars <= 0:
        raise ValueError("본문 예산이 0 이하다")
    measure = size or (lambda u: len(u[1] if isinstance(u, tuple) else str(u)) + 1)
    base = len(head) + (1 if head else 0)
    chunks: list[list[Any]] = []
    i = 0
    n = len(units)
    while i < n:
        used = base
        j = i
        while j < n and (j == i or used + measure(units[j]) <= body_chars):
            used += measure(units[j])
            j += 1
        chunks.append(list(units[i:j]))
        if j >= n:
            break
        # 다음 조각은 새 문장(j)을 꼭 담는다. 겹침과 새 문장이 함께 들어가지 않으면 겹침을 2 → 1 → 0으로 줄인다
        ov = 0
        for k in range(min(OVERLAP, j - i - 1), 0, -1):
            if base + sum(measure(units[x]) for x in range(j - k, j + 1)) <= body_chars:
                ov = k
                break
        i = j - ov
    return chunks


def _row_size(row: TRow, keep: Iterable[str] | None = None) -> int:
    return len(row.line(keep)) + 1


def split_table(table: NumberedTable, body_chars: int, *, head: str = "") -> list[list[str]]:
    """행을 조각으로 나눈다. 한 행이 넘치면 첫 열과 열 묶음으로 나눈다.

    조각마다 `head`(문서 카드와 구역 제목), 표 설명, 머리행(그 열 묶음만)을 다시 넣는다. 각 조각은 보일 줄의 목록이다.
    """
    if body_chars <= 0:
        raise ValueError("본문 예산이 0 이하다")
    caption = [line for _, line in table.caption]
    all_cols = [k for k, _ in (table.rows or table.header or [TRow("R0", "", ())])[0].cols]
    for r in (*table.header, *table.rows):
        for k, _ in r.cols:
            if k not in all_cols:
                all_cols.append(k)

    def fixed(keep: list[str]) -> int:
        size = len(head) + (1 if head else 0) + sum(len(c) + 1 for c in caption)
        return size + sum(_row_size(h, keep) for h in table.header)

    groups: list[list[str]] = []
    if all(fixed(all_cols) + _row_size(r, all_cols) <= body_chars for r in table.rows) or len(all_cols) <= 1:
        groups = [all_cols]
    else:
        cur: list[str] = []
        for k in all_cols:
            trial = [*cur, k]
            fits = all(fixed(trial) + _row_size(r, trial) <= body_chars for r in table.rows)
            if cur and not fits:
                groups.append(cur)
                cur = [k]
            else:
                cur = trial
        if cur:
            groups.append(cur)

    chunks: list[list[str]] = []
    for keep in groups:
        top = [*caption, *(h.line(keep) for h in table.header)]
        base = fixed(keep)
        cur_rows: list[str] = []
        used = base
        for r in table.rows:
            s = _row_size(r, keep)
            if cur_rows and used + s > body_chars:
                chunks.append([*top, *cur_rows])
                cur_rows, used = [], base
            cur_rows.append(r.line(keep))
            used += s
        if cur_rows or not table.rows:
            chunks.append([*top, *cur_rows])
    return chunks


def trim_claims(cards: list[dict[str, Any]], chars: int, attached_first: bool = True
                ) -> tuple[list[dict[str, Any]], int]:
    """넘치면 마디에 직접 붙은 것 → 최근 것 순으로 남긴다. (남긴 것을 원래 순서로, 잘린 수).

    카드는 `text`, `attached`(마디에 직접 붙었는가), `at`(쓴 시각)을 가진 사전이다.
    """
    order = sorted(
        range(len(cards)),
        key=lambda i: ((not cards[i].get("attached")) if attached_first else False,
                       _neg(cards[i].get("at") or ""), i),
    )
    kept: set[int] = set()
    used = 0
    for i in order:
        size = len(cards[i]["text"]) + 1
        if used + size > chars:
            continue
        kept.add(i)
        used += size
    return [cards[i] for i in range(len(cards)) if i in kept], len(cards) - len(kept)


def _neg(at: str) -> tuple[int, ...]:
    # 최근 것이 앞에 오게 시각 글자를 거꾸로 정렬하는 열쇠
    return tuple(-ord(c) for c in at)


def merge_by_loc(items: Iterable[Any], key: Callable[[Any], Any] | None = None) -> list[Any]:
    """겹친 조각에서 같은 위치로 나온 항목을 하나로 합친다. 먼저 나온 것을 남기고 순서를 지킨다."""
    get = key or (lambda x: x["loc"])
    seen: set[Any] = set()
    out = []
    for it in items:
        k = get(it)
        if isinstance(k, list):
            k = tuple(k)
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out



# ---------------------------------------------------------------- 카드(01의 "예산과 나누기", 02의 "가림 보기")
#
# 카드마다 자기 표시와 가림 카드를 가진 항목으로 넣는다. 가릴지는 걸음이 정하지 않는다(`gate.route`).
# `with_cards=False`이면 가림 카드를 넘기지 않는다(내용이 들어가야 하는 걸음).


def kind_counts(claims: Iterable[dict[str, Any]]) -> dict[str, int] | None:
    out: dict[str, int] = {}
    for c in claims:
        out[c["kind"]] = out.get(c["kind"], 0) + 1
    return out or None


def _status_of(state: Any) -> str | None:
    if state is None:
        return None
    if getattr(state, "rejected", False):
        return "rejected"
    if getattr(state, "review_needed", False):
        return "review_needed"
    return None


def claim_value(c: dict[str, Any]) -> str | None:
    kind = c.get("kind")
    if kind in ("fact", "premise") and isinstance(c.get("num"), dict):
        return c["num"].get("value")
    if kind == "calc":
        return (c.get("result") or {}).get("value")
    if kind == "estimate":
        v = c.get("value") or {}
        if v.get("num") is not None:
            return v["num"]
        if v.get("low") is not None:
            return f"{v.get('low')}~{v.get('high')}"
        return v.get("label")
    return None


def add_claim(b: Bundle, c: dict[str, Any], *, state: Any = None, with_cards: bool = True) -> str:
    """주장 카드. 종류, 항목, 값, 인용(사실), 글(추정·제안·전제), 발행일. 표시는 주장의 `label`이다."""
    h = b.handles.issue("C", c["claim_id"])
    if b.has(h):
        return h
    status = _status_of(state)
    parts = [f"[{h}] {c['kind']}"]
    if c.get("item"):
        parts.append(f"항목 {c['item']}")
    val = claim_value(c)
    if val is not None:
        parts.append(f"값 {val}")
    if c.get("period"):
        parts.append(f"기간 {c['period']}")
    if c.get("quote"):
        parts.append(f"인용 \"{c['quote']}\"")
    if c.get("text"):
        parts.append(f"글 {c['text']}")
    if c.get("nature"):
        parts.append(f"성격 {c['nature']}")
    if c.get("published_date"):
        parts.append(f"발행 {c['published_date']}")
    if status:
        parts.append(f"표시 {status}")
    card = mask_card(h, c["kind"], status=status) if with_cards else None
    b.add(" | ".join(parts), c["label"], handle=h, card=card)
    return h


def add_entity(b: Bundle, e: dict[str, Any], *, aliases: dict[str, dict[str, str]] | None = None,
               claims: Iterable[dict[str, Any]] = (), with_cards: bool = True) -> str:
    """개체 카드. 이름과 종류는 개체의 `label`, 별칭은 별칭마다 자기 `label`로 따로 넣는다.

    internal 별칭에는 가림 카드를 붙이지 않는다(가림 보기에서 빠진다).
    """
    h = b.handles.issue("E", e["entity_id"])
    if b.has(h):
        return h
    counts = kind_counts(c for c in claims if c.get("subject") == e["entity_id"])
    card = mask_card(h, "entity", counts=counts) if with_cards else None
    b.add(f"[{h}] 개체 | {e['name']} | {e['type']}", e["label"], handle=h, card=card)
    for alias, v in sorted((aliases or {}).items()):
        if v.get("entity_id") == e["entity_id"] and alias != e["name"]:
            b.add(f"  {h}의 별칭: {alias}", v["label"])
    return h


def add_node(b: Bundle, node: Any, *, tree: Any = None, claims: Iterable[dict[str, Any]] = (),
             entities: dict[str, dict[str, Any]] | None = None, aliases: dict[str, dict[str, str]] | None = None,
             focus: bool = False, steps_left: int | None = None, with_cards: bool = True) -> str:
    """마디 카드. 마디 자신의 줄, 조상 질문 한 줄씩, 대상 개체 카드가 각자의 표시로 따로 들어간다."""
    claims = list(claims)
    h = b.handles.issue("A", node.node_id)
    own = [c for c in claims if c.get("node_id") == node.node_id]
    parts = [f"[{h}] 마디 | {node.kind} | {node.question} | 상태 {node.status}"]
    sc = node.scope
    if sc.sources or sc.period_from or sc.period_to:
        parts.append(f"범위 {','.join(sc.sources) or '전체'} {sc.period_from or ''}~{sc.period_to or ''}")
    if steps_left is not None:
        parts.append(f"남은 걸음 {steps_left}")
    card = mask_card(h, "node", status=node.status, counts=kind_counts(own)) if with_cards else None
    b.add(" | ".join(parts), node.label, handle=h, card=card)
    if focus:
        b.focus_label = node.label
    if tree is not None:
        for anc in tree.ancestors(node.node_id):
            ah = b.handles.issue("A", anc.node_id)
            acard = (mask_card(ah, "node", status=anc.status,
                               counts=kind_counts(c for c in claims if c.get("node_id") == anc.node_id))
                     if with_cards else None)
            b.add(f"[{ah}] 조상 질문 | {anc.kind} | {anc.question}", anc.label, handle=ah, card=acard)
    ents = entities or {}
    targets = list(node.target.entities)
    if node.target.set is not None:
        targets += list(node.target.set.members)
    for eid in targets:
        e = ents.get(eid)
        if e is not None:
            eh = add_entity(b, e, aliases=aliases, claims=claims, with_cards=with_cards)
            b.add(f"  {h}의 대상: {eh}", labels.PUBLIC)
    return h


def doc_size(ws: Workspace, doc_id: str) -> dict[str, int]:
    secs = shape.list_sections(ws, doc_id)
    rows = 0
    for sec in secs:
        if sec.get("kind") == "table":
            tbl = shape.load_table(ws, doc_id, sec["section_id"])
            rows += len(tbl["rows"]) if tbl else 0
    from .. import jsonl
    return {"sections": len(secs), "units": len(jsonl.read(ws.units_file(doc_id))), "rows": rows}


def add_doc(b: Bundle, ws: Workspace, meta: dict[str, Any], *, with_cards: bool = True) -> str:
    """문서 카드: 제목, 발행일, 대상 기간, 작성 주체, 감사·검토 여부. 표시는 문서의 `label`이다."""
    h = b.handles.issue("D", meta["doc_id"])
    if b.has(h):
        return h
    attrs = meta.get("attrs") or {}
    line = (f"[{h}] 문서 | {meta.get('title') or ''} | 발행 {meta.get('published_date')} | 기간 {meta.get('period')}"
            f" | 작성 {attrs.get('author_role', 'unknown')} | 검토 {attrs.get('assurance', 'unknown')}")
    pub = (meta.get("published_date") or "")[:7] or None
    card = mask_card(h, "document", size=doc_size(ws, meta["doc_id"]), published=pub) if with_cards else None
    b.add(line, meta["label"], handle=h, card=card)
    return h


def add_section(b: Bundle, ws: Workspace, meta: dict[str, Any], sec: dict[str, Any], *,
                with_cards: bool = True) -> str:
    """구역 카드: 제목과 문서 번호. 표시는 문서의 `label`이다."""
    loc = f"{meta['doc_id']}#{sec['section_id']}"
    h = b.handles.issue("S", loc)
    if b.has(h):
        return h
    dh = b.handles.issue("D", meta["doc_id"])
    is_table = sec.get("kind") == "table"
    size: dict[str, int] = {"units": int(sec.get("unit_count") or 0)}
    if is_table:
        tbl = shape.load_table(ws, meta["doc_id"], sec["section_id"])
        size["rows"] = len(tbl["rows"]) if tbl else 0
    card = mask_card(h, "table" if is_table else "section", size=size) if with_cards else None
    kind = "표" if is_table else "글"
    b.add(f"[{h}] 구역 | {kind} | {sec.get('title') or '(제목 없음)'} | 문서 {dh}", meta["label"], handle=h, card=card)
    return h


@dataclass
class WsView:
    """걸음의 `build`가 읽는 워크스페이스의 현재 모양(아젠다, 장부, 개체, 별칭). 파일을 쓰지 않는다."""

    tree: Any
    view: Any
    entities: dict[str, dict[str, Any]]
    aliases: dict[str, dict[str, str]]

    @property
    def claims(self) -> list[dict[str, Any]]:
        return self.view.current()


def ws_view(ws: Workspace) -> WsView:
    from ..agenda import store as agenda_store
    from ..ledger import store as ledger_store
    from ..notes import store as notes_store
    return WsView(tree=agenda_store.load(ws), view=ledger_store.view(ws),
                  entities={e["entity_id"]: e for e in notes_store.current_entities(ws)},
                  aliases=notes_store.load_aliases(ws))


def public_aliases(aliases: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """public 별칭만. 가리지 않는 걸음은 internal 별칭을 넣지 않는다. 별칭 하나 때문에 공개 자료의 걸음 전체가
    internal이 되어 외부 모델이나 internal_model 없는 실행에서 막히지 않게 한다. 본문 작성에는 `{E1}`을 쓰므로 별칭이
    필요 없다."""
    return {k: v for k, v in (aliases or {}).items() if v.get("label") == labels.PUBLIC}


def add_node_full(b: Bundle, node: Any, wv: WsView, *, focus: bool = False, steps_left: int | None = None,
                  with_cards: bool = True) -> str:
    # 가림 카드를 넘기지 않는 걸음(with_cards=False)은 public 별칭만 넣는다
    aliases = wv.aliases if with_cards else public_aliases(wv.aliases)
    return add_node(b, node, tree=wv.tree, claims=wv.claims, entities=wv.entities, aliases=aliases,
                    focus=focus, steps_left=steps_left, with_cards=with_cards)


def number_units_tokens(ws: Workspace, section_loc: str, handles: Handles,
                        unit_ids: Iterable[str] | None = None) -> list[tuple[str, str]]:
    """`number_units`에 더해 문장마다 명사 토큰에 번호(`t1`…)를 붙인 줄을 문장 아래에 둔다."""
    from ..search.tokenize import tokens as noun_tokens
    loc = _split_doc(section_loc)
    text = shape.load_text(ws, loc.doc_id, loc.section)
    keep = None if unit_ids is None else set(unit_ids)
    out = []
    for u in shape.load_units(ws, loc.doc_id, loc.section):
        if keep is not None and u["unit_id"] not in keep:
            continue
        real = ids.format_loc(ids.Loc(loc.doc_id, loc.section, unit=u["unit_id"]))
        h = handles.issue("L", real)
        handles.add_numbers(h, (n["n"] for n in u.get("numbers") or []))
        sent = text[u["start"]:u["end"]]
        toks = noun_tokens(sent)
        handles.add_tokens(h, sent, [(t.start, t.end) for t in toks])
        line = unit_line(text, u, h)
        if toks:
            line += "\n    " + " | ".join(f"t{i}: {t.form}" for i, t in enumerate(toks, 1))
        out.append((h, line))
    return out

__all__ = [
    "Budget", "Bundle", "CARD_KINDS", "Handles", "Item", "NumberedTable", "PREFIXES", "TRow", "budget", "card_line",
    "mask_card", "merge_by_loc", "number_rows", "number_units", "split_table", "split_units", "trim_claims",
    "unit_line", "add_claim", "add_doc", "add_entity", "add_node", "add_section", "claim_value", "doc_size",
    "kind_counts", "number_units_tokens", "WsView", "ws_view", "add_node_full", "public_aliases",
]
