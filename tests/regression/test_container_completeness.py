"""
Regression Test — Container Completeness
=========================================
Bug: container.py ناقص self.metrics و self.health_monitor بعد كل refactor.
Prevention: هاد test يفشل فوراً إذا أي attribute ناقص.

Rule: أي module يُضاف للـ Container لازم يُضاف هنا.
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from config.schema import MonsterConfig
from container import Container

# كل attribute مطلوب في Container — أي نقصان = regression
REQUIRED_ATTRIBUTES = [
    "clock",
    "event_bus",
    "metrics",           # bug: كان ناقص
    "memory",
    "idempotency",
    "portfolio",
    "trading_adapter",
    "risk_engine",
    "decision_engine",
    "execution_engine",
    "trading_agent",
    "health_monitor",    # bug: كان ناقص
]


@pytest.fixture
def container():
    return Container(MonsterConfig())


def test_all_required_attributes_present(container):
    """Every required module must be wired in Container."""
    missing = [
        attr for attr in REQUIRED_ATTRIBUTES
        if not hasattr(container, attr) or getattr(container, attr) is None
    ]
    assert not missing, f"Container missing attributes: {missing}"


def test_metrics_is_shared_instance(container):
    """All modules must share the SAME Metrics instance — not create their own."""
    from observability.metrics import Metrics
    assert isinstance(container.metrics, Metrics)
    # risk_engine, decision_engine, execution_engine must share container.metrics
    assert container.risk_engine._metrics is container.metrics, \
        "RiskEngine has its own Metrics — should use container.metrics"
    assert container.decision_engine._metrics is container.metrics, \
        "DecisionEngine has its own Metrics — should use container.metrics"
    assert container.execution_engine._metrics is container.metrics, \
        "ExecutionEngine has its own Metrics — should use container.metrics"


def test_portfolio_is_shared_instance(container):
    """RiskEngine must use the Container's PortfolioState — not its own."""
    assert container.risk_engine._portfolio is container.portfolio, \
        "RiskEngine created its own PortfolioState — breaks single source of truth"


def test_event_bus_is_shared_instance(container):
    """All modules must share the same EventBus."""
    bus = container.event_bus
    assert container.risk_engine._bus      is bus
    assert container.decision_engine._bus  is bus
    assert container.execution_engine._bus is bus
    assert container.trading_agent._bus    is bus
    assert container.health_monitor._bus   is bus
    assert container.memory._bus           is bus


def test_clock_is_shared_instance(container):
    """All modules must share the same SystemClock."""
    clock = container.clock
    assert container.risk_engine._clock      is clock
    assert container.decision_engine._clock  is clock
    assert container.execution_engine._clock is clock
    assert container.trading_agent._clock    is clock
    assert container.health_monitor._clock   is clock


def test_health_monitor_wired_to_correct_modules(container):
    """HealthMonitor must exist and be connected to EventBus."""
    from core.health_monitor import HealthMonitor
    assert isinstance(container.health_monitor, HealthMonitor)
    assert container.health_monitor._bus is container.event_bus
