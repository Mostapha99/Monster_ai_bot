from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class SlippageModel:
    """
    Deterministic slippage calculation.
    No randomness — same inputs = same slippage always.

    Formula: slippage = base_pct + size_impact * (size / reference_size)
    Large orders have proportionally more slippage (market impact).
    """
    base_pct:        float = 0.001   # 0.1% base slippage
    size_impact:     float = 0.0001  # additional per unit above reference
    reference_size:  float = 100.0   # size at which impact starts scaling
    max_slippage_pct: float = 0.05   # hard cap — never exceed 5%

    def calculate(self, size: float, price: float) -> float:
        """
        Returns slippage as fraction (e.g. 0.002 = 0.2%).
        Always positive (buy pays more, sell receives less).
        """
        impact    = self.size_impact * max(0.0, size - self.reference_size)
        slippage  = self.base_pct + impact
        return min(slippage, self.max_slippage_pct)

    def apply(self, price: float, size: float, is_buy: bool) -> float:
        """Returns fill price after slippage."""
        slip = self.calculate(size, price)
        return price * (1 + slip) if is_buy else price * (1 - slip)
