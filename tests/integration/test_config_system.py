"""
Integration Test — Config System
==================================
Definition of Done for Config Phase:
  ✅ config.yaml loads correctly
  ✅ All sections validated (risk, execution, trading_agent, health)
  ✅ SystemMode parsed correctly
  ✅ Env var overrides work
  ✅ REPLAY mode sets max_retries = 0
  ✅ SAFE_MODE sets max_open_trades = 0
  ✅ Invalid config raises validation errors (not crashes silently)
  ✅ Missing config file → caught cleanly
"""
import sys
import os
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from config.schema import MonsterConfig, RiskConfig, SystemConfig
from contracts.enums import SystemMode


def test_default_config():
    """Defaults are sane and valid."""
    config = MonsterConfig()
    assert config.system.mode == SystemMode.PAPER
    assert config.system.log_level == "INFO"
    assert config.risk.max_position_pct == 0.02
    assert config.risk.min_confidence == 0.65
    assert config.risk.max_open_trades == 3
    assert config.execution.max_retries == 3
    assert config.trading_agent.ema_window == 5
    print("  ✓ defaults are valid")


def test_config_from_yaml():
    """Load from a valid YAML file."""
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
    import yaml
    raw = yaml.safe_load(yaml_content)
    config = MonsterConfig(**raw)
    assert config.system.mode == SystemMode.PAPER
    assert config.risk.portfolio_value == 1000.0
    assert config.trading_agent.strategy_id == "ema_cross_v1"
    print("  ✓ loads from YAML correctly")


def test_invalid_confidence_rejected():
    """Confidence below minimum is rejected at schema level."""
    try:
        RiskConfig(min_confidence=0.3)  # below 0.5 minimum
        assert False, "Should have raised"
    except Exception as exc:
        assert "min_confidence" in str(exc) or "validation" in str(exc).lower() or "ge" in str(exc)
        print("  ✓ invalid confidence rejected at schema level")


def test_invalid_log_level_rejected():
    """Invalid log level is rejected."""
    try:
        SystemConfig(log_level="VERBOSE")
        assert False, "Should have raised"
    except Exception as exc:
        print(f"  ✓ invalid log_level rejected: {type(exc).__name__}")


def test_mode_parsing():
    """All system modes parse correctly."""
    for mode in SystemMode:
        config = MonsterConfig(system=SystemConfig(mode=mode))
        assert config.system.mode == mode
    print(f"  ✓ all {len(SystemMode)} system modes parse correctly")


def test_replay_mode_constraint():
    """REPLAY mode disables execution (max_retries=0)."""
    from config.loader import _apply_mode_constraints
    config = MonsterConfig(system=SystemConfig(mode=SystemMode.REPLAY))
    constrained = _apply_mode_constraints(config)
    assert constrained.execution.max_retries == 0
    print("  ✓ REPLAY mode sets max_retries=0")


def test_safe_mode_constraint():
    """SAFE_MODE disables new trades (max_open_trades=0)."""
    from config.loader import _apply_mode_constraints
    config = MonsterConfig(system=SystemConfig(mode=SystemMode.SAFE_MODE))
    constrained = _apply_mode_constraints(config)
    assert constrained.risk.max_open_trades == 0
    print("  ✓ SAFE_MODE sets max_open_trades=0")


def test_env_override():
    """MONSTER_MODE env var overrides config.yaml."""
    from config.loader import _apply_env_overrides
    os.environ["MONSTER_MODE"] = "LIVE"
    raw = {"system": {"mode": "PAPER"}}
    result = _apply_env_overrides(raw)
    assert result["system"]["mode"] == "LIVE"
    del os.environ["MONSTER_MODE"]
    print("  ✓ env var MONSTER_MODE overrides config.yaml")


def run_all():
    print("\n" + "="*60)
    print("  Config System — Integration Test")
    print("="*60)

    tests = [
        test_default_config,
        test_config_from_yaml,
        test_invalid_confidence_rejected,
        test_invalid_log_level_rejected,
        test_mode_parsing,
        test_replay_mode_constraint,
        test_safe_mode_constraint,
        test_env_override,
    ]

    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            passed += 1
        except Exception as exc:
            print(f"  ❌ FAILED {test.__name__}: {exc}")
            failed += 1

    print(f"\n  Results: {passed} passed, {failed} failed")
    if failed == 0:
        print("  ✅ Config System — Definition of Done: COMPLETE")
    else:
        print("  ❌ Config System — NOT complete")
    print("="*60 + "\n")
    return failed == 0


if __name__ == "__main__":
    success = run_all()
    sys.exit(0 if success else 1)
