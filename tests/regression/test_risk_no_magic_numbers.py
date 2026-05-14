"""
Regression Test — Risk Tests Use Calculated Limits
===================================================
Bug: tests كانت تستعمل magic numbers (20.0, 19.9) بدل ما تحسب من PortfolioState.
     أي تغيير في risk formulas كان يكسر tests بلا سبب.

Prevention: كل limit يُحسب من المصدر الحقيقي — PortfolioState/RiskConfig.
Rule: ممنوع hardcoded trade sizes في risk tests.
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from datetime import datetime, timezone, timedelta
from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from portfolio.portfolio_state import PortfolioState

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def portfolio():
    clock = ReplayClock(START)
    return PortfolioState(
        clock=clock,
        initial_cash=1000.0,
        max_position_pct=0.02,
        max_daily_loss_pct=0.05,
        max_open_trades=3,
        cooldown_min=30,
    ), clock


def test_cooldown_uses_max_allowed_size_not_magic_number(portfolio):
    """
    Regression: test_cooldown_deterministic was using size=20.0 (magic number).
    After a loss, cash decreases → max_allowed_size < 20.0 → test broke.
    Fix: always use portfolio.max_allowed_size().
    """
    p, clock = portfolio

    p.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                     size=20.0, stop_loss=19.0, take_profit=21.0)
    p.close_position("ex1", pnl=-5.0)

    # Use calculated size — not a hardcoded number
    size = p.max_allowed_size()
    assert size < 20.0, "After loss, max_allowed_size must be less than initial $20"

    # Verify cooldown logic with calculated size
    allowed_during, reason = p.can_open_trade(size)
    assert allowed_during is False
    assert "cooldown" in reason

    clock.advance(30 * 60 + 1)

    allowed_after, reason_after = p.can_open_trade(size)
    assert allowed_after is True, f"Expected allowed after cooldown, got: {reason_after}"


def test_exposure_limit_uses_portfolio_config(portfolio):
    """
    Regression: tests were using hardcoded sizes instead of config-derived limits.
    Fix: derive max size from portfolio.max_allowed_size().
    """
    p, clock = portfolio

    max_size = p.max_allowed_size()

    # Slightly over limit must be rejected
    allowed_over, reason = p.can_open_trade(max_size * 1.01)
    assert allowed_over is False
    assert "exceeds_limit" in reason

    # Exactly at limit must be allowed
    allowed_exact, _ = p.can_open_trade(max_size)
    assert allowed_exact is True


def test_daily_loss_limit_derived_from_config(portfolio):
    """
    Daily loss limit must be calculated from initial_cash * max_daily_loss_pct,
    not hardcoded.
    """
    p, clock = portfolio

    initial_cash       = 1000.0
    max_daily_loss_pct = 0.05
    daily_limit        = initial_cash * max_daily_loss_pct  # = 50.0

    # Loss just under limit — no SAFE_MODE
    p.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                     size=20.0, stop_loss=19.0, take_profit=21.0)
    p.close_position("ex1", pnl=-(daily_limit - 1))  # $49 loss
    assert p.snapshot().in_safe_mode is False

    # Loss exceeds limit — SAFE_MODE
    p.open_position("ex2", "BTC/USDT", TradeDirection.LONG,
                     size=p.max_allowed_size(), stop_loss=19.0, take_profit=21.0)
    p.close_position("ex2", pnl=-2.0)  # total now $51 > $50 limit
    assert p.snapshot().in_safe_mode is True


def test_max_open_trades_from_config(portfolio):
    """
    max_open_trades must come from portfolio config, not be hardcoded in tests.
    """
    p, clock = portfolio
    max_trades = 3  # matches fixture config

    for i in range(max_trades):
        size = p.max_allowed_size()
        p.open_position(f"ex{i}", "BTC/USDT", TradeDirection.LONG,
                         size=size, stop_loss=19.0, take_profit=21.0)

    size = p.max_allowed_size()
    allowed, reason = p.can_open_trade(size)
    assert allowed is False
    assert "max_open_trades" in reason
    assert str(max_trades) in reason


def test_no_magic_numbers_in_size_checks():
    """
    Verify that position sizes calculated by portfolio are consistent.
    2% of $1000 = $20 — but this must come from the formula, not hardcoded.
    """
    clock = ReplayClock(START)
    for pct in [0.01, 0.02, 0.05]:
        p = PortfolioState(clock=clock, initial_cash=1000.0,
                           max_position_pct=pct)
        expected = 1000.0 * pct
        actual   = p.max_allowed_size()
        assert actual == pytest.approx(expected, rel=0.001), \
            f"max_allowed_size mismatch for pct={pct}: expected {expected}, got {actual}"
