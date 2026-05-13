from __future__ import annotations
import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from contracts.clock import SystemClock, LiveClock

_clock: SystemClock = LiveClock()


def set_clock(clock: SystemClock) -> None:
    """Inject SystemClock — called by Container. Never use datetime.now() directly."""
    global _clock
    _clock = clock


class StructuredFormatter(logging.Formatter):
    """
    Emits one JSON object per line.
    Production path: no plain text, no color codes.
    """
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": _clock.now().isoformat(),
            "level":     record.levelname,
            "module":    record.name,
            "message":   record.getMessage(),
        }
        # Propagate trace_id if attached to the record
        if hasattr(record, "trace_id"):
            entry["trace_id"] = str(record.trace_id)
        if hasattr(record, "event_type"):
            entry["event_type"] = record.event_type
        if hasattr(record, "duration_ms"):
            entry["duration_ms"] = record.duration_ms
        if hasattr(record, "error_code"):
            entry["error_code"] = record.error_code
        if hasattr(record, "context"):
            entry["context"] = record.context
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def setup_logging(level: str = "INFO", structured: bool = True) -> None:
    """
    Configure root logger.
    structured=True  → JSON (production)
    structured=False → human-readable (local dev)
    """
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    if root.handlers:
        root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    if structured:
        handler.setFormatter(StructuredFormatter())
    else:
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-8s %(name)-30s %(message)s"
        ))
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


class BoundLogger:
    """
    Logger with pre-bound fields (trace_id, module).
    Use inside modules for consistent structured output.
    """
    def __init__(self, name: str, trace_id: UUID | None = None) -> None:
        self._log = logging.getLogger(name)
        self._trace_id = trace_id

    def _extra(self, **kwargs) -> dict:
        extra = {}
        if self._trace_id:
            extra["trace_id"] = self._trace_id
        extra.update(kwargs)
        return extra

    def info(self, msg: str, **kwargs) -> None:
        self._log.info(msg, extra=self._extra(**kwargs))

    def warning(self, msg: str, **kwargs) -> None:
        self._log.warning(msg, extra=self._extra(**kwargs))

    def error(self, msg: str, **kwargs) -> None:
        self._log.error(msg, extra=self._extra(**kwargs))

    def debug(self, msg: str, **kwargs) -> None:
        self._log.debug(msg, extra=self._extra(**kwargs))

    def critical(self, msg: str, **kwargs) -> None:
        self._log.critical(msg, extra=self._extra(**kwargs))

    def with_trace(self, trace_id: UUID) -> "BoundLogger":
        return BoundLogger(self._log.name, trace_id=trace_id)
