"""사용자 설정(~/.config/telescope-cli/config.toml).

키 자체는 설정 파일에 저장하지 않는다. 설정에는 키가 든 환경 변수의 이름만 적고,
값은 `read_key`로 부를 때마다 환경 변수에서, 비었으면 키체인(`keystore`)에서 읽는다.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from typing import Any, Literal

import tomli_w
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

ENV_PATH = "TELE_CONFIG"
ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


class ConfigError(ValueError):
    """사용자 설정이 틀렸거나 없는 값을 찾았다."""


def config_path() -> Path:
    env = os.environ.get(ENV_PATH)
    if env:
        return Path(env).expanduser()
    return Path("~/.config/telescope-cli/config.toml").expanduser()


def _check_env_name(value: str) -> str:
    if value == "":
        return value
    if not ENV_NAME_RE.match(value):
        # 이름 규칙에 맞지 않으면 키 자체를 적은 것으로 본다. 값은 오류 글에 넣지 않는다.
        raise ValueError(
            "api_key_env에는 환경 변수의 이름만 적는다(예: TELE_DART_KEY). "
            "이름 규칙([A-Z_][A-Z0-9_]*)에 맞지 않아 키를 적은 것으로 보고 거부한다"
        )
    return value


class ModelAlias(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: Literal["openai", "command", "claude"]
    base_url: str | None = None
    model: str | None = None
    command: list[str] | None = None
    api_key_env: str = ""
    external: bool = False
    max_input_tokens: int = Field(default=8000, gt=0)
    chars_per_token: float = Field(default=2.0, gt=0)
    prompts: str = "default"
    cost_in: float = Field(default=0.0, ge=0)
    cost_out: float = Field(default=0.0, ge=0)

    @field_validator("api_key_env")
    @classmethod
    def check_key_env(cls, v: str) -> str:
        return _check_env_name(v)

    @model_validator(mode="after")
    def _required_by_adapter(self) -> "ModelAlias":
        if self.adapter == "openai":
            missing = [f for f in ("base_url", "model") if not getattr(self, f)]
            if missing:
                raise ValueError(f"adapter = \"openai\"에는 {', '.join(missing)}가 필요하다")
        elif self.adapter == "claude":
            # 로그인된 Claude Code CLI를 부른다. 키와 주소는 쓰지 않고, 자료는 밖으로 나간다.
            if not self.model:
                raise ValueError("adapter = \"claude\"에는 model이 필요하다(예: \"sonnet\")")
            if not self.external:
                raise ValueError("adapter = \"claude\"는 자료가 밖으로 나가므로 external = true여야 한다")
        else:
            if not self.command:
                raise ValueError("adapter = \"command\"에는 command가 필요하다")
        return self


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: dict[str, ModelAlias] = Field(default_factory=dict)
    connectors: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_names(self) -> "Config":
        for alias in self.models:
            if not ALIAS_RE.match(alias):
                raise ValueError(f"모델 별칭 이름이 틀렸다: {alias!r}")
        for name, conf in self.connectors.items():
            # 키가 든 환경 변수의 이름을 적는 열쇠는 모두 `_env`로 끝난다(api_key_env, id_env, secret_env 등)
            for k, env in conf.items():
                if not k.endswith("_env"):
                    continue
                if not isinstance(env, str):
                    raise ValueError(f"connectors.{name}.{k}는 문자열이어야 한다")
                try:
                    _check_env_name(env)
                except ValueError as e:
                    raise ValueError(f"connectors.{name}.{k}: {e}".replace("api_key_env에는", f"{k}에는")) from None
            search = conf.get("search")
            if search is not None and (not isinstance(search, str) or not ALIAS_RE.match(search)):
                raise ValueError(f"connectors.{name}.search에는 검색 공급자의 이름만 적는다(예: \"naver\")")
        return self

    def model(self, alias: str) -> ModelAlias:
        if alias not in self.models:
            known = ", ".join(sorted(self.models)) or "(없음)"
            raise ConfigError(f"등록되지 않은 모델 별칭이다: {alias}. 등록된 별칭: {known}")
        return self.models[alias]

    def connector(self, name: str) -> dict[str, Any]:
        return dict(self.connectors.get(name, {}))

    def key_env_names(self) -> list[str]:
        """설정에 적힌 모든 api_key_env 이름. 기록에 키가 섞였는지 볼 때 쓴다."""
        names = {m.api_key_env for m in self.models.values() if m.api_key_env}
        names |= {v for c in self.connectors.values() for k, v in c.items()
                  if k.endswith("_env") and isinstance(v, str) and v}
        return sorted(names)


def _format_validation(err: ValidationError, prefix: str = "") -> str:
    parts = []
    for e in err.errors():
        loc = ".".join(str(x) for x in e["loc"])
        msg = e["msg"].removeprefix("Value error, ")
        parts.append(f"{prefix}{loc}: {msg}" if loc else f"{prefix}{msg}")
    return "; ".join(parts)


def parse_config(data: dict[str, Any], source: str = "설정") -> Config:
    try:
        return Config.model_validate(data)
    except ValidationError as e:
        raise ConfigError(f"{source}이 틀렸다: {_format_validation(e)}") from None


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}를 TOML로 읽지 못했다: {e}") from None
    return parse_config(data, source=str(path))


def save_config(config: Config, path: Path | None = None) -> Path:
    path = path or config_path()
    # 다시 검증해 키처럼 보이는 api_key_env가 파일에 들어가지 않게 한다.
    config = parse_config(config.model_dump(), source="쓰려는 설정")
    data = config.model_dump(exclude_none=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(tomli_w.dumps(data), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path


def read_key(env_name: str) -> str | None:
    """부를 때마다 환경 변수에서 읽고, 비었으면 키체인에서 읽는다. 값을 파일이나 기록에 남기지 않는다."""
    if not env_name:
        return None
    value = os.environ.get(env_name)
    # 붙여 넣을 때 딸려 온 앞뒤 공백과 줄바꿈은 키가 아니다(HTTP 머리에 들어가면 인증이 실패한다).
    value = value.strip() if value else value
    if value:
        return value
    from . import keystore
    return keystore.get(env_name)


# ---------------------------------------------------------------- 자료 경로(T14)

#: 프롬프트 묶음에 있어야 하는 파일. 01의 걸음 종류 13개다. `llm.gate.STEP_TYPES`와 같아야 한다(테스트가 본다).
PROMPT_FILES = (
    "interpret", "plan", "choose", "extract", "pick_cells", "read_attrs", "resolve",
    "match", "calc", "estimate", "propose", "relate", "synthesize",
)


def data_dir() -> Path:
    """설치한 패키지면 `telescope_cli/_data`, 소스에서 돌리면 레포 루트다.

    프롬프트 묶음(`prompts/`)과 예시 지식 묶음(`packs/`)을 읽는 코드는 이 함수만 거친다.
    """
    pkg = Path(__file__).resolve().parent
    bundled = pkg / "_data"
    if bundled.is_dir():
        return bundled
    return pkg.parents[1]


def prompts_root() -> Path:
    return data_dir() / "prompts"


def bundled_packs_dir() -> Path:
    return data_dir() / "packs"


def prompt_bundle_dir(prompts: str, root: Path | None = None) -> Path:
    """별칭의 `prompts` 값을 폴더로 푼다. 절대 경로면 그대로, 이름이면 `<root>/<이름>/`이다."""
    p = Path(prompts).expanduser()
    if p.is_absolute():
        return p
    return (root or prompts_root()) / prompts


def check_prompt_bundle(path: Path) -> None:
    """걸음 종류 13개의 프롬프트 파일이 모두 있는지 본다. 빠지면 빠진 파일 이름과 함께 설정 오류다."""
    missing = [f"{t}.md" for t in PROMPT_FILES if not (path / f"{t}.md").is_file()]
    if missing:
        raise ConfigError(f"프롬프트 묶음 {path}에 파일이 빠졌다: {', '.join(missing)}")


def check_prompts(config: Config, aliases: list[str] | tuple[str, ...], root: Path | None = None) -> None:
    """실행 전에 쓸 별칭들의 프롬프트 묶음을 모두 확인한다. 등록되지 않은 별칭은 `config.model`이 거른다."""
    seen: set[Path] = set()
    for alias in aliases:
        bundle = prompt_bundle_dir(config.model(alias).prompts, root)
        if bundle not in seen:
            seen.add(bundle)
            check_prompt_bundle(bundle)
