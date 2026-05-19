from __future__ import annotations
import asyncio
import logging
from datetime import datetime

from contracts.clock import SystemClock
from contracts.enums import EventPriority
from contracts.market_data import (
    CandleResolution, GapEvent, RawTick,
    StreamHealthReport, StreamStatus,
)
from contracts.models import MonsterEvent
from core.event_bus import EventBus
from market_data.candle_builder import CandleBuilder
from market_data.gap_detector import GapDetector
from observability.metrics import Metrics, MetricName

log = logging.getLogger(__name__)


class StreamSupervisor:
    """
    Supervises one symbol's data stream.

    Responsibilities:
    - Receives RawTick from WebSocketManager (or replay)
    - Builds candles via CandleBuilder
    - Detects gaps via GapDetector
    - Publishes events to EventBus
    - Reports health status

    Rules:
    - One instance per (symbol, resolution)
    - No direct exchange coupling
    - Reconnect-safe: reset() restores clean state
    - Replay-compatible: inject ReplayClock for determinism
    """

    def __init__(
        self,
        symbol:          str,
        resolution:      CandleResolution,
        event_bus:       EventBus,
        clock:           SystemClock,
        max_gap_seconds: float = 30.0,
        metrics:         Metrics | None = None,
    ) -> None:
        self._symbol     = symbol
        self._resolution = resolution
        self._bus        = event_bus
        self._clock      = clock
        self._metrics    = metrics or Metrics()

        self._candle_builder = CandleBuilder(symbol, resolution, clock)
        self._gap_detector   = GapDetector(symbol, max_gap_seconds)
        self._status         = StreamStatus.DISCONNECTED
        self._reconnect_count = 0
        self._tick_count      = 0

    async def process_tick(self, tick: RawTick) -> None:
        """
        Main entry: process one incoming tick.
        Publishes market_tick_received_event and candle_closed_event if applicable.
        """
        # Gap detection
        gap = self._gap_detector.process(tick)
        if gap is not None:
            await self._publish_gap(gap)

        # Candle building
        closed_candle = self._candle_builder.process(tick)
        if closed_candle is not None:
            await self._publish_candle(closed_candle)

        # Market tick event (downstream pipeline)
        await self._bus.publish(MonsterEvent(
            type="market_tick_received_event",
            source="stream_supervisor",
            timestamp=tick.timestamp,
            payload={
                "symbol": tick.symbol,
                "price":  tick.price,
                "volume": tick.volume,
            },
        ))

        self._tick_count += 1
        self._status = StreamStatus.CONNECTED
        self._metrics.increment("market_ticks_received_total")

    async def check_health(self) -> StreamHealthReport:
        """
        Produce a health snapshot. Call periodically.
        Publishes stream_health_event if stale detected.
        """
        now  = self._clock.now()
        stale = self._gap_detector.check_stale(now)

        if stale is not None and self._status == StreamStatus.CONNECTED:
            self._status = StreamStatus.DEGRADED
            await self._publish_gap(stale)
            log.warning("stream_stale symbol=%s gap=%.1fs",
                        self._symbol, stale.gap_seconds)

        report = StreamHealthReport(
            symbol=self._symbol,
            status=self._status,
            last_tick_at=self._gap_detector.last_tick_at,
            ticks_per_sec=0.0,   # Phase 2.6: basic impl — rate tracking Phase 3
            gap_detected=stale is not None,
            reconnect_count=self._reconnect_count,
            timestamp=now,
        )

        await self._bus.publish(MonsterEvent(
            type="stream_health_event",
            source="stream_supervisor",
            timestamp=now,
            payload={
                "symbol":          report.symbol,
                "status":          report.status.value,
                "gap_detected":    report.gap_detected,
                "reconnect_count": report.reconnect_count,
            },
            priority=(EventPriority.HIGH if report.gap_detected
                      else EventPriority.NORMAL),
        ))
        return report

    def on_connect(self) -> None:
        self._status = StreamStatus.CONNECTED
        log.info("stream_connected symbol=%s", self._symbol)

    def on_disconnect(self) -> None:
        self._status = StreamStatus.DISCONNECTED
        log.warning("stream_disconnected symbol=%s", self._symbol)

    def on_reconnecting(self) -> None:
        self._status = StreamStatus.RECONNECTING
        self._reconnect_count += 1
        log.info("stream_reconnecting symbol=%s attempt=%d",
                 self._symbol, self._reconnect_count)

    def reset(self) -> None:
        """Full reset for reconnect or replay. Closes current candle first."""
        open_candle = self._candle_builder.flush()
        # open_candle discarded on reset — incomplete data
        self._gap_detector.reset()
        self._tick_count = 0
        log.info("stream_reset symbol=%s", self._symbol)

    async def flush_and_close(self) -> None:
        """Graceful shutdown: emit partial candle if any data."""
        candle = self._candle_builder.flush()
        if candle is not None:
            await self._publish_candle(candle)
        self._status = StreamStatus.DISCONNECTED

    async def _publish_candle(self, candle) -> None:
        await self._bus.publish(MonsterEvent(
            type="candle_closed_event",
            source="stream_supervisor",
            timestamp=candle.close_time,
            payload={
                "symbol":     candle.symbol,
                "resolution": candle.resolution.value,
                "open":       candle.open,
                "high":       candle.high,
                "low":        candle.low,
                "close":      candle.close,
                "volume":     candle.volume,
                "open_time":  candle.open_time.isoformat(),
                "close_time": candle.close_time.isoformat(),
                "tick_count": candle.tick_count,
                "is_closed":  candle.is_closed,
            },
            memory=True,
        ))
        self._metrics.increment("candles_closed_total")
        log.info("candle_closed symbol=%s res=%s close=%.4f ticks=%d",
                 candle.symbol, candle.resolution.value,
                 candle.close, candle.tick_count)

    async def _publish_gap(self, gap: GapEvent) -> None:
        await self._bus.publish(MonsterEvent(
            type="stream_gap_event",
            source="stream_supervisor",
            timestamp=gap.detected_at,
            payload={
                "symbol":      gap.symbol,
                "gap_seconds": gap.gap_seconds,
                "resolved":    gap.resolved,
            },
            priority=EventPriority.HIGH,
            memory=True,
        ))
        self._metrics.increment("stream_gaps_detected_total")
