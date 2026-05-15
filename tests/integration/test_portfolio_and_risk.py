from strategies.ema_cross import EmaCrossStrategy
"""
Integration Tests — Portfolio State & Risk Hardening
=====================================================
Definition of Done:
  ✅ Portfolio tracks open/closed positions correctly
  ✅ Exposure limit enforced (max_position_pct)
  ✅ Max open trades enforced
  ✅ Daily loss limit triggers SAFE_MODE
  ✅ Cooldown prevents trading after loss
  ✅ Cooldown expires correctly (clock-controlled)
  ✅ SAFE_MODE blocks all new trades
  ✅ SAFE_MODE activates on kill_switch_event
  ✅ Portfolio is single source of truth (Risk Engine reads it)
  ✅ can_open_trade returns correct reason strings
"""
import asyncio
import sys
import os
from datetime import datetime, timezone, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection, HealthStatus, EventPriority
from contracts.models import MonsterEvent
from contracts.errors import RiskViolationError
from core.event_bus import EventBus
from core.risk_engine import RiskEngine, RiskConfig
from core.decision_engine import DecisionEngine
from core.execution_engine import ExecutionEngine
from core.idempotency_service import IdempotencyService
from agents.trading_agent import TradingAgent
from adapters.paper_trading_adapter import PaperTradingAdapter
from observability.metrics import Metrics
from portfolio.portfolio_state import PortfolioState

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def clock():
    return ReplayClock(START)


@pytest.fixture
def portfolio(clock):
    return PortfolioState(
        clock=clock,
        initial_cash=1000.0,
        max_position_pct=0.02,    # $20 max per trade
        max_daily_loss_pct=0.05,  # $50 daily loss limit
        max_open_trades=3,
        cooldown_min=30,
    )


# ── Portfolio State Tests ─────────────────────────────────────────────────────

def test_can_open_trade_initially(portfolio):
    allowed, reason = portfolio.can_open_trade(size=20.0)
    assert allowed is True
    assert reason == ""


def test_position_opens_and_reduces_cash(portfolio):
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    snap = portfolio.snapshot()
    assert snap.open_positions == 1
    assert snap.cash == pytest.approx(980.0)
    assert snap.total_exposure == pytest.approx(20.0)


def test_position_closes_and_restores_cash(portfolio):
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    portfolio.close_position("ex1", pnl=2.0)
    snap = portfolio.snapshot()
    assert snap.open_positions == 0
    assert snap.cash == pytest.approx(1002.0)   # 1000 - 20 + 20 + 2
    assert snap.daily_pnl == pytest.approx(2.0)


def test_max_open_trades_enforced(portfolio):
    for i in range(3):
        portfolio.open_position(f"ex{i}", "BTC/USDT", TradeDirection.LONG,
                                 size=20.0, stop_loss=19.0, take_profit=21.0)
    allowed, reason = portfolio.can_open_trade(size=20.0)
    assert allowed is False
    assert "max_open_trades" in reason


def test_daily_loss_limit_triggers_safe_mode(portfolio):
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    portfolio.close_position("ex1", pnl=-60.0)  # exceeds $50 limit
    snap = portfolio.snapshot()
    assert snap.in_safe_mode is True


def test_safe_mode_blocks_new_trades(portfolio):
    portfolio.activate_safe_mode("test")
    allowed, reason = portfolio.can_open_trade(size=20.0)
    assert allowed is False
    assert "safe_mode" in reason


def test_safe_mode_can_be_deactivated(portfolio):
    portfolio.activate_safe_mode("test")
    portfolio.deactivate_safe_mode()
    allowed, _ = portfolio.can_open_trade(size=20.0)
    assert allowed is True


def test_cooldown_triggered_after_loss(portfolio, clock):
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    portfolio.close_position("ex1", pnl=-5.0)
    snap = portfolio.snapshot()
    assert snap.in_cooldown is True


def test_cooldown_expires_after_time(portfolio, clock):
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    portfolio.close_position("ex1", pnl=-5.0)
    assert portfolio.snapshot().in_cooldown is True

    # Advance clock past cooldown (30 min + 1 sec)
    clock.advance(30 * 60 + 1)
    assert portfolio.snapshot().in_cooldown is False


def test_cooldown_blocks_trading(portfolio, clock):
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    portfolio.close_position("ex1", pnl=-5.0)

    allowed, reason = portfolio.can_open_trade(size=20.0)
    assert allowed is False
    assert "cooldown" in reason


def test_duplicate_position_open_ignored(portfolio):
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)  # duplicate
    assert portfolio.snapshot().open_positions == 1


