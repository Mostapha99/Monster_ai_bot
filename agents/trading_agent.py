from __future__ import annotations
import logging

from contracts.clock import SystemClock
from contracts.models import MonsterEvent
from core.event_bus import EventBus
from strategies.base_strategy import BaseStrategy, StrategySignal

log = logging.getLogger(__name__)


class TradingAgent:
    """
    Stateless event handler — owns lifecycle only.
    Strategy logic lives in BaseStrategy implementations.
    Agent never knows which strategy it runs.

    Rules:
    - Receives market_tick_received_event
    - Delegates analysis to strategy
    - Publishes trade_signal_generated_event if signal exists
    - No direct DB access, no direct module calls
    """

    def __init__(
        self,
        event_bus: EventBus,
        clock:     SystemClock,
        strategy:  BaseStrategy,
    ) -> None:
        self._bus      = event_bus
        self._clock    = clock
        self._strategy = strategy

        self._bus.subscribe("market_tick_received_event", self._on_tick)

    async def _on_tick(self, event: MonsterEvent) -> None:
        p = event.payload

        signal = self._strategy.analyze(
            symbol=p["symbol"],
            price=float(p["price"]),
            volume=float(p["volume"]),
            timestamp=self._clock.now(),
        )

        if signal is None:
            return

        log.info(
            "signal_generated symbol=%s direction=%s confidence=%.2f reason=%s",
            p["symbol"], signal.direction.value, signal.confidence, signal.reason,
        )

        await self._bus.publish(MonsterEvent(
            type="trade_signal_generated_event",
            source="trading_agent",
            timestamp=self._clock.now(),
            payload={"signal": _signal_to_dict(signal, symbol=p["symbol"])},
            trace_id=event.trace_id,
            memory=True,
        ))


def _signal_to_dict(signal: StrategySignal, symbol: str) -> dict:
    from uuid import uuid4
    return {
        "signal_id":   str(uuid4()),
        "symbol":      symbol,
        "direction":   signal.direction.value,
        "confidence":  signal.confidence,
        "strategy_id": signal.strategy_id,
        "timeframe":   signal.timeframe,
        "reason":      signal.reason,
        "timestamp":   signal.timestamp.isoformat(),
    }
