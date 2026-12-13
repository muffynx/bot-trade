"""SQLite journal: orders, equity snapshots, daily start NAV, key/value state."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,
  data TEXT
);
CREATE TABLE IF NOT EXISTS equity (
  ts TEXT NOT NULL,
  nav REAL NOT NULL,
  balance REAL,
  unrealized REAL
);
CREATE TABLE IF NOT EXISTS daily (
  day TEXT PRIMARY KEY,
  start_nav REAL NOT NULL,
  peak_balance REAL
);
CREATE TABLE IF NOT EXISTS kv (
  k TEXT PRIMARY KEY,
  v TEXT
);
CREATE TABLE IF NOT EXISTS trades (
  id TEXT PRIMARY KEY,
  instrument TEXT,
  units REAL,
  open_time TEXT,
  open_price REAL,
  close_time TEXT,
  close_price REAL,
  realized_pl REAL,
  financing REAL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(daily)")}
        if "peak_balance" not in cols:  # migrate journals created by v0.1
            self.db.execute("ALTER TABLE daily ADD COLUMN peak_balance REAL")
        self.db.commit()

    def event(self, kind: str, **data) -> None:
        self.db.execute("INSERT INTO events(ts, kind, data) VALUES (?,?,?)",
                        (_now(), kind, json.dumps(data, default=str)))
        self.db.commit()

    def equity(self, nav: float, balance: float, unrealized: float) -> None:
        self.db.execute("INSERT INTO equity VALUES (?,?,?,?)", (_now(), nav, balance, unrealized))
        self.db.commit()

    def day_start_nav(self, day: str, nav: float) -> float:
        return self.day_track(day, nav, nav)[0]

    def day_track(self, day: str, nav: float, balance: float) -> tuple[float, float]:
        """Record today's starting NAV (first call of the day) and the highest realized
        balance seen today. Returns (start_nav, peak_balance)."""
        row = self.db.execute("SELECT start_nav, peak_balance FROM daily WHERE day=?", (day,)).fetchone()
        if not row:
            self.db.execute("INSERT INTO daily VALUES (?,?,?)", (day, nav, balance))
            self.db.commit()
            return nav, balance
        start, peak = float(row[0]), float(row[1] if row[1] is not None else row[0])
        if balance > peak:
            peak = balance
            self.db.execute("UPDATE daily SET peak_balance=? WHERE day=?", (peak, day))
            self.db.commit()
        return start, peak

    def losses_between(self, start_utc: str, end_utc: str) -> int:
        """Closed trades with a net loss whose close time is in [start_utc, end_utc)."""
        row = self.db.execute(
            "SELECT COUNT(*) FROM trades WHERE close_time >= ? AND close_time < ? "
            "AND realized_pl + COALESCE(financing, 0) < 0", (start_utc, end_utc)).fetchone()
        return int(row[0])

    def get(self, k: str) -> str | None:
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return row[0] if row else None

    def set(self, k: str, v: str) -> None:
        self.db.execute("INSERT INTO kv VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
        self.db.commit()

    def set_json(self, k: str, obj) -> None:
        self.set(k, json.dumps(obj, default=str))

    def closed_trade(self, t: dict) -> None:
        """Record a trade closed at the broker (OANDA trade object)."""
        self.db.execute(
            "INSERT OR REPLACE INTO trades VALUES (?,?,?,?,?,?,?,?,?)",
            (t["id"], t.get("instrument"), float(t.get("initialUnits", 0)), t.get("openTime"),
             float(t.get("price", 0)), t.get("closeTime"), float(t.get("averageClosePrice") or 0),
             float(t.get("realizedPL") or 0), float(t.get("financing") or 0)))
        self.db.commit()
