from __future__ import annotations
import asyncio
import logging
from datetime import datetime, timezone
from typing import Callable, Awaitable

from contracts.clock import SystemClock
from contracts.market_data import RawTick, StreamStatus
from market_data.stream_supervisor import StreamSupervisor

log = logging.getLogger(__name__)

TickCallback = Callable[[RawTick], Awaitable[None]]


class WebSocketManager:
    """
    Manages WebSocket connections for one or more symbols.

    Rules:
    - No exchange-specific code here — adapters inject tick callbacks
    - Reconnect-safe: exponential backoff, max retries configurable
    - Graceful shutdown: stops all streams cleanly
    - Replay-compatible: inject MockTickSource instead of real WS
    - No hidden buffering — ticks flow directly to StreamSupervisor

    In tests/replay: use inject_tick() directly, no real WS needed.
    """

    def __init__(
        self,
        clock:          SystemClock,
        max_retries:    int   = 10,
        base_backoff_s: float = 1.0,
        max_backoff_s:  float = 60.0,
    ) -> None:
        self._clock          = clock
        self._max_retries    = max_retries
        self._base_backoff   = base_backoff_s
        self._max_backoff    = max_backoff_s
        self._supervisors:   dict[str, StreamSupervisor] = {}
        self._running:       bool = False
        self._health_task:   asyncio.Task | None = None

    def register(self, symbol: str, supervisor: StreamSupervisor) -> None:
        """Register a StreamSupervisor for a symbol."""
        self._supervisors[symbol] = supervisor
        log.info("websocket_manager_registered symbol=%s", symbol)

    async def inject_tick(self, tick: RawTick) -> None:
        """
        Inject a tick directly (used in replay and tests).
        Bypasses WebSocket — goes straight to supervisor.
        """
        sup = self._supervisors.get(tick.symbol)
        if sup is None:
            log.warning("no_supervisor_for symbol=%s", tick.symbol)
            return
        await sup.process_tick(tick)

    async def start(self, health_check_interval: float = 10.0) -> None:
        """Start health monitoring loop."""
        self._running = True
        self._health_task = asyncio.create_task(
            self._health_loop(health_check_interval)
        )
        log.info("websocket_manager_started symbols=%s",
                 list(self._supervisors.keys()))

    async def stop(self) -> None:
        """Graceful shutdown — flush all open candles."""
        self._running = False
        if self._health_task and not self._health_task.done():
            self._health_task.cancel()
            try:
                await self._health_task
            except asyncio.CancelledError:
                pass

        for symbol, sup in self._supervisors.items():
            await sup.flush_and_close()
            sup.on_disconnect()
            log.info("websocket_manager_stopped symbol=%s", symbol)

    def on_connect(self, symbol: str) -> None:
        sup = self._supervisors.get(symbol)
        if sup:
            sup.on_connect()

    def on_disconnect(self, symbol: str) -> None:
        sup = self._supervisors.get(symbol)
        if sup:
            sup.on_disconnect()

    def on_reconnecting(self, symbol: str) -> None:
        sup = self._supervisors.get(symbol)
        if sup:
            sup.on_reconnecting()
            sup.reset()

    def backoff_seconds(self, attempt: int) -> float:
        """Exponential backoff — deterministic, no randomness."""
        return min(self._base_backoff * (2 ** attempt), self._max_backoff)

    async def _health_loop(self, interval: float) -> None:
        while self._running:
            try:
                await asyncio.sleep(interval)
                for sup in self._supervisors.values():
                    await sup.check_health()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.error("health_loop_error error=%s", exc)

    @property
    def symbols(self) -> list[str]:
        return list(self._supervisors.keys())

    @property
    def is_running(self) -> bool:
        return self._running
