"""HTML. 제목 요소(`h1`~`h6`)로 구역을 나누고, 문단·목록 항목·인용의 글을 문장 단위로, `table`을 표 구역으로 만든다.

- lxml의 HTML 파서로 읽는다. 스크립트를 실행하지 않고 외부 자원을 풀지 않는다(`no_network`).
  `script`, `style`, `noscript`, `template`, 주석, 처리 명령은 버린다.
- 글자 집합은 응답 머리(`charset` 인자) → 문서의 선언(`<meta charset>`, `http-equiv`) → UTF-8 순으로 정한다.
- 구역: 첫 제목 앞의 글(그리고 제목이 하나도 없는 문서의 글)은 `title`이 문서 제목인 구역 하나다(`level` 0).
  제목 요소마다 구역 하나. `level`은 제목의 단계, `parent`는 앞선 제목 가운데 단계가 더 낮은 가장 가까운 것이다.
  `path`는 부모의 `path` 뒤에 `h<단계>[<그 부모 아래 같은 단계의 순번>]`을 붙인다.
- 표는 그 자리의 제목 구역의 자식 표 구역이다. `caption`은 표 설명 문장이다. 직사각형이 되지 않는 표와 표 안에 표가
  든 바깥 표는 `kind: text`로 저장한다(`ingest.tables`, `shape.table_section`).
- 문장 나누기와 수치 토큰은 XML과 같은 함수(`shape.text_section`)를 쓴다. 메모리 안에서만 만든다.
"""

from __future__ import annotations

import codecs
import re
from typing import Any

from lxml import etree
from lxml import html as lhtml

from . import IngestError
from .normalize import normalize_inline
from .shape import ParsedDoc, ParsedSection, SectionLimitError, table_section, text_section
from .tables import CellIn, RowIn, build_table

DROP = ("script", "style", "noscript", "template")
HEADINGS = {f"h{i}": i for i in range(1, 7)}
# 그 자체로 문단 하나가 되는 요소. 안에 다른 블록이 있으면 나눠 본다.
BLOCKS = {"p", "li", "blockquote", "dd", "dt", "pre", "figcaption", "address", "caption", "summary", "legend",
          "div", "section", "article", "main", "header", "footer", "aside", "nav", "ul", "ol", "dl", "figure",
          "form", "fieldset", "details", "body", "html", "center", "hr", "tr", "td", "th", "thead", "tbody", "tfoot"}
