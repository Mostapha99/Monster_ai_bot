from __future__ import annotations
import os
import sys
import logging
from pathlib import Path

import yaml
from pydantic import ValidationError

from config.schema import MonsterConfig
from contracts.enums import SystemMode

log = logging.getLogger(__name__)
_CONFIG_PATH = Path(__file__).parent / "config.yaml"


def load_config(config_path: Path | None = None) -> MonsterConfig:
    """
    Priority (highest to lowest):
      1. Mode constraints
      2. Env overrides
      3. config.yaml
      4. Pydantic defaults
    Invalid config → exit(1). Blocking dependency.
    """
    _load_env()
    path = config_path or _CONFIG_PATH
    raw = _read_yaml(path)
    raw = _apply_env_overrides(raw)
    config = _validate(raw)
    config = _apply_mode_constraints(config)
    log.info("config_loaded mode=%s log_level=%s", config.system.mode.value, config.system.log_level)
    return config


def _load_env() -> None:
    env_path = Path(".env")
    if not env_path.exists():
        return
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        log.critical("config_file_missing path=%s", path)
        sys.exit(1)
    with open(path) as f:
        return yaml.safe_load(f) or {}


def _apply_env_overrides(raw: dict) -> dict:
    if mode := os.environ.get("MONSTER_MODE"):
        raw.setdefault("system", {})["mode"] = mode
    if log_level := os.environ.get("MONSTER_LOG_LEVEL"):
        raw.setdefault("system", {})["log_level"] = log_level
    if portfolio := os.environ.get("MONSTER_PORTFOLIO_VALUE"):
        raw.setdefault("risk", {})["portfolio_value"] = float(portfolio)
    return raw


def _validate(raw: dict) -> MonsterConfig:
    try:
        return MonsterConfig(**raw)
    except ValidationError as exc:
        log.critical("config_validation_failed errors=%s", exc.errors())
        sys.exit(1)


def _apply_mode_constraints(config: MonsterConfig) -> MonsterConfig:
    data = config.model_dump()
    if config.system.mode == SystemMode.REPLAY:
        data["execution"]["max_retries"] = 0
    if config.system.mode == SystemMode.SAFE_MODE:
        data["risk"]["max_open_trades"] = 0
    return MonsterConfig(**data)
