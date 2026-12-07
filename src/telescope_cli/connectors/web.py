"""웹 연결 장치: 사용자가 준 주소 하나의 응답을 받은 시각의 사본으로 받는다.

- 받는 것은 주소 하나의 응답뿐이다. 쪽 안의 링크, 그림, 스크립트, 스타일은 받지 않는다.
- `http`와 `https`만 받는다. 넘겨 가기는 `MAX_REDIRECTS`번까지 직접 따라가고, 매번 같은 검사를 한다.
- 루프백, 사설 대역, 링크 로컬 등 공인 주소가 아닌 곳으로 풀리는 주소는 거부한다. 내부망의 자료는 `tele add --label internal`로 넣는다.
- 응답 종류가 HTML이나 PDF가 아니거나 크기가 `MAX_BYTES`를 넘으면 거부한다.
- 받은 바이트가 원본이다(`raw/<doc_id>.html|.pdf`). 다시 받지 않는다. 출처 속성은 모두 `unknown`이다.
- 이 파일은 워크스페이스에 쓰지 않는다. 적재는 `ingest.store`가 한다.

검색(03의 U9): 사용자 설정 `[connectors.web]`의 `search`에 공급자 이름이 있을 때만 목록 조회를 한다.
- 공급자는 `SearchProvider` 하나를 더하는 것으로 늘린다(`PROVIDERS`). 첫 공급자는 네이버 검색 API(뉴스, 웹 문서)다.
  # 미정: U9 — 공급자 추가
- 키는 설정이 가리키는 환경 변수에서만 읽는다(`id_env`, `secret_env`). 키 값은 어디에도 남기지 않는다.
- 밖으로 보내는 것은 검색어뿐이다. 검색어의 표시 검사와 승인은 부르는 쪽(`actions.source`)이 한다.
- 결과는 주소 후보(`url`)다. 제목의 태그를 지우고, 발행일이 기준 시점보다 뒤인 결과는 버린다. 받기는 위의 사본 받기다.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import html as html_lib
import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from ..config import load_config, read_key
from ..ingest import IngestError
from ..ingest import html as ingest_html
from ..ingest import pdf as ingest_pdf
from .base import Candidate, Connector, ConnectorError, Fetched, FindQuery, env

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


# ---------------------------------------------------------------- 검색 공급자

SEARCH_DISPLAY = 20          # 미정: 검색어 하나, 끝점 하나에서 받는 결과 수
SEARCH_QUERIES_MAX = 5
CANDIDATES_MAX = 50
_TAG_RE = re.compile(r"<[^>]*>")


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str
    published_date: str | None     # YYYY-MM-DD. 공급자가 주지 않으면 None
    publisher: str | None          # 낸 곳(주소의 호스트)
    source_kind: str               # news | web


def clean_title(text: str | None) -> str:
    """공급자가 강조로 넣은 태그와 문자 참조를 지운다."""
    return re.sub(r"\s+", " ", html_lib.unescape(_TAG_RE.sub("", text or ""))).strip()


class SearchProvider:
    """검색 공급자 하나. 설정(`[connectors.web]`의 값)과 httpx 클라이언트를 받아 검색어 하나의 결과를 낸다."""

    name = ""
    #: (설정 열쇠, 기본 환경 변수 이름, 보일 이름)
    keys: tuple[tuple[str, str, str], ...] = ()

    def credentials(self, conf: dict[str, Any]) -> dict[str, str]:
        out, missing = {}, []
        for key, default, _ in self.keys:
            env_name = str(conf.get(key) or default)
            val = read_key(env_name)
            if val:
                out[key] = val
            else:
                missing.append(env_name)
        if missing:
            raise ConnectorError(
                f"{self.name} 검색 키가 없다. 환경 변수 {', '.join(missing)}에 값을 넣는다"
                f"(사용자 설정 [connectors.web]의 {', '.join(k for k, _, _ in self.keys)}가 이 이름을 가리킨다). 접속하지 않았다")
        return out

    def search(self, client: httpx.Client, query: str, creds: dict[str, str]) -> list[SearchHit]:
        raise NotImplementedError


def _pub_date(raw: Any) -> str | None:
    try:
        d = email.utils.parsedate_to_datetime(str(raw))
    except (TypeError, ValueError, IndexError):
        return None
    return d.date().isoformat() if d is not None else None


class NaverProvider(SearchProvider):
    """네이버 검색 API: 뉴스(`news.json`)와 웹 문서(`webkr.json`). 키는 머리 X-Naver-Client-Id/Secret으로 보낸다."""

    name = "naver"
    keys = (("id_env", "TELE_NAVER_ID", "Client ID"), ("secret_env", "TELE_NAVER_SECRET", "Client Secret"))
    BASE = "https://openapi.naver.com/v1/search"
    ENDPOINTS = (("news", "news.json"), ("web", "webkr.json"))

    def search(self, client: httpx.Client, query: str, creds: dict[str, str]) -> list[SearchHit]:
        headers = {"X-Naver-Client-Id": creds["id_env"], "X-Naver-Client-Secret": creds["secret_env"]}
        out: list[SearchHit] = []
        for kind, path in self.ENDPOINTS:
            r = client.get(f"{self.BASE}/{path}", params={"query": query, "display": SEARCH_DISPLAY, "start": 1,
                                                          "sort": "sim"}, headers=headers)
            if r.status_code != 200:
                raise ConnectorError(f"네이버 검색 응답 {r.status_code}: {path}")
            try:
                items = r.json().get("items") or []
            except (ValueError, AttributeError):
                raise ConnectorError("네이버 검색 응답을 JSON으로 읽지 못했다") from None
            for it in items:
                if not isinstance(it, dict):
                    continue
                url = str(it.get("originallink") or it.get("link") or "").strip()
                out.append(SearchHit(title=clean_title(it.get("title")), url=url,
                                     published_date=_pub_date(it.get("pubDate")) if it.get("pubDate") else None,
                                     publisher=(urlsplit(url).hostname or None), source_kind=kind))
        return out


#: 공급자 이름 → 공급자. 새 공급자는 여기에 더한다.
PROVIDERS: dict[str, SearchProvider] = {p.name: p for p in (NaverProvider(),)}


def _web_conf() -> dict[str, Any]:
    cfg = env().config if env().config is not None else load_config()
    return cfg.connector("web")


def _provider(conf: dict[str, Any]) -> SearchProvider | None:
    name = str(conf.get("search") or "").strip()
    if not name:
        return None
    p = PROVIDERS.get(name)
    if p is None:
        raise ConnectorError(f"알 수 없는 검색 공급자다: {name}. 쓸 수 있는 것: {', '.join(sorted(PROVIDERS))}")
    return p


class WebConnector(Connector):
    name = "web"
    free_text = True
    #: httpx 전송 계층. 테스트는 가짜 전송으로 바꾼다.
    transport: httpx.BaseTransport | None = None
    #: 호스트 이름 → IP 목록. 테스트는 가짜로 바꾼다.
    resolver: Callable[[str], list[str]] = staticmethod(_default_resolver)

    # ---- 규약

    def can_find(self, entity: Any, scope: Any) -> bool:
        """검색 공급자가 설정되어 있고 그 키가 환경 변수에 있을 때만 참이다. 개체의 식별자는 보지 않는다(검색어로 찾는다).
        키가 없으면 선택지에 올리지 않는다. 올리면 탐색이 조용히 실패하고 마디가 바깥을 찾은 것처럼 부재로 닫힌다."""
        try:
            conf = _web_conf()
            provider = _provider(conf)
            if provider is None:
                return False
            provider.credentials(conf)
        except (ConnectorError, ValueError):
            return False
        sources = scope.sources if hasattr(scope, "sources") else (scope or {}).get("sources")
        sources = list(sources or [])
        return not sources or self.name in sources

    def missing_keys(self) -> list[str]:
        """검색 공급자를 설정했는데 그 키가 비었으면 그 환경 변수 이름. 공급자가 없으면 빈 목록."""
        try:
            conf = _web_conf()
            provider = _provider(conf)
        except (ConnectorError, ValueError):
            return []
        if provider is None:
            return []
        return [str(conf.get(key) or default) for key, default, _ in provider.keys
                if not read_key(str(conf.get(key) or default))]

    def find(self, query: FindQuery) -> list[Candidate]:
        conf = _web_conf()
        provider = _provider(conf)
        if provider is None:
            return []       # 공급자가 없으면 사용자가 준 주소만 받는다
        qs = [q.strip() for q in query.queries if q and q.strip()][:SEARCH_QUERIES_MAX]
        if not qs:
            raise ConnectorError("검색어가 없다")
        creds = provider.credentials(conf)
        as_of = query.as_of or (env().ws.settings.as_of if env().ws is not None else None)
        out: list[Candidate] = []
        seen: set[str] = set()
        try:
            with httpx.Client(transport=self.transport, timeout=TIMEOUT,
                              headers={"User-Agent": USER_AGENT}) as client:
                for q in qs:
                    for h in provider.search(client, q, creds):
                        if h.url in seen or self.accepts(h.url, "url") is None:
                            continue
                        if as_of and h.published_date and h.published_date > as_of:
                            continue        # 기준 시점 이후의 결과는 후보로 두지 않는다
                        seen.add(h.url)
                        out.append(Candidate(self.name, "url", h.url, h.title or None, h.published_date,
                                             {"publisher": h.publisher, "provider": provider.name,
                                              "source_kind": h.source_kind}))
        except httpx.HTTPError as e:
            raise ConnectorError(f"검색 전송 실패({type(e).__name__})") from None
        return out[:CANDIDATES_MAX]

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
        # 검색 결과의 발행일(공급자가 준 날짜)은 문서 안의 표기 다음, 받은 날짜 앞에 둔다
        searched = bool(p.get("provider"))
        if p.get("published_date") or (candidate.published_date and not searched):
            date, source = p.get("published_date") or candidate.published_date, "user"
        elif hint.get("published_date"):
            date, source = hint["published_date"], "document"
        elif candidate.published_date:
            date, source = candidate.published_date, "search"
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
