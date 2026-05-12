"""
Integration Test — Bootstrap & Lifecycle
==========================================
Definition of Done:
  ✅ Container builds without error
  ✅ All modules wired correctly
  ✅ system_ready_event published on startup
  ✅ system_shutdown_event published on shutdown
  ✅ Adapter health check runs
  ✅ Shutdown completes cleanly (no hang)
"""
import sys
import os
import asyncio
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from config.schema import MonsterConfig, SystemConfig
from contracts.clock import ReplayClock
from contracts.enums import SystemMode
from contracts.models import MonsterEvent
from container import Container
from lifecycle_manager import LifecycleManager


def make_paper_config() -> MonsterConfig:
    return MonsterConfig(system=SystemConfig(mode=SystemMode.PAPER))


async def test_container_builds():
    """Container wires all modules without error."""
    config = make_paper_config()
    container = Container(config=config)

    assert container.event_bus is not None
    assert container.risk_engine is not None
    assert container.decision_engine is not None
    assert container.execution_engine is not None
    assert container.trading_agent is not None
    assert container.trading_adapter is not None
    assert container.idempotency is not None
    print("  ✓ container builds and wires all modules")


async def test_system_ready_event_published():
    """system_ready_event is published during startup."""
    config = make_paper_config()
    container = Container(config=config)
    lifecycle = LifecycleManager(container=container)

    received = []
    container.event_bus.subscribe("system_ready_event", lambda e: received.append(e) or asyncio.sleep(0))

    # Trigger shutdown immediately after start
    lifecycle.request_shutdown()
    await lifecycle.start()

    assert any(e.type == "system_ready_event" for e in received), \
        "system_ready_event not published"
    print("  ✓ system_ready_event published on startup")


async def test_shutdown_event_published():
    """system_shutdown_event is published during graceful shutdown."""
    config = make_paper_config()
    container = Container(config=config)
    lifecycle = LifecycleManager(container=container)

    received = []

    async def capture(event: MonsterEvent):
        received.append(event)

    container.event_bus.subscribe_all(capture)

    lifecycle.request_shutdown()
    await lifecycle.start()

    event_types = [e.type for e in received]
    assert "system_ready_event" in event_types, "system_ready_event missing"
    assert "kill_switch_event" in event_types, "kill_switch_event missing"
    assert "system_shutdown_event" in event_types, "system_shutdown_event missing"
    print("  ✓ full lifecycle events: ready → kill_switch → shutdown")


async def test_adapter_health_check():
    """Adapter health check runs during startup (paper adapter always healthy)."""
    config = make_paper_config()
    container = Container(config=config)

    healthy = await container.trading_adapter.health_check()
    assert healthy is True
    print("  ✓ PaperTradingAdapter health_check returns True")


async def test_paper_mode_uses_paper_adapter():
    """PAPER mode wires PaperTradingAdapter."""
    from adapters.paper_trading_adapter import PaperTradingAdapter
    config = make_paper_config()
    container = Container(config=config)
    assert isinstance(container.trading_adapter, PaperTradingAdapter)
    print("  ✓ PAPER mode uses PaperTradingAdapter")


async def test_shutdown_does_not_hang():
    """Shutdown completes within 5 seconds."""
    config = make_paper_config()
    container = Container(config=config)
    lifecycle = LifecycleManager(container=container)

    lifecycle.request_shutdown()

    try:
        await asyncio.wait_for(lifecycle.start(), timeout=5.0)
        print("  ✓ shutdown completes without hanging")
    except asyncio.TimeoutError:
        raise AssertionError("Lifecycle shutdown hung — did not complete in 5s")


async def run_all():
    print("\n" + "="*60)
    print("  Bootstrap & Lifecycle — Integration Test")
    print("="*60)

    tests = [
        test_container_builds,
        test_system_ready_event_published,
        test_shutdown_event_published,
        test_adapter_health_check,
        test_paper_mode_uses_paper_adapter,
        test_shutdown_does_not_hang,
    ]

    passed = 0
    failed = 0
    for test in tests:
        try:
            await test()
            passed += 1
        except Exception as exc:
            print(f"  ❌ FAILED {test.__name__}: {exc}")
            import traceback; traceback.print_exc()
            failed += 1

    print(f"\n  Results: {passed} passed, {failed} failed")
    if failed == 0:
        print("  ✅ Bootstrap & Lifecycle — Definition of Done: COMPLETE")
    else:
        print("  ❌ Bootstrap — NOT complete")
    print("="*60 + "\n")
    return failed == 0


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.WARNING)  # quiet during tests
    success = asyncio.run(run_all())
    sys.exit(0 if success else 1)
