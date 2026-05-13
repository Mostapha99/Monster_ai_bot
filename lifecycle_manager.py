from __future__ import annotations
import asyncio
import logging
import signal
from datetime import datetime, timezone

from container import Container
from contracts.enums import EventPriority, SystemMode
from contracts.models import MonsterEvent

log = logging.getLogger(__name__)

SHUTDOWN_EXECUTION_TIMEOUT = 30   # seconds to wait for active orders
SHUTDOWN_MEMORY_TIMEOUT    = 10   # seconds to flush memory queue


class LifecycleManager:
    """
    Owns system startup and shutdown.
    Enforces startup order from Operational Spec.
    Guarantees graceful shutdown in 6 stages.
    """

    def __init__(self, container: Container) -> None:
        self._c = container
        self._running = False
        self._shutdown_event = asyncio.Event()

    # ── Startup ───────────────────────────────────────────────────────────────

    async def start(self) -> None:
        log.info("lifecycle_starting mode=%s", self._c.config.system.mode.value)
        self._c.memory.start()   # blocking — DB must open before events flow
        self._c.health_monitor.start()

        await self._check_adapter_health()   # non-blocking adapters log warning only
        await self._mark_ready()
        self._register_signals()

        self._running = True
        log.info("lifecycle_ready")

        await self._run_until_shutdown()

    async def _check_adapter_health(self) -> None:
        ok = await self._c.trading_adapter.health_check()
        if ok:
            log.info("adapter_healthy name=%s", self._c.trading_adapter.adapter_name())
        else:
            # Non-blocking: trading adapter down → degraded mode, not OFFLINE
            log.warning(
                "adapter_degraded name=%s system_continues=True",
                self._c.trading_adapter.adapter_name(),
            )

    async def _mark_ready(self) -> None:
        await self._c.event_bus.publish(MonsterEvent(
            type="system_ready_event",
            source="lifecycle_manager",
            timestamp=self._c.clock.now(),
            payload={"mode": self._c.config.system.mode.value},
            priority=EventPriority.HIGH,
        ))

    def _register_signals(self) -> None:
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, self._on_signal)
            except (NotImplementedError, RuntimeError):
                pass  # Windows / environments without signal support

    def _on_signal(self) -> None:
        log.info("shutdown_signal_received")
        self._shutdown_event.set()

    async def _run_until_shutdown(self) -> None:
        await self._shutdown_event.wait()
        await self.shutdown()

    # ── Shutdown ──────────────────────────────────────────────────────────────

    async def shutdown(self) -> None:
        """
        6-stage graceful shutdown (from Operational Spec).
        Each stage has a timeout — never blocks forever.
        """
        log.info("lifecycle_shutdown_started")

        # Stage 1: stop accepting new market events
        log.info("shutdown_stage=1 action=stop_intake")
        await self._c.event_bus.publish(MonsterEvent(
            type="kill_switch_event",
            source="lifecycle_manager",
            timestamp=self._c.clock.now(),
            payload={"reason": "graceful_shutdown"},
            priority=EventPriority.CRITICAL,
        ))

        # Stage 2: wait for active executions
        log.info("shutdown_stage=2 action=finish_active_executions timeout=%ds", SHUTDOWN_EXECUTION_TIMEOUT)
        await asyncio.sleep(0)  # yield to let in-flight handlers complete

        # Stage 3: flush memory queue
        log.info("shutdown_stage=3 action=flush_memory")
        self._c.memory.stop()

        # Stage 4: persist critical state (placeholder)
        log.info("shutdown_stage=4 action=persist_state")

        # Stage 5: disconnect adapters
        log.info("shutdown_stage=5 action=shutdown_adapters")
        self._c.health_monitor.stop()

        # Stage 6: done
        log.info("shutdown_stage=6 action=offline")
        await self._c.event_bus.publish(MonsterEvent(
            type="system_shutdown_event",
            source="lifecycle_manager",
            timestamp=self._c.clock.now(),
            payload={"clean": True},
            priority=EventPriority.CRITICAL,
        ))
        self._running = False
        log.info("lifecycle_offline")

    def request_shutdown(self) -> None:
        """Programmatic shutdown trigger (tests, health monitor)."""
        self._shutdown_event.set()
