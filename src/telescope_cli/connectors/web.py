"""웹 연결 장치: 사용자가 준 주소 하나의 응답을 받은 시각의 사본으로 받는다.

- 받는 것은 주소 하나의 응답뿐이다. 쪽 안의 링크, 그림, 스크립트, 스타일은 받지 않는다.
- `http`와 `https`만 받는다. 넘겨 가기는 `MAX_REDIRECTS`번까지 직접 따라가고, 매번 같은 검사를 한다.
- 루프백, 사설 대역, 링크 로컬 등 공인 주소가 아닌 곳으로 풀리는 주소는 거부한다. 내부망의 자료는 `tele add --label internal`로 넣는다.
- 응답 종류가 HTML이나 PDF가 아니거나 크기가 `MAX_BYTES`를 넘으면 거부한다.
- 받은 바이트가 원본이다(`raw/<doc_id>.html|.pdf`). 다시 받지 않는다. 출처 속성은 모두 `unknown`이다.
- 이 파일은 워크스페이스에 쓰지 않는다. 적재는 `ingest.store`가 한다.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import socket
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from ..ingest import IngestError
from ..ingest import html as ingest_html
from ..ingest import pdf as ingest_pdf
from .base import Candidate, Connector, ConnectorError, Fetched, FindQuery

MAX_REDIRECTS = 5
MAX_BYTES = 20 * 1024 * 1024        # 미정: 받는 응답 하나의 크기 상한
TIMEOUT = 30.0
USER_AGENT = "telescope-cli"
_TYPES = {"text/html": "html", "application/xhtml+xml": "html", "application/pdf": "pdf"}
_REDIRECTS = {301, 302, 303, 307, 308}


def _now() -> dt.datetime:
    """받은 시각. 테스트는 바꿔 끼운다."""
    return dt.datetime.now(dt.timezone.utc)


def _default_resolver(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise ConnectorError(f"주소의 호스트를 풀지 못했다: {host} ({e.strerror})") from None
    return sorted({i[4][0] for i in infos})


def _public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    return a.is_global and not (a.is_loopback or a.is_private or a.is_link_local or a.is_multicast
                                or a.is_reserved or a.is_unspecified)


class WebConnector(Connector):
    name = "web"
    #: httpx 전송 계층. 테스트는 가짜 전송으로 바꾼다.
    transport: httpx.BaseTransport | None = None
    #: 호스트 이름 → IP 목록. 테스트는 가짜로 바꾼다.
    resolver: Callable[[str], list[str]] = staticmethod(_default_resolver)

    # ---- 규약

    def can_find(self, entity: Any, scope: Any) -> bool:
        # 미정: U9 — 검색 수단이 없다. 사용자가 준 주소만 받으므로 목록 조회를 하지 않는다
        return False

    def find(self, query: FindQuery) -> list[Candidate]:
        return []   # 미정: U9

    def accepts(self, ref: str, kind: str | None = None) -> Candidate | None:
        if kind not in (None, "url"):
            return None
        ref = (ref or "").strip()
        if urlsplit(ref).scheme.lower() not in ("http", "https") or not urlsplit(ref).hostname:
            return None
        return Candidate(connector=self.name, kind="url", ref=ref, title=None)

    def fetch(self, candidate: Candidate) -> list[Fetched]:
        if candidate.connector != self.name or candidate.kind != "url":
            raise ConnectorError("web은 주소 후보만 받는다")
        p = candidate.params
        data, final, fmt, charset = self._get(candidate.ref)
        now = _now()
        fetched_at = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        try:
            hint = ingest_html.hints(data, charset) if fmt == "html" else ingest_pdf.hints(data)
        except IngestError as e:
            raise ConnectorError(f"받은 응답을 읽지 못했다: {e}") from None
        # 미정: U38 — 발행일은 --date → 문서 안의 발행일 표기 → 받은 날짜 순이다.
        # 받은 날짜로 둔 문서는 기준 시점이 그보다 앞이면 after_as_of가 되어 근거로 쓰지 못한다
        if p.get("published_date") or candidate.published_date:
            date, source = p.get("published_date") or candidate.published_date, "user"
        elif hint.get("published_date"):
            date, source = hint["published_date"], "document"
        else:
            date, source = now.date().isoformat(), "fetched"
        return [Fetched(
            data=data, ext=fmt, fmt=fmt,
            title=p.get("title") or hint.get("title") or final,
            published_date=date, label="public",
            entity=p.get("entity"), entity_code=p.get("entity_code"), period=p.get("period"),
            attrs={},   # 출처 속성은 모두 unknown. 쪽의 글에서 작성 주체를 짐작하지 않는다
            ref=candidate.ref, url=final, fetched_at=fetched_at, charset=charset, date_source=source,
        )]

    # ---- 전송

    def _check(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme.lower() not in ("http", "https"):
            raise ConnectorError(f"http와 https만 받는다: {parts.scheme or '-'}")
        host = parts.hostname
        if not host:
            raise ConnectorError("주소에 호스트가 없다")
        if parts.username or parts.password:
            raise ConnectorError("로그인 정보가 든 주소는 받지 않는다")
        try:
            ips = [str(ipaddress.ip_address(host))]
        except ValueError:
            ips = list(self.resolver(host))
        if not ips:
            raise ConnectorError(f"주소의 호스트를 풀지 못했다: {host}")
        bad = [ip for ip in ips if not _public(ip)]
        if bad:
            raise ConnectorError(
                f"공인 주소가 아닌 곳(루프백, 사설 대역, 링크 로컬 등)으로 풀리는 주소는 받지 않는다: {host}. "
                "내부망의 자료는 tele add --label internal로 넣는다")

    def _get(self, url: str) -> tuple[bytes, str, str, str | None]:
        try:
            with httpx.Client(transport=self.transport, timeout=TIMEOUT, follow_redirects=False,
                              headers={"User-Agent": USER_AGENT}) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    self._check(url)
                    with client.stream("GET", url) as r:
                        if r.status_code in _REDIRECTS and r.headers.get("location"):
                            url = str(r.url.join(r.headers["location"]))
                            continue
                        if r.status_code != 200:
                            raise ConnectorError(f"응답 {r.status_code}: 받지 못했다")
                        ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
                        fmt = _TYPES.get(ctype)
                        if fmt is None:
                            raise ConnectorError(f"받는 응답 종류는 HTML과 PDF뿐이다: {ctype or '없음'}")
                        length = r.headers.get("content-length")
                        if length and length.isdigit() and int(length) > MAX_BYTES:
                            raise ConnectorError(f"응답이 크기 상한({MAX_BYTES}바이트)을 넘는다")
                        buf = bytearray()
                        for chunk in r.iter_bytes():
                            buf.extend(chunk)
                            if len(buf) > MAX_BYTES:
                                raise ConnectorError(f"응답이 크기 상한({MAX_BYTES}바이트)을 넘는다")
                        return bytes(buf), str(r.url), fmt, r.charset_encoding
                raise ConnectorError(f"넘겨 가기가 {MAX_REDIRECTS}번을 넘는다")
        except httpx.HTTPError as e:
            raise ConnectorError(f"전송 실패({type(e).__name__})") from None
