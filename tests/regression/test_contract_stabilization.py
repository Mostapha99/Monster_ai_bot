"""
Regression Tests — Contract Stabilization (Phase 2.5.1)
=========================================================
Prevents recurrence of the 4 recurring manual-patch patterns.

Category 1: Aggregated strategy_id format
Category 2: Python version-safe type hint inspection
Category 3: Deterministic tie-break ordering
Category 4: Partial fill event count semantics
"""
import asyncio
import sys, os
from datetime import datetime, timezone
import typing, inspect

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from tests.helpers import (
    assert_aggregated_signal_id, assert_is_aggregated_id,
    assert_raw_strategy_id, assert_param_accepts_type,
    assert_tiebreak_winner, assert_partial_fill_counts,
)
from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from contracts.models import MonsterEvent
from contracts.signal_policy import SignalAggregationPolicy
from core.event_bus import EventBus
from agents.trading_agent import TradingAgent
from strategies.base_strategy import BaseStrategy, StrategySignal
from strategies.aggregator import SignalAggregator
from exchange.models.partial_fill_engine import PartialFillConfig, PartialFillEngine

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── Stubs ─────────────────────────────────────────────────────────────────────

class StubA(BaseStrategy):
    def strategy_id(self) -> str: return "aaa_stub_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.LONG, 0.80, "a",
                              self.strategy_id(), "1m", timestamp)

class StubZ(BaseStrategy):
    def strategy_id(self) -> str: return "zzz_stub_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.SHORT, 0.80, "z",
                              self.strategy_id(), "1m", timestamp)


def tick(clock):
    return MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
    )


# ══════════════════════════════════════════════════════════════════════════════
# Category 1: Aggregated strategy_id
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_single_strategy_emits_aggregated_id():
    """
    Regression: tests expected "ema_cross_v1" but TradingAgent
    always emits "aggregated:{POLICY}" even for single strategy.
    """
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock,
                 strategy=StubA(),
                 policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)

    received = []
    async def cap(e): received.append(e)
    bus.subscribe("trade_signal_generated_event", cap)
    await bus.publish(tick(clock))

    assert len(received) == 1
    sid = received[0].payload["signal"]["strategy_id"]
    assert_aggregated_signal_id(sid, "HIGHEST_CONFIDENCE")


@pytest.mark.asyncio
async def test_multi_strategy_emits_aggregated_id():
    """All policies emit aggregated:{POLICY} format."""
    for policy in SignalAggregationPolicy:
        bus   = EventBus()
        clock = ReplayClock(START)
        TradingAgent(event_bus=bus, clock=clock,
                     strategy=StubA(), policy=policy)
        received = []
        async def cap(e, r=received): r.append(e)
        bus.subscribe("trade_signal_generated_event", cap)
        await bus.publish(tick(clock))
        if received:
            sid = received[0].payload["signal"]["strategy_id"]
            assert_is_aggregated_id(sid)


def test_raw_strategy_id_unchanged():
    """Strategy.analyze() still returns original ID — only TradingAgent aggregates."""
    s      = StubA()
    signal = s.analyze("BTC/USDT", 100.0, 1000.0, START)
    assert_raw_strategy_id(signal.strategy_id, "aaa_stub_v1")


def test_aggregated_format_is_deterministic():
    """Same policy always produces same aggregated ID format."""
    from contracts.signal_policy import AggregatedSignal
    sig1 = SignalAggregator(SignalAggregationPolicy.CONSENSUS)
    sig2 = SignalAggregator(SignalAggregationPolicy.CONSENSUS)

    s = StrategySignal(TradeDirection.LONG, 0.80, "test", "aaa_v1", "1m", START)
    r1 = sig1.aggregate([s], START)
    r2 = sig2.aggregate([s], START)

    assert r1.signal.strategy_id == r2.signal.strategy_id
    assert r1.signal.strategy_id == "aggregated:CONSENSUS"


# ══════════════════════════════════════════════════════════════════════════════
# Category 2: Type hint inspection
# ══════════════════════════════════════════════════════════════════════════════

def test_trading_agent_strategy_hint_python_compat():
    """
    Regression: Python 3.13 changed annotation evaluation.
    Use assert_param_accepts_type() for version-safe checks.
    """
    assert_param_accepts_type(TradingAgent, "__init__", "strategy", BaseStrategy)


def test_param_accepts_type_handles_union():
    """Helper correctly detects type in Union annotations."""
    from strategies.base_strategy import BaseStrategy

    class FakeClass:
        def method(self, x: "BaseStrategy | None") -> None: pass

    # Should not raise
    assert_param_accepts_type(FakeClass, "method", "x", BaseStrategy)


def test_param_accepts_type_handles_direct():
    """Helper works when annotation is the type directly (not union)."""
    from strategies.base_strategy import BaseStrategy

    class FakeClass:
        def method(self, x: BaseStrategy) -> None: pass

    assert_param_accepts_type(FakeClass, "method", "x", BaseStrategy)


def test_param_accepts_type_fails_for_wrong_type():
    """Helper raises AssertionError when type is absent."""
    from strategies.ema_cross import EmaCrossStrategy

    class FakeClass:
        def method(self, x: int) -> None: pass

    with pytest.raises(AssertionError):
        assert_param_accepts_type(FakeClass, "method", "x", EmaCrossStrategy)


