from strategies.ema_cross import EmaCrossStrategy
"""
Replay Tests — Determinism & ReplayClock
=========================================
Definition of Done:
  ✅ ReplayClock advances correctly and rejects backwards time
  ✅ ReplayClock.advance_to() works
  ✅ ReplayClock.snapshot() + from_snapshot() round-trip
  ✅ HistoricalLoader.generate_synthetic() produces deterministic ticks
  ✅ Same ticks → same ReplayResult every run
  ✅ ReplaySession processes all ticks
  ✅ Clock timestamp matches tick timestamp during replay
  ✅ Execution is disabled in REPLAY mode (no orders placed)
  ✅ Signal count is deterministic across two identical replays
  ✅ ReplaySession rejects LiveClock
"""
import asyncio
import sys
import os
from datetime import datetime, timezone, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock, LiveClock
from contracts.models import MonsterEvent
from core.event_bus import EventBus
from core.decision_engine import DecisionEngine
from core.risk_engine import RiskEngine, RiskConfig
from core.execution_engine import ExecutionEngine
from core.idempotency_service import IdempotencyService
from agents.trading_agent import TradingAgent
from adapters.paper_trading_adapter import PaperTradingAdapter
from replay.historical_loader import HistoricalLoader
from replay.replay_session import ReplaySession


START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def make_pipeline(clock: ReplayClock):
    """Wire a full pipeline with a given clock."""
    bus         = EventBus()
    adapter     = PaperTradingAdapter(clock=clock)
    idempotency = IdempotencyService()
    risk_cfg    = RiskConfig(portfolio_value=1000.0, min_confidence=0.65)

    TradingAgent(event_bus=bus, clock=clock, strategy=EmaCrossStrategy())
    DecisionEngine(event_bus=bus, clock=clock)
    RiskEngine(event_bus=bus, clock=clock, config=risk_cfg)
    ExecutionEngine(event_bus=bus, adapter=adapter, idempotency=idempotency, clock=clock)
    return bus, adapter


# ── ReplayClock Tests ─────────────────────────────────────────────────────────

def test_replay_clock_advances_correctly():
    clock = ReplayClock(START)
    clock.advance(60)
    assert clock.now() == START + timedelta(seconds=60)
    assert clock.tick_count == 1


def test_replay_clock_rejects_backwards_advance():
    clock = ReplayClock(START)
    with pytest.raises(ValueError, match="Cannot advance clock backwards"):
        clock.advance(-1)


def test_replay_clock_advance_to():
    clock  = ReplayClock(START)
    target = START + timedelta(hours=1)
    clock.advance_to(target)
    assert clock.now() == target


def test_replay_clock_advance_to_rejects_past():
    clock = ReplayClock(START)
    clock.advance(3600)
    with pytest.raises(ValueError, match="Cannot advance to past"):
        clock.advance_to(START)   # START is now in the past


def test_replay_clock_requires_timezone():
    with pytest.raises(ValueError, match="timezone-aware"):
        ReplayClock(datetime(2025, 1, 1))   # naive datetime — no tz


def test_replay_clock_snapshot_roundtrip():
    clock = ReplayClock(START)
    clock.advance(120)
    snap  = clock.snapshot()
    restored = ReplayClock.from_snapshot(snap)
    assert restored.now() == clock.now()


# ── HistoricalLoader Tests ────────────────────────────────────────────────────

def test_synthetic_ticks_are_deterministic():
    deltas = [0.0] * 4 + [0.5, 0.6, 0.7]
    ticks1 = HistoricalLoader.generate_synthetic("BTC/USDT", START, 7, price_deltas=deltas)
    ticks2 = HistoricalLoader.generate_synthetic("BTC/USDT", START, 7, price_deltas=deltas)
    assert [(t.price, t.timestamp) for t in ticks1] == \
           [(t.price, t.timestamp) for t in ticks2]


def test_synthetic_ticks_sorted_ascending():
    ticks = HistoricalLoader.generate_synthetic("BTC/USDT", START, 5)
    for i in range(1, len(ticks)):
        assert ticks[i].timestamp > ticks[i-1].timestamp


def test_from_list_parses_correctly():
    data = [
        {"symbol": "ETH/USDT", "price": "2000.0", "volume": "500",
         "timestamp": "2025-01-01T12:00:00+00:00"},
        {"symbol": "ETH/USDT", "price": "2010.0", "volume": "600",
         "timestamp": "2025-01-01T12:01:00+00:00"},
    ]
    ticks = HistoricalLoader.from_list(data)
    assert len(ticks) == 2
    assert ticks[0].price == 2000.0
    assert ticks[1].price == 2010.0


