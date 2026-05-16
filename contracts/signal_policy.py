from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from strategies.base_strategy import StrategySignal
from contracts.enums import TradeDirection


class SignalAggregationPolicy(str, Enum):
    """
    Defines how multiple strategy signals are combined into one.

    FIRST_SIGNAL      — First signal received wins. Others ignored.
                        Simple, deterministic, low latency.
                        Risk: favors whichever strategy runs first.

    HIGHEST_CONFIDENCE — Signal with highest confidence wins regardless of direction.
                        Simple, respects signal strength.
                        Risk: a strong conflicting signal overrides a weak agreeing one.

    CONSENSUS         — All strategies must agree on direction.
                        If any disagreement: no signal emitted.
                        Safe but conservative — reduces trade frequency.

    WEIGHTED_VOTE     — Each direction accumulates weighted confidence.
                        Winning direction must exceed min_consensus_pct of total.
                        Balanced approach — requires minimum agreement strength.

    NO_CONFLICT_ONLY  — Same as CONSENSUS but also rejects if any strategy
                        has no signal (abstention = veto).
                        Most conservative — all must agree AND all must signal.
    """
    FIRST_SIGNAL       = "FIRST_SIGNAL"
    HIGHEST_CONFIDENCE = "HIGHEST_CONFIDENCE"
    CONSENSUS          = "CONSENSUS"
    WEIGHTED_VOTE      = "WEIGHTED_VOTE"
    NO_CONFLICT_ONLY   = "NO_CONFLICT_ONLY"


@dataclass(frozen=True)
class AggregatedSignal:
    """
    Output of signal aggregation.
    Contains the winning signal + full audit trail.
    Immutable — deterministic record of what the aggregator decided.
    """
    direction:               TradeDirection
    confidence:              float
    strategy_id:             str          # "aggregated:{policy}"
    timeframe:               str
    reason:                  str
    timestamp:               datetime
    policy:                  SignalAggregationPolicy
    contributing_strategies: list[str]    # IDs that agreed
    total_strategies:        int          # how many were considered
    skipped_strategies:      list[str]    # IDs that conflicted/abstained

    def __post_init__(self):
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be 0-1, got {self.confidence}")


@dataclass(frozen=True)
class AggregationResult:
    """
    Full result of one aggregation cycle.
    signal=None means no trade — reason explains why.
    Always produced — never raises. Caller decides what to do with None.
    """
    signal:     AggregatedSignal | None
    policy:     SignalAggregationPolicy
    inputs:     int              # how many signals were considered
    reason:     str              # always set — explains the decision
    timestamp:  datetime
