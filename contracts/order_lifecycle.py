from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4

from contracts.enums import TradeDirection


class OrderStatus(str, Enum):
    PENDING    = "PENDING"     # submitted, awaiting acceptance
    ACCEPTED   = "ACCEPTED"    # exchange acknowledged
    PARTIAL    = "PARTIAL"     # partially filled
    FILLED     = "FILLED"      # fully filled
    REJECTED   = "REJECTED"    # exchange refused
    CANCELLED  = "CANCELLED"   # cancelled before fill


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT  = "LIMIT"


@dataclass(frozen=True)
class OrderSubmittedEvent:
    """Internal: ExecutionEngine submitted order to adapter."""
    order_id:      str
    execution_id:  str
    symbol:        str
    direction:     TradeDirection
    requested_size: float
    order_type:    OrderType
    timestamp:     datetime


@dataclass(frozen=True)
class OrderAcceptedEvent:
    """Exchange acknowledged — order is in the book."""
    order_id:   str
    symbol:     str
    timestamp:  datetime
    exchange_order_id: str


@dataclass(frozen=True)
class PartialFillEvent:
    """Exchange filled part of the order."""
    order_id:      str
    symbol:        str
    filled_size:   float    # this fill
    fill_price:    float    # actual execution price (may differ from requested)
    remaining:     float    # still open
    timestamp:     datetime
    slippage_pct:  float    # (fill_price - requested) / requested


@dataclass(frozen=True)
class OrderFilledEvent:
    """Order fully filled."""
    order_id:      str
    symbol:        str
    total_filled:  float
    avg_price:     float
    slippage_pct:  float    # average across fills
    latency_ms:    float    # time from submitted to filled
    timestamp:     datetime


@dataclass(frozen=True)
class OrderRejectedEvent:
    """Exchange refused the order."""
    order_id:  str
    symbol:    str
    reason:    str
    timestamp: datetime


@dataclass(frozen=True)
class OrderCancelledEvent:
    """Order cancelled before full fill."""
    order_id:      str
    symbol:        str
    filled_so_far: float
    reason:        str
    timestamp:     datetime


@dataclass
class OrderState:
    """
    Mutable order record — lives in OrderRegistry only.
    Never passed directly between modules — only via events.
    """
    order_id:       str
    execution_id:   str
    symbol:         str
    direction:      TradeDirection
    requested_size: float
    status:         OrderStatus = OrderStatus.PENDING
    filled_size:    float = 0.0
    avg_fill_price: float = 0.0
    submitted_at:   datetime | None = None
    filled_at:      datetime | None = None
    fills:          list[PartialFillEvent] = field(default_factory=list)

    @property
    def remaining(self) -> float:
        return self.requested_size - self.filled_size

    @property
    def is_complete(self) -> bool:
        return self.status in (
            OrderStatus.FILLED,
            OrderStatus.REJECTED,
            OrderStatus.CANCELLED,
        )
