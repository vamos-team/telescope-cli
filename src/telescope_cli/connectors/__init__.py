"""연결 장치. 출처 하나를 찾고 받는다. 이 패키지만 외부 자료에 접속한다."""

from .base import Candidate, Connector, ConnectorError, Fetched, FindQuery, register, registered
from .local import LocalConnector

register(LocalConnector())

__all__ = ["Candidate", "Connector", "ConnectorError", "Fetched", "FindQuery", "register", "registered"]
