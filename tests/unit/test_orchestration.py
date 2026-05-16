"""
Tests — Multi-Strategy Orchestration
======================================
Contracts enforced:
  ✅ Strategies sorted by strategy_id before analysis (deterministic)
  ✅ Input order to TradingAgent doesn't affect output
  ✅ Single strategy works (backward compat)
  ✅ Conflicting signals handled by policy
  ✅ payload['signal'] structure preserved
  ✅ No strategy accesses EventBus
  ✅ Risk engine still receives ONE signal
  ✅ Triple replay identical with multi-strategy
  ✅ strategy=X and strategies=[X] produce same result
  ✅ Passing both strategy= and strategies= raises
"""
import asyncio
import sys, os
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from contracts.models import MonsterEvent
from contracts.signal_policy import SignalAggregationPolicy
from core.event_bus import EventBus
from agents.trading_agent import TradingAgent
from strategies.base_strategy import BaseStrategy, StrategySignal
from strategies.ema_cross import EmaCrossStrategy

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── Unique EMA subclasses (duplicate strategy_id protection requires unique IDs)

class EmaFastStrategy(EmaCrossStrategy):
    """window=3, unique ID — avoids duplicate strategy_id with EmaSlowStrategy."""
    STRATEGY_ID = "ema_fast_v1"
    def __init__(self, **kwargs): super().__init__(window=3, **kwargs)
    def strategy_id(self) -> str: return self.STRATEGY_ID

class EmaSlowStrategy(EmaCrossStrategy):
    """window=5, unique ID — avoids duplicate strategy_id with EmaFastStrategy."""
    STRATEGY_ID = "ema_slow_v1"
    def __init__(self, **kwargs): super().__init__(window=5, **kwargs)
    def strategy_id(self) -> str: return self.STRATEGY_ID


# ── Stub strategies ───────────────────────────────────────────────────────────

class AlwaysLong(BaseStrategy):
    def strategy_id(self) -> str: return "always_long_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.LONG, 0.80, "always",
                              self.strategy_id(), self.timeframe(), timestamp)


class AlwaysShort(BaseStrategy):
    def strategy_id(self) -> str: return "always_short_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.SHORT, 0.70, "always",
                              self.strategy_id(), self.timeframe(), timestamp)


class WeakLong(BaseStrategy):
    def strategy_id(self) -> str: return "weak_long_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.LONG, 0.66, "weak",
                              self.strategy_id(), self.timeframe(), timestamp)


def make_tick(clock, price=100.0):
    return MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": price, "volume": 1000.0},
    )


# ── Constructor Contract Tests ────────────────────────────────────────────────

def test_both_strategy_and_strategies_raises():
    bus   = EventBus()
    clock = ReplayClock(START)
    with pytest.raises(ValueError, match="not both"):
        TradingAgent(event_bus=bus, clock=clock,
                     strategy=AlwaysLong(), strategies=[AlwaysShort()])


def test_neither_strategy_raises():
    bus   = EventBus()
    clock = ReplayClock(START)
    with pytest.raises(ValueError):
        TradingAgent(event_bus=bus, clock=clock)


def test_single_strategy_kwarg_works():
    bus   = EventBus()
    clock = ReplayClock(START)
    agent = TradingAgent(event_bus=bus, clock=clock, strategy=AlwaysLong())
    assert agent.strategy_ids == ["always_long_v1"]


def test_strategies_list_sorted_by_id():
    bus   = EventBus()
    clock = ReplayClock(START)
    # Pass in reverse alphabetical order
    agent = TradingAgent(event_bus=bus, clock=clock,
                         strategies=[AlwaysShort(), AlwaysLong(), WeakLong()])
    # Must be sorted regardless of input order
    assert agent.strategy_ids == ["always_long_v1", "always_short_v1", "weak_long_v1"]


def test_single_and_list_of_one_produce_same_order():
    bus1   = EventBus(); clock1 = ReplayClock(START)
    bus2   = EventBus(); clock2 = ReplayClock(START)
    agent1 = TradingAgent(event_bus=bus1, clock=clock1, strategy=AlwaysLong())
    agent2 = TradingAgent(event_bus=bus2, clock=clock2, strategies=[AlwaysLong()])
    assert agent1.strategy_ids == agent2.strategy_ids


# ── Signal Publishing Tests ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_single_strategy_publishes_signal():
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock, strategy=AlwaysLong())

    received = []
    bus.subscribe("trade_signal_generated_event",
                  lambda e: received.append(e) or asyncio.sleep(0))

    await bus.publish(make_tick(clock))
    assert len(received) == 1
    assert received[0].payload["signal"]["direction"] == "LONG"


@pytest.mark.asyncio
async def test_multi_strategy_consensus_publishes():
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock,
                 strategies=[AlwaysLong(), WeakLong()],
                 policy=SignalAggregationPolicy.CONSENSUS)

    received = []
    async def cap(e): received.append(e)
    bus.subscribe("trade_signal_generated_event", cap)

    await bus.publish(make_tick(clock))
    assert len(received) == 1
    assert received[0].payload["signal"]["direction"] == "LONG"


@pytest.mark.asyncio
async def test_conflict_consensus_no_signal():
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock,
                 strategies=[AlwaysLong(), AlwaysShort()],
                 policy=SignalAggregationPolicy.CONSENSUS)

    received = []
    async def cap(e): received.append(e)
    bus.subscribe("trade_signal_generated_event", cap)

    await bus.publish(make_tick(clock))
    assert len(received) == 0   # conflict → no signal


