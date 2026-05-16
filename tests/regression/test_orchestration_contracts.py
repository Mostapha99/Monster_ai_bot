"""
Regression Tests — Multi-Strategy Orchestration Contracts
==========================================================
Prevents recurrence of known failure modes.

Bug categories covered:
  1. Empty strategies list → silent failure
  2. Duplicate strategy_id → non-deterministic ordering
  3. SignalAggregator gains mutable state
  4. Input order affects output
  5. asyncio.gather introduced (breaks sync contract)
  6. Aggregated signal loses payload structure
"""
import ast
import sys
import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from contracts.models import MonsterEvent
from contracts.signal_policy import SignalAggregationPolicy
from core.event_bus import EventBus
from agents.trading_agent import TradingAgent
from strategies.aggregator import SignalAggregator
from strategies.base_strategy import BaseStrategy, StrategySignal

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── Stub strategies ───────────────────────────────────────────────────────────

class StubLong(BaseStrategy):
    def __init__(self, sid="stub_long_v1", conf=0.80):
        self._sid = sid; self._conf = conf
    def strategy_id(self) -> str: return self._sid
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.LONG, self._conf, "stub",
                              self._sid, "1m", timestamp)

class StubShort(BaseStrategy):
    def __init__(self, sid="stub_short_v1", conf=0.70):
        self._sid = sid; self._conf = conf
    def strategy_id(self) -> str: return self._sid
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.SHORT, self._conf, "stub",
                              self._sid, "1m", timestamp)


# ── Regression 1: Empty strategies → ValueError ───────────────────────────────

def test_empty_strategies_list_raises_immediately():
    """
    Regression: TradingAgent(strategies=[]) must fail fast.
    Silent fallback = undefined behavior downstream.
    """
    bus   = EventBus()
    clock = ReplayClock(START)
    with pytest.raises(ValueError, match="at least one strategy"):
        TradingAgent(event_bus=bus, clock=clock, strategies=[])


def test_empty_strategies_fails_before_subscribing():
    """ValueError must be raised in __init__, not lazily on first tick."""
    bus   = EventBus()
    clock = ReplayClock(START)
    try:
        TradingAgent(event_bus=bus, clock=clock, strategies=[])
    except ValueError:
        pass
    # No subscriber should have been registered
    assert "market_tick_received_event" not in bus._subscribers or \
           len(bus._subscribers.get("market_tick_received_event", [])) == 0


# ── Regression 2: Duplicate strategy_id → ValueError ─────────────────────────

def test_duplicate_strategy_id_raises_immediately():
    """
    Regression: Two strategies with same ID = non-deterministic sort key.
    Must fail fast with clear message.
    """
    bus   = EventBus()
    clock = ReplayClock(START)
    dup1  = StubLong(sid="same_id_v1", conf=0.80)
    dup2  = StubLong(sid="same_id_v1", conf=0.65)  # same ID, different conf
    with pytest.raises(ValueError, match="Duplicate strategy_id"):
        TradingAgent(event_bus=bus, clock=clock, strategies=[dup1, dup2])


def test_duplicate_single_strategy_ok():
    """Single strategy (no list) never causes duplicate — no false positive."""
    bus   = EventBus()
    clock = ReplayClock(START)
    agent = TradingAgent(event_bus=bus, clock=clock, strategy=StubLong())
    assert len(agent.strategy_ids) == 1


# ── Regression 3: SignalAggregator stays stateless ───────────────────────────

def test_aggregator_has_no_mutable_history():
    """
    Regression: Aggregator must not accumulate history between calls.
    If it stores previous signals, replay becomes non-deterministic.
    """
    import inspect
    agg = SignalAggregator(policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)

    # Check instance attributes after construction
    mutable_state = []
    for name, val in vars(agg).items():
        if isinstance(val, (list, dict, set)) and not name.startswith("_policy"):
            mutable_state.append((name, type(val).__name__))

    assert not mutable_state, (
        f"SignalAggregator has mutable state: {mutable_state}. "
        f"This breaks replay determinism."
    )


def test_aggregator_repeated_calls_identical():
    """Same inputs to aggregator always produce same output."""
    signals = [
        StrategySignal(TradeDirection.LONG, 0.80, "r", "aaa_v1", "1m", START),
        StrategySignal(TradeDirection.SHORT, 0.70, "r", "bbb_v1", "1m", START),
    ]
    agg = SignalAggregator(policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)

    r1 = agg.aggregate(signals, START)
    r2 = agg.aggregate(signals, START)
    r3 = agg.aggregate(signals, START)

    def key(r):
        return (r.signal.direction.value if r.signal else None,
                r.signal.confidence if r.signal else None)

    assert key(r1) == key(r2) == key(r3), "Aggregator is not stateless"


