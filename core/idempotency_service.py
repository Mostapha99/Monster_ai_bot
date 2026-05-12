from __future__ import annotations
import logging

from contracts.errors import DuplicateExecutionError
from contracts.models import ExecutableTrade

log = logging.getLogger(__name__)


class IdempotencyService:
    """
    In-memory duplicate prevention for Phase 0.
    Evolution path: in-memory set → Redis with TTL
    """

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def check_and_register(self, trade: ExecutableTrade) -> None:
        """
        Raises DuplicateExecutionError if key was seen before.
        Registers the key on success.
        """
        key = trade.idempotency_key
        if key in self._seen:
            log.warning("duplicate_execution_prevented key=%s", key)
            raise DuplicateExecutionError(
                f"Duplicate execution prevented: {key}",
                context={"idempotency_key": key},
            )
        self._seen.add(key)
        log.debug("idempotency_registered key=%s", key)

    def clear(self) -> None:
        """For testing only."""
        self._seen.clear()