@pytest.mark.asyncio
async def test_conflict_highest_confidence_picks_winner():
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock,
                 strategies=[AlwaysLong(), AlwaysShort()],  # LONG=0.80 > SHORT=0.70
                 policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)

    received = []
    async def cap(e): received.append(e)
    bus.subscribe("trade_signal_generated_event", cap)

    await bus.publish(make_tick(clock))
    assert len(received) == 1
    assert received[0].payload["signal"]["direction"] == "LONG"
    assert received[0].payload["signal"]["confidence"] == 0.80


@pytest.mark.asyncio
async def test_payload_structure_preserved():
    """payload['signal']['direction'] contract must never break."""
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock, strategy=AlwaysLong())

    received = []
    async def cap(e): received.append(e)
    bus.subscribe("trade_signal_generated_event", cap)

    await bus.publish(make_tick(clock))
    assert len(received) == 1
    sig = received[0].payload["signal"]
    assert "direction"   in sig
    assert "confidence"  in sig
    assert "strategy_id" in sig
    assert "signal_id"   in sig
    assert "symbol"      in sig
    assert "timestamp"   in sig


# ── Determinism Tests ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_input_order_does_not_affect_output():
    """Strategies passed in different order must produce identical signals."""
    async def run(order):
        bus   = EventBus()
        clock = ReplayClock(START)
        TradingAgent(event_bus=bus, clock=clock,
                     strategies=order,
                     policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE)
        received = []
        async def cap(e): received.append(e)
        bus.subscribe("trade_signal_generated_event", cap)
        await bus.publish(make_tick(clock))
        return received[0].payload["signal"] if received else None

    order1 = [AlwaysLong(), AlwaysShort(), WeakLong()]
    order2 = [AlwaysShort(), WeakLong(), AlwaysLong()]
    order3 = [WeakLong(), AlwaysLong(), AlwaysShort()]

    r1, r2, r3 = await run(order1), await run(order2), await run(order3)
    assert r1 is not None
    assert r1["direction"]  == r2["direction"]  == r3["direction"]
    assert r1["confidence"] == r2["confidence"] == r3["confidence"]


@pytest.mark.asyncio
async def test_triple_replay_multi_strategy():
    """Same ticks + same strategies → identical signals across 3 runs."""
    from replay.historical_loader import HistoricalLoader
    from replay.replay_session import ReplaySession
    from core.decision_engine import DecisionEngine
    from core.risk_engine import RiskEngine, RiskConfig
    from core.execution_engine import ExecutionEngine
    from core.idempotency_service import IdempotencyService
    from adapters.paper_trading_adapter import PaperTradingAdapter

    deltas = [0.0]*5 + [0.5, 0.6, 0.5]
    ticks  = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=8, price_deltas=deltas
    )

    async def one_run():
        clock = ReplayClock(START)
        bus   = EventBus()
        TradingAgent(event_bus=bus, clock=clock,
                     strategies=[EmaFastStrategy(),
                                  EmaSlowStrategy()],  # same direction, different window
                     policy=SignalAggregationPolicy.CONSENSUS)
        DecisionEngine(event_bus=bus, clock=clock)
        cfg = RiskConfig(portfolio_value=1000.0)
        RiskEngine(event_bus=bus, clock=clock, config=cfg)
        adapter = PaperTradingAdapter(clock=clock)
        ExecutionEngine(event_bus=bus, adapter=adapter,
                        idempotency=IdempotencyService(), clock=clock)
        session = ReplaySession(event_bus=bus, clock=clock)
        result  = await session.run(ticks)
        return result.to_dict()

    r1, r2, r3 = await one_run(), await one_run(), await one_run()
    assert r1 == r2 == r3, f"Non-deterministic!\n{r1}\n{r2}\n{r3}"


# ── Architecture Contract Tests (AST-based) ───────────────────────────────────

def test_trading_agent_does_not_call_strategy_async():
    """Strategies must be called synchronously inside TradingAgent."""
    import ast
    tree = ast.parse(open("agents/trading_agent.py").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Await):
            # Check if it's awaiting a strategy method
            if isinstance(node.value, ast.Call):
                func = node.value.func
                if isinstance(func, ast.Attribute):
                    assert func.attr != "analyze", \
                        "strategy.analyze() must NOT be awaited — strategies are sync"


def test_strategy_ids_are_deterministically_sorted():
    """TradingAgent.strategy_ids always alphabetical regardless of input."""
    bus   = EventBus()
    clock = ReplayClock(START)
    for _ in range(5):
        agent = TradingAgent(
            event_bus=bus, clock=clock,
            strategies=[WeakLong(), AlwaysShort(), AlwaysLong()],
        )
        assert agent.strategy_ids == sorted(agent.strategy_ids), \
            "strategy_ids must be alphabetically sorted always"


def test_no_strategy_receives_event_bus():
    """Strategies must not have EventBus reference after agent init."""
    bus   = EventBus()
    clock = ReplayClock(START)
    strats = [AlwaysLong(), AlwaysShort()]
    TradingAgent(event_bus=bus, clock=clock, strategies=strats)
    for s in strats:
        assert not hasattr(s, "_bus"), \
            f"Strategy {s.strategy_id()} has _bus — violates isolation"
        assert not hasattr(s, "event_bus"), \
            f"Strategy {s.strategy_id()} has event_bus — violates isolation"
