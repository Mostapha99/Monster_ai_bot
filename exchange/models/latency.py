from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class LatencyModel:
    """
    Deterministic latency simulation.
    No randomness — latency is fixed per config.
    For seeded variation use LatencyModel.with_seed().
    """
    base_ms:    float = 50.0    # base round-trip latency
    jitter_ms:  float = 0.0     # deterministic jitter (add seed for variation)
    seed:       int   = 0       # seed for reproducible jitter

    def calculate_ms(self, order_index: int = 0) -> float:
        """
        Deterministic latency per order.
        order_index: position in sequence (0, 1, 2...) for jitter variation.
        Same seed + same index = same latency every run.
        """
        if self.jitter_ms == 0.0:
            return self.base_ms
        # Deterministic hash-based jitter — no random module
        h = hash((self.seed, order_index)) % 1000
        jitter = (h / 1000.0) * self.jitter_ms
        return self.base_ms + jitter

    @classmethod
    def fixed(cls, ms: float) -> "LatencyModel":
        """No jitter — exactly ms every time."""
        return cls(base_ms=ms, jitter_ms=0.0)

    @classmethod
    def with_seed(cls, base_ms: float, jitter_ms: float,
                  seed: int) -> "LatencyModel":
        """Reproducible jitter — same seed = same sequence."""
        return cls(base_ms=base_ms, jitter_ms=jitter_ms, seed=seed)
