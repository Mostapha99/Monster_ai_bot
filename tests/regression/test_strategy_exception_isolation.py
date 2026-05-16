"""
Regression Tests — Strategy Exception Isolation (SKIP_FAILED policy)
=====================================================================
Policy contract (frozen — see contracts/strategy_failure.py):
  - ONE strategy crash → log + skip, not abort
  - Failed strategy excluded from aggregation
  - Aggregator state never touched before successful signals collected
  - StrategyFailureRecord is immutable audit trail
  - strategy_failure_event published (HIGH priority, memory=True)
  - Behavior is deterministic: same crash = same outcome

Tests:
  ✅ Crashing strategy skipped, healthy strategies continue
  ✅ All strategies crash → no signal, no crash
  ✅ strategy_failure_event published with correct payload
  ✅ Aggregator state not corrupted after failure
  ✅ StrategyFailureRecord is immutable
  ✅ Triple replay: same crash → same StrategyFailureRecord
  ✅ Exception not silently swallowed (logged)
  ✅ No partial mutable state after failure
  ✅ Healthy signal still reaches DecisionEngine after crash
"""
import asyncio
import logging
import sys
import os
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection, EventPriority
from contracts.models import MonsterEvent
from contracts.signal_policy import SignalAggregationPolicy
from contracts.strategy_failure import StrategyFailureRecord, AnalysisOutcome
from core.event_bus import EventBus
from agents.trading_agent import TradingAgent
from strategies.base_strategy import BaseStrategy, StrategySignal
from strategies.aggregator import SignalAggregator

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── Stub strategies ───────────────────────────────────────────────────────────

class HealthyLong(BaseStrategy):
    def strategy_id(self) -> str: return "healthy_long_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        return StrategySignal(TradeDirection.LONG, 0.80, "healthy",
                              self.strategy_id(), "1m", timestamp)


class CrashingStrategy(BaseStrategy):
    """Always raises RuntimeError — simulates buggy strategy."""
    def __init__(self, sid="crashing_v1"):
        self._sid = sid
    def strategy_id(self) -> str: return self._sid
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        raise RuntimeError(f"Simulated crash in {self._sid}")


class CrashingWithState(BaseStrategy):
    """Crashes after mutating internal list — tests for state leak."""
    def __init__(self):
        self._leaked_state = []
    def strategy_id(self) -> str: return "crash_with_state_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: self._leaked_state.clear()
    def analyze(self, symbol, price, volume, timestamp):
        self._leaked_state.append(price)   # mutate before crash
        raise ValueError("Crash after mutation")


def make_tick(clock, price=100.0):
    return MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": price, "volume": 1000.0},
    )


# ── Core behavior tests ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_crashing_strategy_skipped_healthy_continues():
    """SKIP_FAILED: healthy strategy still produces signal after peer crashes."""
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(
        event_bus=bus, clock=clock,
        strategies=[HealthyLong(), CrashingStrategy()],
        policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE,
    )

    signals  = []
    failures = []
    async def cap_signal(e):  signals.append(e)
    async def cap_failure(e): failures.append(e)
    bus.subscribe("trade_signal_generated_event", cap_signal)
    bus.subscribe("strategy_failure_event",       cap_failure)

    await bus.publish(make_tick(clock))

    assert len(signals)  == 1, "Healthy strategy must still produce signal"
    assert len(failures) == 1, "strategy_failure_event must be published"
    assert signals[0].payload["signal"]["direction"] == "LONG"


@pytest.mark.asyncio
async def test_all_strategies_crash_no_signal_no_exception():
    """All crash → no signal, no crash, failure event published."""
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(
        event_bus=bus, clock=clock,
        strategies=[CrashingStrategy("crash_a_v1"),
                    CrashingStrategy("crash_b_v1")],
    )

    signals  = []
    failures = []
    async def cap_signal(e):  signals.append(e)
    async def cap_failure(e): failures.append(e)
    bus.subscribe("trade_signal_generated_event", cap_signal)
    bus.subscribe("strategy_failure_event",       cap_failure)

    await bus.publish(make_tick(clock))

    assert len(signals)  == 0, "No signal when all crash"
    assert len(failures) == 1, "strategy_failure_event must still be published"
    fail_payload = failures[0].payload
    assert fail_payload["succeeded"] == 0
    assert len(fail_payload["failures"]) == 2


@pytest.mark.asyncio
async def test_failure_event_payload_structure():
    """strategy_failure_event must have correct payload structure."""
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock,
                 strategy=CrashingStrategy())

    failures = []
    async def cap(e): failures.append(e)
    bus.subscribe("strategy_failure_event", cap)

    await bus.publish(make_tick(clock))

    assert len(failures) == 1
    p = failures[0].payload
    assert "failures"   in p
    assert "succeeded"  in p
    assert "symbol"     in p
    assert failures[0].priority == EventPriority.HIGH
    assert failures[0].memory   is True

    f = p["failures"][0]
    assert "strategy_id"   in f
    assert "error_type"    in f
    assert "error_message" in f
    assert f["strategy_id"]  == "crashing_v1"
    assert f["error_type"]   == "RuntimeError"
    assert "Simulated crash" in f["error_message"]