def test_max_allowed_size_respects_pct(portfolio):
    size = portfolio.max_allowed_size()
    assert size == pytest.approx(20.0)   # 2% of $1000


def test_daily_reset_clears_pnl(portfolio):
    portfolio.open_position("ex1", "BTC/USDT", TradeDirection.LONG,
                             size=20.0, stop_loss=19.0, take_profit=21.0)
    portfolio.close_position("ex1", pnl=-10.0)
    portfolio.reset_daily()
    snap = portfolio.snapshot()
    assert snap.daily_pnl == 0.0
    assert snap.daily_loss == 0.0


# ── Risk Engine + Portfolio Integration ───────────────────────────────────────

@pytest.mark.asyncio
async def test_kill_switch_activates_safe_mode(clock):
    """kill_switch_event → RiskEngine → PortfolioState SAFE_MODE."""
    bus     = EventBus()
    metrics = Metrics()
    cfg     = RiskConfig(portfolio_value=1000.0)
    risk    = RiskEngine(event_bus=bus, clock=clock, config=cfg, metrics=metrics)

    await bus.publish(MonsterEvent(
        type="kill_switch_event",
        source="test",
        timestamp=clock.now(),
        payload={"reason": "test_trigger"},
        priority=EventPriority.CRITICAL,
    ))
    await asyncio.sleep(0.05)

    snap = risk.portfolio_snapshot()
    assert snap.in_safe_mode is True


@pytest.mark.asyncio
async def test_risk_health_check_critical_when_safe_mode(clock):
    bus  = EventBus()
    risk = RiskEngine(event_bus=bus, clock=clock)

    risk._portfolio.activate_safe_mode("test")
    assert risk.health_check() == HealthStatus.CRITICAL


@pytest.mark.asyncio
async def test_risk_rejects_when_portfolio_blocks(clock):
    """Portfolio in SAFE_MODE → risk_rejected_event published."""
    bus     = EventBus()
    metrics = Metrics()
    cfg     = RiskConfig(portfolio_value=1000.0, min_confidence=0.65)
    risk    = RiskEngine(event_bus=bus, clock=clock, config=cfg, metrics=metrics)
    risk._portfolio.activate_safe_mode("test")

    rejected = []
    async def capture(event: MonsterEvent):
        rejected.append(event)
    bus.subscribe("risk_rejected_event", capture)

    from uuid import uuid4
    await bus.publish(MonsterEvent(
        type="executable_intent_event",
        source="decision_engine",
        timestamp=clock.now(),
        payload={"intent": {
            "intent_id":     str(uuid4()),
            "signal_id":     str(uuid4()),
            "symbol":        "BTC/USDT",
            "direction":     "LONG",
            "proposed_size": 0.8,
            "confidence":    0.8,
            "reason":        "test",
            "timestamp":     clock.now().isoformat(),
        }},
        memory=True,
    ))
    await asyncio.sleep(0.05)

    assert len(rejected) == 1
    assert "safe_mode" in rejected[0].payload["reason"]


@pytest.mark.asyncio
async def test_full_pipeline_risk_metrics(clock):
    """Metrics increment correctly through pipeline with portfolio."""
    bus         = EventBus()
    metrics     = Metrics()
    adapter     = PaperTradingAdapter(clock=clock)
    idempotency = IdempotencyService()
    cfg         = RiskConfig(portfolio_value=1000.0)

    TradingAgent(event_bus=bus, clock=clock, strategy=EmaCrossStrategy())
    DecisionEngine(event_bus=bus, clock=clock, metrics=metrics)
    RiskEngine(event_bus=bus, clock=clock, config=cfg, metrics=metrics)
    ExecutionEngine(event_bus=bus, adapter=adapter, idempotency=idempotency,
                    clock=clock, metrics=metrics)

    for _ in range(5):
        await bus.publish(MonsterEvent(
            type="market_tick_received_event", source="test",
            timestamp=clock.now(),
            payload={"symbol": "BTC/USDT", "price": 100.0, "volume": 1000.0},
        ))
        clock.advance(60)

    await bus.publish(MonsterEvent(
        type="market_tick_received_event", source="test",
        timestamp=clock.now(),
        payload={"symbol": "BTC/USDT", "price": 100.5, "volume": 5000.0},
    ))
    await asyncio.sleep(0.1)

    from observability.metrics import MetricName
    assert metrics.get_count(MetricName.RISK_APPROVED)     >= 1
    assert metrics.get_count(MetricName.EXECUTIONS_PLACED) >= 1
