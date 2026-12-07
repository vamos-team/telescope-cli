"""OpenDART 연결 장치: 공시 목록, 원문 묶음, 재무제표 수치, 고유번호 목록.

- 키는 사용자 설정 `[connectors.dart].api_key_env`가 가리키는 환경 변수에서만 읽는다. 오류 글과 주소에서 키 값을 지운다.
- 밖으로 보내는 것은 고유번호, 날짜 범위, 공시 유형(한 글자), 접수번호, 사업연도와 보고서 코드뿐이다.
  회사 이름과 검색어는 보내지 않는다. 공시 유형은 검색어에서 코드가 고르므로 검색어의 표시를 따른다(`actions.source`가 본다).
- 이 파일은 워크스페이스에 쓰지 않는다. 적재는 `ingest.store`가 한다. 고유번호 목록만 워크스페이스 밖의 사용자 캐시에 둔다.
- 접수번호의 형식 검사와 보고서 종류 → 출처 속성 대응표는 이 파일에만 둔다.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx
from lxml import etree

from ..config import config_path, load_config, read_key
from .base import Candidate, CodeCandidate, Connector, ConnectorError, Fetched, FindQuery, env

BASE_URL = "https://opendart.fss.or.kr/api"
DEFAULT_KEY_ENV = "TELE_DART_KEY"      # 미정: 설정에 api_key_env가 없을 때의 이름(03의 예시 이름)
RCEPT_RE = re.compile(r"\d{14}")
CORP_CODE_RE = re.compile(r"\d{8}")
CANDIDATES_MAX = 50
PAGE_COUNT = 100
# 미정: 기간이 끝난 뒤 정기보고서가 접수되기까지의 유예(사업보고서 90일 + 여유). 접수일 창의 끝에 더한다
FILING_LAG_DAYS = 120
MAX_PAGES = 50
LOOKUP_MAX = 8
CACHE_SECONDS = 24 * 3600
_AMEND_RE = re.compile(r"^\s*\[[^\]]*정정[^\]]*\]\s*")
_YM_RE = re.compile(r"\((\d{4})\.(\d{2})\)")

#: 보고서 종류 → `assurance`(18). 감사를 받는 보고서, 검토를 받는 보고서, 그 밖. 표에 없는 종류만 `unknown`이다.
REPORT_ASSURANCE: dict[str, str] = {
    "사업보고서": "audited",
    "감사보고서": "audited",
    "연결감사보고서": "audited",
    "감사전재무제표미제출신고서": "none",
    "반기보고서": "reviewed",
    "분기보고서": "reviewed",
    "검토보고서": "reviewed",
    "반기검토보고서": "reviewed",
    "분기검토보고서": "reviewed",
    "주요사항보고서": "none",
    "증권신고서": "none",
    "투자설명서": "none",
    "기업설명회(IR)개최": "none",
    "공정공시": "none",
    "단일판매ㆍ공급계약체결": "none",
    "임원ㆍ주요주주특정증권등소유상황보고서": "none",
    "주식등의대량보유상황보고서": "none",
    "최대주주등소유주식변동신고서": "none",
}
#: 재무제표 수치를 함께 받을 수 있는 정기보고서와 OpenDART 보고서 코드.
_REGULAR = ("사업보고서", "반기보고서", "분기보고서")
_REPRT = {"year": "11011", "H1": "11012", "Q1": "11013", "Q3": "11014"}
_REPRT_KIND = {"11011": "사업보고서", "11012": "반기보고서", "11013": "분기보고서", "11014": "분기보고서"}
_FS_DIV = (("CFS", "consolidated", "연결재무제표"), ("OFS", "separate", "별도재무제표"))

#: 찾을 주제 → (검색어에 든 낱말, OpenDART 공시 유형 `pblntf_ty`, 보고서 이름에 든 낱말).
#: 검색어(마디 질문의 명사, 모델이 쓴 검색어)에 낱말이 들면 그 유형의 목록만 받아 보고서 이름으로 거른다.
#: 하나도 맞지 않으면 전과 같이 유형 없이 받는다. 유형: A 정기공시, B 주요사항보고, I 거래소공시.
#: 미정: 낱말과 유형의 짝은 임의로 정했다. 회사, 산업 이름을 넣지 않는다
FILING_TOPICS: tuple[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...] = (
    # 거래 상대방: 정기보고서의 주요 매출처, 특수관계자 거래 주석, 주요 계약
    (("매출처", "고객", "거래처", "거래상대", "특수관계자", "납품처", "공급처", "주요계약"),
     ("A",), ("사업보고서", "반기보고서", "분기보고서")),
    # 공급 계약과 수주
    (("공급계약", "판매계약", "수주", "계약금액", "계약상대방", "단일판매"),
     ("I",), ("공급계약", "판매")),
    # 자금 조달
    (("유상증자", "증자", "자금조달", "사채", "전환사채", "신주인수권", "교환사채", "차입"),
     ("B", "I"), ("유상증자", "사채", "신주인수권", "차입")),
    # 출자와 지분·영업 거래
    (("출자", "타법인", "지분취득", "주식취득", "영업양수", "영업양도", "합병", "분할", "처분"),
     ("B", "I"), ("타법인주식", "출자", "영업양수", "영업양도", "합병", "분할", "처분")),
    # 시설 투자
    (("시설투자", "설비투자", "신규시설", "증설", "투자금액"),
     ("I", "B"), ("시설투자", "유형자산")),
)


def filing_topics(queries: tuple[str, ...] | list[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """검색어 → (공시 유형들, 보고서 이름 낱말들). 맞는 주제가 없으면 빈 짝이다(결정적)."""
    hay = [re.sub(r"\s+", "", q) for q in queries if q and q.strip()]
    hay.append("".join(hay))          # 명사로 쪼개진 낱말(공급 + 계약)도 잇대어 본다
    types: list[str] = []
    names: list[str] = []
    for words, tys, nms in FILING_TOPICS:
        if any(w in h for w in words for h in hay if h):
            types += [t for t in tys if t not in types]
            names += [n for n in nms if n not in names]
    return tuple(types), tuple(names)


# ---------------------------------------------------------------- 보고서 이름


def base_title(title: str | None) -> str:
    """정정 표기를 뺀 제목."""
    return _AMEND_RE.sub("", title or "").strip()


def is_amended(title: str | None) -> bool:
    return bool(_AMEND_RE.match(title or ""))


def report_kind(title: str | None) -> str | None:
    """대응표의 열쇠 가운데 제목에 든 가장 긴 것."""
    t = re.sub(r"\s+", "", _YM_RE.sub("", base_title(title)))
    if t in REPORT_ASSURANCE:
        return t
    hits = [k for k in REPORT_ASSURANCE if k in t]
    return max(hits, key=len) if hits else None


def assurance_of(title: str | None) -> str:
    k = report_kind(title)
    return REPORT_ASSURANCE[k] if k else "unknown"


def period_of(title: str | None) -> str | None:
    """정기보고서의 제목(`분기보고서 (2026.09)`)에서 02의 기간. 모르면 None."""
    k = report_kind(title)
    m = _YM_RE.search(title or "")
    if k not in _REGULAR or m is None:
        return None
    year, month = m.group(1), int(m.group(2))
    if k == "사업보고서":
        return year
    if k == "반기보고서":
        return f"{year}H1"
    return f"{year}Q{(month - 1) // 3 + 1}"


def reprt_code(period: str | None) -> tuple[str, str] | None:
    """기간 → (사업연도, 보고서 코드). 연간, 반기, 1·3분기만."""
    if not period:
        return None
    m = re.fullmatch(r"(\d{4})(H1|Q1|Q3)?", period)
    if not m:
        return None
    return m.group(1), _REPRT["year" if m.group(2) is None else m.group(2)]


def _date(rcept_no: str) -> str:
    d = rcept_no[:8]
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}"


def _period_bounds(period: str | None, end: bool) -> str | None:
    """기간의 첫날 또는 끝날(YYYY-MM-DD)."""
    if not period:
        return None
    p = period.split("/")[-1 if end else 0]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p):
        return p
    m = re.fullmatch(r"(\d{4})(?:([HQ])(\d))?", p)
    if not m:
        return None
    y = int(m.group(1))
    if m.group(2) is None:
        return f"{y}-12-31" if end else f"{y}-01-01"
    n = int(m.group(3))
    months = 6 if m.group(2) == "H" else 3
    first = (n - 1) * months + 1
    if not end:
        return f"{y}-{first:02d}-01"
    last = first + months - 1
    nxt = dt.date(y + (last == 12), last % 12 + 1, 1)
    return (nxt - dt.timedelta(days=1)).isoformat()


def _in_period(row: dict[str, Any], p_from: str | None, p_to: str | None) -> bool:
    """행이 요청 기간에 드는가. 정기보고서는 제목의 기간으로, 그 밖은 접수일로 본다."""
    period = period_of(str(row.get("report_nm") or "").strip() or None)
    if period is not None:
        lo, hi = _period_bounds(period, False), _period_bounds(period, True)
    else:
        rc = str(row.get("rcept_no") or "")
        if not RCEPT_RE.fullmatch(rc):
            return False
        lo = hi = _date(rc)
    if lo is None or hi is None:
        return False
    return (p_from is None or lo >= p_from) and (p_to is None or hi <= p_to)


# ---------------------------------------------------------------- 키와 전송


def _config() -> Any:
    return env().config if env().config is not None else load_config()


def _key_env() -> str:
    return (_config().connector("dart").get("api_key_env") or DEFAULT_KEY_ENV)


def _redact(text: str, key: str | None) -> str:
    out = text
    if key:
        out = out.replace(key, "***")
    return re.sub(r"(crtfc_key=)[^&\s'\"]+", r"\1***", out)


def cache_dir() -> Path:
    """워크스페이스 밖의 사용자 캐시. 환경 변수 `TELE_CACHE`가 있으면 그 폴더."""
    root = os.environ.get("TELE_CACHE")
    return (Path(root) if root else config_path().parent / "cache") / "dart"


class DartConnector(Connector):
    name = "dart"
    #: httpx 전송 계층. 테스트는 가짜 전송으로 바꾼다.
    transport: httpx.BaseTransport | None = None

    # ---- 전송

    def _get(self, path: str, params: dict[str, Any]) -> bytes:
        env_name = _key_env()
        key = read_key(env_name)
        if not key:
            raise ConnectorError(f"OpenDART 키가 없다. 환경 변수 {env_name}에 키를 넣는다. 접속하지 않았다")
        try:
            with httpx.Client(transport=self.transport, timeout=30.0) as c:
                r = c.get(f"{BASE_URL}/{path}", params={"crtfc_key": key, **params})
        except httpx.HTTPError as e:
            raise ConnectorError(_redact(f"OpenDART 전송 실패({type(e).__name__}): {e}", key)) from None
        if r.status_code != 200:
            raise ConnectorError(_redact(f"OpenDART 응답 {r.status_code}: {path}", key))
        return r.content

    @staticmethod
    def _json(data: bytes) -> dict[str, Any]:
        try:
            out = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ConnectorError("OpenDART 응답을 JSON으로 읽지 못했다") from None
        if not isinstance(out, dict):
            raise ConnectorError("OpenDART 응답의 모양이 틀렸다")
        return out

    @staticmethod
    def _status(data: dict[str, Any]) -> str:
        st = str(data.get("status") or "")
        if st in ("000", "013"):
            return st
        raise ConnectorError(f"OpenDART 상태 {st or '?'}: {str(data.get('message') or '')[:100]}")

    # ---- 규약

    def missing_keys(self) -> list[str]:
        try:
            name = _key_env()
        except Exception:  # noqa: BLE001 - 설정을 읽지 못한 것은 모델 점검이 알린다
            return []
        return [] if read_key(name) else [name]

    def can_find(self, entity: Any, scope: Any) -> bool:
        codes = (entity or {}).get("codes") or {}
        if not (codes.get("corp_code") or codes.get("entity_code")):
            return False
        sources = scope.sources if hasattr(scope, "sources") else (scope or {}).get("sources")
        sources = list(sources or [])
        return not sources or self.name in sources

    def find(self, query: FindQuery) -> list[Candidate]:
        corp = query.entity_code or dict(query.codes).get("corp_code") or dict(query.codes).get("entity_code")
        if not corp or not CORP_CODE_RE.fullmatch(corp):
            raise ConnectorError("공시 목록 조회에는 8자리 고유번호가 있어야 한다")
        as_of = query.as_of or (env().ws.settings.as_of if env().ws is not None else None)
        today = as_of or dt.date.today().isoformat()
        # 목록 조회의 bgn_de, end_de는 접수일 조건이다. 대상 기간의 보고서는 기간이 끝난 뒤에 접수되므로
        # 기간의 끝을 접수일의 끝으로 쓰지 않는다. 접수일 창은 기간의 첫날부터 기간 끝 + 제출 유예까지(as_of에서 자른다)
        p_from = _period_bounds(query.period_from, False)
        p_to = _period_bounds(query.period_to, True)
        end = today
        if p_to is not None:
            lag_end = (dt.date.fromisoformat(p_to) + dt.timedelta(days=FILING_LAG_DAYS)).isoformat()
            end = min(end, lag_end)
        begin = p_from
        if begin is None:
            # 미정: 기간을 주지 않은 목록 조회의 시작일. 끝 날짜에서 3년 전으로 둔다
            e = dt.date.fromisoformat(end)
            begin = e.replace(year=e.year - 3).isoformat()
        if begin > end:
            return []
        qs = [q for q in query.queries if q.strip()]
        rows: list[dict[str, Any]] = []
        types, names = filing_topics(qs)
        if types:
            # 주제가 맞으면 그 공시 유형만 받고 보고서 이름으로 거른다(접수번호로 겹침을 뺀다)
            seen: set[str] = set()
            for ty in types:
                for r in self._list(corp, begin, end, ty):
                    rc = str(r.get("rcept_no") or "")
                    nm = re.sub(r"\s+", "", str(r.get("report_nm") or ""))
                    if rc not in seen and any(n in nm for n in names):
                        seen.add(rc)
                        rows.append(r)
            if p_from is not None or p_to is not None:
                rows = [r for r in rows if _in_period(r, p_from, p_to)]
        if not rows:
            rows = self._list(corp, begin, end, None)
            if p_from is not None or p_to is not None:
                rows = [r for r in rows if _in_period(r, p_from, p_to)]
            if qs:
                hit = [r for r in rows if any(q in str(r.get("report_nm") or "") for q in qs)]
                rows = hit or rows      # 미정: 검색어가 보고서 이름에 하나도 맞지 않으면 거르지 않는다
        loaded = self._loaded_refs()
        out: list[Candidate] = []
        for r in rows:
            rc = str(r.get("rcept_no") or "")
            if not RCEPT_RE.fullmatch(rc):
                continue
            title = str(r.get("report_nm") or "").strip() or None
            period = period_of(title)
            params = {"entity": r.get("corp_name"), "entity_code": corp, "period": period,
                      "amended": is_amended(title), "loaded": rc in loaded}
            out.append(Candidate(self.name, "filing", rc, title, _date(rc), params))
            if report_kind(title) in _REGULAR and period and reprt_code(period):
                out.append(Candidate(self.name, "financials", rc, f"재무제표 수치 {period}", _date(rc),
                                     {"entity": r.get("corp_name"), "entity_code": corp, "period": period,
                                      "loaded": False}))
        return out[:CANDIDATES_MAX]

    def core(self, query: FindQuery) -> list[Candidate]:
        """기본 자료: 요청 기간의 정기보고서(사업·반기·분기)와 그 재무제표 수치. 조사 전에 코드가 받는다.

        재무제표 수치가 앞이고 원문이 뒤다. 새 것부터. 정정 보고서가 있으면 같은 기간의 앞선 것을 뺀다."""
        corp = query.entity_code or dict(query.codes).get("corp_code")
        if not corp or not CORP_CODE_RE.fullmatch(corp):
            return []
        today = query.as_of or dt.date.today().isoformat()
        p_from = _period_bounds(query.period_from, False)
        p_to = _period_bounds(query.period_to, True)
        end = today
        if p_to is not None:
            end = min(end, (dt.date.fromisoformat(p_to) + dt.timedelta(days=FILING_LAG_DAYS)).isoformat())
        begin = p_from or dt.date.fromisoformat(end).replace(year=dt.date.fromisoformat(end).year - 2).isoformat()
        if begin > end:
            return []
        rows = [r for r in self._list(corp, begin, end, "A") if _in_period(r, p_from, p_to)]
        loaded = self._loaded_refs()
        seen: set[str] = set()
        nums: list[Candidate] = []
        docs: list[Candidate] = []
        for r in sorted(rows, key=lambda x: str(x.get("rcept_no") or ""), reverse=True):
            rc = str(r.get("rcept_no") or "")
            title = str(r.get("report_nm") or "").strip() or None
            period = period_of(title)
            if not RCEPT_RE.fullmatch(rc) or report_kind(title) not in _REGULAR or not period or period in seen:
                continue
            seen.add(period)
            base = {"entity": r.get("corp_name"), "entity_code": corp, "period": period}
            if reprt_code(period):
                nums.append(Candidate(self.name, "financials", rc, f"재무제표 수치 {period}", _date(rc),
                                      {**base, "loaded": False}))
            docs.append(Candidate(self.name, "filing", rc, title, _date(rc),
                                  {**base, "amended": is_amended(title), "loaded": rc in loaded}))
        return nums + docs

    def _list(self, corp: str, begin: str, end: str, ty: str | None) -> list[dict[str, Any]]:
        """공시 목록을 쪽 나눔 끝까지 받는다. `ty`가 있으면 그 공시 유형만."""
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            params: dict[str, Any] = {"corp_code": corp, "bgn_de": begin.replace("-", ""),
                                      "end_de": end.replace("-", ""), "page_no": page, "page_count": PAGE_COUNT}
            if ty:
                params["pblntf_ty"] = ty
            data = self._json(self._get("list.json", params))
            if self._status(data) == "013":
                break
            rows.extend(x for x in data.get("list") or [] if isinstance(x, dict))
            total = int(data.get("total_page") or 1)
            # 쪽 나눔은 끝까지 따라간다. 후보 상한은 거른 뒤의 목록에만 적용한다
            if page >= total or page >= MAX_PAGES:   # 미정: 쪽 수 안전 상한
                break
            page += 1
        return rows

    def accepts(self, ref: str, kind: str | None = None) -> Candidate | None:
        ref = (ref or "").strip()
        if not RCEPT_RE.fullmatch(ref):
            return None
        if kind in (None, "filing"):
            return Candidate(self.name, "filing", ref, None, _date(ref), {})
        if kind == "financials":
            # 고유번호와 기간은 부르는 쪽이 params에 담는다. 없으면 fetch가 거절한다
            return Candidate(self.name, "financials", ref, None, _date(ref), {})
        return None

    def fetch(self, candidate: Candidate) -> list[Fetched]:
        if candidate.connector != self.name:
            raise ConnectorError("dart 후보가 아니다")
        if not RCEPT_RE.fullmatch(candidate.ref):
            raise ConnectorError(f"접수번호 형식이 아니다: {candidate.ref!r}")
        if candidate.kind == "filing":
            return self._fetch_filing(candidate)
        if candidate.kind == "financials":
            return self._fetch_financials(candidate)
        raise ConnectorError(f"dart는 {candidate.kind} 후보를 받지 않는다")

    # ---- 원문

    def _fetch_filing(self, cand: Candidate) -> list[Fetched]:
        from ..ingest import IngestError, xml_dart
        data = self._get("document.xml", {"rcept_no": cand.ref})
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
            members = sorted(n for n in zf.namelist() if n.lower().endswith(".xml"))
            files = [(n, zf.read(n)) for n in members]
        except (zipfile.BadZipFile, KeyError, OSError):
            raise ConnectorError(f"{cand.ref}: 원문 묶음(zip)을 열지 못했다") from None
        if not files:
            raise ConnectorError(f"{cand.ref}: 원문 묶음에 XML이 없다")
        names: dict[str, str | None] = {}
        for n, b in files:
            try:
                xml_dart.parse(b)        # 깨진 XML이 하나라도 있으면 아무것도 적재하지 않는다
            except IngestError as e:
                raise ConnectorError(f"{cand.ref}: {n}을 읽지 못했다: {e}") from None
            names[n] = _doc_name(b)
        p = cand.params
        main_name = next((n for n in names if Path(n).stem == cand.ref), files[0][0])
        title = cand.title or names.get(main_name) or cand.ref
        period = p.get("period") or period_of(title)
        entity_code = p.get("entity_code")
        entity = p.get("entity") or _tag(files[[n for n, _ in files].index(main_name)][1], "COMPANY-NAME")  # 미정: U4
        published = cand.published_date or _date(cand.ref)
        amends = self._amends(title, entity_code, period, cand.ref)
        out: list[Fetched] = []
        for n, b in files:
            main = n == main_name
            sub = names.get(n) or Path(n).stem
            if main:
                role, assurance, doc_title = "party", assurance_of(title), title
            else:
                k = report_kind(sub)
                role = "auditor" if k in ("감사보고서", "연결감사보고서", "검토보고서", "반기검토보고서",
                                          "분기검토보고서") else "unknown"
                assurance, doc_title = assurance_of(sub), f"{title} - {sub}"
            out.append(Fetched(
                data=b, ext="xml", fmt="xml_dart", title=doc_title, published_date=published, label="public",
                entity=entity, entity_code=entity_code, period=period,
                attrs={"author_role": role, "primary": True, "assurance": assurance, "basis": "unknown",
                       "amends": amends if main else None},
                ref=cand.ref, fetched_at=_now(), code_key="corp_code"))
        return out

    def _amends(self, title: str, entity_code: str | None, period: str | None, ref: str) -> str | None:
        """정정 공시면 같은 대상, 같은 기간, 정정 표기를 뺀 같은 제목의 문서가 정확히 하나일 때 그 문서."""
        ws = env().ws
        if not is_amended(title) or ws is None:
            return None
        want = base_title(title)
        hits = []
        for m in _metas(ws):
            if (m.get("connector") == self.name and m.get("entity_code") == entity_code and m.get("period") == period
                    and m.get("ref") != ref and m.get("title") == want):
                hits.append(m["doc_id"])
        return hits[0] if len(hits) == 1 else None

    def _loaded_refs(self) -> set[str]:
        ws = env().ws
        if ws is None:
            return set()
        return {m.get("ref") for m in _metas(ws) if m.get("connector") == self.name and m.get("format") == "xml_dart"}

    # ---- 재무제표 수치

    def _fetch_financials(self, cand: Candidate) -> list[Fetched]:
        p = cand.params
        corp = p.get("entity_code") or (p.get("codes") or {}).get("corp_code")
        period = p.get("period")
        rc = reprt_code(period)
        if not corp or not CORP_CODE_RE.fullmatch(str(corp)) or rc is None:
            raise ConnectorError("재무제표 수치에는 고유번호와 연간·반기·1·3분기 기간이 있어야 한다. 원문을 먼저 받는다")
        year, code = rc
        out: list[Fetched] = []
        for div, basis, basis_ko in _FS_DIV:
            raw = self._get("fnlttSinglAcntAll.json", {"corp_code": corp, "bsns_year": year, "reprt_code": code,
                                                       "fs_div": div})
            data = self._json(raw)
            if self._status(data) == "013":
                continue
            rows = [r for r in data.get("list") or [] if isinstance(r, dict)]
            if not rows:
                continue
            ref = str(rows[0].get("rcept_no") or cand.ref)
            if not RCEPT_RE.fullmatch(ref):
                ref = cand.ref
            kind = _REPRT_KIND.get(code)
            xml = financials_xml(rows, basis_ko)
            # 미정: U25 — 원본은 응답 바이트(raw/<doc_id>.json), 적재는 코드가 바꾼 자체 형식 XML(xml_generic)
            out.append(Fetched(
                data=raw, ext="json", fmt="xml_generic", title=f"재무제표 수치 ({basis_ko}, {period})",
                published_date=_date(ref), label="public", entity=p.get("entity"), entity_code=corp, period=period,
                attrs={"author_role": "party", "primary": True, "assurance": REPORT_ASSURANCE.get(kind or "", "unknown"),
                       "basis": basis, "amends": None},
                ref=ref, fetched_at=_now(), parse_data=xml, code_key="corp_code"))
        return out

    # ---- 식별자 찾기

    #: 이름을 맞춰 보는 개체 종류. 종류를 모르는 이름(`other`)도 회사 목록에서 맞춰 본다. 그 밖의 종류는 찾지 않는다
    lookup_types = ("company", "other")

    def lookup(self, name: str, type: str, *, offline: bool = False) -> list[CodeCandidate] | None:  # noqa: A002
        """고유번호 목록 안에서 이름을 맞춰 본다. 회사 이름은 밖으로 보내지 않는다.

        `offline`이면 캐시만 본다. 캐시가 없으면 None(목록을 받아야 한다). 캐시가 하루보다 오래되었고 `offline`이
        아니면 다시 받는다.
        """
        if type not in self.lookup_types:
            return []
        path = cache_dir() / "corpcode.zip"
        fresh = path.exists() and time.time() - path.stat().st_mtime < CACHE_SECONDS
        if not path.exists() and offline:
            return None
        if not fresh and not offline:
            data = self._get("corpCode.xml", {})
            _corp_list(data)                        # 깨진 목록은 캐시에 두지 않는다
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        rows = _corp_list(path.read_bytes())
        from ..notes.resolve import normalize_name
        key = normalize_name(name)
        if not key:
            return []
        exact, partial = [], []
        for r in rows:
            nk = normalize_name(r["name"])
            if not nk:
                continue
            if nk == key:
                exact.append(r)
            elif key in nk or nk in key:
                partial.append(r)
        out = []
        for r in (exact + sorted(partial, key=lambda x: (len(x["name"]), x["code"])))[:LOOKUP_MAX]:
            extra = {"stock_code": r["stock"]} if r.get("stock") else {}
            out.append(CodeCandidate("corp_code", r["code"], r["name"], extra))
        return out


def _doc_name(data: bytes) -> str | None:
    return _tag(data, "DOCUMENT-NAME")


def _tag(data: bytes, tag: str) -> str | None:
    """원문 앞쪽의 단순 태그 글자(표본 확인 전의 규칙. 미정: U4)."""
    m = re.search(rb"<" + tag.encode() + rb"[^>]*>([^<]+)<", data[:20000])
    if not m:
        return None
    try:
        return m.group(1).decode("utf-8").strip() or None
    except UnicodeDecodeError:
        return None


def _corp_list(data: bytes) -> list[dict[str, str]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        xml = next(zf.read(n) for n in zf.namelist() if n.lower().endswith(".xml"))
        root = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    except (zipfile.BadZipFile, StopIteration, etree.XMLSyntaxError, OSError):
        raise ConnectorError("고유번호 목록을 읽지 못했다") from None
    out = []
    for el in root.iter("list"):
        code = (el.findtext("corp_code") or "").strip()
        nm = (el.findtext("corp_name") or "").strip()
        if CORP_CODE_RE.fullmatch(code) and nm:
            out.append({"code": code, "name": nm, "stock": (el.findtext("stock_code") or "").strip()})
    return out


def _metas(ws: Any) -> list[dict[str, Any]]:
    out = []
    for d in ws.doc_ids():
        f = ws.meta_file(d)
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def financials_xml(rows: list[dict[str, Any]], basis_ko: str) -> bytes:
    """재무제표 수치 응답 → 자체 형식 XML(결정적). 재무제표 구분마다 표 하나, 계정마다 행, 당기·전기·전전기가 열.

    표 설명 문장에 단위, 통화, 연결·별도를 글로 적고 머리 칸에 응답이 준 기간 표기를 넣는다(T09의 `src` 위치).
    """
    root = etree.Element("report")
    etree.SubElement(root, "title").text = f"재무제표 수치({basis_ko})"
    groups: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for r in rows:
        sj = str(r.get("sj_nm") or r.get("sj_div") or "재무제표")
        if sj not in groups:
            groups[sj] = []
            order.append(sj)
        groups[sj].append(r)
    for sj in order:
        rs = groups[sj]
        sec = etree.SubElement(root, "section")
        etree.SubElement(sec, "title").text = sj
        tbl = etree.SubElement(sec, "table")
        cur = str(rs[0].get("currency") or "KRW")
        etree.SubElement(tbl, "caption").text = f"이 표는 {basis_ko} 기준이다. 단위는 원이고 통화는 {cur}다."
        thead = etree.SubElement(tbl, "thead")
        tr = etree.SubElement(thead, "tr")
        heads = ["계정", str(rs[0].get("thstrm_nm") or "당기"), str(rs[0].get("frmtrm_nm") or "전기"),
                 str(rs[0].get("bfefrmtrm_nm") or "전전기")]
        for h in heads:
            etree.SubElement(tr, "th").text = h
        tbody = etree.SubElement(tbl, "tbody")
        for r in rs:
            tr = etree.SubElement(tbody, "tr")
            vals = [str(r.get("account_nm") or "").strip() or "-", r.get("thstrm_amount"), r.get("frmtrm_amount"),
                    r.get("bfefrmtrm_amount")]
            for v in vals:
                etree.SubElement(tr, "td").text = "" if v is None else str(v)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


__all__ = ["DartConnector", "FILING_TOPICS", "REPORT_ASSURANCE", "filing_topics", "assurance_of", "base_title", "cache_dir", "financials_xml",
           "is_amended", "period_of", "report_kind", "reprt_code"]
