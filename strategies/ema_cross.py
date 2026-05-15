from __future__ import annotations
from collections import deque
from datetime import datetime

from contracts.enums import TradeDirection
from strategies.base_strategy import BaseStrategy, StrategySignal


class EmaCrossStrategy(BaseStrategy):
    """
    Simple EMA cross strategy — extracted from TradingAgent.

    Signal logic:
    - Price > SMA(window) by threshold% → LONG
    - Price < SMA(window) by threshold% → SHORT
    - Otherwise → None

    Deterministic: same price sequence = same signals.
    No randomness, no external calls, no state outside this class.
    """

    STRATEGY_ID = "ema_cross_v1"
    TIMEFRAME   = "1m"

    def __init__(
        self,
        window:           int   = 5,
        threshold_pct:    float = 0.002,   # 0.2% deviation to trigger
        min_confidence:   float = 0.65,
        max_confidence:   float = 0.95,
    ) -> None:
        if window < 2:
            raise ValueError(f"window must be >= 2, got {window}")
        if not 0 < threshold_pct < 1:
            raise ValueError(f"threshold_pct must be (0,1), got {threshold_pct}")

        self._window         = window
        self._threshold_pct  = threshold_pct
        self._min_confidence = min_confidence
        self._max_confidence = max_confidence
        self._prices: deque[float] = deque(maxlen=window)

    # ── BaseStrategy interface ─────────────────────────────────────────────────

    def strategy_id(self) -> str:
        return self.STRATEGY_ID

    def timeframe(self) -> str:
        return self.TIMEFRAME

    def reset(self) -> None:
        self._prices.clear()

    def analyze(
        self,
        symbol:    str,
        price:     float,
        volume:    float,
        timestamp: datetime,
    ) -> StrategySignal | None:
        self._prices.append(price)

        if len(self._prices) < self._window:
            return None   # warming up

        avg       = sum(self._prices) / len(self._prices)
        deviation = (price - avg) / avg

        if deviation > self._threshold_pct:
            direction  = TradeDirection.LONG
            confidence = self._calc_confidence(deviation)
            reason     = (
                f"price {deviation:.3%} above MA{self._window} "
                f"(price={price:.4f} avg={avg:.4f})"
            )
        elif deviation < -self._threshold_pct:
            direction  = TradeDirection.SHORT
            confidence = self._calc_confidence(abs(deviation))
            reason     = (
                f"price {abs(deviation):.3%} below MA{self._window} "
                f"(price={price:.4f} avg={avg:.4f})"
            )
        else:
            return None

        if confidence < self._min_confidence:
            return None

        return StrategySignal(
            direction=direction,
            confidence=round(confidence, 4),
            reason=reason,
            strategy_id=self.STRATEGY_ID,
            timeframe=self.TIMEFRAME,
            timestamp=timestamp,
        )

    # ── Internal ──────────────────────────────────────────────────────────────

    def _calc_confidence(self, deviation: float) -> float:
        """
        Maps deviation magnitude to confidence score.
        Larger deviation → higher confidence, capped at max_confidence.
        """
        raw = self._min_confidence + deviation * 10
        return min(raw, self._max_confidence)

    # ── Inspection (for tests and replay analytics) ───────────────────────────

    @property
    def window(self) -> int:
        return self._window

    @property
    def price_history(self) -> list[float]:
        return list(self._prices)

    @property
    def is_warmed_up(self) -> bool:
        return len(self._prices) >= self._window

    def current_avg(self) -> float | None:
        if not self.is_warmed_up:
            return None
        return sum(self._prices) / len(self._prices)
