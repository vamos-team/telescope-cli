"""연결 장치 규약(01의 "연결 장치").

모든 연결 장치는 같은 넷을 따른다: `can_find`, `find`, `accepts`, `fetch`. 규약 밖의 공개 함수를 두지 않는다.
연결 장치는 워크스페이스에 쓰지 않는다. 쓰는 것은 `ingest.store`다.
`loop`와 `ops`는 `registered()`의 목록에 `can_find`와 `accepts`를 물을 뿐, 연결 장치의 이름이나 식별자 형식으로 가르지 않는다.
"""

from __future__ import annotations

import contextvars
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

CANDIDATE_KINDS = ("filing", "financials", "url", "file")

# 사용자가 준 속성을 후보에 실을 때 쓰는 `Candidate.params`의 열쇠. 연결 장치는 이 값이 있으면 따른다.
USER_PARAMS = ("label", "published_date", "title", "entity", "entity_code", "period", "fmt")


@dataclass(frozen=True)
class FindQuery:
    entity_code: str | None = None
    period_from: str | None = None
    period_to: str | None = None
    queries: tuple[str, ...] = ()
    codes: tuple[tuple[str, str], ...] = ()   # 개체의 확정된 외부 식별자. 무엇을 쓸지는 연결 장치가 고른다
    as_of: str | None = None          # 조회의 끝 날짜는 이 날을 넘지 않는다


@dataclass(frozen=True)
class Candidate:
    connector: str
    kind: str
    ref: str
    title: str | None = None
    published_date: str | None = None
    params: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in CANDIDATE_KINDS:
            raise ValueError(f"후보 종류는 {', '.join(CANDIDATE_KINDS)} 중 하나다: {self.kind!r}")


@dataclass(frozen=True)
class Fetched:
    data: bytes
    ext: str
    fmt: str
    title: str | None
    published_date: str
    label: str
    entity: str | None = None
    entity_code: str | None = None
    period: str | None = None
    attrs: dict[str, Any] = field(default_factory=dict)
    ref: str | None = None
    url: str | None = None
    fetched_at: str | None = None
    parse_data: bytes | None = None
    code_key: str | None = None        # `entity_code`를 개체의 `codes`에 넣을 때의 키. 없으면 `entity_code`
    charset: str | None = None         # 응답 머리가 밝힌 글자 집합(HTML). 문서의 선언보다 앞선다
    date_source: str | None = None     # 발행일을 얻은 곳: user | document | search | fetched. 적재 요약에만 쓴다


@dataclass(frozen=True)
class CodeCandidate:
    """식별자 찾기(`lookup`)가 낸 후보 하나. 연결 장치가 받은 목록 안에서 이름을 맞춰 본 결과다."""

    key: str
    value: str
    name: str
    extra: dict[str, str] = field(default_factory=dict)   # 함께 확정할 식별자(예: 종목 코드)


@dataclass(frozen=True)
class ConnectorEnv:
    """연결 장치가 읽기만 하는 문맥: 워크스페이스(이미 적재한 문서, 기준 시점)와 사용자 설정(키 환경 변수 이름)."""

    ws: Any = None
    config: Any = None


_ENV: contextvars.ContextVar[ConnectorEnv] = contextvars.ContextVar("connector_env", default=ConnectorEnv())


@contextmanager
def using(ws: Any = None, config: Any = None) -> Iterator[ConnectorEnv]:
    """연결 장치를 부르는 쪽이 문맥을 건다. 연결 장치는 `env()`로 읽는다."""
    token = _ENV.set(ConnectorEnv(ws=ws, config=config))
    try:
        yield _ENV.get()
    finally:
        _ENV.reset(token)


def env() -> ConnectorEnv:
    return _ENV.get()


class ConnectorError(ValueError):
    """후보를 받지 못했거나 연결 장치가 받을 수 없는 요청이다."""


class Connector(ABC):
    name: str = ""
    #: 검색어로 찾는 장치인가. 참이면 개체의 외부 식별자 없이 `can_find(None, 범위)`로 물을 수 있고,
    #: `find`는 `FindQuery.queries`의 글을 밖으로 보낸다. 부르는 쪽은 이 값으로만 가르고 이름으로 가르지 않는다.
    free_text: bool = False

    @abstractmethod
    def can_find(self, entity: Any, scope: Any) -> bool:
        """이 개체와 범위로 목록 조회를 할 수 있는가."""

    @abstractmethod
    def find(self, query: FindQuery) -> list[Candidate]:
        """목록 조회. 결과는 수집 후보다."""

    @abstractmethod
    def accepts(self, ref: str, kind: str | None = None) -> Candidate | None:
        """사용자가 준 식별자나 주소가 이 연결 장치의 것이면 후보로 바꾼다."""

    @abstractmethod
    def fetch(self, candidate: Candidate) -> list[Fetched]:
        """후보 하나를 받는다. 문서 여럿이 될 수 있다."""

    def missing_keys(self) -> list[str]:
        """설정이 쓰라고 한 키가 든 환경 변수 가운데 비어 있는 것의 이름. 값은 보지 않고 남기지 않는다.
        부르는 쪽은 `using`으로 설정을 건다. 키가 필요 없는 장치는 빈 목록이다."""
        return []


_REGISTRY: dict[str, Connector] = {}


def register(connector: Connector) -> Connector:
    if not connector.name:
        raise ValueError("연결 장치에는 이름이 있어야 한다")
    _REGISTRY[connector.name] = connector
    return connector


def registered() -> list[Connector]:
    return list(_REGISTRY.values())


def by_name(name: str) -> Connector | None:
    return _REGISTRY.get(name)


def unregister(name: str) -> None:
    _REGISTRY.pop(name, None)


def can_lookup(conn: Connector) -> bool:
    """식별자를 찾을 수 있는 장치인가(`lookup(name, type, offline=...)`을 가진다)."""
    return callable(getattr(conn, "lookup", None))
