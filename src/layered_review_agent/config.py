"""Load agent configuration from YAML + environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_MAX_LOC = 400
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_RUN_CONCURRENCY = 2


@dataclass
class LlmConfig:
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"
    enabled: bool = False


@dataclass
class JevConfig:
    """TypeSafe Jev decision layer. Off by default; no network when disabled."""

    enabled: bool = False
    api_key: str = ""
    base_url: str = "https://api.typesafe.ai"
    model: str = "jev-latest"
    risk: bool = True
    judge_filter: bool = True
    rereview: bool = True
    low_confidence: float = 0.5
    nit_noul_min: float = 0.6
    theory_noul_min: float = 0.6
    still_present_low: float = 0.4
    still_present_high: float = 0.6


@dataclass
class AgentConfig:
    data_dir: Path = field(default_factory=lambda: Path("data"))
    db_path: Path | None = None
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    max_loc: int = DEFAULT_MAX_LOC
    run_concurrency: int = DEFAULT_RUN_CONCURRENCY
    code_view: bool = True
    plantuml_render: bool = True
    llm: LlmConfig = field(default_factory=LlmConfig)
    jev: JevConfig = field(default_factory=JevConfig)
    default_repo: str = ""
    repo_rule_paths: list[str] = field(default_factory=list)

    def resolved_db_path(self) -> Path:
        if self.db_path is not None:
            return self.db_path
        return self.data_dir / "review.db"


def _merge_env_llm(llm: LlmConfig) -> LlmConfig:
    """Apply env overrides.

    Priority for api_key / base_url / model:
    1. LRA_LLM_* (agent-specific, always wins)
    2. values already set from YAML
    3. OPENAI_* only as fallback when YAML left the field empty

    This prevents a shell OPENAI_API_KEY from overriding an explicit
    DeepSeek (or other) key in config/agent.yaml.
    """
    lra_base = os.environ.get("LRA_LLM_BASE_URL")
    lra_key = os.environ.get("LRA_LLM_API_KEY")
    lra_model = os.environ.get("LRA_LLM_MODEL")

    if lra_base:
        llm.base_url = lra_base.rstrip("/")
    elif not llm.base_url:
        openai_base = os.environ.get("OPENAI_BASE_URL")
        if openai_base:
            llm.base_url = openai_base.rstrip("/")

    if lra_key:
        llm.api_key = lra_key
        llm.enabled = True
    elif not llm.api_key:
        openai_key = os.environ.get("OPENAI_API_KEY")
        if openai_key:
            llm.api_key = openai_key
            llm.enabled = True

    if lra_model:
        llm.model = lra_model
    elif not llm.model:
        openai_model = os.environ.get("OPENAI_MODEL")
        if openai_model:
            llm.model = openai_model

    return llm


def _merge_env_jev(jev: JevConfig) -> JevConfig:
    """LRA_JEV_* wins; TYPESAFE_API_KEY fills empty key."""
    key = os.environ.get("LRA_JEV_API_KEY") or ""
    if not key:
        key = os.environ.get("TYPESAFE_API_KEY") or ""
    if key:
        jev.api_key = key
        jev.enabled = True
    base = os.environ.get("LRA_JEV_BASE_URL")
    if base:
        jev.base_url = base.rstrip("/")
    model = os.environ.get("LRA_JEV_MODEL")
    if model:
        jev.model = model
    flag = os.environ.get("LRA_JEV_ENABLED")
    if flag is not None and flag != "":
        jev.enabled = flag.strip().lower() in {"1", "true", "yes", "on"}
    return jev


def find_default_config() -> Path | None:
    """Locate agent.yaml without assuming the cwd is the tool repo.

    Order: LRA_CONFIG → ./config/agent.yaml → walk up from this package
    until layered-review-agent/config/agent.yaml is found.
    """
    env = os.environ.get("LRA_CONFIG", "").strip()
    if env:
        p = Path(env).expanduser()
        return p.resolve() if p.is_file() else None
    cwd = Path("config/agent.yaml")
    if cwd.is_file():
        return cwd.resolve()
    for parent in Path(__file__).resolve().parents:
        cand = parent / "config" / "agent.yaml"
        if cand.is_file():
            return cand
    return None


def _resolve_against_config(value: Path, config_path: Path | None) -> Path:
    if value.is_absolute() or config_path is None:
        return value
    return (config_path.parent / value).resolve()


def load_config(path: Path | None = None) -> AgentConfig:
    raw: dict[str, Any] = {}
    if path is not None and path.is_file():
        with path.open(encoding="utf-8") as f:
            loaded = yaml.safe_load(f) or {}
            if not isinstance(loaded, dict):
                raise ValueError(f"config must be a mapping: {path}")
            raw = loaded

    data_dir = _resolve_against_config(Path(raw.get("data_dir", "data")), path)
    db_path = (
        _resolve_against_config(Path(raw["db_path"]), path)
        if raw.get("db_path")
        else None
    )
    server = raw.get("server") or {}
    gate = raw.get("gate") or {}
    pipeline = raw.get("pipeline") or {}
    repo_rules = pipeline.get("repo_rules") or {}
    extra_rule_paths = [
        str(p).strip()
        for p in (repo_rules.get("extra_paths") or [])
        if str(p).strip()
    ]
    llm_raw = raw.get("llm") or {}

    llm = LlmConfig(
        base_url=str(llm_raw.get("base_url", "https://api.openai.com/v1")).rstrip("/"),
        api_key=str(llm_raw.get("api_key", "")),
        model=str(llm_raw.get("model", "gpt-4o-mini")),
        enabled=bool(llm_raw.get("enabled", False)),
    )
    if llm.api_key:
        llm.enabled = True
    llm = _merge_env_llm(llm)

    jev_raw = pipeline.get("jev") or {}
    jev = JevConfig(
        enabled=bool(jev_raw.get("enabled", False)),
        api_key=str(jev_raw.get("api_key", "")),
        base_url=str(
            jev_raw.get("base_url", "https://api.typesafe.ai")
        ).rstrip("/"),
        model=str(jev_raw.get("model", "jev-latest")),
        risk=bool(jev_raw.get("risk", True)),
        judge_filter=bool(jev_raw.get("judge_filter", True)),
        rereview=bool(jev_raw.get("rereview", True)),
        low_confidence=float(jev_raw.get("low_confidence", 0.5)),
        nit_noul_min=float(jev_raw.get("nit_noul_min", 0.6)),
        theory_noul_min=float(jev_raw.get("theory_noul_min", 0.6)),
        still_present_low=float(jev_raw.get("still_present_low", 0.4)),
        still_present_high=float(jev_raw.get("still_present_high", 0.6)),
    )
    if jev.api_key:
        jev.enabled = True
    jev = _merge_env_jev(jev)

    return AgentConfig(
        data_dir=data_dir,
        db_path=db_path,
        host=str(server.get("host", DEFAULT_HOST)),
        port=int(server.get("port", DEFAULT_PORT)),
        max_loc=int(gate.get("max_loc", DEFAULT_MAX_LOC)),
        run_concurrency=int(
            pipeline.get("run_concurrency", DEFAULT_RUN_CONCURRENCY)
        ),
        code_view=bool(pipeline.get("code_view", True)),
        plantuml_render=bool(pipeline.get("plantuml_render", True)),
        llm=llm,
        jev=jev,
        repo_rule_paths=extra_rule_paths,
    )
