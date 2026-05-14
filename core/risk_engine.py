from __future__ import annotations
import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from contracts.clock import SystemClock
from contracts.enums import EventPriority, TradeDirection
from contracts.errors import RiskViolationError
from contracts.models import ExecutableIntent, ExecutableTrade, MonsterEvent
from core.event_bus import EventBus
from observability.metrics import Metrics, MetricName
from portfolio.portfolio_state import PortfolioState

log = logging.getLogger(__name__)


@dataclass
class RiskConfig:
    max_position_pct:   float = 0.02
    max_daily_loss_pct: float = 0.05
    max_open_trades:    int   = 3
    min_confidence:     float = 0.65
    portfolio_value:    float = 1000.0
    cooldown_after_loss_min: int = 30


class RiskEngine:
    """
    Deterministic. Rule-based. No AI reasoning.
    Owns: Transform + Veto power.
    Reads portfolio state — never duplicates it.
    """

    def __init__(
        self,
        event_bus:  EventBus,
        clock:      SystemClock,
        config:     RiskConfig | None = None,
        metrics:    Metrics | None = None,
        portfolio:  PortfolioState | None = None,
    ) -> None:
        self._bus      = event_bus
        self._clock    = clock
        self._cfg      = config or RiskConfig()
        self._metrics  = metrics or Metrics()
        self._portfolio = portfolio or PortfolioState(
            clock=clock,
            initial_cash=self._cfg.portfolio_value,
            max_position_pct=self._cfg.max_position_pct,
            max_daily_loss_pct=self._cfg.max_daily_loss_pct,
            max_open_trades=self._cfg.max_open_trades,
            cooldown_min=self._cfg.cooldown_after_loss_min,
        )

        self._bus.subscribe("executable_intent_event",      self._on_intent)
        self._bus.subscribe("execution_order_placed_event", self._on_execution_placed)
        self._bus.subscribe("kill_switch_event",            self._on_kill_switch)

    # ── Event Handlers ────────────────────────────────────────────────────────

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
        log.info("risk_approved symbol=%s direction=%s size=%.2f",
                 trade.symbol, trade.direction.value, trade.size)

        await self._bus.publish(MonsterEvent(
            type="executable_trade_event",
            source="risk_engine",
            timestamp=self._clock.now(),
            payload={"trade": _trade_to_dict(trade)},
            trace_id=event.trace_id,
            memory=True,
        ))

    async def _on_execution_placed(self, event: MonsterEvent) -> None:
        """Register position in portfolio when execution confirms."""
        p = event.payload
        try:
            self._portfolio.open_position(
                execution_id=p["execution_id"],
                symbol=p["symbol"],
                direction=TradeDirection(p["direction"]),
                size=p["size"],
                stop_loss=p["stop_loss"],
                take_profit=p["take_profit"],
            )
        except Exception as exc:
            log.error("portfolio_open_failed execution_id=%s error=%s",
                      p.get("execution_id"), exc)

    async def _on_kill_switch(self, event: MonsterEvent) -> None:
        self._portfolio.activate_safe_mode(
            event.payload.get("reason", "kill_switch")
        )

    # ── Transform ─────────────────────────────────────────────────────────────

    def _transform(self, intent: ExecutableIntent) -> ExecutableTrade:
        """Apply all risk rules. Raises RiskViolationError on any breach."""

        if intent.confidence < self._cfg.min_confidence:
            raise RiskViolationError(
                f"confidence {intent.confidence:.2f} below minimum {self._cfg.min_confidence}"
            )

        size = self._portfolio.max_allowed_size()

        allowed, reason = self._portfolio.can_open_trade(size)
        if not allowed:
            raise RiskViolationError(reason)

        # Stop/take-profit based on a 2% / 4% rule
        # In Phase 0 proposed_size is confidence (0-1), not real price.
        # We use a reference price of portfolio_value * position_pct as proxy.
        ref_price   = self._cfg.portfolio_value * self._cfg.max_position_pct
        stop_loss   = ref_price * 0.98
        take_profit = ref_price * 1.04

        minute = intent.timestamp.strftime("%Y%m%d%H%M")
        key    = f"{intent.symbol}-{intent.direction.value}-{minute}"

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

    # ── Portfolio access (for tests / health monitor) ─────────────────────────

    def portfolio_snapshot(self):
        return self._portfolio.snapshot()

    def health_check(self):
        from contracts.enums import HealthStatus
        snap = self._portfolio.snapshot()
        if snap.in_safe_mode:
            return HealthStatus.CRITICAL
        return HealthStatus.HEALTHY

    def module_name(self) -> str:
        return "risk_engine"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _intent_from_dict(d: dict) -> ExecutableIntent:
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
