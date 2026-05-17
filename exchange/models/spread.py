from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class SpreadModel:
    """
    Deterministic bid-ask spread simulation.
    spread_pct: half-spread (distance from mid to bid or ask).
    """
    spread_pct:     float = 0.0005  # 0.05% half-spread
    min_spread:     float = 0.01    # minimum spread in quote currency
    volatility_mult: float = 1.0   # multiplier for high-volatility regimes

    def ask(self, mid_price: float) -> float:
        """Best ask = mid + half_spread."""
        half = max(self.min_spread, mid_price * self.spread_pct * self.volatility_mult)
        return mid_price + half

    def bid(self, mid_price: float) -> float:
        """Best bid = mid - half_spread."""
        half = max(self.min_spread, mid_price * self.spread_pct * self.volatility_mult)
        return mid_price - half

    def effective_spread(self, mid_price: float) -> float:
        return self.ask(mid_price) - self.bid(mid_price)
