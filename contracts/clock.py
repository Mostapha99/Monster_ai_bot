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
    """Deterministic clock for testing and replay."""
    def __init__(self, start_time: datetime):
        self._current = start_time

    def now(self) -> datetime:
        return self._current

    def advance(self, seconds: int) -> None:
        self._current += timedelta(seconds=seconds)
