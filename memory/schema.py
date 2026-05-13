from __future__ import annotations
import sqlite3
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS events (
    id              TEXT PRIMARY KEY,
    trace_id        TEXT,
    type            TEXT NOT NULL,
    source          TEXT NOT NULL,
    timestamp       TEXT NOT NULL,
    payload         TEXT NOT NULL,
    priority        INTEGER DEFAULT 1,
    created_at      TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_events_trace_id  ON events(trace_id);
CREATE INDEX IF NOT EXISTS idx_events_type      ON events(type);
CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(timestamp);

CREATE TABLE IF NOT EXISTS trade_history (
    execution_id    TEXT PRIMARY KEY,
    trace_id        TEXT,
    symbol          TEXT NOT NULL,
    direction       TEXT NOT NULL,
    size            REAL NOT NULL,
    stop_loss       REAL,
    take_profit     REAL,
    status          TEXT NOT NULL,
    order_id        TEXT,
    timestamp       TEXT NOT NULL,
    created_at      TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_trades_symbol    ON trade_history(symbol);
CREATE INDEX IF NOT EXISTS idx_trades_timestamp ON trade_history(timestamp);
"""


def init_db(db_path: Path) -> sqlite3.Connection:
    """Create DB file + apply schema. Safe to call multiple times (idempotent)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn
