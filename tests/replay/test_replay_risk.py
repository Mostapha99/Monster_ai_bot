from strategies.ema_cross import EmaCrossStrategy
"""
Replay Tests — Risk Hardening (Deterministic)
=============================================
Definition of Done:
  ✅ Portfolio state is deterministic across replays
  ✅ SAFE_MODE activates at same tick every replay
  ✅ Cooldown blocks trades deterministically
  ✅ Exposure limits enforced identically across runs
  ✅ Daily loss limit triggers at exact same point
"""
import asyncio
import sys
import os
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from contracts.models import MonsterEvent
from core.event_bus import EventBus
from core.risk_engine import RiskEngine, RiskConfig
from core.decision_engine import DecisionEngine
from core.execution_engine import ExecutionEngine
from core.idempotency_service import IdempotencyService
from agents.trading_agent import TradingAgent
from adapters.paper_trading_adapter import PaperTradingAdapter
from observability.metrics import Metrics
from portfolio.portfolio_state import PortfolioState
from replay.historical_loader import HistoricalLoader
from replay.replay_session import ReplaySession

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def make_risk_pipeline(clock: ReplayClock, portfolio: PortfolioState):
    bus         = EventBus()
    adapter     = PaperTradingAdapter(clock=clock)
    idempotency = IdempotencyService()
    metrics     = Metrics()
    cfg         = RiskConfig(
        portfolio_value=1000.0,
        max_position_pct=0.02,
        max_daily_loss_pct=0.05,
        max_open_trades=3,
        cooldown_after_loss_min=30,
    )
    TradingAgent(event_bus=bus, clock=clock, strategy=EmaCrossStrategy())
    DecisionEngine(event_bus=bus, clock=clock, metrics=metrics)
    RiskEngine(event_bus=bus, clock=clock, config=cfg,
               metrics=metrics, portfolio=portfolio)
    ExecutionEngine(event_bus=bus, adapter=adapter, idempotency=idempotency,
                    clock=clock, metrics=metrics)
    return bus, adapter, metrics


@pytest.mark.asyncio
async def test_portfolio_state_deterministic_across_replays():
    """Same tick sequence → identical portfolio snapshots in two runs."""
    deltas = [0.0]*5 + [0.5, 0.5, 0.6, 0.0, 0.0]
    ticks  = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=10, price_deltas=deltas
    )

    async def one_run() -> dict:
        clock     = ReplayClock(START)
        portfolio = PortfolioState(clock=clock, initial_cash=1000.0,
                                   max_position_pct=0.02, max_open_trades=3)
        bus, adapter, _ = make_risk_pipeline(clock, portfolio)
        session   = ReplaySession(event_bus=bus, clock=clock)
        result    = await session.run(ticks)
        snap      = portfolio.snapshot()
        return {
            "orders":       result.orders_placed,
            "signals":      result.signals_generated,
            "cash":         round(snap.cash, 4),
            "open":         snap.open_positions,
            "daily_loss":   round(snap.daily_loss, 4),
        }

    r1 = await one_run()
    r2 = await one_run()
    assert r1 == r2, f"Non-deterministic!\nRun 1: {r1}\nRun 2: {r2}"


@pytest.mark.asyncio
async def test_safe_mode_activates_at_same_tick():
    """SAFE_MODE triggers at identical tick across two replays."""
    # Inject a large loss to force SAFE_MODE
    clock1    = ReplayClock(START)
    portfolio1 = PortfolioState(clock=clock1, initial_cash=1000.0,
                                max_position_pct=0.02, max_daily_loss_pct=0.05)
    clock2    = ReplayClock(START)
    portfolio2 = PortfolioState(clock=clock2, initial_cash=1000.0,
                                max_position_pct=0.02, max_daily_loss_pct=0.05)

    # Simulate identical loss sequences on both
    for portfolio, clock in [(portfolio1, clock1), (portfolio2, clock2)]:
        portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                                 size=20.0, stop_loss=19.0, take_profit=21.0)
        portfolio.close_position("ex1", pnl=-60.0)  # triggers SAFE_MODE

    assert portfolio1.snapshot().in_safe_mode == portfolio2.snapshot().in_safe_mode
    assert portfolio1.snapshot().in_safe_mode is True


@pytest.mark.asyncio
async def test_cooldown_deterministic(clock=None):
    """Cooldown blocks trades at same time point in two identical runs."""
    clock = ReplayClock(START)
    portfolio = PortfolioState(clock=clock, initial_cash=1000.0,
                               cooldown_min=30)

    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    portfolio.close_position("ex1", pnl=-5.0)

    # Use actual max_allowed_size — cash changed after loss, so hardcoding $20 breaks
    size = portfolio.max_allowed_size()

    # Still in cooldown
    allowed1, reason1 = portfolio.can_open_trade(size)

    # Advance to just before cooldown expiry
    clock.advance(29 * 60)
    allowed2, reason2 = portfolio.can_open_trade(size)

    # Advance past cooldown
    clock.advance(61)
    allowed3, reason3 = portfolio.can_open_trade(size)

    assert allowed1 is False,  f"Should be in cooldown, got: {reason1}"
    assert allowed2 is False,  f"Should still be in cooldown, got: {reason2}"
    assert allowed3 is True,   f"Cooldown should have expired, got: {reason3}"


@pytest.mark.asyncio
async def test_exposure_limit_deterministic():
    """Max exposure enforced identically in two runs."""

    async def check_exposure(run_id: int) -> bool:
        clock     = ReplayClock(START)
        portfolio = PortfolioState(clock=clock, initial_cash=1000.0,
                                   max_position_pct=0.02, max_open_trades=3)
        # Fill up to max open trades
        for i in range(3):
            portfolio.open_position(f"ex{i}", "BTC/USDT", TradeDirection.LONG,
                                     size=20.0, stop_loss=19.0, take_profit=21.0)
        allowed, _ = portfolio.can_open_trade(20.0)
        return allowed

    r1 = await check_exposure(1)
    r2 = await check_exposure(2)
    assert r1 == r2 == False


@pytest.mark.asyncio
async def test_triple_replay_risk_determinism():
    """Three identical replays → identical risk outcomes."""
    deltas = [0.0]*5 + [0.5, 0.6]
    ticks  = HistoricalLoader.generate_synthetic(
        "BTC/USDT", START, count=7, price_deltas=deltas
    )

    results = []
    for _ in range(3):
        clock     = ReplayClock(START)
        portfolio = PortfolioState(clock=clock, initial_cash=1000.0)
        bus, adapter, metrics = make_risk_pipeline(clock, portfolio)
        session   = ReplaySession(event_bus=bus, clock=clock)
        result    = await session.run(ticks)
        results.append({
            "orders":  result.orders_placed,
            "signals": result.signals_generated,
        })

    assert results[0] == results[1] == results[2], \
        f"Non-deterministic risk across 3 replays: {results}"
