"""워크스페이스 경로 규약과 tele.toml(02의 "워크스페이스 디렉토리", "tele.toml").

다른 모듈은 경로 문자열을 직접 조립하지 않고 여기의 속성과 함수를 쓴다.
"""

from __future__ import annotations

import datetime as dt
import re
import tomllib
from pathlib import Path
from typing import Any, Literal

import tomli_w
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .config import Config, ConfigError, _format_validation

TOML_NAME = "tele.toml"
ROLES = ("agenda", "investigate", "extract", "synthesize")
FOLDERS = ("raw", "docs", "ledger", "notes", "log", "packs", "runs", "reports")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class WorkspaceError(ValueError):
    """워크스페이스를 찾지 못했거나 tele.toml이 틀렸다."""


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_model_calls: int = Field(default=200, ge=1)
    max_fetch: int = Field(default=30, ge=0)
    max_cost: float = Field(default=0.0, ge=0)
    max_depth: int = Field(default=3, ge=1)
    max_children: int = Field(default=5, ge=1)
    max_nodes: int = Field(default=60, ge=1)
    node_steps: int = Field(default=12, ge=1)
    max_chunks_per_read: int = Field(default=4, ge=1)
    max_questions: int = Field(default=5, ge=0)
    idle_node: int = Field(default=3, ge=1)
    idle_run: int = Field(default=10, ge=1)
    step_failures: int = Field(default=3, ge=1)


class Absence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_queries: int = Field(default=2, ge=1)
    min_read_hits: int = Field(default=3, ge=1)


class Bounds(BaseModel):
    """02의 `[bounds]`. T07이 쓰는 것은 `forward_quarters`와 `max_rounds`뿐이다. 나머지 키는 받기만 한다(T09, T12)."""

    model_config = ConfigDict(extra="allow")

    forward_quarters: int = Field(default=8, ge=1)
    max_rounds: int = Field(default=2, ge=0)
    # T09의 기준선(01의 "중요성 기준선"). 숫자는 03의 A30 등급의 기본값이다
    enabled: bool = True
    decision_entity: str = ""
    base_claim: str = ""
    base_order: list[str] = Field(default_factory=lambda: ["pretax_income", "revenue", "equity", "assets"])
    pct: dict[str, str] = Field(default_factory=lambda: {"pretax_income": "0.05", "revenue": "0.01",
                                                         "equity": "0.01", "assets": "0.01"})
    pm_ratio: str = "0.75"
    ct_ratio: str = "0.05"
    flag_factor: str = "0.5"
    event_ratio: str = "0.10"
    measure_steps: int = Field(default=3, ge=0)
    # T10: 두 단계 훑기와 가지별 예산 몫(01의 "두 단계 훑기와 확장 신호"). 03의 A30의 설계값이다
    pass1_steps: int = Field(default=4, ge=1)
    pass1_share: str = "0.3"
    budget_floor: str = "0.25"
    branch_growth: str = "0.5"
    # T12: 파급 감쇠와 페이드아웃(01의 "파급 감쇠와 페이드아웃"). 03의 A30의 설계값이다
    round_theta: str = "0.05"
    max_unknown_hops: int = Field(default=1, ge=0)
    cum_share: str = "0.8"


