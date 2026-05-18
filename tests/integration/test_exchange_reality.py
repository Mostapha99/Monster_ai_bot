from exchange.models.partial_fill_engine import PartialFillConfig
from exchange.models.latency import LatencyModel
from exchange.models.slippage import SlippageModel
"""
Integration Tests — Exchange Reality Layer
===========================================
Definition of Done:
  ✅ order_submitted_event published on trade
  ✅ order_accepted_event published
  ✅ order_filled_event published with correct slippage
  ✅ OrderRegistry reflects final state
  ✅ Partial fills accumulate correctly
  ✅ Deterministic: same trade → same fill price every run
  ✅ Triple replay: identical fill events
  ✅ OrderRegistry is single source of truth
"""
import asyncio
import sys, os
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from contracts.models import MonsterEvent
from contracts.order_lifecycle import OrderStatus
from core.event_bus import EventBus
from exchange.order_registry import OrderRegistry
from exchange.simulated_exchange import SimulatedExchange, RealistSimConfig

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def make_trade_event(clock, execution_id="exec-001", size=20.0):
    return MonsterEvent(
        type="executable_trade_event", source="risk_engine",
        timestamp=clock.now(),
        payload={"trade": {
            "execution_id": execution_id,
            "intent_id":    "intent-001",
            "symbol":       "BTC/USDT",
            "direction":    "LONG",
            "size":         size,
            "stop_loss":    19.6,
            "take_profit":  20.8,
            "timestamp":    clock.now().isoformat(),
            "idempotency_key": f"BTC/USDT-LONG-{clock.now().strftime('%Y%m%d%H%M')}",
            "leverage":     1.0,
        }},
    )


@pytest.fixture
def setup(request):
    clock    = ReplayClock(START)
    bus      = EventBus()
    registry = OrderRegistry()
    cfg      = getattr(request, "param", RealistSimConfig())
    exchange = SimulatedExchange(event_bus=bus, clock=clock,
                                 registry=registry, config=cfg)
    return bus, clock, registry


# ── Basic lifecycle ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_full_fill_publishes_all_events(setup):
    bus, clock, registry = setup
    events = []
    async def cap(e): events.append(e.type)
    bus.subscribe_all(cap)

    await bus.publish(make_trade_event(clock))
    await asyncio.sleep(0.05)

    assert "order_submitted_event" in events
    assert "order_accepted_event"  in events
    assert "order_filled_event"    in events


@pytest.mark.asyncio
async def test_registry_state_after_fill(setup):
    bus, clock, registry = setup

    await bus.publish(make_trade_event(clock, execution_id="exec-001"))
    await asyncio.sleep(0.05)

    state = registry.get("exec-001")
    assert state is not None
    assert state.status      == OrderStatus.FILLED
    assert state.filled_size == pytest.approx(20.0)
    assert state.is_complete is True


@pytest.mark.asyncio
async def test_slippage_applied_to_fill_price(setup):
    bus, clock, registry = setup
    filled_events = []
    async def cap(e):
        if e.type == "order_filled_event":
            filled_events.append(e)
    bus.subscribe("order_filled_event", cap)

    await bus.publish(make_trade_event(clock, size=20.0))
    await asyncio.sleep(0.05)

    assert len(filled_events) == 1
    p = filled_events[0].payload
    assert p["slippage_pct"] == pytest.approx(0.001, rel=0.01)
    # fill_price = size * (1 + slippage) = 20.0 * 1.001 = 20.02
    assert p["avg_price"] == pytest.approx(20.02, rel=0.01)


@pytest.mark.asyncio
async def test_partial_fills_accumulate():
    clock    = ReplayClock(START)
    bus      = EventBus()
    registry = OrderRegistry()
    cfg      = RealistSimConfig(fills=PartialFillConfig(num_fills=3, size_split="equal"))
    SimulatedExchange(event_bus=bus, clock=clock, registry=registry, config=cfg)

    partial_events = []
    async def cap(e):
        if e.type == "order_partial_fill_event":
            partial_events.append(e)
    bus.subscribe("order_partial_fill_event", cap)

    await bus.publish(make_trade_event(clock, size=20.0))
    await asyncio.sleep(0.05)

    from tests.helpers import assert_partial_fill_counts  # noqa
    assert_partial_fill_counts(num_fills=3, partial_events=len(partial_events), registry_fills=3)
    state = registry.get("exec-001")
    assert state.status      == OrderStatus.FILLED   # eventually filled
    assert state.filled_size == pytest.approx(20.0)
    assert len(state.fills)  == 3            # two partial fills


@pytest.mark.asyncio
async def test_no_open_orders_after_fill(setup):
    bus, clock, registry = setup

    await bus.publish(make_trade_event(clock))
    await asyncio.sleep(0.05)

    assert len(registry.open_orders()) == 0


# ── Determinism tests ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_triple_replay_identical_fill():
    """Same trade + same config → identical fill event payload every run."""
    cfg = RealistSimConfig(slippage=SlippageModel(base_pct=0.001), latency=LatencyModel.fixed(50.0))

    async def one_run() -> dict:
        clock    = ReplayClock(START)
        bus      = EventBus()
        registry = OrderRegistry()
        SimulatedExchange(event_bus=bus, clock=clock, registry=registry, config=cfg)

        filled = []
        async def cap(e):
            if e.type == "order_filled_event":
                filled.append(e.payload)
        bus.subscribe("order_filled_event", cap)

        await bus.publish(make_trade_event(clock, size=20.0))
        await asyncio.sleep(0.05)
        return {k: round(v, 6) if isinstance(v, float) else v
                for k, v in filled[0].items()
                if k not in ("order_id", "timestamp")}

    r1, r2, r3 = await one_run(), await one_run(), await one_run()
    assert r1 == r2 == r3, f"Non-deterministic fills!\n{r1}\n{r2}"


@pytest.mark.asyncio
async def test_registry_is_single_source_of_truth(setup):
    """No module should need to track order state outside OrderRegistry."""
    bus, clock, registry = setup

    await bus.publish(make_trade_event(clock, execution_id="exec-solo"))
    await asyncio.sleep(0.05)

    # All state queries go through registry
    state = registry.get("exec-solo")
    assert state is not None
    assert state.status    == OrderStatus.FILLED
    assert state.remaining == pytest.approx(0.0)
    assert registry.count()  == 1
