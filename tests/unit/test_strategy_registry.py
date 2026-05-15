"""
Unit Tests — Strategy Registry
================================
Definition of Done:
  ✅ StrategyRegistry registers strategies by ID
  ✅ Duplicate registration raises immediately
  ✅ build() returns correct instance
  ✅ build() raises KeyError for unknown ID
  ✅ available() returns all registered IDs
  ✅ Config-driven: container loads strategy by config.strategy_id
  ✅ Unregistered strategy_id in config → clear error
  ✅ build_default_registry() includes ema_cross_v1
  ✅ Registry is independent — no EventBus, no clock
"""
import sys, os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from strategies.base_strategy import BaseStrategy, StrategySignal
from strategies.ema_cross import EmaCrossStrategy
from strategies.registry import StrategyRegistry, build_default_registry
from contracts.enums import TradeDirection
from datetime import datetime, timezone

START = datetime(2025, 1, 1, tzinfo=timezone.utc)


# ── Stub strategy for isolation ───────────────────────────────────────────────

class StubStrategy(BaseStrategy):
    def strategy_id(self) -> str: return "stub_v1"
    def timeframe(self) -> str:   return "1m"
    def reset(self) -> None:      pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.LONG, 0.70, "stub",
                              self.strategy_id(), self.timeframe(), timestamp)


# ── Registry Tests ────────────────────────────────────────────────────────────

def test_register_and_retrieve():
    registry = StrategyRegistry()
    registry.register(StubStrategy)
    assert registry.is_registered("stub_v1")


def test_build_returns_correct_instance():
    registry = StrategyRegistry()
    registry.register(StubStrategy)
    instance = registry.build("stub_v1")
    assert isinstance(instance, StubStrategy)
    assert isinstance(instance, BaseStrategy)


def test_build_passes_kwargs():
    registry = StrategyRegistry()
    registry.register(EmaCrossStrategy)
    instance = registry.build("ema_cross_v1", window=10)
    assert instance.window == 10


def test_duplicate_registration_raises():
    registry = StrategyRegistry()
    registry.register(StubStrategy)
    with pytest.raises(ValueError, match="already registered"):
        registry.register(StubStrategy)


def test_unknown_strategy_raises_key_error():
    registry = StrategyRegistry()
    with pytest.raises(KeyError, match="not found"):
        registry.build("nonexistent_v99")


def test_available_returns_all_ids():
    registry = StrategyRegistry()
    registry.register(StubStrategy)
    registry.register(EmaCrossStrategy)
    ids = registry.available()
    assert "stub_v1" in ids
    assert "ema_cross_v1" in ids
    assert len(ids) == 2


def test_empty_registry_available():
    registry = StrategyRegistry()
    assert registry.available() == []


def test_is_registered_false_for_unknown():
    registry = StrategyRegistry()
    assert registry.is_registered("ghost_v1") is False


def test_built_instance_is_functional():
    """Strategy from registry must produce signals correctly."""
    registry = StrategyRegistry()
    registry.register(EmaCrossStrategy)
    strategy = registry.build("ema_cross_v1", window=5)

    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    signal = strategy.analyze("BTC/USDT", 100.5, 5000.0, START)

    assert signal is not None
    assert signal.direction == TradeDirection.LONG


# ── Default Registry Tests ────────────────────────────────────────────────────

def test_default_registry_contains_ema_cross():
    registry = build_default_registry()
    assert registry.is_registered("ema_cross_v1")


def test_default_registry_can_build_ema():
    registry = build_default_registry()
    strategy = registry.build("ema_cross_v1")
    assert isinstance(strategy, EmaCrossStrategy)


# ── Config-Driven Tests ───────────────────────────────────────────────────────

def test_container_loads_strategy_from_config():
    """Container must use registry + config.strategy_id, not hardcode EmaCrossStrategy."""
    from config.schema import MonsterConfig
    from container import Container

    config = MonsterConfig()
    assert config.trading_agent.strategy_id == "ema_cross_v1"

    container = Container(config=config)
    assert container.registry is not None
    assert container.registry.is_registered("ema_cross_v1")
    assert isinstance(container.strategy, EmaCrossStrategy)


def test_container_uses_config_window():
    """Container must pass ema_window from config to strategy."""
    from config.schema import MonsterConfig, TradingAgentConfig
    from container import Container

    config = MonsterConfig(trading_agent=TradingAgentConfig(ema_window=8))
    container = Container(config=config)
    assert container.strategy.window == 8


def test_unknown_strategy_id_in_config_raises():
    """If config references unknown strategy_id, Container must raise KeyError."""
    from config.schema import MonsterConfig, TradingAgentConfig
    from container import Container

    config = MonsterConfig(
        trading_agent=TradingAgentConfig(strategy_id="nonexistent_v99")
    )
    with pytest.raises(KeyError):
        Container(config=config)
