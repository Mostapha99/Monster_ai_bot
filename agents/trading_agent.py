from __future__ import annotations
import logging

from contracts.clock import SystemClock
from contracts.models import MonsterEvent
from contracts.signal_policy import SignalAggregationPolicy
from core.event_bus import EventBus
from strategies.aggregator import SignalAggregator
from strategies.base_strategy import BaseStrategy, StrategySignal

log = logging.getLogger(__name__)


class TradingAgent:
    """
    Stateless event handler. Owns lifecycle and orchestration only.

    Single-strategy mode:  strategy=one_strategy  (backward compatible)
    Multi-strategy mode:   strategies=[a, b, c] + policy

    Rules:
    - Strategies sorted by strategy_id before analysis (deterministic)
    - Each strategy analyzes independently (no cross-strategy state)
    - Aggregator combines results → ONE signal to EventBus
    - No EventBus/adapter/clock access inside strategies
    - payload structure: {"signal": {...}} — never break this
    """

    def __init__(
        self,
        event_bus:  EventBus,
        clock:      SystemClock,
        strategy:   BaseStrategy | None = None,
        strategies: list[BaseStrategy] | None = None,
        policy:     SignalAggregationPolicy = SignalAggregationPolicy.HIGHEST_CONFIDENCE,
        primary_strategy_id: str | None = None,
    ) -> None:
        # Normalize to list — always
        if strategy is not None and strategies is not None:
            raise ValueError("Pass either 'strategy' or 'strategies', not both")
        if strategy is None and strategies is None:
            raise ValueError("Must pass either 'strategy' or 'strategies'")

        self._bus   = event_bus
        self._clock = clock

        raw = [strategy] if strategy is not None else strategies

        # Fail fast on empty list — no silent fallback
        if len(raw) == 0:
            raise ValueError(
                "TradingAgent requires at least one strategy. "
                "Pass strategy=X or strategies=[X, ...]"
            )

        # Fail fast on duplicate strategy_ids — determinism requires unique sort keys
        ids  = [s.strategy_id() for s in raw]
        seen: set[str] = set()
        for sid in ids:
            if sid in seen:
                raise ValueError(
                    f"Duplicate strategy_id '{sid}'. "
                    f"Each strategy must have a unique ID."
                )
            seen.add(sid)

        # Sort by strategy_id — deterministic regardless of caller order
        self._strategies: list[BaseStrategy] = sorted(
            raw, key=lambda s: s.strategy_id()
        )
        self._aggregator = SignalAggregator(
            policy=policy,
            primary_strategy_id=primary_strategy_id,
        )

        self._bus.subscribe("market_tick_received_event", self._on_tick)

    async def _on_tick(self, event: MonsterEvent) -> None:
        p   = event.payload
        now = self._clock.now()

        # SKIP_FAILED policy — see contracts/strategy_failure.py
        # Each strategy runs independently. Exception = log + skip, never crash.
        # Aggregator only receives successful signals — state never corrupted.
        from contracts.strategy_failure import StrategyFailureRecord, AnalysisOutcome
        import traceback as tb

        raw_signals: list[StrategySignal] = []
        failures:    list[StrategyFailureRecord] = []

        for strat in self._strategies:
            try:
                sig = strat.analyze(
                    symbol=p["symbol"],
                    price=float(p["price"]),
                    volume=float(p["volume"]),
                    timestamp=now,
                )
                if sig is not None:
                    raw_signals.append(sig)
            except Exception as exc:
                record = StrategyFailureRecord(
                    strategy_id=strat.strategy_id(),
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    timestamp=now,
                    symbol=p["symbol"],
                    price=float(p["price"]),
                )
                failures.append(record)
                # Full traceback logged — never swallowed silently
                log.error(
                    "strategy_failed strategy_id=%s symbol=%s "
                    "error_type=%s error=%s\n%s",
                    record.strategy_id, record.symbol,
                    record.error_type, record.error_message,
                    tb.format_exc().strip(),
                )

        # Publish failure events for monitoring (non-blocking)
        if failures:
            await self._bus.publish(MonsterEvent(
                type="strategy_failure_event",
                source="trading_agent",
                timestamp=now,
                payload={
                    "failures": [
                        {
                            "strategy_id":   f.strategy_id,
                            "error_type":    f.error_type,
                            "error_message": f.error_message,
                        }
                        for f in failures
                    ],
                    "succeeded": len(raw_signals),
                    "symbol":    p["symbol"],
                },
                priority=__import__("contracts.enums", fromlist=["EventPriority"]).EventPriority.HIGH,
                memory=True,
                trace_id=event.trace_id,
            ))

        # All failed → nothing to aggregate
        if not raw_signals:
            if failures:
                log.warning(
                    "all_strategies_failed symbol=%s count=%d",
                    p["symbol"], len(failures),
                )
            return

        # Aggregator called only after all strategies run — state never partial
        result = self._aggregator.aggregate(raw_signals, now)

        if result.signal is None:
            log.debug(
                "aggregation_no_signal policy=%s reason=%s",
                result.policy.value, result.reason,
            )
            return

        sig = result.signal
        log.info(
            "signal_generated symbol=%s direction=%s confidence=%.2f "
            "policy=%s contributors=%s",
            p["symbol"], sig.direction.value, sig.confidence,
            sig.policy.value, sig.contributing_strategies,
        )

        await self._bus.publish(MonsterEvent(
            type="trade_signal_generated_event",
            source="trading_agent",
            timestamp=now,
            payload={"signal": _signal_to_dict(sig, symbol=p["symbol"])},
            trace_id=event.trace_id,
            memory=True,
        ))

    @property
    def strategy_ids(self) -> list[str]:
        return [s.strategy_id() for s in self._strategies]


def _signal_to_dict(sig, symbol: str) -> dict:
    from uuid import uuid4
    return {
        "signal_id":   str(uuid4()),
        "symbol":      symbol,
        "direction":   sig.direction.value,
        "confidence":  sig.confidence,
        "strategy_id": sig.strategy_id,
        "timeframe":   sig.timeframe,
        "reason":      sig.reason,
        "timestamp":   sig.timestamp.isoformat(),
    }
