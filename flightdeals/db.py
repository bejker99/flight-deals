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
    airline TEXT, transfers INTEGER, link TEXT,
    transfers_to INTEGER, transfers_back INTEGER, duration_to INTEGER, duration_back INTEGER, seller TEXT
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
CREATE TABLE IF NOT EXISTS verifications (ts TEXT, key TEXT, destination TEXT, cabin TEXT, data TEXT, calls INTEGER);
-- najtańsza (efektywna) oferta wg miesiąca wylotu z ostatniego skanu — "kiedy najtaniej"
CREATE TABLE IF NOT EXISTS month_min (
    destination TEXT NOT NULL, cabin TEXT NOT NULL, month TEXT NOT NULL, effective REAL, price REAL,
    depart TEXT, ret TEXT, origin_airport TEXT, ts TEXT,
    PRIMARY KEY (destination, cabin, month)
);
"""

OBSERVATION_RETENTION_DAYS = 3  # pełne oferty; historia cen jest w daily_min (bez limitu)


class Database:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(observations)")}
        for col, typ in [("transfers_to", "INTEGER"), ("transfers_back", "INTEGER"), ("duration_to", "INTEGER"),
                         ("duration_back", "INTEGER"), ("seller", "TEXT"), ("found_at", "TEXT")]:
            if col not in cols:
                self.conn.execute(f"ALTER TABLE observations ADD COLUMN {col} {typ}")
        if "calls" not in {r[1] for r in self.conn.execute("PRAGMA table_info(verifications)")}:
            self.conn.execute("ALTER TABLE verifications ADD COLUMN calls INTEGER")
        if "nobag" not in {r[1] for r in self.conn.execute("PRAGMA table_info(month_min)")}:
            self.conn.execute("ALTER TABLE month_min ADD COLUMN nobag INTEGER")
        if "long" not in {r[1] for r in self.conn.execute("PRAGMA table_info(month_min)")}:
            self.conn.execute("ALTER TABLE month_min ADD COLUMN long INTEGER")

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
            """INSERT INTO observations (ts, day, source, cabin, grp, origin, origin_airport, destination,
                   destination_airport, depart, ret, price, effective_price, airline, transfers, link,
                   transfers_to, transfers_back, duration_to, duration_back, seller, found_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (ts, day, o.source, o.cabin, o.group, o.origin, o.origin_airport,
                 o.destination, o.destination_airport, o.depart.isoformat(), o.ret.isoformat(),
                 o.price, eff, o.airline, o.transfers, o.link,
                 o.transfers_to, o.transfers_back, o.duration_to, o.duration_back, o.seller, o.found_at)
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
        self.conn.execute("DELETE FROM alerts WHERE ts < ?",
                          ((today - timedelta(days=30)).isoformat(),))
        self.conn.commit()
        self.conn.execute("VACUUM")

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

    def set_month_min(self, destination: str, cabin: str, now: datetime, rows: list[tuple]) -> None:
        """rows: (month 'YYYY-MM', effective, price, depart, ret, origin_airport, nobag, long). Zastępuje poprzedni skan.
        long = podróż w którąś stronę dłuższa niż próg dla STEAL."""
        self.conn.execute("DELETE FROM month_min WHERE destination = ? AND cabin = ?", (destination, cabin))
        self.conn.executemany(
            "INSERT INTO month_min (destination, cabin, month, effective, price, depart, ret, origin_airport, nobag, long, ts) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(destination, cabin, *r, now.isoformat()) for r in rows])
        self.conn.commit()

    def month_min(self, destination: str, cabin: str) -> list[tuple]:
        return self.conn.execute(
            "SELECT month, effective, price, depart, ret, origin_airport, COALESCE(nobag, 0), COALESCE(long, 0) FROM month_min "
            "WHERE destination = ? AND cabin = ? ORDER BY month", (destination, cabin)).fetchall()

    def latest_offers(self, destination: str, cabin: str) -> list[Offer]:
        """Oferty (najtańsze zapisane) z ostatniego skanu dla kierunku + klasy, od najtańszej "do oceny"."""
        rows = self.conn.execute(
            """SELECT source, cabin, grp, origin, origin_airport, destination, destination_airport, depart, ret,
                      price, airline, transfers, link, transfers_to, transfers_back, duration_to, duration_back,
                      seller, effective_price, found_at
               FROM observations WHERE destination = ? AND cabin = ?
                 AND ts = (SELECT ts FROM observations ORDER BY julianday(ts) DESC LIMIT 1)  -- czas z różną strefą (zima/lato)
               ORDER BY effective_price, price""",
            (destination, cabin),
        ).fetchall()
        return [
            Offer(r[0], r[1], r[2], r[3], r[4], r[5], r[6], date.fromisoformat(r[7]), date.fromisoformat(r[8]),
                  r[9], r[10] or "", r[11], r[12] or "", r[13], r[14], r[15], r[16], r[17] or "", r[19] or "")
            for r in rows
        ]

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
