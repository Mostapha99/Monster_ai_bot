"""
ReconciliationEngine
====================
Verifies that portfolio positions match broker fills exactly.

القانون: PortfolioState و SimulatedBroker لازم يكونو متطابقين دائماً.
أي فرق = خطأ معماري أو bug — يرفع ReconciliationError فوراً.

يشتغل:
1. بعد كل دورة تداول كاملة
2. عند بداية الـ replay
3. عند أي anomaly في الـ health check
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from contracts.errors import ReconciliationError
from contracts.models import ReconciliationResult
from portfolio.portfolio_state import PortfolioState, PositionStatus

log = logging.getLogger(__name__)


class ReconciliationEngine:
    """
    Compares portfolio open positions vs broker fill records.

    Two types of discrepancies:
    - Ghost position: open in portfolio, no fill in broker
    - Missing fill:   fill in broker, no matching open position
    """

    def __init__(
        self,
        broker,       # SimulatedBroker (or any real broker with same API)
        portfolio:    PortfolioState,
    ) -> None:
        self._broker    = broker
        self._portfolio = portfolio

    async def reconcile(self) -> ReconciliationResult:
        """
        Run reconciliation sweep.

        Returns ReconciliationResult if clean.
        Raises ReconciliationError if discrepancies found.
        """
        portfolio_open_ids = self._get_portfolio_open_ids()
        broker_filled_ids  = self._broker.get_filled_order_ids()

        ghost_positions = list(portfolio_open_ids - broker_filled_ids)
        missing_fills   = list(broker_filled_ids - portfolio_open_ids)

        discrepancies = len(ghost_positions) + len(missing_fills)
        is_clean      = discrepancies == 0

        result = ReconciliationResult(
            is_clean=is_clean,
            discrepancies=discrepancies,
            ghost_positions=ghost_positions,
            missing_fills=missing_fills,
            timestamp=datetime.now(timezone.utc),
        )

        if not is_clean:
            log.error(
                "reconciliation_failed discrepancies=%d "
                "ghost_positions=%s missing_fills=%s",
                discrepancies, ghost_positions, missing_fills,
            )
            raise ReconciliationError(
                f"Reconciliation failed: {discrepancies} discrepancies found",
                context={
                    "discrepancies":  discrepancies,
                    "ghost_positions": ghost_positions,
                    "missing_fills":   missing_fills,
                },
            )

        log.info("reconciliation_clean positions=%d", len(portfolio_open_ids))
        return result

    def _get_portfolio_open_ids(self) -> set[str]:
        """Get execution_ids of all open positions in portfolio."""
        return {
            pos.execution_id
            for pos in self._portfolio._positions.values()
            if pos.status == PositionStatus.OPEN
        }
