from __future__ import annotations
import logging
from datetime import datetime, timezone, timedelta

from contracts.clock import SystemClock
from contracts.market_data import Candle, CandleResolution, RawTick

log = logging.getLogger(__name__)

# Resolution → timedelta mapping
RESOLUTION_DELTA: dict[CandleResolution, timedelta] = {
    CandleResolution.M1:  timedelta(minutes=1),
    CandleResolution.M5:  timedelta(minutes=5),
    CandleResolution.M15: timedelta(minutes=15),
    CandleResolution.H1:  timedelta(hours=1),
    CandleResolution.H4:  timedelta(hours=4),
    CandleResolution.D1:  timedelta(days=1),
}


def candle_open_time(ts: datetime, resolution: CandleResolution) -> datetime:
    """
    Return the start of the candle period containing ts.
    Deterministic: same ts + resolution = same open_time always.
    """
    delta = RESOLUTION_DELTA[resolution]
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    elapsed = (ts - epoch).total_seconds()
    period  = delta.total_seconds()
    aligned = (elapsed // period) * period
    return epoch + timedelta(seconds=aligned)


class CandleBuilder:
    """
    Builds OHLCV candles from a stream of RawTicks.

    Rules:
    - One builder per (symbol, resolution)
    - Stateful: accumulates ticks until candle closes
    - Out-of-order ticks: accepted if within current candle, dropped otherwise
    - Deterministic: same tick sequence = same candles
    - No EventBus — caller receives closed candles via return value
    """

    def __init__(self, symbol: str, resolution: CandleResolution,
                 clock: SystemClock) -> None:
        self._symbol     = symbol
        self._resolution = resolution
        self._clock      = clock
        self._delta      = RESOLUTION_DELTA[resolution]

        # Current candle state (mutable, owned here only)
        self._open:       float | None = None
        self._high:       float | None = None
        self._low:        float | None = None
        self._close:      float | None = None
        self._volume:     float        = 0.0
        self._tick_count: int          = 0
        self._open_time:  datetime | None = None

    def process(self, tick: RawTick) -> Candle | None:
        """
        Process one tick.
        Returns a CLOSED Candle if this tick closes the current period.
        Returns None if tick is added to current candle or dropped.
        """
        if tick.symbol != self._symbol:
            return None

        tick_open = candle_open_time(tick.timestamp, self._resolution)

        # Out-of-order: tick belongs to a past candle → drop
        if self._open_time is not None and tick_open < self._open_time:
            log.warning(
                "out_of_order_tick_dropped symbol=%s tick_ts=%s current_open=%s",
                tick.symbol, tick.timestamp, self._open_time,
            )
            return None

        # Tick belongs to a NEW candle → close current, start new
        if self._open_time is not None and tick_open > self._open_time:
            closed = self._close_candle()
            self._start_candle(tick, tick_open)
            return closed

        # First tick ever
        if self._open_time is None:
            self._start_candle(tick, tick_open)
            return None

        # Tick belongs to current candle → update
        self._update(tick)
        return None

    def flush(self) -> Candle | None:
        """
        Force-close the current in-progress candle.
        Used on shutdown or end of replay.
        Returns None if no ticks received yet.
        """
        if self._open_time is None:
            return None
        return self._close_candle()

    @property
    def has_data(self) -> bool:
        return self._open_time is not None

    def _start_candle(self, tick: RawTick, open_time: datetime) -> None:
        self._open_time  = open_time
        self._open       = tick.price
        self._high       = tick.price
        self._low        = tick.price
        self._close      = tick.price
        self._volume     = tick.volume
        self._tick_count = 1

    def _update(self, tick: RawTick) -> None:
        self._high        = max(self._high, tick.price)
        self._low         = min(self._low,  tick.price)
        self._close       = tick.price
        self._volume     += tick.volume
        self._tick_count += 1

    def _close_candle(self) -> Candle:
        candle = Candle(
            symbol=self._symbol,
            resolution=self._resolution,
            open=self._open,
            high=self._high,
            low=self._low,
            close=self._close,
            volume=self._volume,
            open_time=self._open_time,
            close_time=self._open_time + self._delta,
            tick_count=self._tick_count,
            is_closed=True,
        )
        self._reset()
        return candle

    def _reset(self) -> None:
        self._open = self._high = self._low = self._close = None
        self._volume = 0.0
        self._tick_count = 0
        self._open_time = None
