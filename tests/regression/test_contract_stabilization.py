"""
Regression Tests — Contract Stabilization (Phase 2.5.1)
=========================================================
Tests are built on OBSERVED behavior, not assumptions.
Each category has a documented contract comment.
No sed patches needed — helpers encode the contracts.
"""
import asyncio
import sys, os, itertools
from datetime import datetime, timezone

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

class StubLong(BaseStrategy):
    def __init__(self, sid="stub_long_v1", conf=0.80):
        self._sid, self._conf = sid, conf
    def strategy_id(self): return self._sid
    def timeframe(self):   return "1m"
    def reset(self):       pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.LONG, self._conf,
                              "stub", self._sid, "1m", timestamp)


class StubShort(BaseStrategy):
    def __init__(self, sid="stub_short_v1", conf=0.70):
        self._sid, self._conf = sid, conf
    def strategy_id(self): return self._sid
    def timeframe(self):   return "1m"
    def reset(self):       pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.SHORT, self._conf,
                              "stub", self._sid, "1m", timestamp)


def tick(clock):
    return MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
    )


# ══════════════════════════════════════════════════════════════════════════════
# Category 1: Aggregated strategy_id
# Contract: "aggregated:{POLICY_VALUE}"
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_single_strategy_emits_aggregated_id():
    bus = EventBus(); clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock, strategy=StubLong(),
                 policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)
    received = []
    async def cap(e): received.append(e)
    bus.subscribe("trade_signal_generated_event", cap)
    await bus.publish(tick(clock))
    assert len(received) == 1
    assert_aggregated_signal_id(
        received[0].payload["signal"]["strategy_id"],
        "HIGHEST_CONFIDENCE",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", list(SignalAggregationPolicy))
async def test_all_policies_emit_aggregated_id(policy):
    bus = EventBus(); clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock, strategy=StubLong(), policy=policy)
    received = []
    async def cap(e): received.append(e)
    bus.subscribe("trade_signal_generated_event", cap)
    await bus.publish(tick(clock))
    if received:
        assert_is_aggregated_id(received[0].payload["signal"]["strategy_id"])


def test_raw_strategy_id_unaffected():
    """strategy.analyze() still returns the original ID."""
    s = StubLong(sid="my_strategy_v1")
    signal = s.analyze("BTC/USDT", 100.0, 1000.0, START)
    assert_raw_strategy_id(signal.strategy_id, "my_strategy_v1")


def test_aggregated_id_format_exact():
    """Format is exactly 'aggregated:{policy.value}' — no variation."""
    from strategies.base_strategy import StrategySignal
    s = StrategySignal(TradeDirection.LONG, 0.80, "r", "sid_v1", "1m", START)
    for policy in SignalAggregationPolicy:
        agg = SignalAggregator(policy=policy)
        result = agg.aggregate([s], START)
        if result.signal:
            expected = f"aggregated:{policy.value}"
            assert result.signal.strategy_id == expected, \
                f"Policy {policy}: got '{result.signal.strategy_id}'"


# ══════════════════════════════════════════════════════════════════════════════
# Category 2: Type hint inspection (Python 3.10–3.13)
# Contract: strategy param includes BaseStrategy in annotation
# ══════════════════════════════════════════════════════════════════════════════

def test_trading_agent_strategy_hint():
    assert_param_accepts_type(TradingAgent, "__init__", "strategy", BaseStrategy)


def test_helper_handles_union_annotation():
    class C:
        def m(self, x: "BaseStrategy | None") -> None: pass
    assert_param_accepts_type(C, "m", "x", BaseStrategy)


def test_helper_handles_direct_annotation():
    class C:
        def m(self, x: BaseStrategy) -> None: pass
    assert_param_accepts_type(C, "m", "x", BaseStrategy)


def test_helper_fails_for_absent_type():
    class C:
        def m(self, x: int) -> None: pass
    with pytest.raises(AssertionError):
        assert_param_accepts_type(C, "m", "x", BaseStrategy)


# ══════════════════════════════════════════════════════════════════════════════
# Category 3: Tie-break ordering
# Contract: equal confidence → max(strategy_id) wins (alphabetically LAST)
# ══════════════════════════════════════════════════════════════════════════════

