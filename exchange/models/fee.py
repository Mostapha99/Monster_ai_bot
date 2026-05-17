from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class FeeModel:
    """
    Deterministic trading fee calculation.
    maker_pct: fee when providing liquidity (limit orders)
    taker_pct: fee when taking liquidity (market orders)
    """
    taker_pct: float = 0.001   # 0.1% taker fee (market orders)
    maker_pct: float = 0.0005  # 0.05% maker fee (limit orders)
    min_fee:   float = 0.0     # minimum fee per order

    def calculate(self, notional: float, is_taker: bool = True) -> float:
        """Returns fee in quote currency. notional = fill_price * size."""
        pct = self.taker_pct if is_taker else self.maker_pct
        return max(self.min_fee, notional * pct)

    def net_pnl(self, gross_pnl: float, notional: float,
                is_taker: bool = True) -> float:
        """PnL after fees."""
        return gross_pnl - self.calculate(notional, is_taker)
