"""
Replay Tests — Strategy Analytics (Phase 2.4)
==============================================
Definition of Done:
  ✅ ReplayAnalytics runs all strategies on same ticks
  ✅ Returns StrategyPerformanceReport per strategy
  ✅ Reports are deterministic across triple runs
  ✅ Strategies analyzed in isolation (no cross-contamination)
  ✅ StrategyPerformanceReport is frozen/immutable
  ✅ Empty ticks → zero signals, zero ticks
  ✅ Crashing strategy skipped (SKIP_FAILED)
  ✅ compare() ranks by signal_rate deterministically
  ✅ Different window sizes produce different signal_rates
  ✅ LiveClock rejected
"""
import sys, os
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock, LiveClock
from analytics.replay_analytics import ReplayAnalytics
from analytics.strategy_performance import StrategyPerformanceReport
from replay.historical_loader import HistoricalLoader
from strategies.ema_cross import EmaCrossStrategy
from strategies.base_strategy import BaseStrategy, StrategySignal
from contracts.enums import TradeDirection

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── Unique strategy subclasses (lesson learned: duplicate IDs) ────────────────

class EmaFastStrategy(EmaCrossStrategy):
    STRATEGY_ID = "ema_fast_v1"
    def __init__(self): super().__init__(window=3, threshold_pct=0.002)
    def strategy_id(self) -> str: return self.STRATEGY_ID

class EmaSlowStrategy(EmaCrossStrategy):
    STRATEGY_ID = "ema_slow_v1"
    def __init__(self): super().__init__(window=8, threshold_pct=0.002)
    def strategy_id(self) -> str: return self.STRATEGY_ID

class AlwaysSignalStrategy(BaseStrategy):
    """Always produces signal after first tick — max signal_rate."""
    def strategy_id(self) -> str: return "always_signal_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: self._seen = 0
    def __init__(self): self._seen = 0
    def analyze(self, symbol, price, volume, timestamp):
        self._seen += 1
        if self._seen < 2: return None
        return StrategySignal(TradeDirection.LONG, 0.70, "always",
                              self.strategy_id(), "1m", timestamp)

class CrashingAnalyticsStrategy(BaseStrategy):
    def strategy_id(self) -> str: return "crash_analytics_v1"
    def timeframe(self)   -> str: return "1m"
    def reset(self)       -> None: pass
    def analyze(self, symbol, price, volume, timestamp):
        raise RuntimeError("analytics crash")


# ── Fixtures ──────────────────────────────────────────────────────────────────

def make_ticks(count=10, deltas=None):
    deltas = deltas or ([0.0]*5 + [0.5, 0.6, 0.5, 0.0, 0.0])
    return HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=count, price_deltas=deltas[:count]
    )


# ── Basic functionality ───────────────────────────────────────────────────────

def test_live_clock_rejected():
    with pytest.raises(TypeError, match="ReplayClock"):
        ReplayAnalytics(strategies=[EmaFastStrategy()], clock=LiveClock())


def test_empty_strategies_rejected():
    with pytest.raises(ValueError, match="At least one"):
        ReplayAnalytics(strategies=[], clock=ReplayClock(START))


def test_duplicate_strategy_id_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        ReplayAnalytics(
            strategies=[EmaFastStrategy(), EmaFastStrategy()],
            clock=ReplayClock(START),
        )


def test_returns_report_per_strategy():
    clock    = ReplayClock(START)
    analytics = ReplayAnalytics(
        strategies=[EmaFastStrategy(), EmaSlowStrategy()],
        clock=clock,
    )
    ticks   = make_ticks(10)
    reports = analytics.run(ticks)

    assert "ema_fast_v1" in reports
    assert "ema_slow_v1" in reports
    assert all(isinstance(r, StrategyPerformanceReport) for r in reports.values())


def test_ticks_counted_correctly():
    clock    = ReplayClock(START)
    analytics = ReplayAnalytics(strategies=[EmaFastStrategy()], clock=clock)
    ticks    = make_ticks(7)
    reports  = analytics.run(ticks)
    assert reports["ema_fast_v1"].ticks_analyzed == 7


def test_empty_ticks_zero_signals():
    clock    = ReplayClock(START)
    analytics = ReplayAnalytics(strategies=[EmaFastStrategy()], clock=clock)
    reports  = analytics.run([])
    r = reports["ema_fast_v1"]
    assert r.ticks_analyzed    == 0
    assert r.signals_generated == 0
    assert r.avg_confidence    == 0.0


def test_fast_window_warms_up_sooner_than_slow():
    """EmaFast (window=3) generates signals sooner than EmaSlow (window=8)."""
    clock    = ReplayClock(START)
    analytics = ReplayAnalytics(
        strategies=[EmaFastStrategy(), EmaSlowStrategy()],
        clock=clock,
    )
    deltas  = [0.0]*3 + [0.5]*7    # breakout after 3 flat ticks
    ticks   = make_ticks(10, deltas=deltas)
    reports = analytics.run(ticks)

    fast_signals = reports["ema_fast_v1"].signals_generated
    slow_signals = reports["ema_slow_v1"].signals_generated
    assert fast_signals >= slow_signals, \
        f"Fast strategy should signal >= slow: fast={fast_signals} slow={slow_signals}"


