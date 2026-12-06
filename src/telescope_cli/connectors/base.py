"""연결 장치 규약(01의 "연결 장치").

모든 연결 장치는 같은 넷을 따른다: `can_find`, `find`, `accepts`, `fetch`. 규약 밖의 공개 함수를 두지 않는다.
연결 장치는 워크스페이스에 쓰지 않는다. 쓰는 것은 `ingest.store`다.
`loop`와 `ops`는 `registered()`의 목록에 `can_find`와 `accepts`를 물을 뿐, 연결 장치의 이름이나 식별자 형식으로 가르지 않는다.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

CANDIDATE_KINDS = ("filing", "financials", "url", "file")

# 사용자가 준 속성을 후보에 실을 때 쓰는 `Candidate.params`의 열쇠. 연결 장치는 이 값이 있으면 따른다.
USER_PARAMS = ("label", "published_date", "title", "entity", "entity_code", "period", "fmt")


@dataclass(frozen=True)
class FindQuery:
    entity_code: str | None = None
    period_from: str | None = None
    period_to: str | None = None
    queries: tuple[str, ...] = ()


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


class ConnectorError(ValueError):
    """후보를 받지 못했거나 연결 장치가 받을 수 없는 요청이다."""


class Connector(ABC):
    name: str = ""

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


_REGISTRY: dict[str, Connector] = {}


def register(connector: Connector) -> Connector:
    if not connector.name:
        raise ValueError("연결 장치에는 이름이 있어야 한다")
    _REGISTRY[connector.name] = connector
    return connector


def registered() -> list[Connector]:
    return list(_REGISTRY.values())
