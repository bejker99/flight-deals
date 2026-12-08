from __future__ import annotations

import sqlite3
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path

from .models import Offer

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    ts TEXT NOT NULL, day TEXT NOT NULL, source TEXT, cabin TEXT, grp TEXT,
    origin TEXT, origin_airport TEXT, destination TEXT, destination_airport TEXT,
    depart TEXT, ret TEXT, price REAL, effective_price REAL,
    airline TEXT, transfers INTEGER, link TEXT
);
CREATE INDEX IF NOT EXISTS obs_dest ON observations (destination, cabin, day);

-- najniższa (efektywna) cena znaleziona danego dnia dla kierunku + klasy
CREATE TABLE IF NOT EXISTS daily_min (
    day TEXT NOT NULL, destination TEXT NOT NULL, cabin TEXT NOT NULL, price REAL NOT NULL,
    PRIMARY KEY (day, destination, cabin)
);
CREATE TABLE IF NOT EXISTS alerts (key TEXT PRIMARY KEY, level TEXT, price REAL, ts TEXT);
CREATE TABLE IF NOT EXISTS sms_log (ts TEXT, day TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS rss_seen (guid TEXT PRIMARY KEY, ts TEXT);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS runs (ts TEXT, kind TEXT, ok INTEGER, info TEXT);
"""

OBSERVATION_RETENTION_DAYS = 30


class Database:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    # --- kv -----------------------------------------------------------------
    def get(self, k: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT v FROM kv WHERE k = ?", (k,)).fetchone()
        return row[0] if row else default

    def set(self, k: str, v: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", (k, v))
        self.conn.commit()

    # --- obserwacje cen ------------------------------------------------------
    def add_observations(self, now: datetime, items: list[tuple[Offer, float]]) -> None:
        ts, day = now.isoformat(timespec="seconds"), now.date().isoformat()
        self.conn.executemany(
            "INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (ts, day, o.source, o.cabin, o.group, o.origin, o.origin_airport,
                 o.destination, o.destination_airport, o.depart.isoformat(), o.ret.isoformat(),
                 o.price, eff, o.airline, o.transfers, o.link)
                for o, eff in items
            ],
        )
        self.conn.commit()

    def update_daily_min(self, day: date, destination: str, cabin: str, price: float) -> None:
        self.conn.execute(
            """INSERT INTO daily_min (day, destination, cabin, price) VALUES (?, ?, ?, ?)
               ON CONFLICT (day, destination, cabin) DO UPDATE SET price = MIN(price, excluded.price)""",
            (day.isoformat(), destination, cabin, price),
        )
        self.conn.commit()

    def baseline(self, destination: str, cabin: str, today: date, window_days: int,
                 min_days: int) -> float | None:
        """Mediana dziennych minimów z ostatnich `window_days` dni (bez dzisiaj)."""
        since = (today - timedelta(days=window_days)).isoformat()
        rows = self.conn.execute(
            "SELECT price FROM daily_min WHERE destination = ? AND cabin = ? AND day >= ? AND day < ?",
            (destination, cabin, since, today.isoformat()),
        ).fetchall()
        if len(rows) < min_days:
            return None
        return float(statistics.median(r[0] for r in rows))

    def prune(self, today: date) -> None:
        cutoff = (today - timedelta(days=OBSERVATION_RETENTION_DAYS)).isoformat()
        self.conn.execute("DELETE FROM observations WHERE day < ?", (cutoff,))
        self.conn.execute("DELETE FROM alerts WHERE ts < ?", (cutoff,))
        self.conn.commit()

    # --- alerty ---------------------------------------------------------------
    def last_alert_price(self, key: str) -> float | None:
        row = self.conn.execute("SELECT price FROM alerts WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def record_alert(self, key: str, level: str, price: float, now: datetime) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO alerts (key, level, price, ts) VALUES (?, ?, ?, ?)",
            (key, level, price, now.isoformat(timespec="seconds")),
        )
        self.conn.commit()

    def sms_count(self, day: date) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM sms_log WHERE day = ?", (day.isoformat(),)
        ).fetchone()[0]

    def record_sms(self, now: datetime, text: str) -> None:
        self.conn.execute("INSERT INTO sms_log VALUES (?, ?, ?)",
                          (now.isoformat(timespec="seconds"), now.date().isoformat(), text))
        self.conn.commit()

    # --- RSS --------------------------------------------------------------------
    def rss_is_seen(self, guid: str) -> bool:
        return self.conn.execute("SELECT 1 FROM rss_seen WHERE guid = ?", (guid,)).fetchone() is not None

    def rss_mark_seen(self, guid: str, now: datetime) -> None:
        self.conn.execute("INSERT OR IGNORE INTO rss_seen VALUES (?, ?)",
                          (guid, now.isoformat(timespec="seconds")))
        self.conn.commit()

    # --- przebiegi --------------------------------------------------------------
    def record_run(self, now: datetime, kind: str, ok: bool, info: str) -> None:
        self.conn.execute("INSERT INTO runs VALUES (?, ?, ?, ?)",
                          (now.isoformat(timespec="seconds"), kind, int(ok), info))
        self.conn.commit()

    def recent_runs(self, kind: str, limit: int) -> list[tuple[str, int, str]]:
        return self.conn.execute(
            "SELECT ts, ok, info FROM runs WHERE kind = ? ORDER BY ts DESC LIMIT ?", (kind, limit)
        ).fetchall()

    def best_today(self, day: date) -> list[tuple]:
        """Najtańsza oferta dzisiaj dla każdego kierunku + klasy."""
        return self.conn.execute(
            """SELECT o.destination, o.cabin, o.price, o.effective_price, o.origin_airport,
                      o.depart, o.ret, o.grp
               FROM observations o
               JOIN (SELECT destination, cabin, MIN(effective_price) AS m FROM observations
                     WHERE day = ? GROUP BY destination, cabin) b
                 ON o.destination = b.destination AND o.cabin = b.cabin AND o.effective_price = b.m
               WHERE o.day = ?
               GROUP BY o.destination, o.cabin
               ORDER BY o.grp, o.cabin, o.destination""",
            (day.isoformat(), day.isoformat()),
        ).fetchall()
