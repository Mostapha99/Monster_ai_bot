"""
Strategy Failure Policy — Frozen Contract

Behavior: SKIP_FAILED

When a strategy raises during analyze():
  1. Exception is logged with full traceback (never swallowed silently)
  2. Failed strategy is skipped — its signal = None
  3. Remaining strategies continue
  4. StrategyFailureRecord is returned for audit/monitoring
  5. Aggregator receives only successful signals
  6. Aggregator state is never touched before successful signals are collected

This is deterministic:
  same crashing strategy + same inputs = same StrategyFailureRecord every run

Rejected alternatives:
  FAIL_FAST:  one bad strategy stops all trading — too aggressive
  SAFE_MODE:  kill_switch on every exception — overreaction
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class StrategyFailureRecord:
    """
    Immutable audit record of one strategy failure.
    Produced per-exception, never mutated.
    """
    strategy_id:    str
    error_type:     str       # exception class name
    error_message:  str       # str(exception)
    timestamp:      datetime
    symbol:         str
    price:          float


@dataclass(frozen=True)
class AnalysisOutcome:
    """
    Result of running all strategies on one tick.
    signals:  list of successful StrategySignals
    failures: list of StrategyFailureRecords (empty = all OK)
    Immutable — safe to log, replay, compare.
    """
    signals:  tuple         # tuple[StrategySignal, ...]  — immutable
    failures: tuple         # tuple[StrategyFailureRecord, ...] — immutable

    @property
    def had_failures(self) -> bool:
        return len(self.failures) > 0

    @property
    def all_failed(self) -> bool:
        return len(self.signals) == 0 and len(self.failures) > 0
