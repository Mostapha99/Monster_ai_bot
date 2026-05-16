from __future__ import annotations
import logging
from datetime import datetime, timezone

from contracts.order_lifecycle import OrderState, OrderStatus, PartialFillEvent

log = logging.getLogger(__name__)


class OrderRegistry:
    """
    Single source of truth for all order state.
    No module holds order state outside this registry.
    All mutations go through explicit methods — no direct attribute setting.
    """

    def __init__(self) -> None:
        self._orders: dict[str, OrderState] = {}

    def register(self, state: OrderState) -> None:
        if state.order_id in self._orders:
            log.warning("order_already_registered order_id=%s", state.order_id)
            return
        self._orders[state.order_id] = state
        log.debug("order_registered order_id=%s", state.order_id)

    def get(self, order_id: str) -> OrderState | None:
        return self._orders.get(order_id)

    def mark_accepted(self, order_id: str, exchange_order_id: str,
                      timestamp: datetime) -> None:
        s = self._require(order_id)
        if s.status != OrderStatus.PENDING:
            log.warning("mark_accepted on non-pending order_id=%s status=%s",
                        order_id, s.status)
            return
        s.status     = OrderStatus.ACCEPTED
        s.submitted_at = timestamp
        log.debug("order_accepted order_id=%s", order_id)

    def apply_partial_fill(self, fill: PartialFillEvent) -> None:
        s = self._require(fill.order_id)
        s.filled_size   += fill.filled_size
        s.avg_fill_price = (
            (s.avg_fill_price * (s.filled_size - fill.filled_size) +
             fill.fill_price * fill.filled_size) / s.filled_size
            if s.filled_size > 0 else fill.fill_price
        )
        s.status = OrderStatus.PARTIAL
        s.fills.append(fill)
        log.debug("partial_fill order_id=%s filled=%.2f remaining=%.2f",
                  fill.order_id, s.filled_size, s.remaining)

    def mark_filled(self, order_id: str, timestamp: datetime) -> None:
        s = self._require(order_id)
        s.status    = OrderStatus.FILLED
        s.filled_at = timestamp
        log.info("order_filled order_id=%s total=%.2f avg_price=%.4f",
                 order_id, s.filled_size, s.avg_fill_price)

    def mark_rejected(self, order_id: str) -> None:
        s = self._require(order_id)
        s.status = OrderStatus.REJECTED
        log.warning("order_rejected order_id=%s", order_id)

    def mark_cancelled(self, order_id: str) -> None:
        s = self._require(order_id)
        s.status = OrderStatus.CANCELLED
        log.info("order_cancelled order_id=%s filled_so_far=%.2f",
                 order_id, s.filled_size)

    def open_orders(self) -> list[OrderState]:
        return [s for s in self._orders.values() if not s.is_complete]

    def count(self) -> int:
        return len(self._orders)

    def _require(self, order_id: str) -> OrderState:
        s = self._orders.get(order_id)
        if s is None:
            raise KeyError(f"Order not found: {order_id}")
        return s
