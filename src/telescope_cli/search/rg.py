"""ripgrep으로 워크스페이스의 정규화 텍스트를 찾아 적중을 위치 문자열로 바꾼다.

- 글 구역의 적중은 적중 글자를 덮는 문장 단위다.
- 표 구역의 행 줄 적중은 그 행(`#s0013.r004`), 표 설명 줄의 적중은 문장 단위다.
- rg는 바이트 위치를 낸다. 텍스트 파일을 UTF-8로 읽어 글자 위치로 바꾼다.
- 검색어는 글자 그대로(`--fixed-strings`) 찾고 영문 대소문자는 가리지 않는다.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..ingest import shape
from ..workspace import Workspace
from . import catalog

INSTALL_HINT = "ripgrep(rg)이 없다. macOS는 `brew install ripgrep`, 그 밖은 https://github.com/BurntSushi/ripgrep 의 안내대로 설치한다"
MAX_QUERIES = 5


class SearchError(RuntimeError):
    """검색을 실행하지 못했다. 빈 결과와 다르다."""


class RgNotFound(SearchError):
    pass


@dataclass(frozen=True)
class Scope:
    doc_ids: tuple[str, ...] | None = None
    connectors: tuple[str, ...] | None = None
    published_from: str | None = None
    published_to: str | None = None


@dataclass
class Hit:
    query: str
    loc: str
    doc_id: str
    section_id: str
    text: str            # 적중한 문장 또는 행의 글자

    def as_dict(self) -> dict[str, Any]:
        return {"query": self.query, "loc": self.loc, "doc_id": self.doc_id, "section_id": self.section_id,
                "text": self.text}


@dataclass
class SearchResult:
    queries: list[str]
    counts: dict[str, int]
    hits: list[Hit] = field(default_factory=list)
    docs_searched: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "queries": self.queries,
            "hits_by_query": [{"query": q, "count": self.counts[q]} for q in self.queries],
            "hits": [h.as_dict() for h in self.hits],
            "docs_searched": self.docs_searched,
        }


def rg_path() -> str:
    path = shutil.which("rg")
    if path is None:
        raise RgNotFound(INSTALL_HINT)
    return path


def _check_queries(queries: Iterable[str]) -> list[str]:
    out: list[str] = []
    for q in queries:
        if not isinstance(q, str) or not q.strip():
            raise ValueError("빈 검색어는 쓸 수 없다")
        if "\n" in q or "\r" in q:
            raise ValueError("검색어에 줄바꿈을 넣을 수 없다")
        q = q.strip()
        if q not in out:
            out.append(q)
    if not out:
        raise ValueError("검색어를 하나 이상 준다")
    if len(out) > MAX_QUERIES:
        raise ValueError(f"검색어는 {MAX_QUERIES}개까지다")
    return out


def _run_rg(query: str, paths: list[str]) -> list[dict[str, Any]]:
    # --encoding none: 맨 앞의 U+FEFF를 BOM으로 떼지 않게 한다. 떼면 바이트 위치가 텍스트 파일과 어긋난다.
    cmd = [rg_path(), "--json", "--fixed-strings", "--ignore-case", "--no-config", "--no-ignore", "--encoding", "none",
           "--glob", "*.txt", "-e", query, "--", *paths]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        raise SearchError("rg가 120초 안에 끝나지 않았다") from None
    except OSError as e:
        raise SearchError(f"rg를 실행하지 못했다: {e.strerror}") from None
    if proc.returncode not in (0, 1):
        msg = proc.stderr.decode("utf-8", "replace").strip()
        raise SearchError(f"rg가 실패했다(종료 코드 {proc.returncode}): {msg}")
    events = []
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "match":
            events.append(ev["data"])
    return events


def _decode(field_: dict[str, Any]) -> bytes:
    if "text" in field_:
        return field_["text"].encode("utf-8")
    import base64
    return base64.b64decode(field_["bytes"])


class _SectionView:
    """구역 하나의 텍스트, 문장 단위, 표의 행 줄 위치."""

    def __init__(self, ws: Workspace, doc_id: str, section_id: str) -> None:
        self.doc_id, self.section_id = doc_id, section_id
        self.text = shape.load_text(ws, doc_id, section_id)
        self.raw = self.text.encode("utf-8")
        self.units = shape.load_units(ws, doc_id, section_id)
        tbl = shape.load_table(ws, doc_id, section_id)
        self.rows: list[tuple[int, int, str]] = []    # (시작 글자, 끝 글자, 행 번호)
        if tbl is not None and tbl["rows"]:
            n = len(tbl["rows"])
            lines = self.text.split("\n")
            pos = len("\n".join(lines[:-n])) + (1 if len(lines) > n else 0)
            for line, row in zip(lines[-n:], tbl["rows"]):
                self.rows.append((pos, pos + len(line), row["r"]))
                pos += len(line) + 1

    def char_at(self, byte_offset: int) -> int:
        return len(self.raw[:byte_offset].decode("utf-8", "replace"))

    def locate(self, start: int, end: int) -> list[tuple[str, str]]:
        """글자 범위 → [(위치 꼬리, 글자)]."""
        for rs, re_, rid in self.rows:
            if rs <= start < re_ + 1:
                return [(f"{self.section_id}.{rid}", self.text[rs:re_])]
        out = []
        for u in self.units:
            if u["start"] < max(end, start + 1) and start < u["end"]:
                out.append((f"{self.section_id}.{u['unit_id']}", self.text[u["start"]:u["end"]]))
        return out


def search(
    ws: Workspace,
    queries: Iterable[str],
    scope: Scope | None = None,
    include_after_as_of: bool = False,
) -> SearchResult:
    """검색어마다 rg를 한 번 돌린다. 적중은 (문서, 구역, 위치) 순으로 정렬하고 검색어마다 중복 위치를 합친다."""
    qs = _check_queries(queries)
    scope = scope or Scope()
    docs = catalog.list_docs(
        ws,
        doc_ids=scope.doc_ids,
        connectors=scope.connectors,
        published_from=scope.published_from,
        published_to=scope.published_to,
        include_after_as_of=include_after_as_of,
    )
    result = SearchResult(queries=qs, counts={q: 0 for q in qs}, docs_searched=len(docs))
    if not docs:
        return result
    rg_path()
    paths = [str(ws.text_dir(d["doc_id"])) for d in docs if ws.text_dir(d["doc_id"]).exists()]
    views: dict[tuple[str, str], _SectionView] = {}
    for q in qs:
        seen: set[str] = set()
        for ev in _run_rg(q, paths):
            path = _decode(ev["path"]).decode("utf-8", "replace")
            # .../docs/<doc_id>/text/<section_id>.txt
            parts = path.replace("\\", "/").split("/")
            if len(parts) < 3 or parts[-2] != "text":
                continue
            doc_id, section_id = parts[-3], parts[-1].removesuffix(".txt")
            key = (doc_id, section_id)
            if key not in views:
                try:
                    views[key] = _SectionView(ws, doc_id, section_id)
                except shape.LocError:
                    continue
            view = views[key]
            line_off = ev["absolute_offset"]
            for sm in ev.get("submatches", []):
                start = view.char_at(line_off + sm["start"])
                end = view.char_at(line_off + sm["end"])
                for tail, text in view.locate(start, end):
                    loc = f"{doc_id}#{tail}"
                    if loc in seen:
                        continue
                    seen.add(loc)
                    result.hits.append(Hit(query=q, loc=loc, doc_id=doc_id, section_id=section_id, text=text))
        result.counts[q] = len(seen)
    result.hits.sort(key=lambda h: (h.doc_id, h.section_id, _loc_key(h.loc), qs.index(h.query)))
    return result


def _loc_key(loc: str) -> tuple:
    tail = loc.split("#", 1)[1].split(".", 1)
    rest = tail[1] if len(tail) > 1 else ""
    # 문장(u)이 표의 행(r)보다 앞이다. 표 구역에서 설명이 행보다 앞에 오기 때문이다.
    return (0 if rest.startswith("u") else 1, rest)
