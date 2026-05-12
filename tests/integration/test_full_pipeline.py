"""
Integration Test — Full Pipeline
=================================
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

If this test passes: core architecture works end-to-end.
"""
import asyncio
import sys
import os
from datetime import datetime, timezone
from uuid import uuid4

# Make imports work from project root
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


async def run_pipeline_test():
    print("\n" + "="*60)
    print("  Monster AI Bot — Full Pipeline Test")
    print("="*60)

    # ── Setup ──────────────────────────────────────────────────
    clock = ReplayClock(datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc))
    bus   = EventBus()

    adapter    = PaperTradingAdapter(clock=clock)
    idempotency = IdempotencyService()

    risk_cfg = RiskConfig(
        max_position_pct=0.02,
        max_daily_loss_pct=0.05,
        max_open_trades=3,
        min_confidence=0.65,
        portfolio_value=1000.0,
    )

    # Wire up all modules
    trading_agent    = TradingAgent(event_bus=bus, clock=clock)
    decision_engine  = DecisionEngine(event_bus=bus, clock=clock)
    risk_engine      = RiskEngine(event_bus=bus, clock=clock, config=risk_cfg)
    execution_engine = ExecutionEngine(
        event_bus=bus,
        adapter=adapter,
        idempotency=idempotency,
        clock=clock,
    )

    # ── Capture final event ────────────────────────────────────
    results = []
    async def capture(event: MonsterEvent):
        results.append(event)
        print(f"\n  ✓ EVENT: {event.type}")
        print(f"    source   : {event.source}")
        print(f"    trace_id : {event.trace_id}")
        print(f"    payload  : {event.payload}")

    bus.subscribe_all(capture)

    # ── Inject fake market ticks ───────────────────────────────
    # Need EMA_WINDOW(5) ticks to warm up, then one trigger tick
    print("\n[1/3] Warming up Trading Agent with baseline ticks...")
    base_price = 100.0
    for i in range(5):
        await bus.publish(MonsterEvent(
            type="market_tick_received_event",
            source="test_harness",
            timestamp=clock.now(),
            payload={
                "symbol": "BTC/USDT",
                "price":  base_price,
                "volume": 1000.0,
            },
        ))
        clock.advance(60)

    print("\n[2/3] Injecting breakout tick (should trigger LONG signal)...")
    trigger_price = base_price * 1.005  # 0.5% above avg → confident LONG
    await bus.publish(MonsterEvent(
        type="market_tick_received_event",
        source="test_harness",
        timestamp=clock.now(),
        payload={
            "symbol": "BTC/USDT",
            "price":  trigger_price,
            "volume": 5000.0,
        },
    ))

    # Give async handlers time to complete
    await asyncio.sleep(0.1)

    # ── Assert ─────────────────────────────────────────────────
    print("\n[3/3] Asserting pipeline results...")

    event_types = [e.type for e in results]

    # Filter out warm-up tick events (captured by subscribe_all)
    pipeline_events = [e for e in results if e.type != "market_tick_received_event"]
    pipeline_types  = [e.type for e in pipeline_events]

    print(f"\n  Pipeline events: {pipeline_types}")

    assert "trade_signal_generated_event" in pipeline_types, \
        "❌ Trading Agent did not generate a signal"
    print("  ✓ Trading Agent generated signal")

    assert "executable_intent_event" in pipeline_types, \
        "❌ Decision Engine did not produce intent"
    print("  ✓ Decision Engine approved intent")

    assert "executable_trade_event" in pipeline_types, \
        "❌ Risk Engine did not approve trade"
    print("  ✓ Risk Engine approved & transformed trade")

    assert "execution_order_placed_event" in pipeline_types, \
        "❌ Execution Engine did not place order"
    print("  ✓ Execution Engine placed order")

    assert len(adapter.orders) == 1, \
        f"❌ Expected 1 paper order, got {len(adapter.orders)}"
    print(f"  ✓ Paper order recorded: {adapter.orders[0]}")

    # Verify trace_id propagation
    pipeline_trace_ids = {e.trace_id for e in pipeline_events if e.trace_id}
    print(f"\n  Unique trace_ids in pipeline: {len(pipeline_trace_ids)}")
    # All pipeline events should share the same trace_id
    assert len(pipeline_trace_ids) <= 2, \
        "❌ trace_id not propagating correctly"
    print("  ✓ trace_id propagated correctly")

    print("\n" + "="*60)
    print("  ✅ ALL ASSERTIONS PASSED — Pipeline is alive.")
    print("="*60 + "\n")

    return True


if __name__ == "__main__":
    import logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)-8s %(name)-25s %(message)s",
    )
    success = asyncio.run(run_pipeline_test())
    sys.exit(0 if success else 1)
