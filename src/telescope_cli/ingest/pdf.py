"""PDF. pypdf로 쪽마다 글자를 뽑아 쪽 하나를 구역 하나로 둔다.

- `path`는 `page[<쪽 번호>]`, `title`은 `null`, 모든 구역은 `kind: text`다. 표는 찾지 않는다.
- 쪽 안의 줄바꿈은 문단 경계로 보지 않는다(PDF의 줄은 조판의 줄이다). 빈 줄만 문단 경계다.
  그래서 XML·HTML의 같은 문장과 같은 정규화 텍스트, 같은 문장 단위 경계를 가진다.
- 글자 층 검사: 뽑은 글자가 없거나 쪽당 평균 글자 수(공백 제외)가 `MIN_CHARS_PER_PAGE`보다 적으면
  `fact_eligible: false`, `ineligible_reason: no_text_layer`다. 글자 인식(OCR)은 하지 않는다.
- 암호가 걸렸거나 읽을 수 없는 PDF는 `IngestError`다.
"""

from __future__ import annotations

import datetime as dt
import io
import logging
import re
from typing import Any

from . import IngestError
from .shape import ParsedDoc, SectionLimitError, text_section

MIN_CHARS_PER_PAGE = 20         # 미정: 글자 층으로 볼 쪽당 평균 글자 수(공백 제외)의 기준
MAX_PAGES = 9999                # 02의 구역 번호(s0001~s9999)
_PARA_RE = re.compile(r"\n\s*\n")
_PDF_DATE_RE = re.compile(r"(?:D:)?(\d{4})(\d{2})(\d{2})")


def _reader(data: bytes) -> Any:
    if not data:
        raise IngestError("빈 파일이다")
    if not data.lstrip()[:5] == b"%PDF-":
        raise IngestError("PDF가 아니다(파일 머리에 %PDF-가 없다)")
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
    except ImportError:   # pragma: no cover - 설치 문제
        raise IngestError("PDF를 읽으려면 pypdf가 필요하다") from None
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise IngestError("암호가 걸린 PDF다. 적재하지 않았다")
        _ = len(reader.pages)
    except IngestError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, OSError) as e:
        raise IngestError(f"PDF를 읽지 못했다: {type(e).__name__}") from None
    return reader


def _info(reader: Any) -> dict[str, Any]:
    try:
        return dict(reader.metadata or {})
    except Exception:  # noqa: BLE001 - 깨진 문서 정보는 없는 것으로 본다
        return {}


def hints(data: bytes) -> dict[str, str | None]:
    """연결 장치가 적재 전에 쓰는 문서 제목과 문서 정보의 작성일."""
    info = _info(_reader(data))
    title = info.get("/Title")
    date = None
    m = _PDF_DATE_RE.match(str(info.get("/CreationDate") or ""))
    if m:
        try:
            date = dt.date(*map(int, m.groups())).isoformat()
        except ValueError:
            date = None
    return {"title": (str(title).strip() or None) if title else None, "published_date": date}


def _page_text(page: Any) -> str:
    try:
        return page.extract_text() or ""
    except Exception:  # noqa: BLE001 - 글자를 뽑지 못한 쪽은 글자 없는 쪽이다
        return ""


def parse(data: bytes) -> ParsedDoc:
    reader = _reader(data)
    pages = list(reader.pages)
    if len(pages) > MAX_PAGES:
        raise IngestError(f"쪽이 {len(pages)}개다. 02의 구역 번호(s0001~s9999)를 넘는다")
    sections = []
    chars = 0
    try:
        for i, page in enumerate(pages):
            raw = _page_text(page)
            chars += len(re.sub(r"\s", "", raw))
            paragraphs = _PARA_RE.split(raw)
            sections.append(text_section(index=i, path=f"page[{i + 1}]", title=None, level=1, parent=None,
                                         paragraphs=paragraphs))
    except SectionLimitError as e:
        raise IngestError(str(e)) from None
    eligible = bool(pages) and chars / len(pages) >= MIN_CHARS_PER_PAGE
    return ParsedDoc(sections=sections, fact_eligible=eligible,
                     ineligible_reason=None if eligible else "no_text_layer")


__all__ = ["MIN_CHARS_PER_PAGE", "hints", "parse"]
