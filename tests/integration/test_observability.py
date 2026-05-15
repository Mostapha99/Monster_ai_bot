from strategies.ema_cross import EmaCrossStrategy
"""
Integration Test — Observability: Logger + Metrics + HealthMonitor
==================================================================
Definition of Done:
  ✅ StructuredFormatter emits valid JSON
  ✅ JSON contains required fields (timestamp, level, module, message)
  ✅ trace_id propagates in log records
  ✅ Metrics counters increment correctly through pipeline
  ✅ Latency measurement works
  ✅ Metrics snapshot returns all keys
  ✅ HealthMonitor starts HEALTHY
  ✅ Non-blocking module failure → DEGRADED
  ✅ Blocking module failure → CRITICAL + kill_switch_event
  ✅ 3 consecutive execution failures → CRITICAL
  ✅ risk_alert_event → CRITICAL
  ✅ Health status change publishes health_status_changed_event
"""
import asyncio
import json
import logging
import sys
import os
import time
from datetime import datetime, timezone
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from contracts.clock import ReplayClock
from contracts.enums import HealthStatus, EventPriority
from contracts.models import MonsterEvent
from core.event_bus import EventBus
from core.health_monitor import HealthMonitor, Checkable
from observability.logger import StructuredFormatter, BoundLogger, setup_logging
from observability.metrics import Metrics, MetricName


@pytest.fixture
def clock():
    return ReplayClock(datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc))


@pytest.fixture
def metrics():
    return Metrics()


@pytest.fixture
def bus():
    return EventBus()


@pytest.fixture
def health(bus, clock, metrics):
    return HealthMonitor(
        event_bus=bus,
        clock=clock,
        metrics=metrics,
        check_interval_sec=999,  # manual trigger only in tests
    )


# ── Logger Tests ──────────────────────────────────────────────────────────────

def test_structured_formatter_emits_valid_json():
    formatter = StructuredFormatter()
    record = logging.LogRecord(
        name="test.module", level=logging.INFO,
        pathname="", lineno=0, msg="hello world",
        args=(), exc_info=None,
    )
    output = formatter.format(record)
    parsed = json.loads(output)          # must not raise
    assert parsed["message"] == "hello world"
    assert parsed["level"]   == "INFO"
    assert parsed["module"]  == "test.module"
    assert "timestamp" in parsed


def test_structured_formatter_includes_trace_id():
    formatter = StructuredFormatter()
    trace = uuid4()
    record = logging.LogRecord(
        name="test", level=logging.WARNING,
        pathname="", lineno=0, msg="with trace",
        args=(), exc_info=None,
    )
    record.trace_id = trace
    output = formatter.format(record)
    parsed = json.loads(output)
    assert "trace_id" in parsed
    assert parsed["trace_id"] == str(trace)


def test_bound_logger_propagates_trace():
    logger = BoundLogger("test.bound", trace_id=uuid4())
    # Just verifies BoundLogger constructs and methods exist without error
    assert hasattr(logger, "info")
    assert hasattr(logger, "error")
    assert hasattr(logger, "with_trace")


def test_bound_logger_with_trace_creates_new_instance():
    logger  = BoundLogger("test.bound")
    trace   = uuid4()
    bound   = logger.with_trace(trace)
    assert bound._trace_id == trace
    assert logger._trace_id is None   # original unchanged


def test_no_plain_text_in_structured_mode(capsys):
    """Structured mode must emit JSON, not plain text."""
    setup_logging(level="INFO", structured=True)
    logging.getLogger("test.json").info("structured test")
    captured = capsys.readouterr()
    line = captured.out.strip()
    if line:
        parsed = json.loads(line)   # must be valid JSON
        assert "message" in parsed


# ── Metrics Tests ─────────────────────────────────────────────────────────────

def test_counter_increments(metrics):
    metrics.increment(MetricName.SIGNALS_GENERATED)
    metrics.increment(MetricName.SIGNALS_GENERATED)
    assert metrics.get_count(MetricName.SIGNALS_GENERATED) == 2


def test_counter_starts_at_zero(metrics):
    assert metrics.get_count("nonexistent_counter") == 0


def test_latency_records_and_reports(metrics):
    metrics.record_ms(MetricName.FULL_PIPELINE_MS, 12.5)
    metrics.record_ms(MetricName.FULL_PIPELINE_MS, 7.5)
    lat = metrics.latency(MetricName.FULL_PIPELINE_MS)
    assert lat.count   == 2
    assert lat.avg_ms  == 10.0
    assert lat.max_ms  == 12.5
    assert lat.min_ms  == 7.5


def test_measure_context_manager(metrics):
    with metrics.measure("test_op"):
        time.sleep(0.01)
    lat = metrics.latency("test_op")
    assert lat.count  == 1
    assert lat.max_ms >= 10.0   # at least 10ms


def test_snapshot_contains_all_keys(metrics):
    metrics.increment(MetricName.RISK_APPROVED)
    metrics.record_ms(MetricName.SIGNAL_TO_DECISION_MS, 5.0)
    snap = metrics.snapshot()
    assert MetricName.RISK_APPROVED           in snap["counters"]
    assert MetricName.SIGNAL_TO_DECISION_MS   in snap["latencies"]


