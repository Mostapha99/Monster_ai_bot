from __future__ import annotations
import logging

from contracts.clock import SystemClock
from contracts.enums import EventPriority, TradeDirection
from contracts.models import (
    ExecutableIntent,
    MonsterEvent,
    TradeSignal,
)
from core.event_bus import EventBus
from observability.metrics import Metrics, MetricName

log = logging.getLogger(__name__)

MIN_CONFIDENCE = 0.65


class DecisionEngine:
    """
    Owns: Intent only — not the final trade.
    Receives trade_signal_generated_event → proposes ExecutableIntent.
    Risk Engine transforms intent into ExecutableTrade.
    """

    def __init__(self, event_bus: EventBus, clock: SystemClock, metrics: Metrics | None = None) -> None:
        self._bus = event_bus
        self._clock = clock
        self._metrics = metrics or Metrics()
        self._bus.subscribe("trade_signal_generated_event", self._on_signal)

    async def _on_signal(self, event: MonsterEvent) -> None:
        signal = _signal_from_dict(event.payload["signal"])

        if signal.confidence < MIN_CONFIDENCE:
            log.info(
                "decision_rejected reason=low_confidence confidence=%.2f",
                signal.confidence,
            )
            await self._bus.publish(MonsterEvent(
                type="decision_rejected_event",
                source="decision_engine",
                timestamp=self._clock.now(),
                payload={
                    "reason": "confidence below threshold",
                    "confidence": signal.confidence,
                    "signal_id": str(signal.signal_id),
                },
                trace_id=event.trace_id,
                priority=EventPriority.HIGH,
                memory=True,
            ))
            return

        intent = ExecutableIntent(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            direction=signal.direction,
            proposed_size=signal.confidence,   # Phase 0: price proxy
            confidence=signal.confidence,
            reason=signal.reason,
            timestamp=self._clock.now(),
        )

        self._metrics.increment(MetricName.DECISIONS_APPROVED)
        log.info(
            "decision_approved symbol=%s direction=%s confidence=%.2f",
            intent.symbol, intent.direction.value, intent.confidence,
        )

        await self._bus.publish(MonsterEvent(
            type="executable_intent_event",
            source="decision_engine",
            timestamp=self._clock.now(),
            payload={"intent": _intent_to_dict(intent)},
            trace_id=event.trace_id,
            memory=True,
        ))


def _signal_from_dict(d: dict) -> TradeSignal:
    from uuid import UUID
    from datetime import datetime
    return TradeSignal(
        signal_id=UUID(d["signal_id"]),
        symbol=d["symbol"],
        direction=TradeDirection(d["direction"]),
        confidence=d["confidence"],
        strategy_id=d["strategy_id"],
        timeframe=d["timeframe"],
        reason=d["reason"],
        timestamp=datetime.fromisoformat(d["timestamp"]),
    )


def _intent_to_dict(intent: ExecutableIntent) -> dict:
    return {
        "intent_id":     str(intent.intent_id),
        "signal_id":     str(intent.signal_id),
        "symbol":        intent.symbol,
        "direction":     intent.direction.value,
        "proposed_size": intent.proposed_size,
        "confidence":    intent.confidence,
        "reason":        intent.reason,
        "timestamp":     intent.timestamp.isoformat(),
    }
