from __future__ import annotations
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator


@dataclass
class Counter:
    name: str
    _value: int = field(default=0, repr=False)

    def increment(self, by: int = 1) -> None:
        self._value += by

    @property
    def value(self) -> int:
        return self._value

    def reset(self) -> None:
        self._value = 0


@dataclass
class LatencyMetric:
    """Tracks min/max/avg latency in milliseconds."""
    name: str
    _samples: list[float] = field(default_factory=list, repr=False)

    def record(self, ms: float) -> None:
        self._samples.append(ms)

    @property
    def count(self) -> int:
        return len(self._samples)

    @property
    def avg_ms(self) -> float:
        return sum(self._samples) / len(self._samples) if self._samples else 0.0

    @property
    def max_ms(self) -> float:
        return max(self._samples) if self._samples else 0.0

    @property
    def min_ms(self) -> float:
        return min(self._samples) if self._samples else 0.0

    def reset(self) -> None:
        self._samples.clear()


class Metrics:
    """
    In-memory metrics store. MVP — no external dependencies.
    Evolution path: in-memory → Prometheus / StatsD
    """

    def __init__(self) -> None:
        self._counters: dict[str, Counter]       = {}
        self._latencies: dict[str, LatencyMetric] = {}

    # ── Counters ──────────────────────────────────────────────────────────────

    def counter(self, name: str) -> Counter:
        if name not in self._counters:
            self._counters[name] = Counter(name=name)
        return self._counters[name]

    def increment(self, name: str, by: int = 1) -> None:
        self.counter(name).increment(by)

    def get_count(self, name: str) -> int:
        return self._counters.get(name, Counter(name=name)).value

    # ── Latency ───────────────────────────────────────────────────────────────

    def latency(self, name: str) -> LatencyMetric:
        if name not in self._latencies:
            self._latencies[name] = LatencyMetric(name=name)
        return self._latencies[name]

    def record_ms(self, name: str, ms: float) -> None:
        self.latency(name).record(ms)

    @contextmanager
    def measure(self, name: str) -> Iterator[None]:
        """Context manager: automatically records elapsed ms."""
        start = time.perf_counter()
        try:
            yield
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000
            self.record_ms(name, elapsed_ms)

    # ── Snapshot ──────────────────────────────────────────────────────────────

    def snapshot(self) -> dict:
        """Return all current metrics as a plain dict."""
        return {
            "counters": {
                name: c.value for name, c in self._counters.items()
            },
            "latencies": {
                name: {
                    "count":  m.count,
                    "avg_ms": round(m.avg_ms, 2),
                    "max_ms": round(m.max_ms, 2),
                    "min_ms": round(m.min_ms, 2),
                }
                for name, m in self._latencies.items()
            },
        }

    def reset_all(self) -> None:
        """For testing only."""
        for c in self._counters.values():
            c.reset()
        for m in self._latencies.values():
            m.reset()


# Pre-defined metric names (single source of truth)
class MetricName:
    # Pipeline counters
    SIGNALS_GENERATED      = "signals_generated_total"
    SIGNALS_REJECTED       = "signals_rejected_total"
    DECISIONS_APPROVED     = "decisions_approved_total"
    DECISIONS_REJECTED     = "decisions_rejected_total"
    RISK_APPROVED          = "risk_approved_total"
    RISK_REJECTED          = "risk_rejected_total"
    EXECUTIONS_PLACED      = "executions_placed_total"
    EXECUTIONS_FAILED      = "executions_failed_total"
    DUPLICATES_PREVENTED   = "duplicate_executions_prevented_total"

    # Latency
    SIGNAL_TO_DECISION_MS  = "signal_to_decision_ms"
    RISK_TO_EXECUTION_MS   = "risk_to_execution_ms"
    FULL_PIPELINE_MS       = "full_pipeline_ms"

    # Health
    HEALTH_CHECKS_TOTAL    = "health_checks_total"
    HEALTH_DEGRADED_TOTAL  = "health_degraded_total"
    HEALTH_CRITICAL_TOTAL  = "health_critical_total"