class Sufficiency(BaseModel):
    """02의 `[sufficiency]`(T10의 독립 확인)."""

    model_config = ConfigDict(extra="allow")

    independent_sources: int = Field(default=2, ge=2)
    strong_single: str = "audited"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: str
    permission: Literal["ask", "collect", "auto"] = "ask"
    allow_external: bool = False
    mode: Literal["external", "local"] | None = None
    model: str
    internal_model: str | None = None
    packs: list[str] = Field(default_factory=list)
    roles: dict[str, str] = Field(default_factory=dict)
    limits: Limits = Field(default_factory=Limits)
    absence: Absence = Field(default_factory=Absence)
    bounds: Bounds = Field(default_factory=Bounds)
    sufficiency: Sufficiency = Field(default_factory=Sufficiency)

    @field_validator("as_of")
    @classmethod
    def _date(cls, v: str) -> str:
        if not _DATE_RE.fullmatch(v):
            raise ValueError(f"날짜는 YYYY-MM-DD다: {v!r}")
        try:
            dt.date.fromisoformat(v)
        except ValueError:
            raise ValueError(f"없는 날짜다: {v!r}") from None
        return v

    @field_validator("roles")
    @classmethod
    def _roles(cls, v: dict[str, str]) -> dict[str, str]:
        unknown = sorted(set(v) - set(ROLES))
        if unknown:
            raise ValueError(f"모르는 역할이다: {', '.join(unknown)}. 역할: {', '.join(ROLES)}")
        return v

    @model_validator(mode="after")
    def _mode_pair(self) -> "Settings":
        if self.mode is None:
            self.mode = "external" if self.allow_external else "local"
        if not self.allow_external and self.mode == "external":
            raise ValueError("allow_external = false인데 mode = \"external\"이다. 외부 전송을 막은 워크스페이스는 local 모드만 쓴다")
        if self.mode == "local" and not self.internal_model:
            raise ValueError("mode = \"local\"인데 internal_model이 없다. local 모드의 모든 호출은 internal_model로 간다")
        return self

    def model_for(self, role: str) -> str:
        if role not in ROLES:
            raise WorkspaceError(f"모르는 역할이다: {role}. 역할: {', '.join(ROLES)}")
        return self.roles.get(role, self.model)

    def aliases(self) -> list[str]:
        names = {self.model, *self.roles.values()}
        if self.internal_model:
            names.add(self.internal_model)
        return sorted(names)

    def check_mode(self, config: Config) -> None:
        """사용자 설정과 함께 보아야 아는 짝을 확인한다."""
        for alias in self.aliases():
            try:
                config.model(alias)
            except ConfigError as e:
                raise WorkspaceError(f"tele.toml이 쓰는 별칭을 사용자 설정에서 찾지 못했다. {e}") from None
        if self.internal_model and config.model(self.internal_model).external:
            raise WorkspaceError(
                f"internal_model = {self.internal_model!r}은 외부 전송 별칭이다. "
                "internal_model은 자료가 밖으로 나가지 않는 별칭이어야 한다"
            )
        if not self.allow_external:
            external = [a for a in self.aliases() if config.model(a).external]
            if external:
                raise WorkspaceError(
                    f"allow_external = false인데 외부 전송 별칭을 쓴다: {', '.join(external)}"
                )


def parse_settings(data: dict[str, Any], source: str = TOML_NAME) -> Settings:
    try:
        return Settings.model_validate(data)
    except ValidationError as e:
        raise WorkspaceError(f"{source}이 틀렸다: {_format_validation(e)}") from None


