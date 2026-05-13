"""
Integration Test — Bootstrap & Lifecycle (pytest compatible)
"""
import sys
import os
import asyncio

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

from config.schema import MonsterConfig, SystemConfig
from contracts.enums import SystemMode
from contracts.models import MonsterEvent
from container import Container
from lifecycle_manager import LifecycleManager
from adapters.paper_trading_adapter import PaperTradingAdapter


@pytest.fixture
def paper_config():
    return MonsterConfig(system=SystemConfig(mode=SystemMode.PAPER))


@pytest.fixture
def container(paper_config):
    return Container(config=paper_config)


@pytest.mark.asyncio
async def test_container_builds(container):
    assert container.event_bus is not None
    assert container.risk_engine is not None
    assert container.decision_engine is not None
    assert container.execution_engine is not None
    assert container.trading_agent is not None
    assert container.trading_adapter is not None
    assert container.idempotency is not None


@pytest.mark.asyncio
async def test_system_ready_event_published(container):
    lifecycle = LifecycleManager(container=container)
    received = []

    async def capture(event: MonsterEvent):
        received.append(event)
    container.event_bus.subscribe("system_ready_event", capture)

    lifecycle.request_shutdown()
    await lifecycle.start()

    assert any(e.type == "system_ready_event" for e in received)


@pytest.mark.asyncio
async def test_full_lifecycle_events(container):
    lifecycle = LifecycleManager(container=container)
    received = []

    async def capture(event: MonsterEvent):
        received.append(event)
    container.event_bus.subscribe_all(capture)

    lifecycle.request_shutdown()
    await lifecycle.start()

    event_types = [e.type for e in received]
    assert "system_ready_event" in event_types
    assert "kill_switch_event" in event_types
    assert "system_shutdown_event" in event_types


@pytest.mark.asyncio
async def test_adapter_health_check(container):
    healthy = await container.trading_adapter.health_check()
    assert healthy is True


@pytest.mark.asyncio
async def test_paper_mode_uses_paper_adapter(container):
    assert isinstance(container.trading_adapter, PaperTradingAdapter)


@pytest.mark.asyncio
async def test_shutdown_does_not_hang(container):
    lifecycle = LifecycleManager(container=container)
    lifecycle.request_shutdown()
    await asyncio.wait_for(lifecycle.start(), timeout=5.0)
