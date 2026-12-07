"""연결 장치. 출처 하나를 찾고 받는다. 이 패키지만 외부 자료에 접속한다."""

from .base import (Candidate, CodeCandidate, Connector, ConnectorError, Fetched, FindQuery, by_name, can_lookup,
                   register, registered, using)
from .dart import DartConnector
from .local import LocalConnector
from .web import WebConnector

register(LocalConnector())
register(DartConnector())
register(WebConnector())

__all__ = ["Candidate", "CodeCandidate", "Connector", "ConnectorError", "Fetched", "FindQuery", "by_name", "can_lookup",
           "register", "registered", "using"]