class Workspace:
    def __init__(self, path: Path | str):
        self.root = Path(path).expanduser().resolve()

    def __repr__(self) -> str:
        return f"Workspace({str(self.root)!r})"

    # ---- 설정 ----
    @property
    def toml_path(self) -> Path:
        return self.root / TOML_NAME

    @property
    def notes_md(self) -> Path:
        return self.root / "NOTES.md"

    @property
    def settings(self) -> Settings:
        if not self.toml_path.exists():
            raise WorkspaceError(f"{self.root}에 {TOML_NAME}이 없다")
        try:
            data = tomllib.loads(self.toml_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as e:
            raise WorkspaceError(f"{self.toml_path}를 TOML로 읽지 못했다: {e}") from None
        return parse_settings(data, source=str(self.toml_path))

    def save_settings(self, settings: Settings) -> None:
        settings = parse_settings(settings.model_dump(), source="쓰려는 설정")
        data = settings.model_dump(exclude_none=True)
        tmp = self.toml_path.with_suffix(".toml.tmp")
        tmp.write_text(tomli_w.dumps(data), encoding="utf-8")
        tmp.replace(self.toml_path)

    # ---- 자료 ----
    @property
    def raw_dir(self) -> Path:
        return self.root / "raw"

    def raw_path(self, doc_id: str, ext: str) -> Path:
        return self.raw_dir / f"{doc_id}.{ext.lstrip('.')}"

    @property
    def docs_dir(self) -> Path:
        return self.root / "docs"

    def doc_dir(self, doc_id: str) -> Path:
        return self.docs_dir / doc_id

    def meta_file(self, doc_id: str) -> Path:
        return self.doc_dir(doc_id) / "meta.json"

    def sections_file(self, doc_id: str) -> Path:
        return self.doc_dir(doc_id) / "sections.jsonl"

    def units_file(self, doc_id: str) -> Path:
        return self.doc_dir(doc_id) / "units.jsonl"

    def tables_dir(self, doc_id: str) -> Path:
        return self.doc_dir(doc_id) / "tables"

    def table_file(self, doc_id: str, section_id: str) -> Path:
        return self.tables_dir(doc_id) / f"{section_id}.jsonl"

    def text_dir(self, doc_id: str) -> Path:
        return self.doc_dir(doc_id) / "text"

    def text_file(self, doc_id: str, section_id: str) -> Path:
        return self.text_dir(doc_id) / f"{section_id}.txt"

    def doc_ids(self) -> list[str]:
        if not self.docs_dir.exists():
            return []
        # 점으로 시작하는 폴더는 적재 중인 임시 폴더다.
        return sorted(p.name for p in self.docs_dir.iterdir() if p.is_dir() and not p.name.startswith("."))

    # ---- 아젠다, 장부, 노트, 기록 ----
    @property
    def agenda_file(self) -> Path:
        return self.root / "agenda.jsonl"

    @property
    def ledger_dir(self) -> Path:
        return self.root / "ledger"

    @property
    def claims_file(self) -> Path:
        return self.ledger_dir / "claims.jsonl"

    @property
    def marks_file(self) -> Path:
        return self.ledger_dir / "marks.jsonl"

    @property
    def rejected_file(self) -> Path:
        return self.ledger_dir / "rejected.jsonl"

    @property
    def notes_dir(self) -> Path:
        return self.root / "notes"

    @property
    def entities_file(self) -> Path:
        return self.notes_dir / "entities.jsonl"

    @property
    def relations_file(self) -> Path:
        return self.notes_dir / "relations.jsonl"

    @property
    def aliases_file(self) -> Path:
        return self.notes_dir / "aliases.json"

    @property
    def log_dir(self) -> Path:
        return self.root / "log"

    @property
    def calls_file(self) -> Path:
        return self.log_dir / "calls.jsonl"

    @property
    def pending_file(self) -> Path:
        return self.root / "pending.jsonl"

    @property
    def packs_dir(self) -> Path:
        return self.root / "packs"

    def pack_file(self, name: str) -> Path:
        return self.packs_dir / f"{name}.yaml"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    def run_file(self, run_id: str) -> Path:
        return self.runs_dir / f"{run_id}.jsonl"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    def report_file(self, report_id: str) -> Path:
        return self.reports_dir / f"{report_id}.json"

    def report_md(self, report_id: str) -> Path:
        return self.reports_dir / f"{report_id}.md"

    @property
    def run_flag(self) -> Path:
        return self.root / ".run"

    @property
    def stop_flag(self) -> Path:
        return self.root / ".stop"


def find_workspace(start: Path | str | None = None, explicit: Path | str | None = None) -> Workspace:
    """`explicit`(전역 옵션 --workspace)이 있으면 그 폴더, 없으면 위로 올라가며 tele.toml을 찾는다."""
    if explicit is not None:
        ws = Workspace(explicit)
        if not ws.toml_path.exists():
            raise WorkspaceError(f"{ws.root}에 {TOML_NAME}이 없다")
        return ws
    here = Path(start or Path.cwd()).expanduser().resolve()
    for folder in (here, *here.parents):
        if (folder / TOML_NAME).exists():
            return Workspace(folder)
    raise WorkspaceError(f"{here}와 그 위 폴더에서 {TOML_NAME}을 찾지 못했다. tele new로 만들거나 --workspace를 준다")


def create_workspace(
    path: Path | str,
    as_of: str,
    model: str,
    mode: str = "external",
    internal_model: str | None = None,
    *,
    permission: str = "ask",
    allow_external: bool = True,
    config: Config | None = None,
) -> Workspace:
    ws = Workspace(path)
    if ws.toml_path.exists():
        raise WorkspaceError(f"{ws.root}에는 이미 워크스페이스가 있다")
    settings = parse_settings(
        {
            "as_of": as_of,
            "permission": permission,
            "allow_external": allow_external,
            "mode": mode,
            "model": model,
            "internal_model": internal_model,
        },
        source="새 워크스페이스 설정",
    )
    if config is not None:
        settings.check_mode(config)
    ws.root.mkdir(parents=True, exist_ok=True)
    for name in FOLDERS:
        (ws.root / name).mkdir(exist_ok=True)
    ws.save_settings(settings)
    if not ws.notes_md.exists():
        ws.notes_md.write_text("", encoding="utf-8")
    return ws