_BREAKING = BLOCKS | {"br", "table"}
#: 발행일을 읽는 메타 태그(고정 목록, 앞의 것이 먼저). (속성 이름, 속성 값)
DATE_META = (
    ("property", "article:published_time"),
    ("name", "article:published_time"),
    ("itemprop", "datepublished"),
    ("name", "pubdate"),
    ("name", "publishdate"),
    ("name", "date"),
    ("name", "dc.date.issued"),
    ("name", "dc.date"),
)
_DATE_RE = re.compile(r"\s*(\d{4})-(\d{2})-(\d{2})")
_META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]+)""", re.I)
_XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>")


# ---------------------------------------------------------------- 읽기


def _codec(name: str | None) -> str | None:
    if not name:
        return None
    try:
        return codecs.lookup(name.strip()).name
    except LookupError:
        return None


def decode(data: bytes, charset: str | None = None) -> str:
    """응답 머리 → 문서의 선언 → BOM → UTF-8. 어느 것으로도 풀리지 않는 바이트는 대체 글자로 둔다."""
    if data.startswith(codecs.BOM_UTF8):
        return data[len(codecs.BOM_UTF8):].decode("utf-8", errors="replace")
    for name in (_codec(charset), _declared(data)):
        if name:
            try:
                return data.decode(name)
            except UnicodeDecodeError:
                continue
    return data.decode("utf-8", errors="replace")


def _declared(data: bytes) -> str | None:
    m = _META_CHARSET_RE.search(data[:4096])
    return _codec(m.group(1).decode("ascii", "ignore")) if m else None


def _tree(data: bytes, charset: str | None) -> etree._Element:
    if not data or not data.strip():
        raise IngestError("빈 파일이다")
    text = _XML_DECL_RE.sub("", decode(data, charset), count=1)
    parser = lhtml.HTMLParser(remove_comments=True, remove_pis=True, no_network=True, remove_blank_text=False)
    try:
        root = lhtml.document_fromstring(text, parser=parser)
    except (etree.ParserError, ValueError) as e:
        raise IngestError(f"HTML을 읽지 못했다: {e}") from None
    etree.strip_elements(root, *DROP, with_tail=False)
    return root


def _tag(el: Any) -> str:
    return el.tag.lower() if isinstance(el.tag, str) else ""


def _is_el(node: Any) -> bool:
    return isinstance(node, etree._Element) and isinstance(node.tag, str)


def inline_text(el: etree._Element) -> str:
    """요소 안의 글자를 문서 순서대로 잇는다. 줄 바꾸는 요소의 앞뒤에는 공백을 둔다(`2025<br>2026`이 붙지 않게)."""
    parts = [el.text or ""]
    for c in el:
        if _is_el(c):
            sep = " " if _tag(c) in _BREAKING else ""
            parts.append(sep + inline_text(c) + sep)
        parts.append(c.tail or "")
    return "".join(parts)


def doc_title(root: etree._Element) -> str | None:
    t = root.find(".//title")
    return (normalize_inline(inline_text(t)) or None) if t is not None else None


def published_hint(root: etree._Element) -> str | None:
    """고정된 메타 태그 목록에서 발행일(YYYY-MM-DD)을 읽는다. 없거나 날짜로 읽히지 않으면 None."""
    metas = [m for m in root.iter("meta")]
    for attr, value in DATE_META:
        for m in metas:
            if (m.get(attr) or "").strip().lower() == value:
                d = _DATE_RE.match(m.get("content") or "")
                if d:
                    out = "-".join(d.groups())
                    try:
                        import datetime as dt
                        dt.date.fromisoformat(out)
                    except ValueError:
                        continue
                    return out
    return None


def hints(data: bytes, charset: str | None = None) -> dict[str, str | None]:
    """연결 장치가 적재 전에 쓰는 문서 제목과 문서 안의 발행일 표기."""
    root = _tree(data, charset)
    return {"title": doc_title(root), "published_date": published_hint(root)}


# ---------------------------------------------------------------- 구역


class _Sec:
    def __init__(self, index: int, path: str, title: str | None, level: int, parent: str | None):
        self.index, self.path, self.title, self.level, self.parent = index, path, title, level, parent
        self.paragraphs: list[str] = []
        self.child_count: dict[int, int] = {}


class _Builder:
    def __init__(self, title: str | None):
        self.sections: list[ParsedSection | None] = []
        self.opened: list[_Sec] = []
        self.stack: list[_Sec] = []          # 열린 제목 구역(단계가 오름차순)
        self.top_count: dict[int, int] = {}
        self.preamble: _Sec | None = None
        self.title = title
        self.buf: list[str] = []

    @staticmethod
    def _sid(index: int) -> str:
        from .. import ids
        try:
            return ids.nth_id("section", index + 1)
        except ValueError:
            raise SectionLimitError("구역이 9999개를 넘는다. 02의 형식(s0001~s9999)을 넘는다") from None

    def _reserve(self) -> int:
        self.sections.append(None)
        return len(self.sections) - 1

    def current(self) -> _Sec:
        if self.stack:
            return self.stack[-1]
        if self.preamble is None:
            self.preamble = _Sec(self._reserve(), "body", self.title, 0, None)
            self.opened.append(self.preamble)
        return self.preamble

    def flush(self) -> None:
        text = "".join(self.buf)
        self.buf = []
        if text.strip():
            self.current().paragraphs.append(text)

    def heading(self, el: etree._Element) -> None:
        self.flush()
        level = HEADINGS[_tag(el)]
        while self.stack and self.stack[-1].level >= level:
            self.stack.pop()
        parent = self.stack[-1] if self.stack else None
        counts = parent.child_count if parent else self.top_count
        counts[level] = counts.get(level, 0) + 1
        seg = f"h{level}[{counts[level]}]"
        path = f"{parent.path}/{seg}" if parent else seg
        sec = _Sec(self._reserve(), path, normalize_inline(inline_text(el)) or None, level,
                   self._sid(parent.index) if parent else None)
        self.opened.append(sec)
        self.stack.append(sec)

    def table(self, el: etree._Element) -> None:
        self.flush()
        owner = self.current()
        owner.child_count[0] = owner.child_count.get(0, 0) + 1
        index = self._reserve()
        path = f"{owner.path}/table[{owner.child_count[0]}]"
        caption: list[str] = []
        rows: list[RowIn] = []
        nested = any(True for _ in el.iterdescendants("table"))

        def take(container: etree._Element, in_thead: bool) -> None:
            for c in container:
                if not _is_el(c):
                    continue
                name = _tag(c)
                if name == "tr":
                    cells = [CellIn(text=inline_text(td), rowspan=_int(td.get("rowspan")),
                                    colspan=_int(td.get("colspan")), th=_tag(td) == "th")
                             for td in c if _is_el(td) and _tag(td) in ("td", "th")]
                    rows.append(RowIn(cells=cells, in_thead=in_thead))
                elif name in ("thead", "tbody", "tfoot") and container is el:
                    take(c, in_thead=(name == "thead"))
                elif name in ("colgroup", "col"):
                    continue
                else:
                    caption.append(inline_text(c))

        take(el, in_thead=False)
        table = None if nested else build_table(rows)
        fallback = [[cell.text for cell in r.cells] for r in rows]
        self.sections[index] = table_section(index=index, path=path, title=None, level=owner.level + 1,
                                             parent=self._sid(owner.index), caption=caption, table=table,
                                             fallback_rows=fallback)

    def walk(self, el: etree._Element) -> None:
        """블록 안의 글을 문단으로 모은다. 블록을 품은 요소는 나눠 본다."""
        self.buf.append(el.text or "")
        for c in el:
            if not _is_el(c):
                self.buf.append(c.tail or "")
                continue
            name = _tag(c)
            if name in HEADINGS:
                self.heading(c)
            elif name == "table":
                self.table(c)
            elif name in BLOCKS:
                self.flush()
                if _has_structure(c):
                    self.walk(c)
                    self.flush()
                else:
                    self.buf.append(inline_text(c))
                    self.flush()
            else:
                if _has_structure(c):
                    self.walk(c)
                else:
                    sep = " " if name == "br" else ""
                    self.buf.append(sep + inline_text(c) + sep)
            self.buf.append(c.tail or "")

    def build(self) -> list[ParsedSection]:
        self.flush()
        for s in self.opened:
            self.sections[s.index] = text_section(index=s.index, path=s.path, title=s.title, level=s.level,
                                                  parent=s.parent, paragraphs=s.paragraphs)
        return [s for s in self.sections if s is not None]


def _has_structure(el: etree._Element) -> bool:
    for d in el.iterdescendants():
        if _is_el(d):
            t = _tag(d)
            if t in BLOCKS or t in HEADINGS or t == "table":
                return True
    return False


def _int(value: str | None) -> int:
    try:
        return int((value or "1").strip())
    except ValueError:
        return 1


def parse(data: bytes, charset: str | None = None) -> ParsedDoc:
    root = _tree(data, charset)
    body = root.find("body")
    b = _Builder(doc_title(root))
    try:
        b.walk(body if body is not None else root)
        sections = b.build()
    except SectionLimitError as e:
        raise IngestError(str(e)) from None
    except RecursionError:
        raise IngestError("HTML의 중첩이 너무 깊다") from None
    if not sections:
        sections = [text_section(index=0, path="body", title=b.title, level=0, parent=None, paragraphs=[])]
    return ParsedDoc(sections=sections)


__all__ = ["DATE_META", "decode", "hints", "parse"]
