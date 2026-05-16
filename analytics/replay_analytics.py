from __future__ import annotations
import logging
from datetime import datetime, timezone

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from analytics.strategy_performance import (
    StrategyPerformanceReport,
    _StrategyMetricsAccumulator,
)
from replay.historical_loader import HistoricalTick
from strategies.base_strategy import BaseStrategy

log = logging.getLogger(__name__)


class ReplayAnalytics:
    """
    Runs one or more strategies against historical ticks independently.
    Produces StrategyPerformanceReport per strategy.

    Rules:
    - Each strategy analyzed in isolation (no cross-strategy state)
    - Strategies sorted by strategy_id (deterministic)
    - Uses ReplayClock — no wall-clock dependency
    - Same inputs = same reports (fully deterministic)
    - No EventBus, no adapters, no side effects
    """

    def __init__(
        self,
        strategies: list[BaseStrategy],
        clock:      ReplayClock,
    ) -> None:
        if not isinstance(clock, ReplayClock):
            raise TypeError("ReplayAnalytics requires ReplayClock")
        if not strategies:
            raise ValueError("At least one strategy required")

        # Deterministic order
        self._strategies = sorted(strategies, key=lambda s: s.strategy_id())
        self._clock      = clock

        # Validate unique IDs
        ids  = [s.strategy_id() for s in self._strategies]
        seen: set[str] = set()
        for sid in ids:
            if sid in seen:
                raise ValueError(f"Duplicate strategy_id: '{sid}'")
            seen.add(sid)

    def run(self, ticks: list[HistoricalTick]) -> dict[str, StrategyPerformanceReport]:
        """
        Run all strategies on all ticks.
        Returns: {strategy_id: StrategyPerformanceReport}
        Deterministic: same ticks + same strategies = same result.
        """
        # Reset all strategies — clean state for this replay
        for s in self._strategies:
            s.reset()

        # One accumulator per strategy
        accumulators = {
            s.strategy_id(): _StrategyMetricsAccumulator(strategy_id=s.strategy_id())
            for s in self._strategies
        }

        for tick in ticks:
            self._clock.advance_to(tick.timestamp)
            now = self._clock.now()

            for strat in self._strategies:
                acc = accumulators[strat.strategy_id()]
                acc.record_tick(now)

                try:
                    signal = strat.analyze(
                        symbol=tick.symbol,
                        price=tick.price,
                        volume=tick.volume,
                        timestamp=now,
                    )
                    if signal is not None:
                        acc.record_signal(signal.direction.value, signal.confidence)
                except Exception as exc:
                    log.error(
                        "analytics_strategy_failed strategy_id=%s tick=%s error=%s",
                        strat.strategy_id(), tick.timestamp, exc,
                    )
                    # SKIP_FAILED: continue with other strategies

        reports = {
            sid: acc.build_report()
            for sid, acc in accumulators.items()
        }

        log.info(
            "replay_analytics_complete strategies=%d ticks=%d",
            len(self._strategies), len(ticks),
        )
        return reports

    def compare(
        self,
        ticks: list[HistoricalTick],
    ) -> list[StrategyPerformanceReport]:
        """
        Run and return reports sorted by signal_rate descending.
        Useful for ranking strategies by activity.
        """
        reports = self.run(ticks)
        return sorted(
            reports.values(),
            key=lambda r: (-r.signal_rate, r.strategy_id),  # deterministic tiebreak
        )
