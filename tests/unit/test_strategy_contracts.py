"""
Contract Tests — Strategy Architecture
=======================================
هاد الـ tests مو functional — هي architectural boundaries.
إذا فشل واحد منهم: architecture تكسرت.

Rules enforced:
  ✅ Strategy لا تستورد EventBus
  ✅ Strategy لا تستورد adapters
  ✅ Strategy لا تستورد memory/portfolio/risk
  ✅ Strategy لا تستورد logging (side effect)
  ✅ Strategy لا تستورد asyncio (side effect)
  ✅ Strategy.analyze() ماشي async
  ✅ Strategy deterministic — triple replay identical
  ✅ TradingAgent يعمل مع أي BaseStrategy implementation
  ✅ strategy.analyze() يرجع StrategySignal | None فقط
  ✅ StrategySignal frozen — immutable
"""
import ast
import sys
import os
import inspect
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from strategies.base_strategy import BaseStrategy, StrategySignal
from strategies.ema_cross import EmaCrossStrategy
from contracts.enums import TradeDirection

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

# ── Import Boundary Tests (AST-based) ─────────────────────────────────────────

STRATEGY_FILES = [
    "strategies/base_strategy.py",
    "strategies/ema_cross.py",
]

FORBIDDEN_IN_STRATEGIES = [
    "event_bus",
    "adapters",
    "memory",
    "portfolio",
    "risk_engine",
    "decision_engine",
    "execution_engine",
    "logging",       # side effect — use caller's logger
    "asyncio",       # strategies are sync pure functions
]


def _get_imports(filepath: str) -> list[str]:
    """Extract all imported names from a Python file via AST."""
    tree = ast.parse(open(filepath).read())
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name.lower())
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").lower()
            imports.append(module)
            for alias in node.names:
                imports.append(f"{module}.{alias.name}".lower())
    return imports


@pytest.mark.parametrize("strategy_file", STRATEGY_FILES)
@pytest.mark.parametrize("forbidden", FORBIDDEN_IN_STRATEGIES)
def test_strategy_does_not_import_forbidden(strategy_file, forbidden):
    """Strategy files must not import forbidden modules."""
    imports = _get_imports(strategy_file)
    violations = [imp for imp in imports if forbidden in imp]
    assert not violations, (
        f"{strategy_file} imports forbidden '{forbidden}': {violations}\n"
        f"Strategies must be pure — no side effects, no infrastructure."
    )


# ── Interface Contract Tests ───────────────────────────────────────────────────

def test_analyze_is_not_async():
    """strategy.analyze() must be synchronous — no async/await."""
    assert not inspect.iscoroutinefunction(EmaCrossStrategy.analyze), \
        "analyze() must not be async — strategies are pure sync functions"


def test_analyze_returns_signal_or_none():
    """analyze() must return StrategySignal or None — nothing else."""
    s = EmaCrossStrategy(window=3)
    # Before warm-up → None
    result = s.analyze("BTC/USDT", 100.0, 1000.0, START)
    assert result is None

    s.analyze("BTC/USDT", 100.0, 1000.0, START)
    s.analyze("BTC/USDT", 100.0, 1000.0, START)
    result2 = s.analyze("BTC/USDT", 100.5, 1000.0, START)

    if result2 is not None:
        assert isinstance(result2, StrategySignal), \
            f"analyze() must return StrategySignal, got {type(result2)}"


def test_strategy_signal_is_frozen():
    """StrategySignal must be immutable (frozen dataclass)."""
    sig = StrategySignal(
        direction=TradeDirection.LONG,
        confidence=0.75,
        reason="test",
        strategy_id="test_v1",
        timeframe="1m",
        timestamp=START,
    )
    with pytest.raises((TypeError, AttributeError)):
        sig.confidence = 0.99   # type: ignore


def test_strategy_signal_validates_confidence():
    """StrategySignal rejects confidence outside [0, 1]."""
    with pytest.raises(ValueError):
        StrategySignal(
            direction=TradeDirection.LONG,
            confidence=1.5,   # invalid
            reason="test",
            strategy_id="test_v1",
            timeframe="1m",
            timestamp=START,
        )


def test_reset_is_idempotent():
    """Calling reset() multiple times must not raise or corrupt state."""
    s = EmaCrossStrategy(window=5)
    s.reset()
    s.reset()
    s.reset()
    assert not s.is_warmed_up


# ── Determinism Contract Tests ─────────────────────────────────────────────────

