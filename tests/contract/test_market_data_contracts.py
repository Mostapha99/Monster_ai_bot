"""
Contract Tests — Market Data Infrastructure (Phase 2.6)
Written BEFORE implementation.
"""
import sys, os, math
from datetime import datetime, timezone, timedelta
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.market_data import (
    RawTick, Candle, CandleResolution, StreamStatus,
    StreamHealthReport, GapEvent,
)

UTC = timezone.utc
NOW = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)


# ── RawTick contracts ──────────────────────────────────────────────────────────

def test_raw_tick_frozen():
    t = RawTick("BTC/USDT", 100.0, 1000.0, NOW)
    with pytest.raises((TypeError, AttributeError)):
        t.price = 200.0  # type: ignore


def test_raw_tick_rejects_zero_price():
    with pytest.raises(ValueError, match="price"):
        RawTick("BTC/USDT", 0.0, 1000.0, NOW)


def test_raw_tick_rejects_negative_price():
    with pytest.raises(ValueError):
        RawTick("BTC/USDT", -1.0, 1000.0, NOW)


def test_raw_tick_rejects_negative_volume():
    with pytest.raises(ValueError, match="volume"):
        RawTick("BTC/USDT", 100.0, -1.0, NOW)


def test_raw_tick_rejects_naive_datetime():
    with pytest.raises(ValueError, match="timezone"):
        RawTick("BTC/USDT", 100.0, 1000.0, datetime(2025, 1, 1))


def test_raw_tick_allows_zero_volume():
    t = RawTick("BTC/USDT", 100.0, 0.0, NOW)
    assert t.volume == 0.0


def test_raw_tick_bid_ask_optional():
    t1 = RawTick("BTC/USDT", 100.0, 1000.0, NOW)
    t2 = RawTick("BTC/USDT", 100.0, 1000.0, NOW, bid=99.9, ask=100.1)
    assert t1.bid is None
    assert t2.bid == 99.9


# ── Candle contracts ───────────────────────────────────────────────────────────

def make_candle(**kwargs):
    defaults = dict(
        symbol="BTC/USDT", resolution=CandleResolution.M1,
        open=100.0, high=105.0, low=98.0, close=102.0,
        volume=1000.0, tick_count=10,
        open_time=NOW,
        close_time=NOW + timedelta(minutes=1),
        is_closed=False,
    )
    defaults.update(kwargs)
    return Candle(**defaults)


def test_candle_frozen():
    c = make_candle()
    with pytest.raises((TypeError, AttributeError)):
        c.close = 999.0  # type: ignore


def test_candle_rejects_high_below_open():
    with pytest.raises(ValueError, match="high"):
        make_candle(open=105.0, high=100.0, low=98.0, close=102.0)


def test_candle_rejects_low_above_open():
    with pytest.raises(ValueError, match="low"):
        make_candle(open=100.0, high=105.0, low=103.0, close=102.0)


def test_candle_rejects_open_time_after_close_time():
    with pytest.raises(ValueError, match="open_time"):
        make_candle(open_time=NOW + timedelta(minutes=1), close_time=NOW)


def test_candle_valid_ohlc():
    c = make_candle()
    assert c.high >= c.open
    assert c.high >= c.close
    assert c.low  <= c.open
    assert c.low  <= c.close


def test_candle_is_closed_flag():
    open_c   = make_candle(is_closed=False)
    closed_c = make_candle(is_closed=True)
    assert open_c.is_closed   is False
    assert closed_c.is_closed is True


# ── StreamStatus contracts ─────────────────────────────────────────────────────

def test_all_stream_statuses_defined():
    required = {"CONNECTING", "CONNECTED", "DEGRADED",
                "RECONNECTING", "DISCONNECTED"}
    assert required == {s.value for s in StreamStatus}


# ── GapEvent contracts ─────────────────────────────────────────────────────────

def test_gap_event_frozen():
    g = GapEvent(
        symbol="BTC/USDT",
        expected_after=NOW,
        detected_at=NOW + timedelta(seconds=10),
        gap_seconds=10.0,
    )
    with pytest.raises((TypeError, AttributeError)):
        g.gap_seconds = 0.0  # type: ignore


def test_gap_event_resolved_default_false():
    g = GapEvent("BTC/USDT", NOW, NOW + timedelta(seconds=5), 5.0)
    assert g.resolved is False


# ── Architecture boundary ─────────────────────────────────────────────────────

def test_contracts_no_project_imports():
    import ast
    tree = ast.parse(open("contracts/market_data.py").read())
    forbidden = ["core", "agents", "adapters", "memory",
                 "analytics", "strategies", "exchange", "market_data"]
    violations = [
        node.module for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and any((node.module or "").startswith(p) for p in forbidden)
    ]
    assert not violations, f"Forbidden imports: {violations}"
