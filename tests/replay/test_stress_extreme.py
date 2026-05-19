"""
Extreme Stress Tests — Monster AI Bot
======================================
Flood, Rapid Restart, and Huge Replay tests.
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


# ── FLOOD TEST ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_flood_1000_ticks_no_crash():
    """
    Publish 1,000 ticks rapidly and verify the system survives without crash.
    """
    clock = ReplayClock(START)
    bus   = EventBus()
    
    strategy = EmaCrossStrategy(window=5, threshold_pct=0.002)
    TradingAgent(event_bus=bus, clock=clock, strategy=strategy)
    DecisionEngine(event_bus=bus, clock=clock)
    RiskEngine(event_bus=bus, clock=clock, config=RiskConfig(portfolio_value=100000.0))
    ExecutionEngine(
        event_bus=bus,
        adapter=PaperTradingAdapter(clock=clock),
        idempotency=IdempotencyService(),
        clock=clock,
    )
    
    received = []
    async def capture(event: MonsterEvent):
        received.append(event)
    bus.subscribe("trade_signal_generated_event", capture)
    
    # Fire 1,000 ticks rapidly
    for i in range(1000):
        price = 100.0  # flat base
        if i >= 998:
            price = 105.0  # HUGE breakout at the end
        
        await bus.publish(MonsterEvent(
            type="market_tick_received_event",
            source="flood_test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": price, "volume": 10000.0},
        ))
        clock.advance(60)
    
    await asyncio.sleep(0.3)
    
    # System must have survived and produced at least one signal
    assert len(received) > 0, "System produced no signals during flood"


# ── RAPID RESTART TEST ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_rapid_restart_10_times():
    """
    Create and destroy the full pipeline 10 times rapidly.
    System must survive all restarts without crash.
    """
    for run in range(10):
        clock = ReplayClock(START)
        bus   = EventBus()
        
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
        
        # Warm-up + trigger
        for _ in range(5):
            await bus.publish(MonsterEvent(
                type="market_tick_received_event",
                source="restart_test",
                timestamp=clock.now(),
                payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
            ))
            clock.advance(60)
        
        await bus.publish(MonsterEvent(
            type="market_tick_received_event",
            source="restart_test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": 100.5, "volume": 5000.0},
        ))
        await asyncio.sleep(0.05)
    
    # If we reached here, all 10 restarts succeeded
    assert True


# ── HUGE REPLAY TEST ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_huge_replay_50k_ticks_deterministic():
    """
    Replay 50,000 ticks and ensure determinism across two runs.
    """
    # Generate 50k synthetic ticks
    deltas = [0.0] * 500 + [0.001] * 49500  # mostly flat with tiny drift
    ticks  = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=50000, price_deltas=deltas
    )
    
    async def one_run():
        clk = ReplayClock(START)
        bus = EventBus()
        strategy = EmaCrossStrategy(window=5, threshold_pct=0.002)
        TradingAgent(event_bus=bus, clock=clk, strategy=strategy)
        DecisionEngine(event_bus=bus, clock=clk)
        RiskEngine(event_bus=bus, clock=clk, config=RiskConfig(portfolio_value=100000.0))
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
    assert r1 == r2, "Huge replay is non-deterministic!"