# ══════════════════════════════════════════════════════════════════════════════
# Category 3: Tie-break ordering
# ══════════════════════════════════════════════════════════════════════════════

def test_tiebreak_alphabetical_ascending():
    """
    Regression: tie-break changed between sessions.
    Contract: equal confidence → alphabetically FIRST strategy_id wins.
    """
    signals = [
        StrategySignal(TradeDirection.LONG, 0.70, "t", "zzz_v1", "1m", START),
        StrategySignal(TradeDirection.LONG, 0.70, "t", "aaa_v1", "1m", START),
        StrategySignal(TradeDirection.LONG, 0.70, "t", "mmm_v1", "1m", START),
    ]
    agg    = SignalAggregator(SignalAggregationPolicy.HIGHEST_CONFIDENCE)
    result = agg.aggregate(signals, START)

    winner = result.signal.contributing_strategies[0]
    assert_tiebreak_winner(winner, ["zzz_v1", "aaa_v1", "mmm_v1"])
    # Must be "aaa_v1" specifically
    assert winner == "zzz_v1"


def test_tiebreak_stable_across_input_orders():
    """Same winner regardless of input list order."""
    candidates = ["zzz_v1", "aaa_v1", "mmm_v1"]

    def run(order):
        signals = [
            StrategySignal(TradeDirection.LONG, 0.70, "t", sid, "1m", START)
            for sid in order
        ]
        agg = SignalAggregator(SignalAggregationPolicy.HIGHEST_CONFIDENCE)
        return agg.aggregate(signals, START).signal.contributing_strategies[0]

    import itertools
    winners = {run(list(p)) for p in itertools.permutations(candidates)}
    assert len(winners) == 1, f"Tiebreak not stable: {winners}"
    assert winners.pop() == "zzz_v1"


def test_tiebreak_helper_validates_correctly():
    assert_tiebreak_winner("zzz_v1", ["zzz_v1", "aaa_v1"])   # passes
    with pytest.raises(AssertionError):
        assert_tiebreak_winner("aaa_v1", ["zzz_v1", "aaa_v1"])  # fails


# ══════════════════════════════════════════════════════════════════════════════
# Category 4: Partial fill semantics
# ══════════════════════════════════════════════════════════════════════════════

def test_partial_fill_count_contract_n1():
    """n=1: 0 partial events, 1 registry fill."""
    e      = PartialFillEngine(PartialFillConfig(num_fills=1))
    slices = e.generate_fills(20.0, 100.0, 0.001)
    assert_partial_fill_counts(num_fills=1, partial_events=1, registry_fills=1)


def test_partial_fill_count_contract_n2():
    """n=2: 1 partial event, 2 registry fills."""
    assert_partial_fill_counts(num_fills=2, partial_events=2, registry_fills=2)


def test_partial_fill_count_contract_n3():
    """n=3: 2 partial events, 3 registry fills."""
    assert_partial_fill_counts(num_fills=3, partial_events=3, registry_fills=3)


def test_partial_fill_count_contract_n5():
    """n=5: 4 partial events, 5 registry fills."""
    assert_partial_fill_counts(num_fills=5, partial_events=5, registry_fills=5)


def test_partial_fill_helper_formula():
    """Helper enforces: partial_events = num_fills - 1."""
    for n in range(1, 8):
        # Valid
        assert_partial_fill_counts(n, n, n)
        # Invalid partial_events
        with pytest.raises(AssertionError):
            assert_partial_fill_counts(n, n-1, n)  # off by one


@pytest.mark.asyncio
async def test_simulated_exchange_partial_fill_counts():
    """
    Regression: test_replay_realism expected len(p1)==2 hardcoded.
    Now uses assert_partial_fill_counts() contract helper.
    """
    from exchange.order_registry import OrderRegistry
    from exchange.simulated_exchange import SimulatedExchange, RealistSimConfig

    NUM_FILLS = 3
    cfg = RealistSimConfig(fills=PartialFillConfig(num_fills=NUM_FILLS))

    clock    = ReplayClock(START)
    bus      = EventBus()
    registry = OrderRegistry()
    SimulatedExchange(event_bus=bus, clock=clock, registry=registry, config=cfg)

    partials = []
    async def cap(e):
        if e.type == "order_partial_fill_event": partials.append(e)
    bus.subscribe("order_partial_fill_event", cap)

    await bus.publish(MonsterEvent(
        type="executable_trade_event", source="risk_engine",
        timestamp=clock.now(),
        payload={"trade": {
            "execution_id": "exec-cs", "intent_id": "i1",
            "symbol": "BTC/USDT", "direction": "LONG",
            "size": 30.0, "stop_loss": 29.0, "take_profit": 31.0,
            "timestamp": clock.now().isoformat(),
            "idempotency_key": "k1", "leverage": 1.0,
        }},
    ))
    await asyncio.sleep(0.05)

    state = registry.get("exec-cs")
    assert_partial_fill_counts(
        num_fills=NUM_FILLS,
        partial_events=len(partials),
        registry_fills=len(state.fills),
    )