def test_triple_replay_identical_signals():
    """
    Core contract: same ticks → identical signals across 3 independent runs.
    Each run creates a fresh strategy instance.
    """
    prices = [100.0, 100.0, 100.0, 100.0, 100.0, 100.5, 99.8, 100.3, 100.7]

    def one_run() -> list:
        s = EmaCrossStrategy(window=5, threshold_pct=0.002)
        results = []
        for p in prices:
            sig = s.analyze("BTC/USDT", p, 1000.0, START)
            results.append(
                {
                    "direction":  sig.direction.value,
                    "confidence": round(sig.confidence, 6),
                    "reason":     sig.reason,
                }
                if sig else None
            )
        return results

    r1, r2, r3 = one_run(), one_run(), one_run()
    assert r1 == r2, "Run 1 ≠ Run 2 — not deterministic"
    assert r2 == r3, "Run 2 ≠ Run 3 — not deterministic"


def test_no_hidden_state_between_instances():
    """Two instances with same inputs must produce same outputs (no class-level state)."""
    prices = [100.0] * 5 + [100.5]

    s1 = EmaCrossStrategy(window=5)
    s2 = EmaCrossStrategy(window=5)

    sigs1 = [s1.analyze("BTC/USDT", p, 1000.0, START) for p in prices]
    sigs2 = [s2.analyze("BTC/USDT", p, 1000.0, START) for p in prices]

    def to_comparable(sig):
        return (sig.direction.value, round(sig.confidence, 6)) if sig else None

    assert [to_comparable(s) for s in sigs1] == [to_comparable(s) for s in sigs2]


def test_strategy_has_no_class_level_mutable_state():
    """Class-level mutable attributes are forbidden — would cause shared state bugs."""
    import inspect
    cls = EmaCrossStrategy
    for name, val in inspect.getmembers(cls):
        if name.startswith("_"):
            continue
        if isinstance(val, (list, dict, set)):
            pytest.fail(
                f"EmaCrossStrategy has class-level mutable attribute '{name}' — "
                f"use instance attributes in __init__ only"
            )


# ── Polymorphism Contract Tests ────────────────────────────────────────────────

class ConstantLongStrategy(BaseStrategy):
    """Minimal strategy for polymorphism tests — always returns LONG after 1 tick."""
    def strategy_id(self) -> str: return "constant_long_v1"
    def timeframe(self) -> str:   return "1m"
    def reset(self) -> None:      self._seen = 0
    def __init__(self):
        self._seen = 0
    def analyze(self, symbol, price, volume, timestamp):
        self._seen += 1
        if self._seen < 2:
            return None
        return StrategySignal(
            direction=TradeDirection.LONG,
            confidence=0.70,
            reason="always long",
            strategy_id=self.strategy_id(),
            timeframe=self.timeframe(),
            timestamp=timestamp,
        )


def test_agent_type_hints_base_strategy():
    """TradingAgent type-hints BaseStrategy — verified via annotations."""
    import inspect
    from agents.trading_agent import TradingAgent
    from strategies.base_strategy import BaseStrategy

    hints = inspect.get_annotations(TradingAgent.__init__, eval_str=True)
    strategy_hint = hints.get("strategy")

    if isinstance(strategy_hint, str):
        assert "BaseStrategy" in strategy_hint
    else:
        assert strategy_hint == BaseStrategy or strategy_hint == BaseStrategy | None


@pytest.mark.asyncio
async def test_agent_works_with_any_base_strategy_implementation():
    """TradingAgent must work with any BaseStrategy — not just EmaCrossStrategy."""
    import asyncio
    from contracts.clock import ReplayClock
    from contracts.models import MonsterEvent
    from core.event_bus import EventBus
    from agents.trading_agent import TradingAgent

    clock    = ReplayClock(START)
    bus      = EventBus()
    strategy = ConstantLongStrategy()
    agent    = TradingAgent(event_bus=bus, clock=clock, strategy=strategy)

    received = []
    async def capture(event: MonsterEvent):
        received.append(event)
    bus.subscribe("trade_signal_generated_event", capture)

    await bus.publish(MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "ETH/USDT", "price": 2000.0, "volume": 500.0},
    ))
    clock.advance(60)

    await bus.publish(MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "ETH/USDT", "price": 2001.0, "volume": 600.0},
    ))

    assert len(received) == 1
    assert received[0].payload["signal"]["direction"]   == "LONG"
    assert "aggregated" in received[0].payload["signal"]["strategy_id"]


def test_all_abstract_methods_must_be_implemented():
    """Any class missing a required method must raise TypeError."""
    class IncompleteStrategy(BaseStrategy):
        def strategy_id(self): return "incomplete"
        def timeframe(self):   return "1m"
        # Missing: analyze(), reset()

    with pytest.raises(TypeError):
        IncompleteStrategy()
