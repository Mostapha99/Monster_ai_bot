from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from contracts.clock import SystemClock
from contracts.enums import EventPriority, HealthStatus
from contracts.models import MonsterEvent
from core.event_bus import EventBus
from observability.metrics import Metrics, MetricName

log = logging.getLogger(__name__)


@runtime_checkable
class Checkable(Protocol):
    """Any module that wants to report its own health implements this."""
    def health_check(self) -> HealthStatus: ...
    def module_name(self) -> str: ...


@dataclass
class ModuleHealth:
    name:       str
    status:     HealthStatus = HealthStatus.HEALTHY
    last_error: str | None   = None


# Modules whose failure = system CRITICAL (blocking dependencies)
BLOCKING_MODULES = {
    "event_bus",
    "risk_engine",
    "execution_engine",
    "memory_system",
}


class HealthMonitor:
    """
    Periodic health checker — owns SystemHealth state.
    No module sets its own health — HealthMonitor decides.

    HEALTHY   → everything normal
    DEGRADED  → non-blocking module down, system continues
    CRITICAL  → blocking module failure or loss threshold → SAFE_MODE trigger
    OFFLINE   → system stopped
    """

    def __init__(
        self,
        event_bus: EventBus,
        clock: SystemClock,
        metrics: Metrics,
        check_interval_sec: int = 30,
    ) -> None:
        self._bus              = event_bus
        self._clock            = clock
        self._metrics          = metrics
        self._interval         = check_interval_sec
        self._module_health:   dict[str, ModuleHealth] = {}
        self._system_status:   HealthStatus = HealthStatus.HEALTHY
        self._checkable_modules: list[Checkable] = []
        self._task: asyncio.Task | None = None

        # Listen for critical events that affect health
        self._bus.subscribe("execution_order_failed_event", self._on_execution_failed)
        self._bus.subscribe("risk_alert_event",             self._on_risk_alert)
        self._bus.subscribe("system_shutdown_event",        self._on_shutdown)

        self._consecutive_execution_failures = 0

    def register(self, module: Checkable) -> None:
        """Register a module for periodic health checks."""
        self._checkable_modules.append(module)
        self._module_health[module.module_name()] = ModuleHealth(name=module.module_name())

    def start(self) -> None:
        """Start the background health check loop."""
        self._task = asyncio.create_task(self._check_loop())
        log.info("health_monitor_started interval_sec=%d", self._interval)

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._system_status = HealthStatus.OFFLINE
        log.info("health_monitor_stopped")

    @property
    def status(self) -> HealthStatus:
        return self._system_status

    def module_status(self, name: str) -> HealthStatus:
        mh = self._module_health.get(name)
        return mh.status if mh else HealthStatus.OFFLINE

    # ── Internal ──────────────────────────────────────────────────────────────

    async def _check_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._interval)
                await self._run_checks()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.error("health_check_loop_error error=%s", exc)

    async def _run_checks(self) -> None:
        self._metrics.increment(MetricName.HEALTH_CHECKS_TOTAL)
        previous = self._system_status

        for module in self._checkable_modules:
            name = module.module_name()
            try:
                status = module.health_check()
                self._module_health[name] = ModuleHealth(name=name, status=status)
            except Exception as exc:
                self._module_health[name] = ModuleHealth(
                    name=name,
                    status=HealthStatus.OFFLINE,
                    last_error=str(exc),
                )

        self._system_status = self._compute_system_status()

        if self._system_status != previous:
            await self._on_status_changed(previous, self._system_status)

    def _compute_system_status(self) -> HealthStatus:
        statuses = self._module_health

        # Any blocking module offline/critical → system CRITICAL
        for name in BLOCKING_MODULES:
            mh = statuses.get(name)
            if mh and mh.status in (HealthStatus.OFFLINE, HealthStatus.CRITICAL):
                self._metrics.increment(MetricName.HEALTH_CRITICAL_TOTAL)
                return HealthStatus.CRITICAL

        # Any module degraded → system DEGRADED
        if any(mh.status == HealthStatus.DEGRADED for mh in statuses.values()):
            self._metrics.increment(MetricName.HEALTH_DEGRADED_TOTAL)
            return HealthStatus.DEGRADED

        return HealthStatus.HEALTHY

    async def _on_status_changed(
        self, previous: HealthStatus, current: HealthStatus
    ) -> None:
        log.warning(
            "health_status_changed previous=%s current=%s",
            previous.value, current.value,
        )

        priority = (
            EventPriority.CRITICAL
            if current in (HealthStatus.CRITICAL, HealthStatus.OFFLINE)
            else EventPriority.HIGH
        )

        await self._bus.publish(MonsterEvent(
            type="health_status_changed_event",
            source="health_monitor",
            timestamp=self._clock.now(),
            payload={
                "previous": previous.value,
                "current":  current.value,
                "modules":  {
                    name: mh.status.value
                    for name, mh in self._module_health.items()
                },
            },
            priority=priority,
            memory=True,
        ))

        # CRITICAL → trigger SAFE_MODE
        if current == HealthStatus.CRITICAL:
            await self._bus.publish(MonsterEvent(
                type="kill_switch_event",
                source="health_monitor",
                timestamp=self._clock.now(),
                payload={"reason": "health_critical"},
                priority=EventPriority.CRITICAL,
            ))

    async def _on_execution_failed(self, event: MonsterEvent) -> None:
        self._consecutive_execution_failures += 1
        if self._consecutive_execution_failures >= 3:
            log.error("health_execution_failures_threshold_reached count=3")
            await self._force_status(HealthStatus.CRITICAL, "execution_failures_threshold")

    async def _on_risk_alert(self, event: MonsterEvent) -> None:
        await self._force_status(HealthStatus.CRITICAL, "risk_alert")

    async def _on_shutdown(self, event: MonsterEvent) -> None:
        self.stop()

    async def _force_status(self, status: HealthStatus, reason: str) -> None:
        previous = self._system_status
        if status == previous:
            return
        self._system_status = status
        log.warning("health_forced_status status=%s reason=%s", status.value, reason)
        await self._on_status_changed(previous, status)

    # Reset consecutive failures on successful execution
    def on_execution_success(self) -> None:
        self._consecutive_execution_failures = 0
