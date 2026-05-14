from __future__ import annotations
import asyncio
import json
import logging
import sqlite3
import threading
from pathlib import Path

from contracts.models import MonsterEvent
from contracts.errors import MemoryUnavailableError
from core.event_bus import EventBus
from memory.schema import init_db

log = logging.getLogger(__name__)

DEFAULT_DB_PATH = Path("monster.db")
WRITE_TIMEOUT   = 5.0   # seconds before a write is considered failed


class MemorySystem:
    """
    Single source of truth for all historical state.
    - Subscribes to every event tagged memory=True
    - Writes are async — never block the event pipeline
    - Write failure → log + continue (non-blocking)
    - No module writes here directly — only via events
    
    Evolution: SQLite (MVP) → PostgreSQL + Vector DB
    """

    def __init__(
        self,
        event_bus: EventBus,
        db_path: Path = DEFAULT_DB_PATH,
    ) -> None:
        self._bus     = event_bus
        self._db_path = db_path
        self._conn: sqlite3.Connection | None = None
        self._ready   = False
        self._lock    = threading.Lock()   # serialize concurrent thread writes

        self._bus.subscribe_all(self._on_event)

    def start(self) -> None:
        """Initialize DB connection. Call during lifecycle startup."""
        try:
            self._conn  = init_db(self._db_path)
            self._ready = True
            log.info("memory_started db=%s", self._db_path)
        except Exception as exc:
            log.critical("memory_start_failed error=%s", exc)
            raise MemoryUnavailableError(f"Cannot open DB: {exc}")

    def stop(self) -> None:
        """Flush and close. Call during graceful shutdown."""
        if self._conn:
            try:
                self._conn.commit()
                self._conn.close()
                log.info("memory_stopped")
            except Exception as exc:
                log.error("memory_stop_error error=%s", exc)
        self._ready = False

    async def _on_event(self, event: MonsterEvent) -> None:
        """Persist every event tagged memory=True. Non-blocking on failure."""
        if not event.memory:
            return
        if not self._ready:
            log.warning("memory_not_ready event_type=%s dropped", event.type)
            return

        try:
            await asyncio.wait_for(
                asyncio.get_event_loop().run_in_executor(None, self._write_event, event),
                timeout=WRITE_TIMEOUT,
            )
        except asyncio.TimeoutError:
            log.error("memory_write_timeout event_type=%s", event.type)
        except Exception as exc:
            log.error("memory_write_failed event_type=%s error=%s", event.type, exc)
        # Never raise — write failure is non-blocking

    def _write_event(self, event: MonsterEvent) -> None:
        """Synchronous DB write — runs in executor thread. Lock prevents concurrent access."""
        with self._lock:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO events
                    (id, trace_id, type, source, timestamp, payload, priority)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(event.id),
                    str(event.trace_id) if event.trace_id else None,
                    event.type,
                    event.source,
                    event.timestamp.isoformat(),
                    json.dumps(event.payload),
                    int(event.priority),
                ),
            )

            # Specialised write for execution results
            if event.type == "execution_order_placed_event":
                self._write_trade(event)

            self._conn.commit()
            log.debug("memory_written event_type=%s id=%s", event.type, event.id)

    def _write_trade(self, event: MonsterEvent) -> None:
        p = event.payload
        self._conn.execute(
            """
            INSERT OR IGNORE INTO trade_history
                (execution_id, trace_id, symbol, direction,
                 size, status, order_id, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                p.get("execution_id", ""),
                str(event.trace_id) if event.trace_id else None,
                p.get("symbol", ""),
                p.get("direction", ""),
                0.0,            # size not in execution event — enriched later
                p.get("status", ""),
                p.get("order_id", ""),
                event.timestamp.isoformat(),
            ),
        )

    # ── Query API ─────────────────────────────────────────────────────────────

    def get_events_by_trace(self, trace_id: str) -> list[dict]:
        """Return all events for a given trace_id, ordered by timestamp."""
        if not self._ready:
            raise MemoryUnavailableError("Memory not started")
        rows = self._conn.execute(
            "SELECT * FROM events WHERE trace_id = ? ORDER BY timestamp",
            (trace_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_recent_trades(self, limit: int = 20) -> list[dict]:
        """Return the most recent completed trades."""
        if not self._ready:
            raise MemoryUnavailableError("Memory not started")
        rows = self._conn.execute(
            "SELECT * FROM trade_history ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def count_events(self, event_type: str | None = None) -> int:
        if not self._ready:
            raise MemoryUnavailableError("Memory not started")
        if event_type:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM events WHERE type = ?", (event_type,)
            ).fetchone()
        else:
            row = self._conn.execute("SELECT COUNT(*) FROM events").fetchone()
        return row[0]