# ── Regression 4: Input order independence ────────────────────────────────────

@pytest.mark.asyncio
async def test_shuffled_input_order_identical_output():
    """
    Regression: strategies passed in any order must produce same signal.
    Core determinism guarantee.
    """
    import asyncio
    import itertools

    strategies = [
        StubLong(sid="aaa_v1", conf=0.80),
        StubShort(sid="bbb_v1", conf=0.70),
        StubLong(sid="ccc_v1", conf=0.65),
    ]

    results = []
    for perm in itertools.permutations(strategies):
        bus   = EventBus()
        clock = ReplayClock(START)
        TradingAgent(event_bus=bus, clock=clock,
                     strategies=list(perm),
                     policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)
        received = []
        async def cap(e, r=received): r.append(e)
        bus.subscribe("trade_signal_generated_event", cap)
        await bus.publish(MonsterEvent(
            type="market_tick_received_event", source="test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
        ))
        key = (
            received[0].payload["signal"]["direction"],
            received[0].payload["signal"]["confidence"],
        ) if received else None
        results.append(key)

    # All 6 permutations must produce identical result
    assert len(set(str(r) for r in results)) == 1, \
        f"Input order affects output: {results}"


# ── Regression 5: No asyncio.gather in orchestration ─────────────────────────

def test_no_asyncio_gather_in_trading_agent():
    """
    Regression: asyncio.gather would make strategy execution order
    non-deterministic (scheduling-dependent). Must use sequential loop.
    """
    tree = ast.parse(open("agents/trading_agent.py").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = ""
            if isinstance(func, ast.Attribute):
                name = func.attr
            elif isinstance(func, ast.Name):
                name = func.id
            assert name != "gather", (
                "asyncio.gather found in trading_agent.py. "
                "Strategy execution must be sequential for determinism."
            )


def test_no_sleep_in_orchestration_tests():
    """
    Regression: asyncio.sleep > 0 in tests slows suite and hides timing bugs.
    Only asyncio.sleep(0) (yield) is acceptable.
    """
    import re
    test_file = "tests/unit/test_orchestration.py"
    content   = open(test_file).read()
    # Find sleep calls with non-zero durations
    bad_sleeps = re.findall(r"asyncio\.sleep\s*\(\s*([0-9]+\.?[0-9]*)\s*\)", content)
    non_zero   = [s for s in bad_sleeps if float(s) > 0]
    assert not non_zero, \
        f"Real sleeps found in {test_file}: {non_zero}. Use sleep(0) only."


# ── Regression 6: Payload structure preserved ────────────────────────────────

@pytest.mark.asyncio
async def test_aggregated_signal_payload_structure():
    """
    Regression: payload must always be {"signal": {...}}.
    Direct flat payload breaks DecisionEngine.
    """
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock, strategy=StubLong())

    received = []
    async def cap(e): received.append(e)
    bus.subscribe("trade_signal_generated_event", cap)

    await bus.publish(MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
    ))

    assert len(received) == 1
    payload = received[0].payload
    assert "signal" in payload, \
        "payload must have 'signal' key — flat structure breaks DecisionEngine"

    sig = payload["signal"]
    required_keys = {"direction", "confidence", "strategy_id",
                     "signal_id", "symbol", "timestamp", "timeframe", "reason"}
    missing = required_keys - set(sig.keys())
    assert not missing, f"signal dict missing keys: {missing}"


@pytest.mark.asyncio
async def test_multi_strategy_same_payload_structure():
    """Payload structure identical for single vs multi-strategy."""
    async def get_payload(agent_kwargs):
        bus   = EventBus()
        clock = ReplayClock(START)
        TradingAgent(event_bus=bus, clock=clock, **agent_kwargs)
        received = []
        async def cap(e): received.append(e)
        bus.subscribe("trade_signal_generated_event", cap)
        await bus.publish(MonsterEvent(
            type="market_tick_received_event", source="test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
        ))
        return set(received[0].payload["signal"].keys()) if received else set()

    keys_single = await get_payload({"strategy": StubLong()})
    keys_multi  = await get_payload({
        "strategies": [StubLong(sid="aaa_v1"), StubLong(sid="bbb_v1", conf=0.65)],
        "policy": SignalAggregationPolicy.HIGHEST_CONFIDENCE,
    })

    assert keys_single == keys_multi, \
        f"Payload structure differs: single={keys_single} multi={keys_multi}"
