from __future__ import annotations
import logging
from datetime import datetime, timedelta

from contracts.market_data import GapEvent, RawTick

log = logging.getLogger(__name__)


class GapDetector:
    """
    Detects gaps in a tick stream.
    
    Rules:
    - Stateless between symbols (one instance per symbol)
    - Gap = no tick received within max_gap_seconds
    - Out-of-order ticks do NOT reset gap timer
    - Deterministic: same tick sequence = same gaps detected
    """

    def __init__(self, symbol: str, max_gap_seconds: float = 30.0) -> None:
        if max_gap_seconds <= 0:
            raise ValueError(f"max_gap_seconds must be > 0, got {max_gap_seconds}")
        self._symbol          = symbol
        self._max_gap         = max_gap_seconds
        self._last_tick_at:   datetime | None = None
        self._gap_count:      int = 0

    def process(self, tick: RawTick) -> GapEvent | None:
        """
        Update with new tick.
        Returns GapEvent if a gap was detected before this tick, else None.
        """
        if tick.symbol != self._symbol:
            return None

        now = tick.timestamp
        gap_event = None

        if self._last_tick_at is not None:
            gap_secs = (now - self._last_tick_at).total_seconds()
            if gap_secs > self._max_gap:
                self._gap_count += 1
                gap_event = GapEvent(
                    symbol=self._symbol,
                    expected_after=self._last_tick_at,
                    detected_at=now,
                    gap_seconds=round(gap_secs, 3),
                    resolved=True,   # resolved because new tick arrived
                )
                log.warning(
                    "gap_detected symbol=%s gap_seconds=%.1f total_gaps=%d",
                    self._symbol, gap_secs, self._gap_count,
                )

        # Only advance if tick is in order
        if self._last_tick_at is None or now >= self._last_tick_at:
            self._last_tick_at = now

        return gap_event

    def check_stale(self, current_time: datetime) -> GapEvent | None:
        """
        Check if stream is currently stale (no tick since max_gap_seconds).
        Returns unresolved GapEvent if stale, None if healthy.
        Call periodically from health monitor.
        """
        if self._last_tick_at is None:
            return None
        gap_secs = (current_time - self._last_tick_at).total_seconds()
        if gap_secs > self._max_gap:
            return GapEvent(
                symbol=self._symbol,
                expected_after=self._last_tick_at,
                detected_at=current_time,
                gap_seconds=round(gap_secs, 3),
                resolved=False,   # not resolved — stream still silent
            )
        return None

    @property
    def last_tick_at(self) -> datetime | None:
        return self._last_tick_at

    @property
    def gap_count(self) -> int:
        return self._gap_count

    def reset(self) -> None:
        """Reset state — for replay sessions."""
        self._last_tick_at = None
        self._gap_count    = 0
