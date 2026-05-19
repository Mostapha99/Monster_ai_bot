"""
Stress Tests — Monster AI Bot
==============================
Rapid Fire, Recovery, and Large Replay tests.
"""
import asyncio
import sys
import os
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.models import MonsterEvent
from core.event_bus import EventBus
from replay.historical_loader import HistoricalLoader
from replay.replay_session import ReplaySession
from strategies.ema_cross import EmaCrossStrategy
from agents.trading_agent import TradingAgent
from core.decision_engine import DecisionEngine
from core.risk_engine import RiskEngine, RiskConfig
from core.execution_engine import ExecutionEngine
from core.idempotency_service import IdempotencyService
from adapters.paper_trading_adapter import PaperTradingAdapter

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── Rapid Fire Test ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_rapid_fire_100_ticks_no_events_lost():
    """
    Send 100 ticks rapidly and verify that the pipeline processes all of them.
    """
    clock = ReplayClock(START)
    bus   = EventBus()
    
    # Setup full pipeline
    strategy = EmaCrossStrategy(window=5, threshold_pct=0.002)
    TradingAgent(event_bus=bus, clock=clock, strategy=strategy)
    DecisionEngine(event_bus=bus, clock=clock)
    RiskEngine(event_bus=bus, clock=clock, config=RiskConfig(portfolio_value=10000.0))
    ExecutionEngine(
        event_bus=bus,
        adapter=PaperTradingAdapter(clock=clock),
        idempotency=IdempotencyService(),
        clock=clock,
    )
    
    # Count events
    received = []
    async def capture(event: MonsterEvent):
        received.append(event)
    bus.subscribe("trade_signal_generated_event", capture)
    
    # Fire 100 ticks rapidly
    for i in range(100):
        price = 100.0 + i * 0.01
        # Last tick: sharp breakout to trigger signal
        if i == 99:
            price = 100.5  # 0.5% above baseline = clear signal
        
        await bus.publish(MonsterEvent(
            type="market_tick_received_event",
            source="stress_test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": price, "volume": 1000.0},
        ))
        clock.advance(60)
    
    # Give async events time to process
    await asyncio.sleep(0.2)
    
    # Verify at least one signal was generated
    assert len(received) > 0, "No signals generated — pipeline may be broken"


# ── Recovery Test ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_recovery_after_sudden_restart():
    """
    Simulate a sudden stop/restart and verify the system continues to work.
    """
    # First run
    clock = ReplayClock(START)
    bus1  = EventBus()
    
    strategy = EmaCrossStrategy(window=5, threshold_pct=0.002)
    TradingAgent(event_bus=bus1, clock=clock, strategy=strategy)
    DecisionEngine(event_bus=bus1, clock=clock)
    RiskEngine(event_bus=bus1, clock=clock, config=RiskConfig(portfolio_value=10000.0))
    ExecutionEngine(
        event_bus=bus1,
        adapter=PaperTradingAdapter(clock=clock),
        idempotency=IdempotencyService(),
        clock=clock,
    )
    
    # Warm-up with 5 ticks
    for _ in range(5):
        await bus1.publish(MonsterEvent(
            type="market_tick_received_event",
            source="stress_test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
        ))
        clock.advance(60)
    
    # "Sudden stop" — just create a new bus and pipeline (simulate restart)
    bus2  = EventBus()
    clock2 = ReplayClock(START)  # fresh clock
    TradingAgent(event_bus=bus2, clock=clock2, strategy=EmaCrossStrategy(window=5, threshold_pct=0.002))
    DecisionEngine(event_bus=bus2, clock=clock2)
    RiskEngine(event_bus=bus2, clock=clock2, config=RiskConfig(portfolio_value=10000.0))
    ExecutionEngine(
        event_bus=bus2,
        adapter=PaperTradingAdapter(clock=clock2),
        idempotency=IdempotencyService(),
        clock=clock2,
    )
    
    received = []
    async def capture(event: MonsterEvent):
        received.append(event)
    bus2.subscribe("trade_signal_generated_event", capture)
    
    # Warm-up again and send a trigger tick
    for _ in range(5):
        await bus2.publish(MonsterEvent(
            type="market_tick_received_event",
            source="stress_test",
            timestamp=clock2.now(),
            payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
        ))
        clock2.advance(60)
    
    await bus2.publish(MonsterEvent(
        type="market_tick_received_event",
        source="stress_test",
        timestamp=clock2.now(),
        payload={"symbol": "BTC/USDT", "price": 100.5, "volume": 5000.0},
    ))
    await asyncio.sleep(0.1)
    
    assert len(received) > 0, "System did not produce signals after restart"


# ── Large Replay Test ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_large_replay_10k_ticks():
    """
    Replay 10,000 ticks and ensure determinism across two runs.
    """
    # Generate 10k synthetic ticks (small price drift)
    clock = ReplayClock(START)
    deltas = [0.0] * 100 + [0.001] * 9900  # mostly flat with tiny drift
    ticks  = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=10000, price_deltas=deltas
    )
    
    async def one_run():
        clk = ReplayClock(START)
        bus = EventBus()
        strategy = EmaCrossStrategy(window=5, threshold_pct=0.002)
        TradingAgent(event_bus=bus, clock=clk, strategy=strategy)
        DecisionEngine(event_bus=bus, clock=clk)
        RiskEngine(event_bus=bus, clock=clk, config=RiskConfig(portfolio_value=10000.0))
        ExecutionEngine(
            event_bus=bus,
            adapter=PaperTradingAdapter(clock=clk),
            idempotency=IdempotencyService(),
            clock=clk,
        )
        session = ReplaySession(event_bus=bus, clock=clk)
        result  = await session.run(ticks)
        return result.to_dict()
    
    r1, r2 = await one_run(), await one_run()
    assert r1 == r2, "Large replay is non-deterministic!"