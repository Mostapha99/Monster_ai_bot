from abc import ABC, abstractmethod
from datetime import datetime, timezone, timedelta


class SystemClock(ABC):
    """
    Single source of time for the entire system.
    No module calls datetime.now() directly — ever.
    """
    @abstractmethod
    def now(self) -> datetime: ...


class LiveClock(SystemClock):
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class ReplayClock(SystemClock):
    """
    Deterministic clock for testing and replay.

    Rules:
    - Time only moves when explicitly advanced
    - Same sequence of advance() calls = identical timestamps
    - No randomness, no wall-clock dependency
    """
    def __init__(self, start_time: datetime) -> None:
        if start_time.tzinfo is None:
            raise ValueError("ReplayClock requires timezone-aware datetime")
        self._current = start_time
        self._tick_count: int = 0

    def now(self) -> datetime:
        return self._current

    def advance(self, seconds: int) -> None:
        """Move clock forward by N seconds."""
        if seconds < 0:
            raise ValueError(f"Cannot advance clock backwards: {seconds}")
        self._current += timedelta(seconds=seconds)
        self._tick_count += 1

    def advance_to(self, target: datetime) -> None:
        """Jump clock to a specific datetime (must be in the future)."""
        if target < self._current:
            raise ValueError(
                f"Cannot advance to past: {target} < {self._current}"
            )
        self._current = target

    @property
    def tick_count(self) -> int:
        """How many times advance() was called — useful for determinism checks."""
        return self._tick_count

    def snapshot(self) -> dict:
        """Serializable state — for replay checkpointing."""
        return {
            "current": self._current.isoformat(),
            "tick_count": self._tick_count,
        }

    @classmethod
    def from_snapshot(cls, snap: dict) -> "ReplayClock":
        return cls(start_time=datetime.fromisoformat(snap["current"]))
