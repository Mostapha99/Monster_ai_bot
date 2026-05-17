from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from typing import Iterator


@dataclass(frozen=True)
class FillSlice:
    """One deterministic partial fill slice."""
    size:         float
    price:        float
    slippage_pct: float
    fill_index:   int     # 0-based position in fill sequence


@dataclass(frozen=True)
class PartialFillConfig:
    """
    Config for how an order gets filled.
    All fields deterministic — no randomness.
    """
    num_fills:      int   = 1      # 1 = single fill (instant)
    size_split:     str   = "equal"  # "equal" | "front_loaded" | "back_loaded"
    price_drift_pct: float = 0.0   # price drift between fills (deterministic)

    def __post_init__(self):
        if self.num_fills < 1:
            raise ValueError(f"num_fills must be >= 1, got {self.num_fills}")
        if self.size_split not in ("equal", "front_loaded", "back_loaded"):
            raise ValueError(f"Unknown size_split: {self.size_split}")


class PartialFillEngine:
    """
    Generates deterministic fill slices for an order.
    Same config + same order = same slices every run.
    No mutable state — pure function semantics.
    """

    def __init__(self, config: PartialFillConfig | None = None) -> None:
        self._cfg = config or PartialFillConfig()

    def generate_fills(
        self,
        total_size:   float,
        entry_price:  float,
        slippage_pct: float,
    ) -> list[FillSlice]:
        """
        Returns ordered list of FillSlice.
        Total size of all slices == total_size exactly (no rounding drift).
        """
        sizes  = self._split_sizes(total_size)
        slices = []
        for i, size in enumerate(sizes):
            # Deterministic price drift per fill index
            drift  = self._cfg.price_drift_pct * i
            price  = entry_price * (1 + slippage_pct + drift)
            slices.append(FillSlice(
                size=round(size, 8),
                price=round(price, 8),
                slippage_pct=round(slippage_pct + drift, 8),
                fill_index=i,
            ))
        return slices

    def _split_sizes(self, total: float) -> list[float]:
        n = self._cfg.num_fills
        if n == 1:
            return [total]

        if self._cfg.size_split == "equal":
            base  = total / n
            sizes = [base] * (n - 1)
            sizes.append(total - sum(sizes))  # last absorbs rounding
            return sizes

        if self._cfg.size_split == "front_loaded":
            # First fill gets half, rest split equally
            first  = total * 0.5
            remain = (total - first) / (n - 1)
            sizes  = [first] + [remain] * (n - 2)
            sizes.append(total - sum(sizes))
            return sizes

        # back_loaded: last fill gets half
        last   = total * 0.5
        front  = (total - last) / (n - 1)
        sizes  = [front] * (n - 2) + [last]
        sizes.insert(0, total - sum(sizes))
        return sizes
