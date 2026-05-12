from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4
from typing import Any

from contracts.enums import (
    EventPriority,
    TradeDirection,
    ExecutionStatus,
)


# ── Base Event ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class MonsterEvent:
    """
    Every message in the system is a MonsterEvent.
    frozen=True enforces immutability.
    All fields must be JSON-serializable (future durable replay support).
    """
    type: str
    source: str
    timestamp: datetime
    payload: dict[str, Any]
    id: UUID = field(default_factory=uuid4)
    trace_id: UUID = field(default_factory=uuid4)
    priority: EventPriority = EventPriority.NORMAL
    memory: bool = False


# ── Domain Models ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class MarketTick:
    symbol: str
    price: float
    volume: float
    timestamp: datetime


@dataclass(frozen=True)
class TradeSignal:
    symbol: str
    direction: TradeDirection
    confidence: float          # 0.0 – 1.0
    strategy_id: str
    timeframe: str
    reason: str
    timestamp: datetime
    signal_id: UUID = field(default_factory=uuid4)

    def __post_init__(self):
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be 0–1, got {self.confidence}")


@dataclass(frozen=True)
class ExecutableIntent:
    signal_id: UUID
    symbol: str
    direction: TradeDirection
    proposed_size: float
    confidence: float
    reason: str
    timestamp: datetime
    intent_id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True)
class ExecutableTrade:
    intent_id: UUID
    symbol: str
    direction: TradeDirection
    size: float
    stop_loss: float
    take_profit: float
    timestamp: datetime
    idempotency_key: str
    execution_id: UUID = field(default_factory=uuid4)
    leverage: float = 1.0


@dataclass(frozen=True)
class OrderResult:
    execution_id: UUID
    status: ExecutionStatus
    timestamp: datetime
    order_id: str = ""
    exchange_response: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