def test_tiebreak_last_alphabetically_wins():
    """zzz_v1 beats aaa_v1 at equal confidence."""
    signals = [
        StrategySignal(TradeDirection.LONG, 0.70, "t", "zzz_v1", "1m", START),
        StrategySignal(TradeDirection.LONG, 0.70, "t", "aaa_v1", "1m", START),
    ]
    agg    = SignalAggregator(SignalAggregationPolicy.HIGHEST_CONFIDENCE)
    result = agg.aggregate(signals, START)
    winner = result.signal.contributing_strategies[0]
    assert_tiebreak_winner(winner, ["zzz_v1", "aaa_v1"])
    assert winner == "zzz_v1"


def test_tiebreak_stable_all_permutations():
    """Same winner regardless of input order."""
    candidates = ["zzz_v1", "aaa_v1", "mmm_v1"]
    agg = SignalAggregator(SignalAggregationPolicy.HIGHEST_CONFIDENCE)

    winners = set()
    for perm in itertools.permutations(candidates):
        signals = [
            StrategySignal(TradeDirection.LONG, 0.70, "t", sid, "1m", START)
            for sid in perm
        ]
        result = agg.aggregate(signals, START)
        winners.add(result.signal.contributing_strategies[0])

    assert len(winners) == 1, f"Non-deterministic tiebreak: {winners}"
    assert_tiebreak_winner(winners.pop(), candidates)


def test_tiebreak_helper_fails_for_wrong_winner():
    with pytest.raises(AssertionError):
        assert_tiebreak_winner("aaa_v1", ["zzz_v1", "aaa_v1"])


def test_higher_confidence_wins_over_tiebreak():
    """When confidence differs, higher confidence always wins."""
    signals = [
        StrategySignal(TradeDirection.LONG, 0.90, "t", "aaa_v1", "1m", START),
        StrategySignal(TradeDirection.LONG, 0.70, "t", "zzz_v1", "1m", START),
    ]
    agg    = SignalAggregator(SignalAggregationPolicy.HIGHEST_CONFIDENCE)
    result = agg.aggregate(signals, START)
    assert result.signal.contributing_strategies[0] == "aaa_v1"


# ══════════════════════════════════════════════════════════════════════════════
# Category 4: Partial fill event counts
# Contract: num_fills=1 → 0 partial events; num_fills=N → N partial events
# ══════════════════════════════════════════════════════════════════════════════

def test_partial_fill_formula_single():
    """num_fills=1: no partial events (single fill → directly filled_event)."""
    assert_partial_fill_counts(num_fills=1, partial_events=0, registry_fills=1)


@pytest.mark.parametrize("n", [2, 3, 4, 5])
def test_partial_fill_formula_multi(n):
    """num_fills=N: N partial events + N registry fills."""
    assert_partial_fill_counts(num_fills=n, partial_events=n, registry_fills=n)


def test_partial_fill_helper_rejects_wrong_count():
    with pytest.raises(AssertionError):
        assert_partial_fill_counts(num_fills=3, partial_events=2, registry_fills=3)


@pytest.mark.asyncio
async def test_simulated_exchange_partial_fill_counts():
    """End-to-end: simulated exchange matches partial fill contract."""
    from exchange.order_registry import OrderRegistry
    from exchange.simulated_exchange import SimulatedExchange, RealistSimConfig

    for num_fills in [1, 2, 3]:
        cfg      = RealistSimConfig(fills=PartialFillConfig(num_fills=num_fills))
        clock    = ReplayClock(START)
        bus      = EventBus()
        registry = OrderRegistry()
        SimulatedExchange(event_bus=bus, clock=clock, registry=registry, config=cfg)

        partials = []
        async def cap(e, p=partials):
            if e.type == "order_partial_fill_event": p.append(e)
        bus.subscribe("order_partial_fill_event", cap)

        eid = f"exec-{num_fills}"
        await bus.publish(MonsterEvent(
            type="executable_trade_event", source="test",
            timestamp=clock.now(),
            payload={"trade": {
                "execution_id": eid, "intent_id": "i1",
                "symbol": "BTC/USDT", "direction": "LONG", "size": 30.0,
                "stop_loss": 29.0, "take_profit": 31.0,
                "timestamp": clock.now().isoformat(),
                "idempotency_key": f"k{num_fills}", "leverage": 1.0,
            }},
        ))
        await asyncio.sleep(0.05)

        state = registry.get(eid)
        assert_partial_fill_counts(
            num_fills=num_fills,
            partial_events=len(partials),
            registry_fills=len(state.fills),
        )
