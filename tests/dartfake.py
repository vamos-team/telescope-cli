"""가짜 OpenDART(httpx.MockTransport). 지어낸 고정 자료(`tests/fixtures/dart`)만 돌려준다. 네트워크를 쓰지 않는다."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest

from telescope_cli.connectors import base as cbase

FIX = Path(__file__).parent / "fixtures" / "dart"
DART_KEY = "dart-FAKE-KEY-0123456789"
KEY_ENV = "TELE_DART_KEY"


def fx(name: str) -> bytes:
    return (FIX / name).read_bytes()


class FakeDart:
    """경로마다 고정 자료. `list_rows`를 주면 `page_count`로 쪽을 나눠 낸다. 받은 요청은 `requests`에 남는다."""

    def __init__(self, *, list_name: str = "list.json", page_size: int | None = None,
                 fail: Callable[[httpx.Request], httpx.Response | None] | None = None,
                 list_rows: list[dict[str, Any]] | None = None):
        self.list_rows = list_rows
        self.requests: list[httpx.Request] = []
        self.list_name = list_name
        self.page_size = page_size
        self.fail = fail
        self.fin_rcept = {"11011": "20260315000456", "11012": "20260814000077"}
        self.documents = {"20261114000123": "document.zip", "20261125000999": "document_amended.zip"}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.fail is not None:
            r = self.fail(req)
            if r is not None:
                return r
        path = req.url.path.rsplit("/", 1)[-1]
        q = dict(req.url.params)
        if path == "list.json":
            data = json.loads(fx(self.list_name))
            if self.list_rows is not None:   # 실제 API처럼 접수일(bgn_de~end_de)로 거른다
                lo, hi = q.get("bgn_de", "00000000"), q.get("end_de", "99999999")
                data = {**data, "total_page": 1,
                        "list": [r for r in self.list_rows if lo <= r["rcept_dt"] <= hi]}
            if self.page_size and data.get("list"):
                rows = data["list"]
                n = int(q.get("page_no", 1))
                pages = (len(rows) + self.page_size - 1) // self.page_size
                data = {**data, "page_no": n, "total_page": pages,
                        "list": rows[(n - 1) * self.page_size:n * self.page_size]}
            return httpx.Response(200, content=json.dumps(data, ensure_ascii=False).encode())
        if path == "document.xml":
            name = self.documents.get(q.get("rcept_no", ""))
            if name is None:
                return httpx.Response(200, content=b'<?xml version="1.0"?><result><status>014</status></result>')
            return httpx.Response(200, content=fx(name))
        if path == "fnlttSinglAcntAll.json":
            body = fx("fnltt.json" if q.get("fs_div") == "CFS" else "fnltt_ofs.json")
            if q.get("reprt_code") != "11014":   # 고정 자료는 3분기 응답이다. 다른 보고서는 코드와 연도만 바꾼다
                data = json.loads(body)
                for r in data["list"]:
                    r.update(reprt_code=q.get("reprt_code"), bsns_year=q.get("bsns_year"),
                             rcept_no=self.fin_rcept.get(q.get("reprt_code") or "", r["rcept_no"]))
                body = json.dumps(data, ensure_ascii=False).encode()
            return httpx.Response(200, content=body)
        if path == "corpCode.xml":
            return httpx.Response(200, content=fx("corpcode.zip"))
        return httpx.Response(404)

    def params(self) -> list[dict[str, Any]]:
        return [dict(r.url.params) for r in self.requests]

    def text(self) -> str:
        return "\n".join(str(r.url) for r in self.requests)


@pytest.fixture
def dart(monkeypatch: pytest.MonkeyPatch) -> FakeDart:
    fake = FakeDart()
    conn = cbase.by_name("dart")
    monkeypatch.setattr(conn, "transport", httpx.MockTransport(fake))
    monkeypatch.setenv(KEY_ENV, DART_KEY)
    return fake


def install(monkeypatch: pytest.MonkeyPatch, fake: FakeDart) -> FakeDart:
    monkeypatch.setattr(cbase.by_name("dart"), "transport", httpx.MockTransport(fake))
    monkeypatch.setenv(KEY_ENV, DART_KEY)
    return fake
