"""
Integration Test — Config System (pytest compatible)
"""
import sys
import os

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from config.schema import MonsterConfig, RiskConfig, SystemConfig
from config.loader import _apply_env_overrides, _apply_mode_constraints
from contracts.enums import SystemMode


def test_default_config_is_valid():
    config = MonsterConfig()
    assert config.system.mode == SystemMode.PAPER
    assert config.system.log_level == "INFO"
    assert config.risk.max_position_pct == 0.02
    assert config.risk.min_confidence == 0.65
    assert config.execution.max_retries == 3
    assert config.trading_agent.ema_window == 5


def test_config_loads_from_yaml():
    import yaml
    yaml_content = """
system:
  mode: PAPER
  log_level: INFO
risk:
  max_position_pct: 0.02
  max_daily_loss_pct: 0.05
  max_open_trades: 3
  min_confidence: 0.65
  portfolio_value: 1000.0
  cooldown_after_loss_min: 30
execution:
  order_timeout_sec: 10
  max_retries: 3
  retry_backoff_sec: 2
trading_agent:
  strategy_id: ema_cross_v1
  timeframe: 1m
  ema_window: 5
health:
  check_interval_sec: 30
  execution_latency_warn_ms: 500.0
"""
    raw = yaml.safe_load(yaml_content)
    config = MonsterConfig(**raw)
    assert config.system.mode == SystemMode.PAPER
    assert config.risk.portfolio_value == 1000.0


def test_invalid_confidence_rejected():
    with pytest.raises(Exception):
        RiskConfig(min_confidence=0.3)


def test_invalid_log_level_rejected():
    with pytest.raises(Exception):
        SystemConfig(log_level="VERBOSE")


@pytest.mark.parametrize("mode", list(SystemMode))
def test_all_system_modes_parse(mode):
    config = MonsterConfig(system=SystemConfig(mode=mode))
    assert config.system.mode == mode


def test_replay_mode_disables_retries():
    config = MonsterConfig(system=SystemConfig(mode=SystemMode.REPLAY))
    constrained = _apply_mode_constraints(config)
    assert constrained.execution.max_retries == 0


def test_safe_mode_disables_new_trades():
    config = MonsterConfig(system=SystemConfig(mode=SystemMode.SAFE_MODE))
    constrained = _apply_mode_constraints(config)
    assert constrained.risk.max_open_trades == 0


def test_env_var_overrides_config(monkeypatch):
    monkeypatch.setenv("MONSTER_MODE", "LIVE")
    raw = {"system": {"mode": "PAPER"}}
    result = _apply_env_overrides(raw)
    assert result["system"]["mode"] == "LIVE"
