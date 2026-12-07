"""사용자가 넣는 파일. 목록 조회는 하지 않는다."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..ingest.store import FORMAT_EXT, FORMATS, detect_format
from ..labels import LABELS
from .base import Candidate, Connector, ConnectorError, Fetched, FindQuery


class LocalConnector(Connector):
    name = "local"

    def can_find(self, entity: Any, scope: Any) -> bool:
        return False

    def find(self, query: FindQuery) -> list[Candidate]:
        return []

    def accepts(self, ref: str, kind: str | None = None) -> Candidate | None:
        if kind not in (None, "file"):
            return None
        try:
            path = Path(ref).expanduser()
            if not path.is_file():
                return None
        except (OSError, ValueError):
            return None
        path = path.resolve()
        return Candidate(connector=self.name, kind="file", ref=str(path), title=path.name)

    def fetch(self, candidate: Candidate) -> list[Fetched]:
        if candidate.connector != self.name or candidate.kind != "file":
            raise ConnectorError("local은 파일 후보만 받는다")
        p = candidate.params
        path = Path(candidate.ref)
        try:
            with path.open("rb") as fh:
                head = fh.read(1024)
        except OSError as e:
            raise ConnectorError(f"{path.name}을 읽지 못했다: {e.strerror}") from None
        # 형식은 --format → 확장자 → 파일 머리 순으로 정한다
        fmt = p.get("fmt") or detect_format(path.name, head)
        if fmt is None:
            raise ConnectorError(f"{path.name}의 형식을 정하지 못했다. --format({', '.join(FORMATS)})으로 준다")
        if fmt not in FORMATS:
            raise ConnectorError(f"모르는 형식이다: {fmt!r}. 형식: {', '.join(FORMATS)}")
        ext = FORMAT_EXT[fmt]
        label = p.get("label")
        if label not in LABELS:
            raise ConnectorError("넣는 파일의 표시(--label public|internal)를 정한다. 기본값은 없다")
        date = p.get("published_date") or candidate.published_date
        if not date:
            raise ConnectorError("넣는 파일의 발행일(--date YYYY-MM-DD)을 정한다")
        try:
            data = path.read_bytes()
        except OSError as e:
            raise ConnectorError(f"{path.name}을 읽지 못했다: {e.strerror}") from None
        return [Fetched(
            data=data, ext=ext, fmt=fmt,
            title=p.get("title") or path.name,
            published_date=date, label=label,
            entity=p.get("entity"), entity_code=p.get("entity_code"), period=p.get("period"),
            attrs={},  # 미정: U24 — 출처 속성은 unknown으로 둔다
            ref=path.name,
        )]
