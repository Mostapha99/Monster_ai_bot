"""
Unit Tests — Strategy System
==============================
Definition of Done:
  ✅ BaseStrategy interface enforced (ABC)
  ✅ EmaCrossStrategy warms up correctly
  ✅ No signal before window filled
  ✅ LONG signal on upward breakout
  ✅ SHORT signal on downward breakout
  ✅ No signal on flat market
  ✅ Confidence scales with deviation
  ✅ Confidence capped at max_confidence
  ✅ reset() clears state completely
  ✅ Deterministic: same inputs → same outputs
  ✅ TradingAgent publishes signal via EventBus (not directly)
"""
import sys, os
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from strategies.base_strategy import BaseStrategy, StrategySignal
from strategies.ema_cross import EmaCrossStrategy

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def strategy():
    return EmaCrossStrategy(window=5, threshold_pct=0.002, min_confidence=0.65)


def test_base_strategy_is_abstract():
    with pytest.raises(TypeError):
        BaseStrategy()


def test_ema_cross_implements_interface(strategy):
    assert isinstance(strategy, BaseStrategy)
    assert strategy.strategy_id() == "ema_cross_v1"
    assert strategy.timeframe()   == "1m"


def test_invalid_window_rejected():
    with pytest.raises(ValueError, match="window"):
        EmaCrossStrategy(window=1)


def test_invalid_threshold_rejected():
    with pytest.raises(ValueError, match="threshold_pct"):
        EmaCrossStrategy(threshold_pct=1.5)


def test_no_signal_before_window_filled(strategy):
    for i in range(4):
        result = strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
        assert result is None, f"Expected None on tick {i+1}"
    assert not strategy.is_warmed_up


def test_warmed_up_after_window(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    assert strategy.is_warmed_up
    assert strategy.current_avg() == pytest.approx(100.0)


def test_long_signal_on_upward_breakout(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    signal = strategy.analyze("BTC/USDT", 100.5, 5000.0, START)
    assert signal is not None
    assert signal.direction   == TradeDirection.LONG
    assert signal.confidence  >= 0.65
    assert signal.strategy_id == "ema_cross_v1"


def test_short_signal_on_downward_breakout(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    signal = strategy.analyze("BTC/USDT", 99.5, 5000.0, START)
    assert signal is not None
    assert signal.direction == TradeDirection.SHORT


def test_no_signal_on_flat_market(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    signal = strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    assert signal is None


def test_no_signal_below_threshold(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    signal = strategy.analyze("BTC/USDT", 100.1, 1000.0, START)
    assert signal is None


def test_confidence_scales_with_deviation(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    s1 = strategy.analyze("BTC/USDT", 100.3, 1000.0, START)
    strategy.reset()
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    s2 = strategy.analyze("BTC/USDT", 100.8, 1000.0, START)
    assert s1 is not None and s2 is not None
    assert s2.confidence > s1.confidence


def test_confidence_capped_at_max(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    signal = strategy.analyze("BTC/USDT", 120.0, 1000.0, START)
    assert signal is not None
    assert signal.confidence <= 0.95


def test_reset_clears_price_history(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    assert strategy.is_warmed_up
    strategy.reset()
    assert not strategy.is_warmed_up
    assert strategy.price_history == []


def test_no_signal_after_reset(strategy):
    for _ in range(5):
        strategy.analyze("BTC/USDT", 100.0, 1000.0, START)
    strategy.reset()
    signal = strategy.analyze("BTC/USDT", 100.5, 1000.0, START)
    assert signal is None


def test_same_inputs_same_output():
    prices = [100.0, 100.0, 100.0, 100.0, 100.0, 100.5, 100.3]
    def run():
        s = EmaCrossStrategy(window=5, threshold_pct=0.002)
        return [
            (sig.direction.value, round(sig.confidence, 4))
            if (sig := s.analyze("BTC/USDT", p, 1000.0, START)) else None
            for p in prices
        ]
    assert run() == run()


def test_window_3_warms_faster_than_window_10():
    prices = [100.0] * 3 + [100.5]
    s3  = EmaCrossStrategy(window=3,  threshold_pct=0.002)
    s10 = EmaCrossStrategy(window=10, threshold_pct=0.002)
    sig3  = [s3.analyze("BTC/USDT",  p, 1000.0, START) for p in prices]
    sig10 = [s10.analyze("BTC/USDT", p, 1000.0, START) for p in prices]
    assert sig3[-1]  is not None
    assert sig10[-1] is None


@pytest.mark.asyncio
async def test_agent_publishes_signal_via_event_bus():
    import asyncio
    from contracts.models import MonsterEvent
    from core.event_bus import EventBus
    from agents.trading_agent import TradingAgent

    clock    = ReplayClock(START)
    bus      = EventBus()
    strategy = EmaCrossStrategy(window=5, threshold_pct=0.002)
    agent    = TradingAgent(event_bus=bus, clock=clock, strategy=strategy)

    received = []
    async def capture(event: MonsterEvent):
        received.append(event)
    bus.subscribe("trade_signal_generated_event", capture)

    for _ in range(5):
        await bus.publish(MonsterEvent(
            type="market_tick_received_event", source="test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
        ))
        clock.advance(60)

    await bus.publish(MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.5, "volume": 5000.0},
    ))

    assert len(received) == 1
    assert received[0].payload["signal"]["direction"]   == "LONG"
    assert "aggregated" in received[0].payload["signal"]["strategy_id"]
    assert received[0].payload["signal"]["confidence"]  >= 0.65


def test_agent_type_hints_base_strategy():
    """TradingAgent must accept BaseStrategy, not EmaCrossStrategy directly."""
    import inspect
    from agents.trading_agent import TradingAgent
    from strategies.base_strategy import BaseStrategy

    hints = inspect.get_annotations(TradingAgent.__init__, eval_str=True)
    strategy_hint = hints.get("strategy")

    # Handle both evaluated type and string annotation
    if isinstance(strategy_hint, str):
        assert "BaseStrategy" in strategy_hint, \
            f"strategy annotation should reference BaseStrategy, got '{strategy_hint}'"
    else:
        assert strategy_hint == BaseStrategy or strategy_hint == BaseStrategy | None, \
            f"strategy annotation should be BaseStrategy, got {strategy_hint}"