@pytest.mark.asyncio
async def test_aggregator_state_not_corrupted_after_failure():
    """
    Aggregator called only after all strategies complete.
    A crash must not leave aggregator in partial state.
    """
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(
        event_bus=bus, clock=clock,
        strategies=[CrashingStrategy(), HealthyLong()],
        policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE,
    )

    signals = []
    async def cap(e): signals.append(e)
    bus.subscribe("trade_signal_generated_event", cap)

    # Run 3 times — aggregator must produce consistent results
    for _ in range(3):
        await bus.publish(make_tick(clock))
        clock.advance(60)

    assert len(signals) == 3, "Should get signal each tick despite crash"
    confidences = {s.payload["signal"]["confidence"] for s in signals}
    assert len(confidences) == 1, "Aggregator output must be identical every run"


@pytest.mark.asyncio
async def test_crash_after_state_mutation_does_not_leak():
    """
    Strategy that mutates internal state then crashes.
    Crash isolation must not let that state affect aggregator.
    """
    bus   = EventBus()
    clock = ReplayClock(START)
    strat = CrashingWithState()
    TradingAgent(
        event_bus=bus, clock=clock,
        strategies=[strat, HealthyLong()],
        policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE,
    )

    signals = []
    async def cap(e): signals.append(e)
    bus.subscribe("trade_signal_generated_event", cap)

    await bus.publish(make_tick(clock, price=100.0))
    await bus.publish(make_tick(clock, price=101.0))

    # Strategy's internal state mutated, but aggregator output unaffected
    assert len(signals) == 2
    assert all(s.payload["signal"]["direction"] == "LONG" for s in signals)


# ── Determinism tests ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_triple_replay_same_crash_same_failure_record():
    """
    SKIP_FAILED is deterministic:
    same crashing strategy + same tick = same StrategyFailureRecord every run.
    """
    async def one_run() -> dict:
        bus   = EventBus()
        clock = ReplayClock(START)
        TradingAgent(
            event_bus=bus, clock=clock,
            strategies=[CrashingStrategy(), HealthyLong()],
            policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE,
        )
        failures = []
        async def cap(e): failures.append(e)
        bus.subscribe("strategy_failure_event", cap)
        await bus.publish(make_tick(clock, price=100.0))

        f = failures[0].payload["failures"][0]
        return {
            "strategy_id":   f["strategy_id"],
            "error_type":    f["error_type"],
            "error_message": f["error_message"],
        }

    r1, r2, r3 = await one_run(), await one_run(), await one_run()
    assert r1 == r2 == r3, f"Non-deterministic failure records!\n{r1}\n{r2}"


@pytest.mark.asyncio
async def test_crash_position_in_sorted_order_does_not_matter():
    """
    Whether crashing strategy is first or last alphabetically,
    healthy strategy still produces signal.
    """
    async def run_with_crash_id(crash_id: str) -> str:
        bus   = EventBus()
        clock = ReplayClock(START)
        TradingAgent(
            event_bus=bus, clock=clock,
            strategies=[CrashingStrategy(crash_id), HealthyLong()],
            policy=SignalAggregationPolicy.HIGHEST_CONFIDENCE,
        )
        received = []
        async def cap(e): received.append(e)
        bus.subscribe("trade_signal_generated_event", cap)
        await bus.publish(make_tick(clock))
        return received[0].payload["signal"]["direction"] if received else "NO_SIGNAL"

    # "aaa_crash" sorts before "healthy_long_v1" → crash runs first
    d1 = await run_with_crash_id("aaa_crash_v1")
    # "zzz_crash" sorts after "healthy_long_v1" → crash runs last
    d2 = await run_with_crash_id("zzz_crash_v1")

    assert d1 == d2 == "LONG", f"Crash position affected output: {d1} vs {d2}"


# ── Logging contract tests (no silent swallowing) ─────────────────────────────

@pytest.mark.asyncio
async def test_exception_is_logged_not_swallowed(caplog):
    """Exception traceback must appear in logs — never silently swallowed."""
    bus   = EventBus()
    clock = ReplayClock(START)
    TradingAgent(event_bus=bus, clock=clock,
                 strategy=CrashingStrategy())

    with caplog.at_level(logging.ERROR, logger="agents.trading_agent"):
        await bus.publish(make_tick(clock))

    error_msgs = [r.message for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("strategy_failed" in m or "crashing_v1" in m for m in error_msgs), \
        "Exception was silently swallowed — must appear in logs"


# ── StrategyFailureRecord immutability ────────────────────────────────────────

def test_strategy_failure_record_is_immutable():
    """StrategyFailureRecord must be frozen — audit trail cannot be modified."""
    record = StrategyFailureRecord(
        strategy_id="test_v1",
        error_type="RuntimeError",
        error_message="test crash",
        timestamp=START,
        symbol="BTC/USDT",
        price=100.0,
    )
    with pytest.raises((TypeError, AttributeError)):
        record.error_message = "tampered"   # type: ignore
