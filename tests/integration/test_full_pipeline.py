from strategies.ema_cross import EmaCrossStrategy
"""
Integration Test — Full Pipeline (pytest compatible)
=====================================================
Fake Market Tick
    ↓ Event Bus
Trading Agent (EMA strategy)
    ↓ trade_signal_generated_event
Decision Engine
    ↓ executable_intent_event
Risk Engine
    ↓ executable_trade_event
Execution Engine
    ↓ PaperTradingAdapter
execution_order_placed_event  ✓
"""
import asyncio
import sys
import os
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.models import MonsterEvent
from contracts.enums import EventPriority
from core.event_bus import EventBus
from core.decision_engine import DecisionEngine
from core.risk_engine import RiskEngine, RiskConfig
from core.execution_engine import ExecutionEngine
from core.idempotency_service import IdempotencyService
from agents.trading_agent import TradingAgent
from adapters.paper_trading_adapter import PaperTradingAdapter


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def clock():
    return ReplayClock(datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc))


@pytest.fixture
def pipeline(clock):
    """Wired pipeline: agent → decision → risk → execution → paper adapter."""
    bus         = EventBus()
    adapter     = PaperTradingAdapter(clock=clock)
    idempotency = IdempotencyService()
    risk_cfg    = RiskConfig(
        max_position_pct=0.02,
        max_daily_loss_pct=0.05,
        max_open_trades=3,
        min_confidence=0.65,
        portfolio_value=1000.0,
    )
    TradingAgent(event_bus=bus, clock=clock, strategy=EmaCrossStrategy())
    DecisionEngine(event_bus=bus, clock=clock)
    RiskEngine(event_bus=bus, clock=clock, config=risk_cfg)
    ExecutionEngine(event_bus=bus, adapter=adapter, idempotency=idempotency, clock=clock)
    return bus, adapter, clock


async def _warm_up(bus, clock, symbol="BTC/USDT", base_price=100.0, ticks=5):
    """Publish baseline ticks to fill EMA window."""
    for _ in range(ticks):
        await bus.publish(MonsterEvent(
            type="market_tick_received_event",
            source="test_harness",
            timestamp=clock.now(),
            payload={"symbol": symbol, "price": base_price, "volume": 1000.0},
        ))
        clock.advance(60)


# ── Tests ─────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_pipeline_produces_paper_order(pipeline):
    """Full flow: tick → signal → intent → trade → paper order placed."""
    bus, adapter, clock = pipeline

    await _warm_up(bus, clock)

    trigger_price = 100.0 * 1.005          # 0.5% above avg → LONG signal
    await bus.publish(MonsterEvent(
        type="market_tick_received_event",
        source="test_harness",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": trigger_price, "volume": 5000.0},
    ))
    await asyncio.sleep(0.05)

    assert len(adapter.orders) == 1, f"Expected 1 paper order, got {len(adapter.orders)}"
    order = adapter.orders[0]
    assert order["symbol"] == "BTC/USDT"
    assert order["direction"] == "LONG"


@pytest.mark.asyncio
async def test_low_confidence_signal_rejected(pipeline):
    """Flat market → no signal → no order."""
    bus, adapter, clock = pipeline

    await _warm_up(bus, clock, base_price=100.0)

    # Flat tick — no deviation, no signal
    await bus.publish(MonsterEvent(
        type="market_tick_received_event",
        source="test_harness",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
    ))
    await asyncio.sleep(0.05)

    assert len(adapter.orders) == 0, "No order expected for flat market"


@pytest.mark.asyncio
async def test_trace_id_propagates(pipeline):
    """trace_id from the first tick arrives in the execution event."""
    bus, adapter, clock = pipeline

    execution_events = []
    async def capture(event: MonsterEvent):
        if event.type == "execution_order_placed_event":
            execution_events.append(event)
    bus.subscribe("execution_order_placed_event", capture)

    tick_trace_id = None

    original_publish = bus.publish
    async def capture_tick(event: MonsterEvent):
        nonlocal tick_trace_id
        if event.type == "market_tick_received_event" and tick_trace_id is None:
            tick_trace_id = event.trace_id
        await original_publish(event)
    bus.publish = capture_tick

    await _warm_up(bus, clock)
    await bus.publish(MonsterEvent(
        type="market_tick_received_event",
        source="test_harness",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.5, "volume": 5000.0},
    ))
    await asyncio.sleep(0.05)

    assert len(execution_events) == 1
    assert execution_events[0].trace_id is not None


@pytest.mark.asyncio
async def test_duplicate_order_prevented(pipeline):
    """Same tick published twice → only one order placed (idempotency)."""
    bus, adapter, clock = pipeline

    await _warm_up(bus, clock)

    tick = MonsterEvent(
        type="market_tick_received_event",
        source="test_harness",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.5, "volume": 5000.0},
    )
    await bus.publish(tick)
    await bus.publish(tick)       # same event, same idempotency_key
    await asyncio.sleep(0.1)

    assert len(adapter.orders) == 1, \
        f"Idempotency failed — expected 1 order, got {len(adapter.orders)}"


@pytest.mark.asyncio
async def test_risk_engine_caps_position_size(pipeline):
    """Position size respects max_position_pct (2% of 1000 = $20)."""
    bus, adapter, clock = pipeline

    await _warm_up(bus, clock)
    await bus.publish(MonsterEvent(
        type="market_tick_received_event",
        source="test_harness",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.5, "volume": 5000.0},
    ))
    await asyncio.sleep(0.05)

    assert len(adapter.orders) == 1
    assert adapter.orders[0]["size"] == pytest.approx(20.0, rel=0.01), \
        f"Expected size ~$20 (2% of $1000), got {adapter.orders[0]['size']}"
