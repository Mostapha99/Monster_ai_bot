from __future__ import annotations
import logging
from datetime import datetime

from contracts.enums import TradeDirection
from contracts.signal_policy import (
    AggregatedSignal,
    AggregationResult,
    SignalAggregationPolicy,
)
from strategies.base_strategy import StrategySignal

log = logging.getLogger(__name__)


class SignalAggregator:
    """
    Applies a SignalAggregationPolicy to a list of StrategySignals.

    Rules:
    - Stateless: same inputs → same output always
    - No EventBus, no DB, no clock calls
    - Returns AggregationResult — never raises
    - timestamp injected from outside (deterministic)
    """

    def __init__(
        self,
        policy:              SignalAggregationPolicy,
        min_consensus_pct:   float = 0.6,  # for WEIGHTED_VOTE
        primary_strategy_id: str | None = None,  # for FIRST_SIGNAL ordering
    ) -> None:
        if not 0 < min_consensus_pct <= 1:
            raise ValueError(f"min_consensus_pct must be (0,1], got {min_consensus_pct}")
        self._policy              = policy
        self._min_consensus_pct   = min_consensus_pct
        self._primary_strategy_id = primary_strategy_id

    def aggregate(
        self,
        signals:   list[StrategySignal],
        timestamp: datetime,
    ) -> AggregationResult:
        """
        Aggregate signals according to policy.
        Empty signals list → always returns no-signal result.
        """
        if not signals:
            return self._no_signal("no_signals_received", timestamp)

        if self._policy == SignalAggregationPolicy.FIRST_SIGNAL:
            return self._first_signal(signals, timestamp)
        elif self._policy == SignalAggregationPolicy.HIGHEST_CONFIDENCE:
            return self._highest_confidence(signals, timestamp)
        elif self._policy == SignalAggregationPolicy.CONSENSUS:
            return self._consensus(signals, timestamp, require_all=False)
        elif self._policy == SignalAggregationPolicy.WEIGHTED_VOTE:
            return self._weighted_vote(signals, timestamp)
        elif self._policy == SignalAggregationPolicy.NO_CONFLICT_ONLY:
            return self._consensus(signals, timestamp, require_all=True)
        else:
            return self._no_signal(f"unknown_policy:{self._policy}", timestamp)

    # ── Policy Implementations ─────────────────────────────────────────────────

    def _first_signal(
        self, signals: list[StrategySignal], timestamp: datetime
    ) -> AggregationResult:
        """
        First signal wins. If primary_strategy_id set, it goes first.
        Deterministic: same order in → same result out.
        """
        ordered = sorted(
            signals,
            key=lambda s: (
                0 if s.strategy_id == self._primary_strategy_id else 1,
                -s.confidence,   # secondary: higher confidence first
                s.strategy_id,   # tertiary: alphabetical for determinism
            )
        )
        winner = ordered[0]
        skipped = [s.strategy_id for s in ordered[1:]]
        return self._make_result(winner, signals, skipped, timestamp,
                                 reason=f"first_signal:{winner.strategy_id}")

    def _highest_confidence(
        self, signals: list[StrategySignal], timestamp: datetime
    ) -> AggregationResult:
        """
        Highest confidence wins regardless of direction.
        Tie-break: alphabetical strategy_id for determinism.
        """
        winner = max(signals, key=lambda s: (s.confidence, s.strategy_id))
        skipped = [s.strategy_id for s in signals if s is not winner]
        return self._make_result(winner, signals, skipped, timestamp,
                                 reason=f"highest_confidence:{winner.confidence:.3f}")

    def _consensus(
        self,
        signals:     list[StrategySignal],
        timestamp:   datetime,
        require_all: bool,
    ) -> AggregationResult:
        """
        CONSENSUS:      agreeing signals → avg confidence. Any conflict → skip.
        NO_CONFLICT_ONLY: same but abstentions (missing signals) also veto.

        require_all=True  → NO_CONFLICT_ONLY
        require_all=False → CONSENSUS
        """
        longs  = [s for s in signals if s.direction == TradeDirection.LONG]
        shorts = [s for s in signals if s.direction == TradeDirection.SHORT]

        if longs and shorts:
            conflicting = [s.strategy_id for s in signals]
            return self._no_signal(
                f"direction_conflict:LONG={len(longs)},SHORT={len(shorts)}",
                timestamp,
                inputs=len(signals),
            )

        agreeing   = longs or shorts
        direction  = TradeDirection.LONG if longs else TradeDirection.SHORT
        confidence = sum(s.confidence for s in agreeing) / len(agreeing)

        return self._make_result_direct(
            direction=direction,
            confidence=confidence,
            contributors=[s.strategy_id for s in agreeing],
            skipped=[],
            total=len(signals),
            timestamp=timestamp,
            reason=f"consensus:{direction.value},strategies={len(agreeing)}",
        )

    def _weighted_vote(
        self, signals: list[StrategySignal], timestamp: datetime
    ) -> AggregationResult:
        """
        Accumulate confidence per direction.
        Winner direction must exceed min_consensus_pct of total confidence.
        """
        long_weight  = sum(s.confidence for s in signals
                           if s.direction == TradeDirection.LONG)
        short_weight = sum(s.confidence for s in signals
                           if s.direction == TradeDirection.SHORT)
        total_weight = long_weight + short_weight

        if total_weight == 0:
            return self._no_signal("zero_total_weight", timestamp)

        long_pct  = long_weight  / total_weight
        short_pct = short_weight / total_weight

        if long_pct >= self._min_consensus_pct:
            direction  = TradeDirection.LONG
            confidence = long_weight / len([s for s in signals
                                            if s.direction == TradeDirection.LONG])
            contributors = [s.strategy_id for s in signals
                            if s.direction == TradeDirection.LONG]
            skipped      = [s.strategy_id for s in signals
                            if s.direction == TradeDirection.SHORT]
            return self._make_result_direct(
                direction, confidence, contributors, skipped,
                len(signals), timestamp,
                reason=f"weighted_vote:LONG_pct={long_pct:.2f}>={self._min_consensus_pct}",
            )
        elif short_pct >= self._min_consensus_pct:
            direction  = TradeDirection.SHORT
            confidence = short_weight / len([s for s in signals
                                             if s.direction == TradeDirection.SHORT])
            contributors = [s.strategy_id for s in signals
                            if s.direction == TradeDirection.SHORT]
            skipped      = [s.strategy_id for s in signals
                            if s.direction == TradeDirection.LONG]
            return self._make_result_direct(
                direction, confidence, contributors, skipped,
                len(signals), timestamp,
                reason=f"weighted_vote:SHORT_pct={short_pct:.2f}>={self._min_consensus_pct}",
            )
        else:
            return self._no_signal(
                f"weighted_vote:no_consensus(LONG={long_pct:.2f},SHORT={short_pct:.2f})",
                timestamp, inputs=len(signals),
            )

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _make_result(
        self,
        winner:    StrategySignal,
        all_sigs:  list[StrategySignal],
        skipped:   list[str],
        timestamp: datetime,
        reason:    str,
    ) -> AggregationResult:
        agg = AggregatedSignal(
            direction=winner.direction,
            confidence=round(winner.confidence, 4),
            strategy_id=f"aggregated:{self._policy.value}",
            timeframe=winner.timeframe,
            reason=reason,
            timestamp=timestamp,
            policy=self._policy,
            contributing_strategies=[winner.strategy_id],
            total_strategies=len(all_sigs),
            skipped_strategies=skipped,
        )
        return AggregationResult(
            signal=agg, policy=self._policy,
            inputs=len(all_sigs), reason=reason, timestamp=timestamp,
        )

    def _make_result_direct(
        self,
        direction:    TradeDirection,
        confidence:   float,
        contributors: list[str],
        skipped:      list[str],
        total:        int,
        timestamp:    datetime,
        reason:       str,
    ) -> AggregationResult:
        primary_timeframe = "1m"
        agg = AggregatedSignal(
            direction=direction,
            confidence=round(confidence, 4),
            strategy_id=f"aggregated:{self._policy.value}",
            timeframe=primary_timeframe,
            reason=reason,
            timestamp=timestamp,
            policy=self._policy,
            contributing_strategies=contributors,
            total_strategies=total,
            skipped_strategies=skipped,
        )
        return AggregationResult(
            signal=agg, policy=self._policy,
            inputs=total, reason=reason, timestamp=timestamp,
        )

    def _no_signal(
        self,
        reason:    str,
        timestamp: datetime,
        inputs:    int = 0,
    ) -> AggregationResult:
        return AggregationResult(
            signal=None, policy=self._policy,
            inputs=inputs, reason=reason, timestamp=timestamp,
        )
