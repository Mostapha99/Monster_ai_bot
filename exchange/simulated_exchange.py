from __future__ import annotations
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from contracts.clock import SystemClock
from contracts.enums import EventPriority
from contracts.models import MonsterEvent
from contracts.order_lifecycle import (
    OrderAcceptedEvent, OrderCancelledEvent, OrderFilledEvent,
    OrderRejectedEvent, OrderState, OrderStatus, OrderSubmittedEvent,
    OrderType, PartialFillEvent,
)
from core.event_bus import EventBus
from exchange.order_registry import OrderRegistry

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SimulationConfig:
    """
    Deterministic simulation parameters.
    No randomness — same config + same order = same fill result.
    """
    slippage_pct:       float = 0.001    # 0.1% slippage on market orders
    latency_ms:         float = 50.0     # simulated execution latency
    fill_in_one_tick:   bool  = True     # True = instant fill, False = partial fills
    reject_probability: float = 0.0      # 0.0 = never reject (deterministic)
    partial_fill_pct:   float = 0.5      # if not fill_in_one_tick: fill this fraction


class SimulatedExchange:
    """
    Deterministic exchange simulator.

    Rules:
    - No randomness — slippage and latency are fixed config values
    - Same order + same config = same OrderFilledEvent every time
    - Publishes all lifecycle events via EventBus
    - OrderRegistry is the only mutable state owner
    - Replay-safe: deterministic by design
    """

    def __init__(
        self,
        event_bus: EventBus,
        clock:     SystemClock,
        registry:  OrderRegistry,
        config:    SimulationConfig | None = None,
    ) -> None:
        self._bus      = event_bus
        self._clock    = clock
        self._registry = registry
        self._cfg      = config or SimulationConfig()

        self._bus.subscribe("executable_trade_event", self._on_trade)

    async def _on_trade(self, event: MonsterEvent) -> None:
        """Receive executable_trade_event → simulate full order lifecycle."""
        t         = event.payload["trade"]
        order_id  = str(uuid4())
        now       = self._clock.now()

        # 1. Register order
        state = OrderState(
            order_id=t["execution_id"],
            execution_id=t["execution_id"],
            symbol=t["symbol"],
            direction=__import__("contracts.enums", fromlist=["TradeDirection"])
                      .TradeDirection(t["direction"]),
            requested_size=t["size"],
            submitted_at=now,
        )
        self._registry.register(state)

        # 2. Publish submitted
        submitted = OrderSubmittedEvent(
            order_id=t["execution_id"], execution_id=t["execution_id"],
            symbol=t["symbol"],
            direction=state.direction,
            requested_size=t["size"],
            order_type=OrderType.MARKET,
            timestamp=now,
        )
        await self._bus.publish(MonsterEvent(
            type="order_submitted_event", source="simulated_exchange",
            timestamp=now, payload=_to_dict(submitted),
            trace_id=event.trace_id, memory=True,
        ))

        # 3. Accept
        self._registry.mark_accepted(t["execution_id"], f"SIM-{order_id[:8]}", now)
        await self._bus.publish(MonsterEvent(
            type="order_accepted_event", source="simulated_exchange",
            timestamp=now,
            payload={"order_id": t["execution_id"],
                     "exchange_order_id": f"SIM-{order_id[:8]}"},
            trace_id=event.trace_id,
        ))

        # 4. Fill (deterministic slippage)
        fill_price = t["size"] * (1 + self._cfg.slippage_pct)

        if self._cfg.fill_in_one_tick:
            await self._full_fill(t, fill_price, now, event.trace_id)
        else:
            await self._partial_fill(t, fill_price, now, event.trace_id)

    async def _full_fill(self, t: dict, fill_price: float,
                         now: datetime, trace_id) -> None:
        oid = t["execution_id"]

        fill = PartialFillEvent(
            order_id=oid, symbol=t["symbol"],
            filled_size=t["size"], fill_price=fill_price,
            remaining=0.0, slippage_pct=self._cfg.slippage_pct,
            timestamp=now,
        )
        self._registry.apply_partial_fill(fill)
        self._registry.mark_filled(oid, now)

        filled = OrderFilledEvent(
            order_id=oid, symbol=t["symbol"],
            total_filled=t["size"], avg_price=fill_price,
            slippage_pct=self._cfg.slippage_pct,
            latency_ms=self._cfg.latency_ms,
            timestamp=now,
        )
        await self._bus.publish(MonsterEvent(
            type="order_filled_event", source="simulated_exchange",
            timestamp=now, payload=_to_dict(filled),
            trace_id=trace_id, memory=True,
        ))
        log.info("order_filled order_id=%s size=%.2f price=%.4f slippage=%.4f",
                 oid, t["size"], fill_price, self._cfg.slippage_pct)

    async def _partial_fill(self, t: dict, fill_price: float,
                             now: datetime, trace_id) -> None:
        oid          = t["execution_id"]
        first_size   = t["size"] * self._cfg.partial_fill_pct
        second_size  = t["size"] - first_size

        # First partial
        p1 = PartialFillEvent(
            order_id=oid, symbol=t["symbol"],
            filled_size=first_size, fill_price=fill_price,
            remaining=second_size, slippage_pct=self._cfg.slippage_pct,
            timestamp=now,
        )
        self._registry.apply_partial_fill(p1)
        await self._bus.publish(MonsterEvent(
            type="order_partial_fill_event", source="simulated_exchange",
            timestamp=now, payload=_to_dict(p1),
            trace_id=trace_id, memory=True,
        ))

        # Second partial → full
        p2 = PartialFillEvent(
            order_id=oid, symbol=t["symbol"],
            filled_size=second_size, fill_price=fill_price,
            remaining=0.0, slippage_pct=self._cfg.slippage_pct,
            timestamp=now,
        )
        self._registry.apply_partial_fill(p2)
        self._registry.mark_filled(oid, now)

        filled = OrderFilledEvent(
            order_id=oid, symbol=t["symbol"],
            total_filled=t["size"], avg_price=fill_price,
            slippage_pct=self._cfg.slippage_pct,
            latency_ms=self._cfg.latency_ms,
            timestamp=now,
        )
        await self._bus.publish(MonsterEvent(
            type="order_filled_event", source="simulated_exchange",
            timestamp=now, payload=_to_dict(filled),
            trace_id=trace_id, memory=True,
        ))


def _to_dict(event) -> dict:
    """Convert frozen dataclass to JSON-safe dict."""
    import dataclasses
    result = {}
    for f in dataclasses.fields(event):
        val = getattr(event, f.name)
        if hasattr(val, "value"):
            val = val.value
        elif hasattr(val, "isoformat"):
            val = val.isoformat()
        result[f.name] = val
    return result
