"""자체 형식 XML. 태그의 뜻을 모른다고 보고 구조만으로 구역을 나눈다.

요소를 둘로 가른다. 아래에서 위로 한 번 판정하고 결과를 기억한다(요소 수에 비례하는 시간).
- **구조 요소**: 표를 담았거나, 구조 자식을 가졌거나, 제목 요소(`title`, `name`, `heading`, `제목`)로 시작하고
  그 밖의 내용이 있거나, 자식 요소가 둘 이상인데 자식 사이에 제 글자가 없는 요소. 구조 요소는 구역이 된다.
- **글 요소**: 그 밖의 요소. 글자만 가진 요소, `<b><i>…</i></b>`처럼 글을 감싼 요소, 글자 사이에 요소가 낀 문단.

구역을 만드는 규칙:
- 루트는 항상 구역이다. 이름이 `table`인 요소(대소문자 무시)는 표 구역이다. 행은 `tr`, 칸은 `td`와 `th`다.
- 구역 안에서 글 요소는 문단이다. 바로 앞이나 뒤에 글자가 있는 글 요소(문장 안에 낀 요소)는 나누지 않고 글자를 잇는다.
- 구조 요소는 하위 구역이다. 그 앞뒤의 글자는 부모 구역의 문단이다. 구역의 제목 요소는 뒤에 글자가 붙어 있어도 따로 문단이다.
- 제 글자 없이 요소만 감싼 글 요소(`<item><p>…</p></item>`)도 앞뒤에 글자가 없으면 하위 구역이다.
- 글자를 이을 때 줄 바꾸는 요소(`br`, `p`, `div`, `li`, `td` 등)와 글자 없는 요소는 앞뒤에 공백을 둔다.
  그래야 `2025<br/>2026`이 수 하나로 붙지 않는다. 그 밖의 요소는 붙여 잇는다(`<b>1</b>,234` → `1,234`).
- 주석, 처리 명령, 풀지 않은 개체 참조는 버린다. 외부 개체와 DTD는 읽지 않는다. 문자 참조는 lxml이 한 번 푼다.
메모리 안에서만 만든다. 파일을 쓰지 않는다.
"""

from __future__ import annotations

from lxml import etree

from . import IngestError
from .normalize import normalize_inline
from .shape import ParsedDoc, ParsedSection, SectionLimitError, table_section, text_section
from .tables import CellIn, RowIn, build_table

TITLE_NAMES = {"title", "name", "heading", "제목"}
_ROW_CONTAINERS = {"thead", "tbody", "tfoot"}
_IGNORED_IN_TABLE = {"colgroup", "col"}
_BREAKING = {"br", "p", "div", "tr", "td", "th", "li", "table"}


def _parser(recover: bool = False) -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        remove_comments=True,
        remove_pis=True,
        huge_tree=recover,
        recover=recover,
    )


def _name(el: etree._Element) -> str:
    return etree.QName(el).localname


def _lname(el: etree._Element) -> str:
    return _name(el).lower()


def _is_element(node: object) -> bool:
    # 주석, 처리 명령, 개체 참조는 _Element의 하위 형이지만 tag가 문자열이 아니다.
    return isinstance(node, etree._Element) and isinstance(node.tag, str)


def _children(el: etree._Element) -> list[etree._Element]:
    return [c for c in el if _is_element(c)]


def _text(s: str | None) -> str:
    return s or ""


def _path_parts(el: etree._Element) -> str:
    parent = el.getparent()
    name = _name(el)
    if parent is None:
        return name
    same = [c for c in parent if _is_element(c) and _name(c) == name]
    return name if len(same) == 1 else f"{name}[{same.index(el) + 1}]"


def _int(value: str | None) -> int:
    try:
        return int((value or "1").strip())
    except ValueError:
        return 1


