from __future__ import annotations
import asyncio
import logging
from uuid import UUID
from datetime import datetime

from adapters.interfaces.trading_adapter import TradingAdapterInterface
from contracts.clock import SystemClock
from contracts.enums import EventPriority, ExecutionStatus, TradeDirection
from contracts.errors import DuplicateExecutionError
from contracts.models import ExecutableTrade, MonsterEvent
from core.event_bus import EventBus
from observability.metrics import Metrics, MetricName
from core.idempotency_service import IdempotencyService

log = logging.getLogger(__name__)

MAX_RETRIES    = 3
RETRY_BACKOFF  = 2  # seconds


class ExecutionEngine:
    """
    Executes only. Zero thinking. Zero decision.
    Accepts events from Risk Engine only.
    """

    def __init__(
        self,
        event_bus: EventBus,
        adapter: TradingAdapterInterface,
        idempotency: IdempotencyService,
        clock: SystemClock,
        metrics: Metrics | None = None,
    ) -> None:
        self._bus         = event_bus
        self._adapter     = adapter
        self._idempotency = idempotency
        self._clock       = clock
        self._metrics     = metrics or Metrics()

        self._bus.subscribe("executable_trade_event", self._on_trade)

    async def _on_trade(self, event: MonsterEvent) -> None:
        trade = _trade_from_dict(event.payload["trade"])

        try:
            self._idempotency.check_and_register(trade)
        except DuplicateExecutionError as exc:
            log.warning("duplicate_trade_dropped key=%s", trade.idempotency_key)
            self._metrics.increment(MetricName.DUPLICATES_PREVENTED)
            return

        result = await self._execute_with_retry(trade)

        if result.status in (ExecutionStatus.PLACED, ExecutionStatus.SIMULATED):
            self._metrics.increment(MetricName.EXECUTIONS_PLACED)
            log.info(
                "execution_success order_id=%s symbol=%s",
                result.order_id, trade.symbol,
            )
            await self._bus.publish(MonsterEvent(
                type="execution_order_placed_event",
                source="execution_engine",
                timestamp=self._clock.now(),
                payload={
                    "execution_id": str(result.execution_id),
                    "order_id":     result.order_id,
                    "symbol":       trade.symbol,
                    "direction":    trade.direction.value,
                    "size":         trade.size,
                    "stop_loss":    trade.stop_loss,
                    "take_profit":  trade.take_profit,
                    "status":       result.status.value,
                },
                trace_id=event.trace_id,
                memory=True,
            ))
        else:
            self._metrics.increment(MetricName.EXECUTIONS_FAILED)
            log.error("execution_failed symbol=%s error=%s", trade.symbol, result.error)
            await self._bus.publish(MonsterEvent(
                type="execution_order_failed_event",
                source="execution_engine",
                timestamp=self._clock.now(),
                payload={
                    "execution_id": str(result.execution_id),
                    "symbol":       trade.symbol,
                    "error":        result.error,
                },
                trace_id=event.trace_id,
                priority=EventPriority.HIGH,
                memory=True,
            ))

    async def _execute_with_retry(self, trade: ExecutableTrade):
        from contracts.models import OrderResult
        from contracts.enums import ExecutionStatus
        from uuid import uuid4

        last_error = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                return await self._adapter.place_order(trade)
            except Exception as exc:
                last_error = str(exc)
                log.warning(
                    "execution_retry attempt=%d symbol=%s error=%s",
                    attempt, trade.symbol, exc,
                )
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(RETRY_BACKOFF ** attempt)

        return OrderResult(
            execution_id=trade.execution_id,
            status=ExecutionStatus.FAILED,
            timestamp=self._clock.now(),
            error=last_error,
        )


def _trade_from_dict(d: dict) -> ExecutableTrade:
    return ExecutableTrade(
        execution_id=UUID(d["execution_id"]),
        intent_id=UUID(d["intent_id"]),
        symbol=d["symbol"],
        direction=TradeDirection(d["direction"]),
        size=d["size"],
        stop_loss=d["stop_loss"],
        take_profit=d["take_profit"],
        timestamp=datetime.fromisoformat(d["timestamp"]),
        idempotency_key=d["idempotency_key"],
        leverage=d.get("leverage", 1.0),
    )
