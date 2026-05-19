"""
Market Data Contracts — Phase 2.6

Frozen types for live market data infrastructure.
No exchange-specific fields. No hidden state.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class StreamStatus(str, Enum):
    CONNECTING  = "CONNECTING"
    CONNECTED   = "CONNECTED"
    DEGRADED    = "DEGRADED"   # receiving but stale/slow
    RECONNECTING = "RECONNECTING"
    DISCONNECTED = "DISCONNECTED"


class CandleResolution(str, Enum):
    M1  = "1m"
    M5  = "5m"
    M15 = "15m"
    H1  = "1h"
    H4  = "4h"
    D1  = "1d"


@dataclass(frozen=True)
class RawTick:
    """
    Exchange-agnostic tick. Adapters normalize to this.
    No exchange-specific fields allowed here.
    """
    symbol:    str
    price:     float
    volume:    float
    timestamp: datetime
    bid:       float | None = None
    ask:       float | None = None

    def __post_init__(self):
        if self.price <= 0:
            raise ValueError(f"price must be > 0, got {self.price}")
        if self.volume < 0:
            raise ValueError(f"volume must be >= 0, got {self.volume}")
        if self.timestamp.tzinfo is None:
            raise ValueError("RawTick requires timezone-aware datetime")


@dataclass(frozen=True)
class Candle:
    """
    OHLCV candle. Deterministic given same ticks.
    is_closed: True = candle is complete (no more ticks accepted)
    """
    symbol:     str
    resolution: CandleResolution
    open:       float
    high:       float
    low:        float
    close:      float
    volume:     float
    open_time:  datetime   # candle start
    close_time: datetime   # candle end (exclusive)
    tick_count: int
    is_closed:  bool = False

    def __post_init__(self):
        if self.high < self.open or self.high < self.close:
            raise ValueError("high must be >= open and close")
        if self.low > self.open or self.low > self.close:
            raise ValueError("low must be <= open and close")
        if self.open_time >= self.close_time:
            raise ValueError("open_time must be < close_time")


@dataclass(frozen=True)
class StreamHealthReport:
    """Point-in-time health snapshot of a data stream."""
    symbol:          str
    status:          StreamStatus
    last_tick_at:    datetime | None
    ticks_per_sec:   float
    gap_detected:    bool
    reconnect_count: int
    timestamp:       datetime


@dataclass(frozen=True)
class GapEvent:
    """Detected gap in tick stream — used for stale detection."""
    symbol:         str
    expected_after: datetime
    detected_at:    datetime
    gap_seconds:    float
    resolved:       bool = False
