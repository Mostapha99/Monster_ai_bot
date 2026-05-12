from __future__ import annotations
import logging
from collections import deque

from contracts.clock import SystemClock
from contracts.enums import TradeDirection
from contracts.models import MarketTick, MonsterEvent, TradeSignal
from core.event_bus import EventBus

log = logging.getLogger(__name__)

STRATEGY_ID      = "ema_cross_v1"
TIMEFRAME        = "1m"
EMA_WINDOW       = 5         # simple moving average window (Phase 0)
MIN_CONFIDENCE   = 0.65      # agent self-filter before publishing


class TradingAgent:
    """
    Phase 0: single strategy — price vs moving average.
    Stateless between ticks. No direct DB. No direct Risk access.
    Communicates only via Event Bus.
    """

    def __init__(self, event_bus: EventBus, clock: SystemClock) -> None:
        self._bus   = event_bus
        self._clock = clock
        self._prices: deque[float] = deque(maxlen=EMA_WINDOW)

        self._bus.subscribe("market_tick_received_event", self._on_tick)

    async def _on_tick(self, event: MonsterEvent) -> None:
        tick = MarketTick(
            symbol=event.payload["symbol"],
            price=event.payload["price"],
            volume=event.payload["volume"],
            timestamp=self._clock.now(),
        )

        self._prices.append(tick.price)

        if len(self._prices) < EMA_WINDOW:
            log.debug("warming_up prices_collected=%d", len(self._prices))
            return

        signal = self._analyze(tick)
        if signal is None:
            return

        if signal.confidence < MIN_CONFIDENCE:
            log.debug(
                "signal_filtered confidence=%.2f symbol=%s",
                signal.confidence, signal.symbol,
            )
            return

        log.info(
            "signal_generated symbol=%s direction=%s confidence=%.2f reason=%s",
            signal.symbol, signal.direction.value, signal.confidence, signal.reason,
        )

        await self._bus.publish(MonsterEvent(
            type="trade_signal_generated_event",
            source="trading_agent",
            timestamp=self._clock.now(),
            payload={"signal": _signal_to_dict(signal)},
            trace_id=event.trace_id,
            memory=True,
        ))

    def _analyze(self, tick: MarketTick) -> TradeSignal | None:
        """
        Strategy: price vs simple moving average.
        Phase 0 — deterministic, no LLM, no ML.
        """
        avg = sum(self._prices) / len(self._prices)
        deviation = (tick.price - avg) / avg

        if deviation > 0.002:      # price 0.2% above avg → LONG
            direction  = TradeDirection.LONG
            confidence = min(0.65 + deviation * 10, 0.95)
            reason     = f"price {deviation:.3%} above MA{EMA_WINDOW}"
        elif deviation < -0.002:   # price 0.2% below avg → SHORT
            direction  = TradeDirection.SHORT
            confidence = min(0.65 + abs(deviation) * 10, 0.95)
            reason     = f"price {abs(deviation):.3%} below MA{EMA_WINDOW}"
        else:
            return None            # no signal — market too flat

        return TradeSignal(
            symbol=tick.symbol,
            direction=direction,
            confidence=round(confidence, 4),
            strategy_id=STRATEGY_ID,
            timeframe=TIMEFRAME,
            reason=reason,
            timestamp=self._clock.now(),
        )


def _signal_to_dict(signal: TradeSignal) -> dict:
    return {
        "signal_id":   str(signal.signal_id),
        "symbol":      signal.symbol,
        "direction":   signal.direction.value,
        "confidence":  signal.confidence,
        "strategy_id": signal.strategy_id,
        "timeframe":   signal.timeframe,
        "reason":      signal.reason,
        "timestamp":   signal.timestamp.isoformat(),
    }
