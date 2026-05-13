from __future__ import annotations
import csv
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


@dataclass(frozen=True)
class HistoricalTick:
    symbol:    str
    price:     float
    volume:    float
    timestamp: datetime

    def to_event_payload(self) -> dict:
        return {
            "symbol":    self.symbol,
            "price":     self.price,
            "volume":    self.volume,
            "timestamp": self.timestamp.isoformat(),
        }


class HistoricalLoader:
    """
    Loads historical market ticks from file or in-memory data.
    Supported formats: JSON, CSV, list of dicts.

    Rules:
    - All ticks must be sorted ascending by timestamp
    - No network calls — local data only
    - Deterministic: same file = same sequence every run
    """

    @staticmethod
    def from_json(path: Path) -> list[HistoricalTick]:
        with open(path) as f:
            raw = json.load(f)
        return HistoricalLoader._parse_list(raw)

    @staticmethod
    def from_csv(path: Path) -> list[HistoricalTick]:
        """
        CSV format: timestamp,symbol,price,volume
        timestamp: ISO 8601 string
        """
        ticks = []
        with open(path) as f:
            reader = csv.DictReader(f)
            for row in reader:
                ticks.append(HistoricalLoader._parse_row(row))
        return sorted(ticks, key=lambda t: t.timestamp)

    @staticmethod
    def from_list(data: list[dict]) -> list[HistoricalTick]:
        return HistoricalLoader._parse_list(data)

    @staticmethod
    def generate_synthetic(
        symbol: str,
        start: datetime,
        count: int,
        interval_sec: int = 60,
        base_price: float = 100.0,
        price_deltas: list[float] | None = None,
    ) -> list[HistoricalTick]:
        """
        Generate fully deterministic synthetic ticks.
        price_deltas: explicit list of price changes (no randomness).
        If None: flat price (all deltas = 0).
        """
        from datetime import timedelta

        if price_deltas is None:
            price_deltas = [0.0] * count
        if len(price_deltas) < count:
            price_deltas = price_deltas + [0.0] * (count - len(price_deltas))

        ticks = []
        price = base_price
        ts = start
        for i in range(count):
            price += price_deltas[i]
            ticks.append(HistoricalTick(
                symbol=symbol,
                price=round(price, 6),
                volume=1000.0 + i * 10,   # deterministic volume
                timestamp=ts,
            ))
            ts += timedelta(seconds=interval_sec)
        return ticks

    @staticmethod
    def _parse_list(data: list[dict]) -> list[HistoricalTick]:
        ticks = [HistoricalLoader._parse_row(row) for row in data]
        return sorted(ticks, key=lambda t: t.timestamp)

    @staticmethod
    def _parse_row(row: dict) -> HistoricalTick:
        ts_raw = row["timestamp"]
        ts = (
            datetime.fromisoformat(ts_raw)
            if isinstance(ts_raw, str)
            else datetime.fromtimestamp(float(ts_raw), tz=timezone.utc)
        )
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return HistoricalTick(
            symbol=str(row["symbol"]),
            price=float(row["price"]),
            volume=float(row.get("volume", 1000.0)),
            timestamp=ts,
        )
