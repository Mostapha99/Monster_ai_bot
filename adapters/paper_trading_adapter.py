from __future__ import annotations
import logging
from uuid import uuid4

from adapters.interfaces.trading_adapter import TradingAdapterInterface
from contracts.clock import SystemClock
from contracts.enums import ExecutionStatus
from contracts.models import ExecutableTrade, OrderResult

log = logging.getLogger(__name__)


class PaperTradingAdapter(TradingAdapterInterface):
    """
    Phase 0: simulates trade execution with no real exchange calls.
    Always succeeds — for pipeline validation only.
    """

    def __init__(self, clock: SystemClock) -> None:
        self._clock = clock
        self._orders: list[dict] = []

    async def place_order(self, trade: ExecutableTrade) -> OrderResult:
        fake_order_id = f"PAPER-{uuid4().hex[:8].upper()}"

        self._orders.append({
            "order_id":    fake_order_id,
            "symbol":      trade.symbol,
            "direction":   trade.direction.value,
            "size":        trade.size,
            "stop_loss":   trade.stop_loss,
            "take_profit": trade.take_profit,
            "timestamp":   self._clock.now().isoformat(),
        })

        log.info(
            "paper_order_placed order_id=%s symbol=%s direction=%s size=%.4f",
            fake_order_id, trade.symbol, trade.direction.value, trade.size,
        )

        return OrderResult(
            execution_id=trade.execution_id,
            status=ExecutionStatus.SIMULATED,
            timestamp=self._clock.now(),
            order_id=fake_order_id,
            exchange_response={"simulated": True, "order_id": fake_order_id},
        )

    async def health_check(self) -> bool:
        return True

    def adapter_name(self) -> str:
        return "paper_trading"

    @property
    def orders(self) -> list[dict]:
        """Inspect placed orders in tests."""
        return list(self._orders)
