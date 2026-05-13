from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime

from contracts.clock import ReplayClock
from contracts.enums import SystemMode
from contracts.models import MonsterEvent
from core.event_bus import EventBus
from replay.historical_loader import HistoricalTick

log = logging.getLogger(__name__)


@dataclass
class ReplayResult:
    """Captured outputs of a replay session — for determinism comparison."""
    ticks_processed:    int = 0
    signals_generated:  int = 0
    decisions_approved: int = 0
    risk_approved:      int = 0
    orders_placed:      int = 0
    events_published:   list[str] = field(default_factory=list)  # event types in order

    def to_dict(self) -> dict:
        return {
            "ticks_processed":    self.ticks_processed,
            "signals_generated":  self.signals_generated,
            "decisions_approved": self.decisions_approved,
            "risk_approved":      self.risk_approved,
            "orders_placed":      self.orders_placed,
            "event_sequence":     self.events_published,
        }

    def matches(self, other: "ReplayResult") -> bool:
        """Determinism check — two replays of same input must match."""
        return self.to_dict() == other.to_dict()


class ReplaySession:
    """
    Replays historical ticks through the full pipeline deterministically.

    Rules:
    - ReplayClock controls all time — no wall-clock
    - Execution is DISABLED (mode constraints enforce max_retries=0)
    - Same input → same ReplayResult every run
    - No randomness, no network, no side effects
    """

    def __init__(
        self,
        event_bus: EventBus,
        clock: ReplayClock,
        tick_delay_ms: int = 0,   # 0 = as fast as possible
    ) -> None:
        if not isinstance(clock, ReplayClock):
            raise TypeError("ReplaySession requires ReplayClock — not LiveClock")
        self._bus          = event_bus
        self._clock        = clock
        self._tick_delay   = tick_delay_ms / 1000.0
        self._result       = ReplayResult()
        self._subscribe_tracking()

    def _subscribe_tracking(self) -> None:
        """Track pipeline outputs for determinism verification."""
        async def on_event(event: MonsterEvent) -> None:
            t = event.type
            self._result.events_published.append(t)
            if t == "trade_signal_generated_event":
                self._result.signals_generated += 1
            elif t == "executable_intent_event":
                self._result.decisions_approved += 1
            elif t == "executable_trade_event":
                self._result.risk_approved += 1
            elif t == "execution_order_placed_event":
                self._result.orders_placed += 1

        self._bus.subscribe_all(on_event)

    async def run(self, ticks: list[HistoricalTick]) -> ReplayResult:
        """
        Feed all ticks through the pipeline sequentially.
        Clock advances to each tick's timestamp before publishing.
        """
        log.info("replay_session_started ticks=%d", len(ticks))

        for tick in ticks:
            self._clock.advance_to(tick.timestamp)

            await self._bus.publish(MonsterEvent(
                type="market_tick_received_event",
                source="replay_session",
                timestamp=self._clock.now(),
                payload=tick.to_event_payload(),
            ))
            self._result.ticks_processed += 1

            if self._tick_delay > 0:
                await asyncio.sleep(self._tick_delay)

        # Let async handlers finish
        await asyncio.sleep(0.05)

        log.info(
            "replay_session_complete ticks=%d signals=%d orders=%d",
            self._result.ticks_processed,
            self._result.signals_generated,
            self._result.orders_placed,
        )
        return self._result
