"""추가 전용 JSONL.

덮어쓰기, 줄 삭제, 줄 수정 함수는 두지 않는다. 고칠 때는 새 줄을 추가한다.
"""

from __future__ import annotations

import fcntl
import json
import os
import threading
import warnings
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterator

from . import ids


_clock_lock = threading.Lock()
_last_stamp: datetime | None = None


def now_utc() -> str:
    """UTC ISO 8601, 마이크로초까지. 한 프로세스 안에서는 앞선 값보다 항상 크다.

    장부의 줄 사이 순서(표시 줄과 주장 줄)는 이 값으로 견준다. 같은 초에 쓴 줄도 순서가 갈린다.
    """
    global _last_stamp
    with _clock_lock:
        t = datetime.now(timezone.utc)
        if _last_stamp is not None and t <= _last_stamp:
            t = _last_stamp + timedelta(microseconds=1)
        _last_stamp = t
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _stamp(record: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise TypeError("JSONL 한 줄은 객체(dict)여야 한다")
    out = dict(record)
    out.setdefault("at", now_utc())
    return out


def _dumps(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, default=_default)


def _default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return num_str(value)
    raise TypeError(f"JSON으로 쓸 수 없는 값이다: {type(value).__name__}")


_dir_locks: dict[str, threading.RLock] = {}
_dir_locks_guard = threading.Lock()
_dir_depth = threading.local()


@contextmanager
def dir_lock(lock_file: Path) -> Iterator[None]:
    """여러 파일에 걸친 확인과 쓰기를 하나씩 하게 하는 잠금(장부, 아젠다, 관계 노트).

    프로세스 사이는 `lock_file`의 파일 잠금, 스레드 사이는 RLock으로 막는다. 같은 스레드는 다시 들어가도 된다.
    """
    key = str(lock_file)
    with _dir_locks_guard:
        rlock = _dir_locks.setdefault(key, threading.RLock())
    with rlock:
        depths: dict[str, int] = getattr(_dir_depth, "d", None) or {}
        _dir_depth.d = depths
        if depths.get(key, 0):
            depths[key] += 1
            try:
                yield
            finally:
                depths[key] -= 1
            return
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                depths[key] = 1
                yield
            finally:
                depths[key] = 0
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


@contextmanager
def _locked(path: Path) -> Iterator[Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o644)
    f = os.fdopen(fd, "r+b")
    try:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield f
    finally:
        try:
            f.flush()
            os.fsync(f.fileno())
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
            f.close()


def _terminate_fragment(f: Any) -> None:
    """끊긴 마지막 줄이 있으면 줄바꿈으로 막아 새 줄과 섞이지 않게 한다."""
    f.seek(0, os.SEEK_END)
    if f.tell() == 0:
        return
    f.seek(-1, os.SEEK_END)
    if f.read(1) != b"\n":
        f.write(b"\n")


def _write_lines(f: Any, records: Iterable[dict[str, Any]]) -> None:
    payload = "".join(_dumps(r) + "\n" for r in records).encode("utf-8")
    _terminate_fragment(f)
    f.write(payload)


def append(path: Path, record: dict[str, Any]) -> dict[str, Any]:
    rec = _stamp(record)
    with _locked(path) as f:
        _write_lines(f, [rec])
    return rec


def append_many(path: Path, records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    recs = [_stamp(r) for r in records]
    if not recs:
        return []
    with _locked(path) as f:
        _write_lines(f, recs)
    return recs


def _parse(raw: bytes) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    """줄을 읽는다. 읽지 못한 줄은 (줄 번호, 사유)로 따로 돌려준다. 사유: torn_tail, not_json, not_object, not_utf8."""
    skipped: list[tuple[int, str]] = []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", "replace")
        skipped.append((0, "not_utf8"))
    lines = text.split("\n")
    tail = lines.pop()  # 줄바꿈으로 끝나면 빈 문자열
    out: list[dict[str, Any]] = []
    for n, line in enumerate(lines, 1):
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            skipped.append((n, "not_json"))
            continue
        if isinstance(obj, dict):
            out.append(obj)
        else:
            skipped.append((n, "not_object"))
    if tail:
        skipped.append((len(lines) + 1, "torn_tail"))
    return out, skipped


def _parse_lines(raw: bytes, path: Path) -> list[dict[str, Any]]:
    out, skipped = _parse(raw)
    for n, reason in skipped:
        if reason == "torn_tail":
            warnings.warn(f"{path}: 끊긴 마지막 줄을 버렸다", stacklevel=3)
        else:
            warnings.warn(f"{path}:{n}: 읽을 수 없는 줄을 버렸다({reason})", stacklevel=3)
    return out


def read(path: Path) -> list[dict[str, Any]]:
    """읽지 못한 줄은 경고만 내고 건너뛴다. 끊긴 뒤에도 루프가 이어 가게 하기 위해서다."""
    if not path.exists():
        return []
    return _parse_lines(path.read_bytes(), path)


def read_checked(path: Path) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    """`read`와 같은 줄을 읽고, 건너뛴 줄을 (줄 번호, 사유)로 함께 돌려준다. 점검(`tele verify`)이 쓴다."""
    if not path.exists():
        return [], []
    return _parse(path.read_bytes())


def append_new(path: Path, id_field: str, kind: str, record: dict[str, Any]) -> str:
    """같은 잠금 안에서 마지막 번호를 읽고 다음 식별자를 붙여 추가한다."""
    rec = _stamp(record)
    with _locked(path) as f:
        f.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            existing = _parse_lines(f.read(), path)
        last = None
        best = 0
        for r in existing:
            value = r.get(id_field)
            if isinstance(value, str):
                try:
                    n = ids.id_number(kind, value)
                except ValueError:
                    continue
                if n > best:
                    best, last = n, value
        new_id = ids.next_id(kind, last)
        rec = {id_field: new_id, **{k: v for k, v in rec.items() if k != id_field}}
        _write_lines(f, [rec])
    return new_id


def fold_last(records: Iterable[dict[str, Any]], id_field: str) -> dict[str, dict[str, Any]]:
    """같은 식별자의 마지막 줄만 남긴다(마디, 승인 대기)."""
    out: dict[str, dict[str, Any]] = {}
    for r in records:
        key = r.get(id_field)
        if key is None:
            continue
        out.pop(key, None)
        out[key] = r
    return out


def current(records: Iterable[dict[str, Any]], id_field: str) -> list[dict[str, Any]]:
    """어떤 줄의 supersedes에도 나오지 않는 줄만 남긴다(주장, 개체, 관계)."""
    recs = list(records)
    replaced = {r["supersedes"] for r in recs if r.get("supersedes")}
    return [r for r in recs if r.get(id_field) not in replaced]


# ---- 수: JSON에는 십진수 문자열로 쓰고 Decimal로 읽는다 ----


def num_str(value: Decimal | int | str) -> str:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError("수는 float로 받지 않는다. Decimal, int, 십진수 문자열만 받는다")
    d = to_decimal(value) if isinstance(value, str) else Decimal(value)
    if not d.is_finite():
        raise ValueError("유한한 수만 쓴다")
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def to_decimal(value: str) -> Decimal:
    if not isinstance(value, str):
        raise TypeError("수는 십진수 문자열로 적는다")
    try:
        d = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"십진수 문자열이 아니다: {value!r}") from None
    if not d.is_finite():
        raise ValueError(f"유한한 수가 아니다: {value!r}")
    return d
