from __future__ import annotations
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from contracts.clock import SystemClock
from contracts.enums import EventPriority, TradeDirection
from contracts.models import MonsterEvent
from contracts.order_lifecycle import (
    OrderFilledEvent, OrderState, OrderStatus,
    OrderSubmittedEvent, OrderType, PartialFillEvent,
)
from core.event_bus import EventBus
from exchange.order_registry import OrderRegistry
from exchange.models.slippage import SlippageModel
from exchange.models.fee import FeeModel
from exchange.models.spread import SpreadModel
from exchange.models.latency import LatencyModel
from exchange.models.partial_fill_engine import PartialFillConfig, PartialFillEngine

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RealistSimConfig:
    """
    Full deterministic simulation configuration.
    Same config + same orders = same results every replay.
    No hidden randomness.
    """
    slippage: SlippageModel      = SlippageModel()
    fee:      FeeModel           = FeeModel()
    spread:   SpreadModel        = SpreadModel()
    latency:  LatencyModel       = LatencyModel()
    fills:    PartialFillConfig  = PartialFillConfig()

    @classmethod
    def instant(cls) -> "RealistSimConfig":
        """Instant single fill — fastest, simplest."""
        return cls(
            slippage=SlippageModel(base_pct=0.001),
            latency=LatencyModel.fixed(10.0),
            fills=PartialFillConfig(num_fills=1),
        )

    @classmethod
    def realistic(cls, seed: int = 42) -> "RealistSimConfig":
        """Multi-fill with seeded latency jitter."""
        return cls(
            slippage=SlippageModel(base_pct=0.001, size_impact=0.0001),
            fee=FeeModel(taker_pct=0.001),
            spread=SpreadModel(spread_pct=0.0005),
            latency=LatencyModel.with_seed(base_ms=50.0, jitter_ms=20.0, seed=seed),
            fills=PartialFillConfig(num_fills=3, size_split="equal"),
        )


class SimulatedExchange:
    """
    Deterministic exchange simulator using pluggable models.
    Same RealistSimConfig + same orders = identical fills every replay.
    No randomness unless seeded via LatencyModel.
    OrderRegistry is the ONLY mutable state owner.
    """

    def __init__(
        self,
        event_bus:   EventBus,
        clock:       SystemClock,
        registry:    OrderRegistry,
        config:      RealistSimConfig | None = None,
    ) -> None:
        self._bus      = event_bus
        self._clock    = clock
        self._registry = registry
        self._cfg      = config or RealistSimConfig.instant()
        self._engine   = PartialFillEngine(self._cfg.fills)
        self._order_counter = 0   # deterministic order index for latency

        self._bus.subscribe("executable_trade_event", self._on_trade)

    async def _on_trade(self, event: MonsterEvent) -> None:
        t   = event.payload["trade"]
        now = self._clock.now()
        eid = t["execution_id"]

        direction = TradeDirection(t["direction"])
        size      = float(t["size"])
        is_buy    = direction == TradeDirection.LONG

        # Mid price proxy (Phase 0: use size as price proxy)
        mid_price = size

        # Spread-adjusted entry price
        entry_price = (self._cfg.spread.ask(mid_price) if is_buy
                       else self._cfg.spread.bid(mid_price))

        # Slippage
        slippage_pct = self._cfg.slippage.calculate(size, entry_price)

        # Latency (deterministic per order index)
        latency_ms = self._cfg.latency.calculate_ms(self._order_counter)
        self._order_counter += 1

        # Register order
        state = OrderState(
            order_id=eid, execution_id=eid, symbol=t["symbol"],
            direction=direction, requested_size=size, submitted_at=now,
        )
        self._registry.register(state)

        # 1. Submitted
        await self._bus.publish(MonsterEvent(
            type="order_submitted_event", source="simulated_exchange",
            timestamp=now,
            payload={"order_id": eid, "symbol": t["symbol"],
                     "size": size, "direction": direction.value},
            trace_id=event.trace_id, memory=True,
        ))

        # 2. Accepted
        self._registry.mark_accepted(eid, f"SIM-{eid[:8]}", now)
        await self._bus.publish(MonsterEvent(
            type="order_accepted_event", source="simulated_exchange",
            timestamp=now,
            payload={"order_id": eid, "exchange_order_id": f"SIM-{eid[:8]}"},
            trace_id=event.trace_id,
        ))

        # 3. Fill slices (deterministic)
        slices      = self._engine.generate_fills(size, entry_price, slippage_pct)
        total_cost  = 0.0
        total_fills = 0.0

        for sl in slices:
            fill = PartialFillEvent(
                order_id=eid, symbol=t["symbol"],
                filled_size=sl.size, fill_price=sl.price,
                remaining=round(size - total_fills - sl.size, 8),
                slippage_pct=sl.slippage_pct,
                timestamp=now,
            )
            self._registry.apply_partial_fill(fill)
            total_cost  += sl.size * sl.price
            total_fills += sl.size

            if len(slices) > 1:
                await self._bus.publish(MonsterEvent(
                    type="order_partial_fill_event", source="simulated_exchange",
                    timestamp=now,
                    payload={"order_id": eid, "filled_size": sl.size,
                             "fill_price": sl.price, "fill_index": sl.fill_index,
                             "slippage_pct": sl.slippage_pct},
                    trace_id=event.trace_id, memory=True,
                ))

        self._registry.mark_filled(eid, now)

        avg_price   = total_cost / total_fills if total_fills > 0 else entry_price
        notional    = total_fills * avg_price
        fee         = self._cfg.fee.calculate(notional, is_taker=True)
        avg_slippage = slippage_pct   # base slippage for reporting

        filled = OrderFilledEvent(
            order_id=eid, symbol=t["symbol"],
            total_filled=round(total_fills, 8),
            avg_price=round(avg_price, 6),
            slippage_pct=round(avg_slippage, 6),
            latency_ms=round(latency_ms, 2),
            timestamp=now,
        )
        await self._bus.publish(MonsterEvent(
            type="order_filled_event", source="simulated_exchange",
            timestamp=now,
            payload={
                "order_id":     eid,
                "symbol":       t["symbol"],
                "total_filled": filled.total_filled,
                "avg_price":    filled.avg_price,
                "slippage_pct": filled.slippage_pct,
                "latency_ms":   filled.latency_ms,
                "fee":          round(fee, 6),
            },
            trace_id=event.trace_id, memory=True,
        ))
        log.info("order_filled eid=%s size=%.2f avg_price=%.4f "
                 "slippage=%.4f latency_ms=%.1f fee=%.4f",
                 eid, total_fills, avg_price, avg_slippage, latency_ms, fee)