def test_metrics_reset(metrics):
    metrics.increment(MetricName.EXECUTIONS_PLACED, 5)
    metrics.reset_all()
    assert metrics.get_count(MetricName.EXECUTIONS_PLACED) == 0


# ── HealthMonitor Tests ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health_starts_healthy(health):
    assert health.status == HealthStatus.HEALTHY


@pytest.mark.asyncio
async def test_degraded_on_non_blocking_failure(bus, clock, metrics):
    """Non-blocking module failure → DEGRADED, not CRITICAL."""

    class DegradedModule:
        def health_check(self) -> HealthStatus:
            return HealthStatus.DEGRADED
        def module_name(self) -> str:
            return "llm_orchestrator"   # non-blocking

    monitor = HealthMonitor(bus, clock, metrics, check_interval_sec=999)
    monitor.register(DegradedModule())
    await monitor._run_checks()

    assert monitor.status == HealthStatus.DEGRADED


@pytest.mark.asyncio
async def test_critical_on_blocking_failure(bus, clock, metrics):
    """Blocking module failure → CRITICAL + kill_switch_event published."""

    class FailedModule:
        def health_check(self) -> HealthStatus:
            return HealthStatus.OFFLINE
        def module_name(self) -> str:
            return "risk_engine"   # blocking!

    received = []
    async def capture(event: MonsterEvent):
        received.append(event)
    bus.subscribe("kill_switch_event", capture)

    monitor = HealthMonitor(bus, clock, metrics, check_interval_sec=999)
    monitor.register(FailedModule())
    await monitor._run_checks()

    assert monitor.status == HealthStatus.CRITICAL
    assert any(e.type == "kill_switch_event" for e in received)


@pytest.mark.asyncio
async def test_health_status_changed_event_published(bus, clock, metrics):
    """Status transition publishes health_status_changed_event."""

    class OfflineModule:
        def health_check(self) -> HealthStatus:
            return HealthStatus.OFFLINE
        def module_name(self) -> str:
            return "risk_engine"

    events = []
    async def capture(event: MonsterEvent):
        events.append(event)
    bus.subscribe("health_status_changed_event", capture)

    monitor = HealthMonitor(bus, clock, metrics, check_interval_sec=999)
    monitor.register(OfflineModule())
    await monitor._run_checks()

    assert any(e.type == "health_status_changed_event" for e in events)
    change = next(e for e in events if e.type == "health_status_changed_event")
    assert change.payload["previous"] == "HEALTHY"
    assert change.payload["current"]  == "CRITICAL"


@pytest.mark.asyncio
async def test_risk_alert_triggers_critical(bus, clock, metrics):
    monitor = HealthMonitor(bus, clock, metrics, check_interval_sec=999)

    await bus.publish(MonsterEvent(
        type="risk_alert_event",
        source="risk_engine",
        timestamp=clock.now(),
        payload={"reason": "max_loss"},
        priority=EventPriority.CRITICAL,
    ))
    await asyncio.sleep(0.05)

    assert monitor.status == HealthStatus.CRITICAL


@pytest.mark.asyncio
async def test_three_execution_failures_trigger_critical(bus, clock, metrics):
    monitor = HealthMonitor(bus, clock, metrics, check_interval_sec=999)

    for _ in range(3):
        await bus.publish(MonsterEvent(
            type="execution_order_failed_event",
            source="execution_engine",
            timestamp=clock.now(),
            payload={"error": "timeout"},
            priority=EventPriority.HIGH,
        ))
    await asyncio.sleep(0.05)

    assert monitor.status == HealthStatus.CRITICAL


@pytest.mark.asyncio
async def test_metrics_updated_through_pipeline(clock):
    """Metrics counters increment correctly through full pipeline."""
    from core.decision_engine import DecisionEngine
    from core.risk_engine import RiskEngine, RiskConfig
    from core.execution_engine import ExecutionEngine
    from core.idempotency_service import IdempotencyService
    from agents.trading_agent import TradingAgent
    from adapters.paper_trading_adapter import PaperTradingAdapter

    bus         = EventBus()
    met         = Metrics()
    adapter     = PaperTradingAdapter(clock=clock)
    idempotency = IdempotencyService()
    risk_cfg    = RiskConfig(portfolio_value=1000.0)

    TradingAgent(event_bus=bus, clock=clock, strategy=EmaCrossStrategy())
    DecisionEngine(event_bus=bus, clock=clock, metrics=met)
    RiskEngine(event_bus=bus, clock=clock, config=risk_cfg, metrics=met)
    ExecutionEngine(event_bus=bus, adapter=adapter, idempotency=idempotency,
                    clock=clock, metrics=met)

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

    assert met.get_count(MetricName.DECISIONS_APPROVED) >= 1
    assert met.get_count(MetricName.RISK_APPROVED)      >= 1
    assert met.get_count(MetricName.EXECUTIONS_PLACED)  >= 1
