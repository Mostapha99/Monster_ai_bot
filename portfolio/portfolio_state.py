from __future__ import annotations
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

from contracts.clock import SystemClock
from contracts.enums import TradeDirection

log = logging.getLogger(__name__)


class PositionStatus(str, Enum):
    OPEN   = "OPEN"
    CLOSED = "CLOSED"


@dataclass
class Position:
    execution_id: str
    symbol:       str
    direction:    TradeDirection
    size:         float
    stop_loss:    float
    take_profit:  float
    opened_at:    datetime
    status:       PositionStatus = PositionStatus.OPEN
    closed_at:    datetime | None = None
    pnl:          float = 0.0


@dataclass
class PortfolioSnapshot:
    """Immutable point-in-time view — safe to pass around."""
    cash:            float
    open_positions:  int
    total_exposure:  float   # sum of open position sizes
    daily_pnl:       float
    daily_loss:      float   # only losses (positive number)
    in_cooldown:     bool
    cooldown_until:  datetime | None
    in_safe_mode:    bool


class PortfolioState:
    """
    Single source of truth for all portfolio state.

    Owns:
    - cash balance
    - open positions registry
    - daily P&L tracking
    - cooldown state
    - SAFE_MODE circuit breaker

    Rules:
    - No module duplicates this state
    - All writes go through explicit methods
    - Reads return snapshots (immutable views)
    - Deterministic: same events = same state
    """

    def __init__(
        self,
        clock:              SystemClock,
        initial_cash:       float = 1000.0,
        max_position_pct:   float = 0.02,
        max_daily_loss_pct: float = 0.05,
        max_open_trades:    int   = 3,
        cooldown_min:       int   = 30,
    ) -> None:
        self._clock = clock
        self._initial_cash       = initial_cash
        self._cash               = initial_cash
        self._max_position_pct   = max_position_pct
        self._max_daily_loss_pct = max_daily_loss_pct
        self._max_open_trades    = max_open_trades
        self._cooldown_min       = cooldown_min

        self._positions: dict[str, Position] = {}  # execution_id → Position
        self._daily_pnl:   float = 0.0
        self._daily_loss:  float = 0.0             # cumulative losses today
        self._cooldown_until: datetime | None = None
        self._safe_mode:  bool = False

    # ── Writes ────────────────────────────────────────────────────────────────

    def open_position(
        self,
        execution_id: str,
        symbol:       str,
        direction:    TradeDirection,
        size:         float,
        stop_loss:    float,
        take_profit:  float,
    ) -> None:
        if execution_id in self._positions:
            log.warning("position_already_exists execution_id=%s", execution_id)
            return
        pos = Position(
            execution_id=execution_id,
            symbol=symbol,
            direction=direction,
            size=size,
            stop_loss=stop_loss,
            take_profit=take_profit,
            opened_at=self._clock.now(),
        )
        self._positions[execution_id] = pos
        self._cash -= size
        log.info("position_opened symbol=%s size=%.2f cash_remaining=%.2f",
                 symbol, size, self._cash)

    def close_position(self, execution_id: str, pnl: float) -> None:
        pos = self._positions.get(execution_id)
        if pos is None or pos.status == PositionStatus.CLOSED:
            log.warning("close_unknown_position execution_id=%s", execution_id)
            return

        pos.status    = PositionStatus.CLOSED
        pos.closed_at = self._clock.now()
        pos.pnl       = pnl

        self._cash     += pos.size + pnl
        self._daily_pnl += pnl

        if pnl < 0:
            self._daily_loss += abs(pnl)
            self._trigger_cooldown()
            self._check_safe_mode()

        log.info("position_closed symbol=%s pnl=%.2f daily_loss=%.2f",
                 pos.symbol, pnl, self._daily_loss)

    def reset_daily(self) -> None:
        """Call at start of each trading day."""
        self._daily_pnl  = 0.0
        self._daily_loss = 0.0
        log.info("portfolio_daily_reset")

    def activate_safe_mode(self, reason: str) -> None:
        if not self._safe_mode:
            self._safe_mode = True
            log.warning("portfolio_safe_mode_activated reason=%s", reason)

    def deactivate_safe_mode(self) -> None:
        self._safe_mode = False
        log.info("portfolio_safe_mode_deactivated")

    # ── Reads (validation) ────────────────────────────────────────────────────

    def can_open_trade(self, size: float) -> tuple[bool, str]:
        """
        Returns (allowed, reason).
        Reason is non-empty only when not allowed.
        """
        if self._safe_mode:
            return False, "portfolio_in_safe_mode"

        if self._in_cooldown():
            return False, f"in_cooldown_until_{self._cooldown_until.isoformat()}"

        open_count = self._open_count()
        if open_count >= self._max_open_trades:
            return False, f"max_open_trades_reached_{open_count}"

        max_size = self._cash * self._max_position_pct
        if size > max_size:
            return False, f"size_{size:.2f}_exceeds_limit_{max_size:.2f}"

        daily_loss_limit = self._initial_cash * self._max_daily_loss_pct
        if self._daily_loss >= daily_loss_limit:
            return False, f"daily_loss_limit_reached_{self._daily_loss:.2f}"

        if size > self._cash:
            return False, f"insufficient_cash_{self._cash:.2f}"

        return True, ""

    def max_allowed_size(self) -> float:
        return min(self._cash * self._max_position_pct, self._cash)

    def snapshot(self) -> PortfolioSnapshot:
        return PortfolioSnapshot(
            cash=self._cash,
            open_positions=self._open_count(),
            total_exposure=self._total_exposure(),
            daily_pnl=self._daily_pnl,
            daily_loss=self._daily_loss,
            in_cooldown=self._in_cooldown(),
            cooldown_until=self._cooldown_until,
            in_safe_mode=self._safe_mode,
        )

    # ── Internal ──────────────────────────────────────────────────────────────

    def _open_count(self) -> int:
        return sum(1 for p in self._positions.values()
                   if p.status == PositionStatus.OPEN)

    def _total_exposure(self) -> float:
        return sum(p.size for p in self._positions.values()
                   if p.status == PositionStatus.OPEN)

    def _in_cooldown(self) -> bool:
        if self._cooldown_until is None:
            return False
        return self._clock.now() < self._cooldown_until

    def _trigger_cooldown(self) -> None:
        from datetime import timedelta
        until = self._clock.now() + timedelta(minutes=self._cooldown_min)
        self._cooldown_until = until
        log.warning("portfolio_cooldown_triggered until=%s", until.isoformat())

    def _check_safe_mode(self) -> None:
        limit = self._initial_cash * self._max_daily_loss_pct
        if self._daily_loss >= limit:
            self.activate_safe_mode("daily_loss_limit_reached")
