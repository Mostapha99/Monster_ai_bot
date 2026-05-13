from __future__ import annotations
import logging
from dataclasses import dataclass
from datetime import datetime

from contracts.clock import SystemClock
from contracts.enums import EventPriority, TradeDirection
from contracts.errors import RiskViolationError
from contracts.models import (
    ExecutableIntent,
    ExecutableTrade,
    MonsterEvent,
)
from core.event_bus import EventBus
from observability.metrics import Metrics, MetricName

log = logging.getLogger(__name__)


@dataclass
class RiskConfig:
    max_position_pct: float = 0.02    # 2% of portfolio
    max_daily_loss_pct: float = 0.05  # 5%
    max_open_trades: int = 3
    min_confidence: float = 0.65
    portfolio_value: float = 1000.0   # PAPER mode starting value


class RiskEngine:
    """
    Deterministic. Rule-based. Strict. No AI reasoning.
    Owns: Transform + Veto power.
    Receives ExecutableIntent → emits ExecutableTrade or rejects.
    """

    def __init__(
        self,
        event_bus: EventBus,
        clock: SystemClock,
        config: RiskConfig | None = None,
        metrics: Metrics | None = None,
    ) -> None:
        self._bus = event_bus
        self._clock = clock
        self._cfg = config or RiskConfig()
        self._metrics = metrics or Metrics()
        self._open_trades: int = 0
        self._daily_loss: float = 0.0

        self._bus.subscribe("executable_intent_event", self._on_intent)
        self._bus.subscribe("execution_order_placed_event", self._on_execution)

    async def _on_intent(self, event: MonsterEvent) -> None:
        intent = _intent_from_dict(event.payload["intent"])

        try:
            trade = self._transform(intent)
        except RiskViolationError as exc:
            log.warning("risk_rejected reason=%s", exc.message)
            self._metrics.increment(MetricName.RISK_REJECTED)
            await self._bus.publish(MonsterEvent(
                type="risk_rejected_event",
                source="risk_engine",
                timestamp=self._clock.now(),
                payload={"reason": exc.message, "intent_id": str(intent.intent_id)},
                trace_id=event.trace_id,
                priority=EventPriority.HIGH,
                memory=True,
            ))
            return

        self._metrics.increment(MetricName.RISK_APPROVED)
        log.info(
            "risk_approved symbol=%s direction=%s size=%s",
            trade.symbol, trade.direction, trade.size,
        )
        await self._bus.publish(MonsterEvent(
            type="executable_trade_event",
            source="risk_engine",
            timestamp=self._clock.now(),
            payload={"trade": _trade_to_dict(trade)},
            trace_id=event.trace_id,
            memory=True,
        ))

    async def _on_execution(self, event: MonsterEvent) -> None:
        """Track open trades count."""
        self._open_trades += 1

    def _transform(self, intent: ExecutableIntent) -> ExecutableTrade:
        """Apply all risk rules. Raises RiskViolationError on any breach."""

        if intent.confidence < self._cfg.min_confidence:
            raise RiskViolationError(
                f"confidence {intent.confidence:.2f} below minimum {self._cfg.min_confidence}",
            )

        if self._open_trades >= self._cfg.max_open_trades:
            raise RiskViolationError(
                f"max_open_trades reached: {self._open_trades}",
            )

        if self._daily_loss >= self._cfg.max_daily_loss_pct * self._cfg.portfolio_value:
            raise RiskViolationError(
                f"daily_loss_limit reached: {self._daily_loss:.2f}",
            )

        size = self._cfg.portfolio_value * self._cfg.max_position_pct
        price = intent.proposed_size  # proposed_size = reference price in Phase 0
        stop_loss   = price * 0.98    # 2% stop
        take_profit = price * 1.04    # 4% target

        # Defense layer 2: key based on signal CONTENT, not UUID
        # Same symbol + direction + strategy + minute window = same key
        minute = intent.timestamp.strftime("%Y%m%d%H%M")
        direction_str = intent.direction.value
        key = f"{intent.symbol}-{direction_str}-{minute}"

        return ExecutableTrade(
            intent_id=intent.intent_id,
            symbol=intent.symbol,
            direction=intent.direction,
            size=size,
            stop_loss=stop_loss,
            take_profit=take_profit,
            timestamp=self._clock.now(),
            idempotency_key=key,
        )


def _intent_from_dict(d: dict) -> ExecutableIntent:
    from uuid import UUID
    return ExecutableIntent(
        intent_id=UUID(d["intent_id"]),
        signal_id=UUID(d["signal_id"]),
        symbol=d["symbol"],
        direction=TradeDirection(d["direction"]),
        proposed_size=d["proposed_size"],
        confidence=d["confidence"],
        reason=d["reason"],
        timestamp=datetime.fromisoformat(d["timestamp"]),
    )


def _trade_to_dict(trade: ExecutableTrade) -> dict:
    return {
        "execution_id":    str(trade.execution_id),
        "intent_id":       str(trade.intent_id),
        "symbol":          trade.symbol,
        "direction":       trade.direction.value,
        "size":            trade.size,
        "stop_loss":       trade.stop_loss,
        "take_profit":     trade.take_profit,
        "timestamp":       trade.timestamp.isoformat(),
        "idempotency_key": trade.idempotency_key,
        "leverage":        trade.leverage,
    }