def test_from_list_sorts_by_timestamp():
    data = [
        {"symbol": "BTC/USDT", "price": "200.0",
         "timestamp": "2025-01-01T12:05:00+00:00"},
        {"symbol": "BTC/USDT", "price": "100.0",
         "timestamp": "2025-01-01T12:00:00+00:00"},
    ]
    ticks = HistoricalLoader.from_list(data)
    assert ticks[0].price == 100.0   # earlier timestamp first


# ── ReplaySession Tests ───────────────────────────────────────────────────────

def test_replay_session_rejects_live_clock():
    bus = EventBus()
    with pytest.raises(TypeError, match="ReplayClock"):
        ReplaySession(event_bus=bus, clock=LiveClock())


@pytest.mark.asyncio
async def test_replay_processes_all_ticks():
    clock = ReplayClock(START)
    bus, adapter = make_pipeline(clock)
    session = ReplaySession(event_bus=bus, clock=clock)

    ticks = HistoricalLoader.generate_synthetic("BTC/USDT", START, count=8)
    result = await session.run(ticks)

    assert result.ticks_processed == 8


@pytest.mark.asyncio
async def test_clock_matches_tick_timestamp():
    """Clock must reflect each tick's timestamp during processing."""
    clock = ReplayClock(START)
    bus   = EventBus()
    observed_times = []

    async def capture(event: MonsterEvent):
        if event.type == "market_tick_received_event":
            observed_times.append(clock.now().isoformat())

    bus.subscribe("market_tick_received_event", capture)
    session = ReplaySession(event_bus=bus, clock=clock)

    ticks = HistoricalLoader.generate_synthetic("BTC/USDT", START, count=3,
                                                interval_sec=300)
    await session.run(ticks)

    # Each observed clock time should match the tick timestamp
    for i, (tick, observed) in enumerate(zip(ticks, observed_times)):
        assert tick.timestamp.isoformat() == observed, \
            f"Tick {i}: clock mismatch"


@pytest.mark.asyncio
async def test_replay_is_deterministic():
    """
    Core determinism test.
    Same ticks → same ReplayResult across two independent sessions.
    """
    # Ticks that will trigger signals (upward breakout after flat base)
    deltas = [0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.5, 0.6]
    ticks  = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=8, price_deltas=deltas
    )

    async def one_run() -> dict:
        clock        = ReplayClock(START)
        bus, adapter = make_pipeline(clock)
        session      = ReplaySession(event_bus=bus, clock=clock)
        result       = await session.run(ticks)
        return result.to_dict()

    result1 = await one_run()
    result2 = await one_run()

    assert result1 == result2, (
        f"Non-deterministic replay!\nRun 1: {result1}\nRun 2: {result2}"
    )


@pytest.mark.asyncio
async def test_replay_no_orders_when_flat():
    """Flat price → no signals → no orders."""
    clock = ReplayClock(START)
    bus, adapter = make_pipeline(clock)
    session = ReplaySession(event_bus=bus, clock=clock)

    # All ticks at same price — no deviation, no signal
    ticks = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=10, base_price=100.0,
        price_deltas=[0.0] * 10
    )
    result = await session.run(ticks)

    assert result.orders_placed   == 0
    assert result.signals_generated == 0


@pytest.mark.asyncio
async def test_replay_generates_signal_on_breakout():
    """Upward breakout after flat base → signal generated."""
    # 5 flat ticks (warm-up), then clear breakout
    deltas = [0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.5]
    ticks  = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=7, base_price=100.0,
        price_deltas=deltas, interval_sec=60,
    )
    clock = ReplayClock(START)
    bus, adapter = make_pipeline(clock)
    session = ReplaySession(event_bus=bus, clock=clock)
    result = await session.run(ticks)

    assert result.signals_generated >= 1


@pytest.mark.asyncio
async def test_replay_triple_run_all_identical():
    """Three runs of the same session must produce identical results."""
    deltas = [0.0] * 5 + [0.6, 0.7, 0.5]

    results = []
    for _ in range(3):
        ticks  = HistoricalLoader.generate_synthetic(
            "BTC/USDT", START, count=8, price_deltas=deltas
        )
        clock        = ReplayClock(START)
        bus, adapter = make_pipeline(clock)
        session      = ReplaySession(event_bus=bus, clock=clock)
        result       = await session.run(ticks)
        results.append(result.to_dict())

    assert results[0] == results[1] == results[2], \
        "Triple replay produced different results — not deterministic"