class _Builder:
    def __init__(self) -> None:
        self.sections: list[ParsedSection] = []
        self._structural: dict[etree._Element, bool] = {}
        self._texts: dict[etree._Element, str] = {}

    # ---- 판정(기억한다) ----

    def all_text(self, el: etree._Element) -> str:
        """요소 안의 글자를 문서 순서대로 잇는다(꼬리 글자는 빼고). 개체 참조와 주석은 건너뛰고 그 꼬리는 남긴다."""
        cached = self._texts.get(el)
        if cached is not None:
            return cached
        parts = [_text(el.text)]
        for c in el:
            if _is_element(c):
                inner = self.all_text(c)
                sep = self.sep(c, inner)
                parts.append(sep + inner + sep)
            parts.append(_text(c.tail))
        out = "".join(parts)
        self._texts[el] = out
        return out

    def sep(self, c: etree._Element, inner: str | None = None) -> str:
        """요소의 글자 앞뒤에 둘 사이 글자."""
        if _lname(c) in _BREAKING:
            return " "
        inner = self.all_text(c) if inner is None else inner
        return "" if inner.strip() else " "

    @staticmethod
    def own_text(el: etree._Element) -> bool:
        return _text(el.text).strip() != "" or any(_text(c.tail).strip() for c in el)

    def structural(self, el: etree._Element) -> bool:
        cached = self._structural.get(el)
        if cached is not None:
            return cached
        kids = _children(el)
        own_text = self.own_text(el)
        result = (
            _lname(el) == "table"
            or any(self.structural(c) for c in kids)
            or (bool(kids) and _lname(kids[0]) in TITLE_NAMES and (len(kids) > 1 or own_text))
            or (len(kids) >= 2 and not own_text)
        )
        self._structural[el] = result
        return result

    def title_of(self, el: etree._Element) -> tuple[etree._Element | None, str | None]:
        kids = _children(el)
        if kids and _lname(kids[0]) in TITLE_NAMES and not self.structural(kids[0]):
            return kids[0], (normalize_inline(self.all_text(kids[0])) or None)
        return None, None

    # ---- 구역 ----

    # 구역 하나를 만든다. 자식 구역은 부모 바로 뒤부터 문서 순서대로 붙는다.
    def section(self, el: etree._Element, path: str, level: int, parent: str | None) -> None:
        if _lname(el) == "table":
            self.table(el, path, level, parent)
            return
        index = len(self.sections)
        self.sections.append(ParsedSection("", path, None, level, parent, "text", ""))

        paragraphs: list[str] = []
        children: list[tuple[etree._Element, str]] = []
        buf = _text(el.text)
        title_el, title = self.title_of(el)

        for c in el:
            if not _is_element(c):
                buf += _text(c.tail)
                continue
            if self.structural(c):
                paragraphs.append(buf)
                children.append((c, f"{path}/{_path_parts(c)}"))
                buf = _text(c.tail)
                continue
            inner = self.all_text(c)
            inline = c is not title_el and (buf.strip() != "" or _text(c.tail).strip() != "")
            if inline:
                sep = self.sep(c, inner)
                buf += sep + inner + sep + _text(c.tail)
            elif _children(c) and not self.own_text(c):
                # 글자 없이 요소만 감싼 요소(`<item><p>…</p></item>`)는 앞뒤에 글자가 없으면 구역이다.
                paragraphs.append(buf)
                children.append((c, f"{path}/{_path_parts(c)}"))
                buf = _text(c.tail)
            else:
                paragraphs.append(buf)
                paragraphs.append(inner)
                buf = _text(c.tail)
        paragraphs.append(buf)

        sec = text_section(index=index, path=path, title=title, level=level, parent=parent, paragraphs=paragraphs)
        self.sections[index] = sec
        for c, cpath in children:
            self.section(c, cpath, level + 1, sec.section_id)

    def table(self, el: etree._Element, path: str, level: int, parent: str | None) -> None:
        index = len(self.sections)
        self.sections.append(ParsedSection("", path, None, level, parent, "table", ""))
        caption: list[str] = []
        rows: list[RowIn] = []
        _, title = self.title_of(el)
        loose: list[str] = [_text(el.text)]

        def take_rows(container: etree._Element, in_thead: bool) -> None:
            for c in container:
                if not _is_element(c):
                    loose.append(_text(c.tail))
                    continue
                name = _lname(c)
                if name == "tr":
                    cells = []
                    for td in c:
                        if _is_element(td) and _lname(td) in ("td", "th"):
                            cells.append(CellIn(
                                text=self.all_text(td),
                                rowspan=_int(td.get("rowspan")),
                                colspan=_int(td.get("colspan")),
                                th=_lname(td) == "th",
                            ))
                    rows.append(RowIn(cells=cells, in_thead=in_thead))
                elif name in _ROW_CONTAINERS and container is el:
                    take_rows(c, in_thead=(name == "thead"))
                elif name in _IGNORED_IN_TABLE:
                    pass
                else:
                    # caption과, 행이 아닌 글자 자식은 표 설명과 주석이다.
                    caption.append(self.all_text(c))
                loose.append(_text(c.tail))

        take_rows(el, in_thead=False)
        cap = [*caption, *loose] if caption else loose
        # 설명은 문서 순서를 지키되 caption 요소를 앞에 둔다.
        table = build_table(rows)
        fallback = [[cell.text for cell in r.cells] for r in rows]
        sec = table_section(index=index, path=path, title=title, level=level, parent=parent,
                            caption=cap, table=table, fallback_rows=fallback)
        self.sections[index] = sec


def parse(data: bytes, *, recover: bool = False) -> ParsedDoc:
    """`recover`면 형식이 어긋난 곳(짝 없는 `&`, 닫히지 않은 태그)을 건너뛰고 읽을 수 있는 만큼 읽는다."""
    if not data:
        raise IngestError("빈 파일이다")
    try:
        root = etree.fromstring(data, parser=_parser(recover))
    except etree.XMLSyntaxError as e:
        line = e.lineno if e.lineno is not None else "?"
        raise IngestError(f"XML을 읽지 못했다({line}번째 줄): {e.msg}") from None
    if root is None or not _is_element(root):
        raise IngestError("XML에 루트 요소가 없다")
    b = _Builder()
    try:
        b.section(root, _name(root), 1, None)
    except SectionLimitError as e:
        raise IngestError(str(e)) from None
    except RecursionError:
        raise IngestError("XML의 중첩이 너무 깊다") from None
    return ParsedDoc(sections=b.sections)


__all__ = ["parse", "TITLE_NAMES"]
