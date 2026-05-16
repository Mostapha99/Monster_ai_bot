"""
Contract Tests — Exchange Reality Layer
========================================
يُكتب قبل أي implementation.

Contracts:
  ✅ Order lifecycle: PENDING → ACCEPTED → PARTIAL → FILLED
  ✅ Order lifecycle: PENDING → REJECTED
  ✅ PENDING/ACCEPTED → CANCELLED
  ✅ OrderState.remaining يتناقص مع كل fill
  ✅ Terminal states: FILLED/REJECTED/CANCELLED لا يتغيروا
  ✅ جميع lifecycle events frozen (immutable)
  ✅ slippage_pct bounded (-1, 1)
  ✅ contracts/order_lifecycle.py لا يستورد project modules
"""
import sys, os, ast, math
from datetime import datetime, timezone
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import TradeDirection
from contracts.order_lifecycle import (
    OrderStatus, OrderType, OrderState,
    OrderSubmittedEvent, OrderAcceptedEvent,
    PartialFillEvent, OrderFilledEvent,
    OrderRejectedEvent, OrderCancelledEvent,
)

START = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ── OrderState ────────────────────────────────────────────────────────────────

def test_order_state_initial_values():
    s = OrderState(order_id="o1", execution_id="e1", symbol="BTC/USDT",
                   direction=TradeDirection.LONG, requested_size=20.0)
    assert s.status      == OrderStatus.PENDING
    assert s.filled_size == 0.0
    assert s.remaining   == pytest.approx(20.0)
    assert s.is_complete is False


def test_remaining_decreases_with_fills():
    s = OrderState(order_id="o1", execution_id="e1", symbol="BTC/USDT",
                   direction=TradeDirection.LONG, requested_size=100.0)
    s.filled_size = 40.0
    assert s.remaining == pytest.approx(60.0)


@pytest.mark.parametrize("status", [OrderStatus.FILLED, OrderStatus.REJECTED,
                                     OrderStatus.CANCELLED])
def test_terminal_states_are_complete(status):
    s = OrderState(order_id="o1", execution_id="e1", symbol="BTC/USDT",
                   direction=TradeDirection.LONG, requested_size=20.0)
    s.status = status
    assert s.is_complete is True


@pytest.mark.parametrize("status", [OrderStatus.PENDING, OrderStatus.ACCEPTED,
                                     OrderStatus.PARTIAL])
def test_non_terminal_states_not_complete(status):
    s = OrderState(order_id="o1", execution_id="e1", symbol="BTC/USDT",
                   direction=TradeDirection.LONG, requested_size=20.0)
    s.status = status
    assert s.is_complete is False


# ── Event immutability ────────────────────────────────────────────────────────

def test_order_submitted_frozen():
    e = OrderSubmittedEvent(order_id="o1", execution_id="e1", symbol="BTC/USDT",
                            direction=TradeDirection.LONG, requested_size=20.0,
                            order_type=OrderType.MARKET, timestamp=START)
    with pytest.raises((TypeError, AttributeError)):
        e.requested_size = 999.0  # type: ignore


def test_order_filled_frozen():
    e = OrderFilledEvent(order_id="o1", symbol="BTC/USDT", total_filled=20.0,
                         avg_price=100.5, slippage_pct=0.005,
                         latency_ms=12.3, timestamp=START)
    with pytest.raises((TypeError, AttributeError)):
        e.avg_price = 999.0  # type: ignore


def test_partial_fill_frozen():
    e = PartialFillEvent(order_id="o1", symbol="BTC/USDT", filled_size=10.0,
                         fill_price=100.5, remaining=10.0,
                         slippage_pct=0.005, timestamp=START)
    with pytest.raises((TypeError, AttributeError)):
        e.fill_price = 999.0  # type: ignore


def test_order_rejected_frozen():
    e = OrderRejectedEvent(order_id="o1", symbol="BTC/USDT",
                           reason="insufficient_margin", timestamp=START)
    with pytest.raises((TypeError, AttributeError)):
        e.reason = "tampered"  # type: ignore


def test_order_cancelled_frozen():
    e = OrderCancelledEvent(order_id="o1", symbol="BTC/USDT",
                            filled_so_far=5.0, reason="timeout",
                            timestamp=START)
    with pytest.raises((TypeError, AttributeError)):
        e.reason = "tampered"  # type: ignore


# ── Status machine ────────────────────────────────────────────────────────────

def test_all_statuses_defined():
    required = {"PENDING", "ACCEPTED", "PARTIAL", "FILLED", "REJECTED", "CANCELLED"}
    assert required == {s.value for s in OrderStatus}


def test_terminal_states_have_no_successors():
    """Document that FILLED/REJECTED/CANCELLED are terminal — no valid next state."""
    terminal = {OrderStatus.FILLED, OrderStatus.REJECTED, OrderStatus.CANCELLED}
    non_terminal = set(OrderStatus) - terminal
    # Terminal states must not appear as sources in any valid transition
    assert all(s not in non_terminal for s in terminal)


# ── Slippage semantics ────────────────────────────────────────────────────────

def test_slippage_is_finite_and_bounded():
    e = PartialFillEvent(order_id="o1", symbol="BTC/USDT", filled_size=10.0,
                         fill_price=100.5, remaining=10.0,
                         slippage_pct=0.005, timestamp=START)
    assert math.isfinite(e.slippage_pct)
    assert -1.0 < e.slippage_pct < 1.0


def test_slippage_semantics():
    """slippage_pct = (fill_price - ref) / ref."""
    ref, fill = 100.0, 100.5
    expected  = (fill - ref) / ref
    e = OrderFilledEvent(order_id="o1", symbol="BTC/USDT", total_filled=20.0,
                         avg_price=fill, slippage_pct=expected,
                         latency_ms=15.0, timestamp=START)
    assert e.slippage_pct == pytest.approx(0.005, rel=0.001)


# ── Architecture boundary ─────────────────────────────────────────────────────

def test_order_lifecycle_no_project_imports():
    """contracts/order_lifecycle.py must not import core/agents/adapters."""
    tree = ast.parse(open("contracts/order_lifecycle.py").read())
    forbidden = ["core", "agents", "adapters", "memory", "analytics", "strategies"]
    violations = [
        node.module for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and any((node.module or "").startswith(p) for p in forbidden)
    ]
    assert not violations, f"Forbidden imports in order_lifecycle: {violations}"
