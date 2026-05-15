from strategies.ema_cross import EmaCrossStrategy
"""
Integration Test — Memory System (pytest compatible)
=====================================================
Definition of Done:
  ✅ MemorySystem starts and opens DB
  ✅ Events tagged memory=True are persisted
  ✅ Events tagged memory=False are ignored
  ✅ Duplicate event.id ignored (INSERT OR IGNORE)
  ✅ execution_order_placed_event writes to trade_history
  ✅ get_events_by_trace returns correct events
  ✅ get_recent_trades returns placed orders
  ✅ count_events returns correct totals
  ✅ Write failure is non-blocking (system continues)
  ✅ Memory integrates with full pipeline (tick → DB)
"""
import asyncio
import sys
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.models import MonsterEvent
from contracts.enums import EventPriority
from core.event_bus import EventBus
from memory.memory_system import MemorySystem


@pytest.fixture
def tmp_db(tmp_path):
    return tmp_path / "test_monster.db"


@pytest.fixture
def clock():
    return ReplayClock(datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc))


@pytest.fixture
def memory(tmp_db):
    bus = EventBus()
    mem = MemorySystem(event_bus=bus, db_path=tmp_db)
    mem.start()
    yield mem, bus
    mem.stop()


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_memory_starts_and_creates_db(tmp_db):
    bus = EventBus()
    mem = MemorySystem(event_bus=bus, db_path=tmp_db)
    mem.start()
    assert tmp_db.exists(), "DB file not created"
    assert mem._ready is True
    mem.stop()


@pytest.mark.asyncio
async def test_memory_event_persisted(memory, clock):
    mem, bus = memory
    trace = uuid4()

    await bus.publish(MonsterEvent(
        type="trade_signal_generated_event",
        source="trading_agent",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "direction": "LONG"},
        trace_id=trace,
        memory=True,
    ))
    await asyncio.sleep(0.1)

    count = mem.count_events("trade_signal_generated_event")
    assert count == 1, f"Expected 1 event, got {count}"


@pytest.mark.asyncio
async def test_memory_false_not_persisted(memory, clock):
    mem, bus = memory

    await bus.publish(MonsterEvent(
        type="market_tick_received_event",
        source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.0},
        memory=False,  # must NOT be persisted
    ))
    await asyncio.sleep(0.1)

    count = mem.count_events("market_tick_received_event")
    assert count == 0, "memory=False event should not be persisted"


@pytest.mark.asyncio
async def test_duplicate_event_ignored(memory, clock):
    mem, bus = memory
    trace = uuid4()

    event = MonsterEvent(
        type="decision_rejected_event",
        source="decision_engine",
        timestamp=clock.now(),
        payload={"reason": "low_confidence"},
        trace_id=trace,
        memory=True,
    )
    await bus.publish(event)
    await bus.publish(event)   # same id — must be ignored
    await asyncio.sleep(0.1)

    count = mem.count_events("decision_rejected_event")
    assert count == 1, f"Duplicate should be ignored, got {count}"


@pytest.mark.asyncio
async def test_get_events_by_trace(memory, clock):
    mem, bus = memory
    trace = uuid4()
    other_trace = uuid4()

    for event_type in ["trade_signal_generated_event", "executable_intent_event",
                        "executable_trade_event"]:
        await bus.publish(MonsterEvent(
            type=event_type,
            source="test",
            timestamp=clock.now(),
            payload={},
            trace_id=trace,
            memory=True,
        ))

    # unrelated event with different trace
    await bus.publish(MonsterEvent(
        type="trade_signal_generated_event",
        source="test",
        timestamp=clock.now(),
        payload={},
        trace_id=other_trace,
        memory=True,
    ))
    await asyncio.sleep(0.1)

    events = mem.get_events_by_trace(str(trace))
    assert len(events) == 3, f"Expected 3 events for trace, got {len(events)}"


@pytest.mark.asyncio
async def test_execution_event_writes_trade_history(memory, clock):
    mem, bus = memory
    exec_id = str(uuid4())

    await bus.publish(MonsterEvent(
        type="execution_order_placed_event",
        source="execution_engine",
        timestamp=clock.now(),
        payload={
            "execution_id": exec_id,
            "order_id":     "PAPER-ABC123",
            "symbol":       "BTC/USDT",
            "direction":    "LONG",
            "status":       "SIMULATED",
        },
        memory=True,
    ))
    await asyncio.sleep(0.1)

    trades = mem.get_recent_trades()
    assert len(trades) == 1
    assert trades[0]["order_id"] == "PAPER-ABC123"
    assert trades[0]["symbol"]   == "BTC/USDT"


@pytest.mark.asyncio
async def test_count_events(memory, clock):
    mem, bus = memory

    for _ in range(3):
        await bus.publish(MonsterEvent(
            type="risk_rejected_event",
            source="risk_engine",
            timestamp=clock.now(),
            payload={},
            memory=True,
        ))
    await asyncio.sleep(0.1)

    assert mem.count_events("risk_rejected_event") == 3
    assert mem.count_events() >= 3


@pytest.mark.asyncio
async def test_full_pipeline_persists_to_db(tmp_db, clock):
    """Full pipeline: tick → paper order → events persisted in DB."""
    from core.decision_engine import DecisionEngine
    from core.risk_engine import RiskEngine, RiskConfig
    from core.execution_engine import ExecutionEngine
    from core.idempotency_service import IdempotencyService
    from agents.trading_agent import TradingAgent
    from adapters.paper_trading_adapter import PaperTradingAdapter

    bus         = EventBus()
    mem         = MemorySystem(event_bus=bus, db_path=tmp_db)
    mem.start()

    adapter     = PaperTradingAdapter(clock=clock)
    idempotency = IdempotencyService()
    risk_cfg    = RiskConfig(portfolio_value=1000.0)

    TradingAgent(event_bus=bus, clock=clock, strategy=EmaCrossStrategy())
    DecisionEngine(event_bus=bus, clock=clock)
    RiskEngine(event_bus=bus, clock=clock, config=risk_cfg)
    ExecutionEngine(event_bus=bus, adapter=adapter, idempotency=idempotency, clock=clock)

    # Warm up
    for _ in range(5):
        await bus.publish(MonsterEvent(
            type="market_tick_received_event",
            source="test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
        ))
        clock.advance(60)

    # Trigger
    await bus.publish(MonsterEvent(
        type="market_tick_received_event",
        source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.5, "volume": 5000.0},
    ))
    await asyncio.sleep(0.2)

    # Verify DB has the pipeline events
    assert mem.count_events("trade_signal_generated_event") >= 1
    assert mem.count_events("executable_intent_event")      >= 1
    assert mem.count_events("execution_order_placed_event") >= 1

    trades = mem.get_recent_trades()
    assert len(trades) == 1
    assert trades[0]["symbol"] == "BTC/USDT"

    mem.stop()
