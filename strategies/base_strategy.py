from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from contracts.enums import TradeDirection


@dataclass(frozen=True)
class StrategySignal:
    """
    Output of a strategy analysis.
    Immutable — strategies never mutate state.
    """
    direction:   TradeDirection
    confidence:  float           # 0.0 – 1.0
    reason:      str
    strategy_id: str
    timeframe:   str
    timestamp:   datetime

    def __post_init__(self):
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be 0-1, got {self.confidence}")


class BaseStrategy(ABC):
    """
    Contract every strategy must implement.

    Rules:
    - Stateless between calls (state lives in the strategy, not outside)
    - No Event Bus access — receives tick, returns signal or None
    - No DB writes
    - No clock calls — timestamp injected from outside
    - Deterministic: same inputs = same output
    """

    @abstractmethod
    def strategy_id(self) -> str:
        """Unique identifier — used in idempotency keys and logs."""
        ...

    @abstractmethod
    def timeframe(self) -> str:
        """e.g. '1m', '5m', '1h'"""
        ...

    @abstractmethod
    def analyze(
        self,
        symbol:    str,
        price:     float,
        volume:    float,
        timestamp: datetime,
    ) -> StrategySignal | None:
        """
        Analyze one tick.
        Returns StrategySignal if signal exists, None if no signal.
        Must be deterministic — same inputs = same output.
        """
        ...

    @abstractmethod
    def reset(self) -> None:
        """
        Reset internal state (e.g. price history).
        Called at start of each replay session.
        """
        ...
