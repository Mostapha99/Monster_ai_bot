"""
Regression Test — Schema/Mode Compatibility
============================================
Bug: config/schema.py كانت ge=1 على max_retries و max_open_trades،
     لكن REPLAY و SAFE_MODE يحتاجون value=0.
     mode constraints كانت تكسر validation.

Prevention: هاد test يتحقق أن كل mode constraint قابل للتطبيق بدون validation error.
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from config.schema import MonsterConfig, SystemConfig, ExecutionConfig, RiskConfig
from config.loader import _apply_mode_constraints
from contracts.enums import SystemMode


# كل mode constraint يجب أن تنجح بدون ValidationError
@pytest.mark.parametrize("mode", list(SystemMode))
def test_all_modes_produce_valid_config(mode):
    """Every SystemMode must produce a valid config after constraints applied."""
    config = MonsterConfig(system=SystemConfig(mode=mode))
    # must not raise
    constrained = _apply_mode_constraints(config)
    assert constrained is not None


def test_replay_mode_sets_retries_to_zero():
    """REPLAY mode must disable execution retries (max_retries=0)."""
    config = MonsterConfig(system=SystemConfig(mode=SystemMode.REPLAY))
    constrained = _apply_mode_constraints(config)
    assert constrained.execution.max_retries == 0, \
        "REPLAY mode must set max_retries=0 — schema ge=1 would break this"


def test_safe_mode_sets_open_trades_to_zero():
    """SAFE_MODE must block new trades (max_open_trades=0)."""
    config = MonsterConfig(system=SystemMode.SAFE_MODE if False else
                           MonsterConfig(system=SystemConfig(mode=SystemMode.SAFE_MODE)).system)
    config = MonsterConfig(system=SystemConfig(mode=SystemMode.SAFE_MODE))
    constrained = _apply_mode_constraints(config)
    assert constrained.risk.max_open_trades == 0, \
        "SAFE_MODE must set max_open_trades=0 — schema ge=1 would break this"


def test_schema_allows_zero_max_retries():
    """Schema must accept max_retries=0 — required by REPLAY mode."""
    try:
        cfg = ExecutionConfig(max_retries=0)
        assert cfg.max_retries == 0
    except Exception as exc:
        pytest.fail(f"Schema rejected max_retries=0: {exc}")


def test_schema_allows_zero_max_open_trades():
    """Schema must accept max_open_trades=0 — required by SAFE_MODE."""
    try:
        cfg = RiskConfig(max_open_trades=0)
        assert cfg.max_open_trades == 0
    except Exception as exc:
        pytest.fail(f"Schema rejected max_open_trades=0: {exc}")


def test_constraints_do_not_affect_other_modes():
    """PAPER and LIVE modes must NOT have max_retries or max_open_trades zeroed."""
    for mode in (SystemMode.PAPER, SystemMode.LIVE):
        config = MonsterConfig(system=SystemConfig(mode=mode))
        constrained = _apply_mode_constraints(config)
        assert constrained.execution.max_retries > 0, \
            f"{mode} must not zero max_retries"
        assert constrained.risk.max_open_trades > 0, \
            f"{mode} must not zero max_open_trades"
