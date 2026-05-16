from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from datetime import timezone


@dataclass(frozen=True)
class StrategyPerformanceReport:
    """
    Immutable performance summary for one strategy across a replay session.
    Comparable: same inputs = same report (deterministic).
    """
    strategy_id:       str
    ticks_analyzed:    int
    signals_generated: int
    signals_long:      int
    signals_short:     int
    avg_confidence:    float
    max_confidence:    float
    min_confidence:    float
    started_at:        datetime
    ended_at:          datetime

    @property
    def signal_rate(self) -> float:
        """Signals per tick — measures strategy sensitivity."""
        if self.ticks_analyzed == 0:
            return 0.0
        return self.signals_generated / self.ticks_analyzed

    @property
    def long_pct(self) -> float:
        if self.signals_generated == 0:
            return 0.0
        return self.signals_long / self.signals_generated

    def to_dict(self) -> dict:
        return {
            "strategy_id":       self.strategy_id,
            "ticks_analyzed":    self.ticks_analyzed,
            "signals_generated": self.signals_generated,
            "signals_long":      self.signals_long,
            "signals_short":     self.signals_short,
            "avg_confidence":    round(self.avg_confidence, 4),
            "max_confidence":    round(self.max_confidence, 4),
            "min_confidence":    round(self.min_confidence, 4),
            "signal_rate":       round(self.signal_rate, 4),
            "long_pct":          round(self.long_pct, 4),
        }


@dataclass
class _StrategyMetricsAccumulator:
    """Mutable accumulator — lives only inside StrategyAnalyzer. Never exposed."""
    strategy_id: str
    ticks:       int   = 0
    signals:     int   = 0
    longs:       int   = 0
    shorts:      int   = 0
    confidences: list  = field(default_factory=list)
    started_at:  datetime | None = None
    ended_at:    datetime | None = None

    def record_tick(self, timestamp: datetime) -> None:
        self.ticks += 1
        if self.started_at is None:
            self.started_at = timestamp
        self.ended_at = timestamp

    def record_signal(self, direction: str, confidence: float) -> None:
        self.signals += 1
        self.confidences.append(confidence)
        if direction == "LONG":
            self.longs += 1
        else:
            self.shorts += 1

    def build_report(self) -> StrategyPerformanceReport:
        now = self.ended_at or self.started_at or datetime.now(timezone.utc)
        return StrategyPerformanceReport(
            strategy_id=self.strategy_id,
            ticks_analyzed=self.ticks,
            signals_generated=self.signals,
            signals_long=self.longs,
            signals_short=self.shorts,
            avg_confidence=sum(self.confidences) / len(self.confidences)
                           if self.confidences else 0.0,
            max_confidence=max(self.confidences) if self.confidences else 0.0,
            min_confidence=min(self.confidences) if self.confidences else 0.0,
            started_at=self.started_at or now,
            ended_at=now,
        )