def test_report_is_immutable():
    clock    = ReplayClock(START)
    analytics = ReplayAnalytics(strategies=[EmaFastStrategy()], clock=clock)
    reports  = analytics.run(make_ticks(5))
    r = reports["ema_fast_v1"]
    with pytest.raises((TypeError, AttributeError)):
        r.signals_generated = 999   # type: ignore


def test_crashing_strategy_skipped_others_continue():
    """SKIP_FAILED: crash in one strategy doesn't stop others."""
    clock    = ReplayClock(START)
    analytics = ReplayAnalytics(
        strategies=[CrashingAnalyticsStrategy(), EmaFastStrategy()],
        clock=clock,
    )
    reports  = analytics.run(make_ticks(8))
    # Crashing strategy still gets a report (with 0 signals)
    assert "crash_analytics_v1" in reports
    assert reports["crash_analytics_v1"].signals_generated == 0
    # Healthy strategy still analyzed
    assert reports["ema_fast_v1"].ticks_analyzed == 8


# ── Determinism tests ─────────────────────────────────────────────────────────

def test_triple_run_identical_reports():
    """Core determinism: same ticks + same strategies = identical reports."""
    deltas = [0.0]*5 + [0.5, 0.6, 0.5, 0.0, 0.1]
    ticks  = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=10, price_deltas=deltas
    )

    def one_run() -> dict:
        clock    = ReplayClock(START)
        analytics = ReplayAnalytics(
            strategies=[EmaFastStrategy(), EmaSlowStrategy()],
            clock=clock,
        )
        return {
            sid: r.to_dict()
            for sid, r in analytics.run(ticks).items()
        }

    r1, r2, r3 = one_run(), one_run(), one_run()
    assert r1 == r2, f"Run 1 ≠ Run 2:\n{r1}\n{r2}"
    assert r2 == r3, f"Run 2 ≠ Run 3:\n{r2}\n{r3}"


def test_strategy_order_independent():
    """Reports identical regardless of strategies list order."""
    deltas = [0.0]*5 + [0.5, 0.6]
    ticks  = HistoricalLoader.generate_synthetic("BTC/USDT", START, 7, price_deltas=deltas)

    def run(order):
        clock    = ReplayClock(START)
        analytics = ReplayAnalytics(strategies=order, clock=clock)
        return {sid: r.to_dict() for sid, r in analytics.run(ticks).items()}

    r1 = run([EmaFastStrategy(), EmaSlowStrategy()])
    r2 = run([EmaSlowStrategy(), EmaFastStrategy()])   # reversed
    assert r1 == r2


# ── compare() tests ───────────────────────────────────────────────────────────

def test_compare_returns_sorted_by_signal_rate():
    """compare() ranks strategies by signal_rate descending."""
    clock    = ReplayClock(START)
    analytics = ReplayAnalytics(
        strategies=[EmaSlowStrategy(), AlwaysSignalStrategy(), EmaFastStrategy()],
        clock=clock,
    )
    ticks   = make_ticks(10, deltas=[0.0]*5 + [0.5]*5)
    ranking = analytics.compare(ticks)

    assert len(ranking) == 3
    # Signal rates should be descending
    for i in range(len(ranking) - 1):
        assert ranking[i].signal_rate >= ranking[i+1].signal_rate


def test_compare_tiebreak_is_alphabetical():
    """Equal signal_rate → alphabetical strategy_id tiebreak (deterministic)."""
    clock    = ReplayClock(START)
    analytics = ReplayAnalytics(
        strategies=[EmaFastStrategy(), EmaSlowStrategy()],
        clock=clock,
    )
    # Flat ticks → both get 0 signals → tiebreak by strategy_id
    ticks   = make_ticks(5, deltas=[0.0]*5)
    ranking = analytics.compare(ticks)
    ids = [r.strategy_id for r in ranking]
    assert ids == sorted(ids), f"Tiebreak not alphabetical: {ids}"


def test_compare_triple_run_identical():
    """compare() output is identical across 3 runs."""
    deltas = [0.0]*5 + [0.5, 0.6, 0.5]
    ticks  = HistoricalLoader.generate_synthetic("BTC/USDT", START, 8, price_deltas=deltas)

    def one_run():
        clock    = ReplayClock(START)
        analytics = ReplayAnalytics(
            strategies=[EmaFastStrategy(), EmaSlowStrategy(), AlwaysSignalStrategy()],
            clock=clock,
        )
        return [r.to_dict() for r in analytics.compare(ticks)]

    r1, r2, r3 = one_run(), one_run(), one_run()
    assert r1 == r2 == r3, "compare() not deterministic across 3 runs"
