"""
SimulatedBroker
===============
Exchange Reality Layer — deterministic simulation.

القواعد:
- seed ثابت = نفس النتائج دائماً (deterministic replay)
- كل order يمر بـ lifecycle كامل: PENDING → ACCEPTED → FILL/REJECT
- Slippage و latency محسوبة من seed — لا randomness خارجي
- يحتفظ بسجل كامل لكل fill (للـ reconciliation)
- لا يعرف شيء عن Strategy أو EventBus
"""
from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from datetime import datetime

from contracts.clock import SystemClock
from contracts.enums import OrderStatus, TradeDirection
from contracts.errors import OrderRejectedError, OrderExpiredError
from contracts.models import ExecutableTrade, FillReport, OrderRecord

log = logging.getLogger(__name__)

# ── Simulation Parameters ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class BrokerConfig:
    """
    All simulation knobs in one place.
    Change config, not code.
    """
    # Slippage
    slippage_base_pct:   float = 0.0005   # 0.05% base slippage
    slippage_max_pct:    float = 0.002    # 0.2% max slippage

    # Latency (ms)
    latency_min_ms:      int   = 50
    latency_max_ms:      int   = 300

    # Partial fill probability
    partial_fill_prob:   float = 0.15     # 15% chance of partial fill
    partial_fill_min:    float = 0.60     # minimum fill ratio on partial

    # Rejection probability
    rejection_prob:      float = 0.03     # 3% chance of rejection

    # Order timeout (seconds in sim time)
    order_timeout_sec:   int   = 30


class SimulatedBroker:
    """
    Deterministic exchange simulator.

    Design:
    - Takes a seed → creates a seeded RNG → all randomness derived from it
    - Same seed + same sequence of orders = identical fills
    - Maintains fill registry for reconciliation
    - Exposes order history (read-only) for replay verification
    """

    def __init__(
        self,
        clock:  SystemClock,
        seed:   int = 42,
        config: BrokerConfig | None = None,
    ) -> None:
        self._clock   = clock
        self._seed    = seed
        self._rng     = random.Random(seed)
        self._config  = config or BrokerConfig()

        # Fill registry: order_id → FillReport(s)
        self._fills:   dict[str, list[FillReport]] = {}
        # Order registry: order_id → OrderRecord
        self._orders:  dict[str, OrderRecord] = {}

    # ── Public API ────────────────────────────────────────────────────────────

    async def submit_order(self, trade: ExecutableTrade) -> FillReport:
        """
        Submit an order and return the FillReport.

        Lifecycle simulated synchronously (no async gaps) to keep
        determinism clean — latency is recorded, not waited.

        Raises:
            OrderRejectedError: if exchange rejects
            OrderExpiredError:  if order times out
        """
        order_id = f"SIM-{self._rng.randint(100000, 999999)}"
        now      = self._clock.now()

        record = OrderRecord(
            order_id=order_id,
            execution_id=str(trade.execution_id),
            trade=trade,
            status=OrderStatus.PENDING,
            submitted_at=now,
        )
        self._orders[order_id] = record

        log.debug(
            "broker_order_submitted order_id=%s symbol=%s size=%.4f",
            order_id, trade.symbol, trade.size,
        )

        # ── Step 1: Check rejection ───────────────────────────────────────────
        if self._rng.random() < self._config.rejection_prob:
            record.status = OrderStatus.REJECTED
            record.error  = "SIMULATED_REJECTION"
            log.warning(
                "broker_order_rejected order_id=%s symbol=%s",
                order_id, trade.symbol,
            )
            raise OrderRejectedError(
                f"Order {order_id} rejected by simulated exchange",
                context={"order_id": order_id, "symbol": trade.symbol},
            )

        # ── Step 2: Accept ────────────────────────────────────────────────────
        record.status     = OrderStatus.ACCEPTED
        record.accepted_at = self._clock.now()

        # ── Step 3: Compute fill parameters (all derived from RNG) ────────────
        latency_ms  = self._rng.randint(
            self._config.latency_min_ms,
            self._config.latency_max_ms,
        )
        slippage_pct = self._config.slippage_base_pct + self._rng.random() * (
            self._config.slippage_max_pct - self._config.slippage_base_pct
        )

        # Slippage direction: always adverse (realistic)
        reference_price = trade.stop_loss + (trade.take_profit - trade.stop_loss) * 0.5
        if reference_price <= 0:
            reference_price = trade.size  # fallback for unusual configs

        slippage_abs = round(reference_price * slippage_pct, 6)

        if trade.direction == TradeDirection.LONG:
            fill_price = round(reference_price + slippage_abs, 6)
        else:
            fill_price = round(reference_price - slippage_abs, 6)

        # ── Step 4: Determine fill size (partial or full) ─────────────────────
        is_partial   = self._rng.random() < self._config.partial_fill_prob
        if is_partial:
            fill_ratio   = self._config.partial_fill_min + self._rng.random() * (
                1.0 - self._config.partial_fill_min
            )
            filled_size  = round(trade.size * fill_ratio, 8)
            record.status = OrderStatus.PARTIAL_FILL
        else:
            filled_size  = trade.size
            record.status = OrderStatus.FILLED

        # ── Step 5: Build FillReport ──────────────────────────────────────────
        fill = FillReport(
            order_id=order_id,
            execution_id=str(trade.execution_id),
            symbol=trade.symbol,
            direction=trade.direction,
            requested_size=trade.size,
            filled_size=filled_size,
            avg_fill_price=fill_price,
            slippage=slippage_abs,
            latency_ms=latency_ms,
            timestamp=self._clock.now(),
            is_partial=is_partial,
        )

        record.add_fill(fill)
        record.total_filled = filled_size

        # Register fill
        if order_id not in self._fills:
            self._fills[order_id] = []
        self._fills[order_id].append(fill)

        log.info(
            "broker_order_filled order_id=%s symbol=%s "
            "filled=%.4f/%.4f price=%.4f slippage=%.4f latency=%dms partial=%s",
            order_id, trade.symbol,
            filled_size, trade.size,
            fill_price, slippage_abs,
            latency_ms, is_partial,
        )

        return fill

    async def health_check(self) -> bool:
        return True

    def adapter_name(self) -> str:
        return "simulated_broker"

    # ── Reconciliation API ────────────────────────────────────────────────────

    def get_filled_order_ids(self) -> set[str]:
        """All execution_ids that have at least one fill."""
        result = set()
        for fills in self._fills.values():
            for fill in fills:
                result.add(fill.execution_id)
        return result

    def get_fills_for_execution(self, execution_id: str) -> list[FillReport]:
        """All fills for a given execution_id."""
        result = []
        for fills in self._fills.values():
            for fill in fills:
                if fill.execution_id == execution_id:
                    result.append(fill)
        return result

    def get_order_record(self, order_id: str) -> OrderRecord | None:
        return self._orders.get(order_id)

    @property
    def total_fills(self) -> int:
        return sum(len(f) for f in self._fills.values())

    @property
    def all_fills(self) -> list[FillReport]:
        result = []
        for fills in self._fills.values():
            result.extend(fills)
        return result

    @property
    def seed(self) -> int:
        return self._seed
