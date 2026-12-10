"""Wpisy z okazjami na publicznym kanale: zapis, oznaczanie „nieaktualne” i statystyki do strony.

Po każdym skanie sprawdzamy okazje z ostatnich dni: jeśli w aktualnych danych nie ma już nic w podobnej cenie
(dwa skany z rzędu, żeby jedna dziura w danych nie oznaczyła żywej okazji), bot edytuje wpis na kanale:
przekreśla nagłówek i dopisuje „❌ Nieaktualne”. Edycja nie wysyła powiadomienia.
"""
from __future__ import annotations

import html
import logging
from datetime import datetime, timedelta

from .db import Database
from .models import Deal

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS channel_posts (
    msg_id INTEGER, ts TEXT, kind TEXT, dest TEXT, cabin TEXT, origin TEXT, depart TEXT, ret TEXT,
    price REAL, usual REAL, title TEXT, status TEXT DEFAULT 'live', misses INTEGER DEFAULT 0, info TEXT);
CREATE TABLE IF NOT EXISTS channel_msgs (msg_id INTEGER PRIMARY KEY, text TEXT);
"""

TOLERANCE = 0.10   # aktualna cena do 10% wyżej = okazja nadal żyje
MISSES = 2         # tyle skanów z rzędu bez podobnej ceny, zanim oznaczymy wpis


def _table(db: Database) -> None:
    db.conn.executescript(SCHEMA)


def track(db: Database, msg_id: int | None, text: str, deals: list[tuple[Deal, str]], now: datetime,
          kind: str = "deal") -> None:
    """Zapisz wysłany wpis: deals = [(okazja, jej nagłówek w treści wpisu)]. Bez numeru wiadomości tylko do statystyk."""
    _table(db)
    ts = now.isoformat(timespec="seconds")
    for deal, title in deals:
        o = deal.offer
        usual = deal.typical or deal.baseline
        db.conn.execute(
            "INSERT INTO channel_posts (msg_id, ts, kind, dest, cabin, origin, depart, ret, price, usual, title, status)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (msg_id, ts, kind, o.destination, o.cabin, o.origin_airport, o.depart.isoformat(), o.ret.isoformat(),
             o.price, usual if usual and usual > o.price else None, title,
             "live" if msg_id and title else "untracked"))
    if msg_id:
        db.conn.execute("INSERT OR REPLACE INTO channel_msgs (msg_id, text) VALUES (?, ?)", (msg_id, text))
    db.conn.commit()


def _note(price: float, current: float, exact: float | None, now: datetime) -> str:
    when = f"od {now:%d.%m}, {now:%H:%M}"
    if exact is not None:
        why = f"w tym terminie już {exact:.0f} zł"
    else:
        why = f"ta cena zniknęła, teraz najtaniej {current:.0f} zł"
    return f"❌ <b>Nieaktualne</b> {when} - {why}"


def mark(text: str, title: str, note: str) -> str | None:
    """Przekreśl nagłówek okazji i dopisz pod nim notkę. None = nagłówka nie ma w treści (już oznaczony)."""
    if title not in text:
        return None
    return text.replace(title, f"<s>{title}</s>\n{note}", 1)


def check(cfg: dict, db: Database, channel, now: datetime) -> int:
    """Po skanie: oznacz wpisy z okazjami, których już nie ma. Zwraca liczbę oznaczonych okazji."""
    ch = cfg.get("channel", {})
    if channel is None or not getattr(channel, "enabled", False) or not ch.get("expire", True):
        return 0
    _table(db)
    since = (now - timedelta(days=ch.get("expire_days", 10))).isoformat(timespec="seconds")
    fresh = (now - timedelta(minutes=20)).isoformat(timespec="seconds")
    rows = db.conn.execute(
        "SELECT rowid, msg_id, dest, cabin, origin, depart, ret, price, title, misses FROM channel_posts "
        "WHERE status = 'live' AND ts >= ? AND ts < ? ORDER BY ts", (since, fresh)).fetchall()
    marked = 0
    for rowid, msg_id, dest, cabin, origin, depart, ret, price, title, misses in rows:
        if depart < now.date().isoformat():
            db.conn.execute("UPDATE channel_posts SET status = 'past' WHERE rowid = ?", (rowid,))
            continue
        offers = db.latest_offers(dest, cabin)
        if not offers:  # brak danych z tego skanu (błąd albo kierunek spoza stałej listy) - nic nie wiemy
            continue
        current = min(o.price for o in offers)
        if current <= price * (1 + TOLERANCE):
            if misses:
                db.conn.execute("UPDATE channel_posts SET misses = 0 WHERE rowid = ?", (rowid,))
            continue
        if misses + 1 < MISSES:
            db.conn.execute("UPDATE channel_posts SET misses = ? WHERE rowid = ?", (misses + 1, rowid))
            continue
        exact = next((o.price for o in offers if o.origin_airport == origin and o.depart.isoformat() == depart
                      and o.ret.isoformat() == ret), None)
        row = db.conn.execute("SELECT text FROM channel_msgs WHERE msg_id = ?", (msg_id,)).fetchone()
        note = _note(price, current, exact, now)
        new = mark(row[0], title, note) if row else None
        if new is None:
            db.conn.execute("UPDATE channel_posts SET status = 'gone', info = 'brak nagłówka' WHERE rowid = ?", (rowid,))
            continue
        if channel.edit(msg_id, new):
            db.conn.execute("UPDATE channel_msgs SET text = ? WHERE msg_id = ?", (new, msg_id))
            db.conn.execute("UPDATE channel_posts SET status = 'gone', info = ? WHERE rowid = ?",
                            (html.unescape(note), rowid))
            marked += 1
            log.info("Kanał: oznaczono jako nieaktualne %s %s (%.0f zł, teraz %.0f zł)", dest, cabin, price, current)
    db.conn.commit()
    return marked


def stats(db: Database) -> dict:
    """Do strony: ile okazji poszło na kanał, od kiedy i o ile średnio taniej niż zwykle."""
    _table(db)
    n, first = db.conn.execute("SELECT COUNT(*), MIN(ts) FROM channel_posts").fetchone()
    drops = [1 - p / u for p, u in db.conn.execute(
        "SELECT price, usual FROM channel_posts WHERE usual IS NOT NULL AND usual > price")]
    return {"count": n or 0, "since": first or "", "avg_drop": sum(drops) / len(drops) if drops else None,
            "gone": db.conn.execute("SELECT COUNT(*) FROM channel_posts WHERE status = 'gone'").fetchone()[0]}
