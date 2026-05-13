from __future__ import annotations
import asyncio
import logging
from collections import defaultdict
from typing import Callable, Awaitable

from contracts.models import MonsterEvent
from contracts.enums import EventPriority

log = logging.getLogger(__name__)

Handler = Callable[[MonsterEvent], Awaitable[None]]


class EventBus:
    """
    Async in-memory pub/sub.
    Phase 0: no persistence, no DLQ.
    All events are JSON-serializable by contract (future replay-safe).

    Evolution path: AsyncIO → Redis Streams → NATS
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, list[Handler]] = defaultdict(list)
        self._wildcard: list[Handler] = []
        self._seen_ids: set = set()   # defense layer 1: drop duplicate event.id

    def subscribe(self, event_type: str, handler: Handler) -> None:
        """Subscribe to a specific event type."""
        self._subscribers[event_type].append(handler)
        log.debug("subscribed handler=%s to event=%s", handler.__qualname__, event_type)

    def subscribe_all(self, handler: Handler) -> None:
        """Subscribe to every event (monitoring, logging)."""
        self._wildcard.append(handler)

    async def publish(self, event: MonsterEvent) -> None:
        """
        Publish event to all subscribers.
        Defense layer 1: duplicate event.id → drop silently.
        CRITICAL priority events are awaited immediately.
        Failures in one handler never crash others.
        """
        if event.id in self._seen_ids:
            log.debug("duplicate_event_dropped event_id=%s type=%s", event.id, event.type)
            return
        self._seen_ids.add(event.id)
        handlers = self._subscribers.get(event.type, []) + self._wildcard

        if not handlers:
            log.debug("no subscribers for event=%s", event.type)
            return

        if event.priority == EventPriority.CRITICAL:
            # CRITICAL: await each handler — nothing skips this
            for handler in handlers:
                await self._safe_call(handler, event)
        else:
            # NORMAL / HIGH: fire concurrently
            await asyncio.gather(
                *[self._safe_call(h, event) for h in handlers],
                return_exceptions=True,
            )

    async def _safe_call(self, handler: Handler, event: MonsterEvent) -> None:
        try:
            await handler(event)
        except Exception as exc:
            # Handler crash never propagates — log and continue
            log.error(
                "handler_error handler=%s event=%s error=%s",
                handler.__qualname__,
                event.type,
                exc,
            )
