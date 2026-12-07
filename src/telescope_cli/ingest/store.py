"""원본 보관, 중복 검사, `docs/<doc_id>/` 쓰기, 문서 정보(02의 "문서").

반쪽 문서를 남기지 않는다. 임시 폴더에 모두 쓴 뒤 원본을 저장하고, 마지막에 임시 폴더의 이름을 바꾼다.
어느 단계든 실패하면 임시 폴더와 이번에 쓴 원본 사본을 지운다. 이미 적재한 문서와 `raw/`의 파일은 고치지 않는다.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from .. import ids, jsonl
from ..labels import LABELS
from ..workspace import Workspace
from . import IngestError, html, pdf, xml_dart, xml_generic
from .normalize import NORM_VERSION
from .shape import ParsedDoc

PARSERS: dict[str, Callable[..., ParsedDoc]] = {
    "xml_generic": xml_generic.parse,
    "xml_dart": xml_dart.parse,
    "html": html.parse,
    "pdf": pdf.parse,
}
FORMATS = tuple(PARSERS)
#: 형식마다 `raw/`의 확장자.
FORMAT_EXT = {"xml_generic": "xml", "xml_dart": "xml", "html": "html", "pdf": "pdf"}
_EXT_FORMAT = {".xml": "xml_generic", ".html": "html", ".htm": "html", ".xhtml": "html", ".pdf": "pdf"}


def detect_format(name: str, head: bytes) -> str | None:
    """확장자와 파일 머리로 형식을 정한다. 정하지 못하면 None."""
    suffix = Path(name).suffix.lower()
    if suffix in _EXT_FORMAT:
        return _EXT_FORMAT[suffix]
    h = head[:1024].lstrip().lower()
    if h.startswith(b"%pdf-"):
        return "pdf"
    if h.startswith(b"<!doctype html") or b"<html" in h:
        return "html"
    if h.startswith(b"<?xml") or h.startswith(b"<"):
        return "xml_generic"
    return None


def _parse(fmt: str, data: bytes, charset: str | None) -> ParsedDoc:
    # 글자 집합은 HTML만 받는다(응답 머리 → 문서의 선언). XML은 문서의 선언, PDF는 글자 집합이 없다.
    if fmt == "html":
        return html.parse(data, charset=charset)
    return PARSERS[fmt](data)

ATTR_VALUES: dict[str, tuple[Any, ...]] = {
    "author_role": ("party", "auditor", "regulator", "third_party", "unknown"),
    "primary": (True, False, "unknown"),
    "assurance": ("audited", "reviewed", "none", "unknown"),
    "basis": ("consolidated", "separate", "unknown"),
}
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
PERIOD_RE = re.compile(
    r"\d{4}|\d{4}H[12]|\d{4}Q[1-4]|\d{4}-\d{2}-\d{2}|\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}"
)
_EXT_RE = re.compile(r"[a-z0-9]{1,8}")


@dataclass
class IngestResult:
    doc_id: str
    duplicate: bool
    after_as_of: bool
    title: str | None
    sections: int = 0
    units: int = 0
    tables: int = 0
    text_tables: int = 0
    # 중복일 때 저장된 값. 요청과 다르면 아무것도 바꾸지 않고 알리는 데 쓴다.
    stored_label: str | None = None
    stored_published_date: str | None = None
    fact_eligible: bool = True
    ineligible_reason: str | None = None


def check_date(value: str, what: str = "발행일") -> str:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        raise IngestError(f"{what}은 YYYY-MM-DD다: {value!r}")
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        raise IngestError(f"없는 날짜다: {value!r}") from None
    return value


def check_period(value: str | None) -> str | None:
    if value is None:
        return None
    if not PERIOD_RE.fullmatch(value):
        raise IngestError(f"기간은 YYYY, YYYYHn, YYYYQn, YYYY-MM-DD, YYYY-MM-DD/YYYY-MM-DD 중 하나다: {value!r}")
    for part in value.split("/"):
        if "-" in part:
            check_date(part, "기간의 날짜")
    if "/" in value:
        a, b = value.split("/")
        if b < a:
            raise IngestError(f"기간의 끝이 시작보다 앞이다: {value!r}")
    return value


def _attrs(given: dict[str, Any] | None) -> dict[str, Any]:
    given = dict(given or {})
    amends = given.pop("amends", None)
    unknown = sorted(set(given) - set(ATTR_VALUES))
    if unknown:
        raise IngestError(f"모르는 출처 속성이다: {', '.join(unknown)}")
    out: dict[str, Any] = {}
    for key, allowed in ATTR_VALUES.items():
        value = given.get(key, "unknown")
        if value not in allowed or (isinstance(value, bool) and key != "primary"):
            raise IngestError(f"출처 속성 {key}의 값이 틀렸다: {value!r}")
        out[key] = value
    if amends is not None and not re.fullmatch(ids.DOC_RE, str(amends)):
        raise IngestError(f"amends는 문서 식별자다: {amends!r}")
    out["amends"] = amends
    return out


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_by_sha(ws: Workspace, sha: str) -> str | None:
    for doc in ws.doc_ids():
        meta = ws.meta_file(doc)
        if not meta.exists():
            continue
        try:
            if json.loads(meta.read_text(encoding="utf-8")).get("sha256") == sha:
                return doc
        except json.JSONDecodeError:
            continue
    return None


@contextmanager
def _ingest_lock(ws: Workspace) -> Iterator[None]:
    """적재는 워크스페이스마다 한 번에 하나다. 중복 검사와 이름 바꾸기 사이에 다른 적재가 끼지 않는다."""
    ws.docs_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(ws.docs_dir / ".ingest.lock", os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _write_doc(tmp: Path, meta: dict[str, Any], parsed: ParsedDoc) -> None:
    (tmp / "tables").mkdir(parents=True)
    (tmp / "text").mkdir()
    sections, units = [], []
    for s in parsed.sections:
        sections.append({
            "section_id": s.section_id, "path": s.path, "title": s.title, "level": s.level,
            "parent": s.parent, "kind": s.kind, "unit_count": len(s.units), "char_count": len(s.text),
        })
        for uid, (start, end), nums in zip(s.unit_ids, s.units, s.numbers):
            units.append({"section_id": s.section_id, "unit_id": uid, "start": start, "end": end, "numbers": nums})
        (tmp / "text" / f"{s.section_id}.txt").write_text(s.text, encoding="utf-8")
        if s.table is not None:
            jsonl.append_many(tmp / "tables" / f"{s.section_id}.jsonl", s.table.records(s.section_id, s.unit_ids))
    jsonl.append_many(tmp / "sections.jsonl", sections)
    jsonl.append_many(tmp / "units.jsonl", units)
    (tmp / "units.jsonl").touch()
    (tmp / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def ingest(
    ws: Workspace,
    data: bytes,
    *,
    connector: str,
    fmt: str,
    ext: str,
    title: str | None,
    label: str,
    published_date: str,
    entity: str | None = None,
    entity_code: str | None = None,
    period: str | None = None,
    attrs: dict[str, Any] | None = None,
    ref: str | None = None,
    url: str | None = None,
    fetched_at: str | None = None,
    parse_data: bytes | None = None,
    charset: str | None = None,
) -> IngestResult:
    """원본 `data`를 보관하고 `parse_data`(없으면 `data`)를 파싱해 문서를 만든다."""
    if not isinstance(data, (bytes, bytearray)):
        raise IngestError("원본은 바이트여야 한다")
    if fmt not in PARSERS:
        raise IngestError(f"모르는 형식이다: {fmt!r}. 형식: {', '.join(FORMATS)}")
    if label not in LABELS:
        raise IngestError(f"표시는 public 또는 internal이다: {label!r}")
    ext = ext.lstrip(".").lower()
    if not _EXT_RE.fullmatch(ext):
        raise IngestError(f"확장자가 틀렸다: {ext!r}")
    check_date(published_date)
    check_period(period)
    attrs_full = _attrs(attrs)
    as_of = ws.settings.as_of

    sha = _sha256(bytes(data))
    doc_id = ids.doc_id(connector, published_date, sha)
    after = published_date > as_of

    with _ingest_lock(ws):
        same = find_by_sha(ws, sha)
        if same is not None:
            meta = json.loads(ws.meta_file(same).read_text(encoding="utf-8"))
            return IngestResult(doc_id=same, duplicate=True, after_as_of=meta.get("published_date", "") > as_of,
                                title=meta.get("title"), stored_label=meta.get("label"),
                                stored_published_date=meta.get("published_date"),
                                fact_eligible=meta.get("fact_eligible", True) is not False,
                                ineligible_reason=meta.get("ineligible_reason"))
        if ws.doc_dir(doc_id).exists():
            raise IngestError(f"문서 식별자 {doc_id}가 이미 다른 원본에 쓰였다")

        tmp = ws.docs_dir / f".tmp-{doc_id}-{os.getpid()}"
        raw = ws.raw_path(doc_id, ext)
        part = raw.with_name(f".{raw.name}.part")
        raw_written = False
        try:
            parsed = _parse(fmt, bytes(parse_data) if parse_data is not None else bytes(data), charset)
            text_sha = _sha256(parsed.text.encode("utf-8"))
            meta = {
                "doc_id": doc_id, "connector": connector, "format": fmt, "title": title, "label": label,
                "entity": entity, "entity_code": entity_code, "published_date": published_date, "period": period,
                "attrs": attrs_full, "ref": ref, "url": url, "fetched_at": fetched_at,
                "fact_eligible": parsed.fact_eligible, "ineligible_reason": parsed.ineligible_reason,
                "after_as_of": after,
                "sha256": sha, "text_sha256": text_sha, "norm_version": NORM_VERSION, "added_at": jsonl.now_utc(),
            }
            if tmp.exists():
                shutil.rmtree(tmp)
            _write_doc(tmp, meta, parsed)
            if raw.exists():
                if _sha256(raw.read_bytes()) != sha:
                    raise IngestError(f"{raw}가 이미 있고 내용이 다르다. raw/의 파일은 고치지 않는다")
            else:
                ws.raw_dir.mkdir(parents=True, exist_ok=True)
                raw_written = True  # 쓰기 도중 실패해도 지우도록 먼저 표시한다
                part.write_bytes(bytes(data))
                os.replace(part, raw)
            os.rename(tmp, ws.doc_dir(doc_id))
        except BaseException as e:
            shutil.rmtree(tmp, ignore_errors=True)
            part.unlink(missing_ok=True)
            if raw_written:
                raw.unlink(missing_ok=True)
            if isinstance(e, IngestError):
                raise
            if isinstance(e, Exception):
                raise IngestError(f"적재하지 못했다: {e}") from e
            raise

    return IngestResult(
        doc_id=doc_id, duplicate=False, after_as_of=after, title=title,
        sections=len(parsed.sections),
        units=sum(len(s.units) for s in parsed.sections),
        tables=sum(1 for s in parsed.sections if s.table is not None),
        text_tables=sum(1 for s in parsed.sections if s.table_fallback),
        fact_eligible=parsed.fact_eligible, ineligible_reason=parsed.ineligible_reason,
    )
