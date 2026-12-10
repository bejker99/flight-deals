"""Osobiste alerty z bota Kapitana Okazji: „okazje z Twojego lotniska w Twoim budżecie”.

Ustawienia zbiera serwer (worker/src/kapitan.js) i trzyma w KV. Tu, po każdym skanie: pobieramy subskrypcje
(/api/subs z PIN-em), dla każdej osoby szukamy okazji tylko z jej lotnisk (te same progi co kanał, ceny do 72 h),
w jej budżecie i z jej kierunków, i wysyłamy przez bota (KAPITAN_BOT_TOKEN). Bez powtórek: ta sama trasa znowu
dopiero po 14 dniach albo gdy jest wyraźnie taniej. Najwyżej kilka wiadomości dziennie, nie w nocy.
Kto zablokował bota (403), tego subskrypcję usuwamy na serwerze.
"""
from __future__ import annotations

import html
import logging
import time
from datetime import datetime, timedelta

import requests

from . import public
from .db import Database
from .deals import find_deal, typical_price
from .models import Deal
from .notify import STALE_HOURS, is_stale

log = logging.getLogger(__name__)

GROUP_KEYS = {"e": "europe", "a": "asia", "w": "world"}
SCHEMA = "CREATE TABLE IF NOT EXISTS personal_sent (chat_id TEXT, dest TEXT, price REAL, ts TEXT)"
API = "https://api.telegram.org/bot{token}/{method}"


def fetch_subs(cfg: dict, pin: str, session=requests) -> list[dict]:
    url = cfg.get("search", {}).get("api_url", "").rstrip("/")
    r = session.post(url + "/api/subs", json={"pin": pin}, timeout=30)
    data = r.json()
    if r.status_code != 200 or "subs" not in data:
        raise RuntimeError(f"Subskrypcje: {data.get('error') or r.status_code}")
    return data["subs"]


def remove_subs(cfg: dict, pin: str, ids: list[str], session=requests) -> None:
    url = cfg.get("search", {}).get("api_url", "").rstrip("/")
    session.post(url + "/api/subs-remove", json={"pin": pin, "chat_ids": ids}, timeout=30)


def candidates(cfg: dict, db: Database, airports: frozenset, groups: str, now: datetime) -> list[Deal]:
    """Okazje (🔥/👀) z tych lotnisk, ze świeżą ceną, w wybranych grupach - od najlepszej."""
    stale = cfg.get("freshness", {}).get("stale_hours", STALE_HOURS)
    hist = cfg["history"]
    out = []
    for letter in groups:
        gkey = GROUP_KEYS.get(letter)
        group = cfg["groups"].get(gkey or "")
        if not group or "economy" not in group.get("cabins", ["economy"]):
            continue
        for dest in group["destinations"]:
            offers = [o for o in db.latest_offers(dest, "economy")
                      if o.origin in airports and not is_stale(o, now, stale)]
            if not offers:
                continue
            baseline = db.baseline(dest, "economy", now.date(), hist["window_days"], hist["min_days"])
            deal = find_deal(cfg, gkey, dest, "economy", offers, baseline,
                             typical_price(cfg, db, dest, "economy", now.date()))
            if deal is not None and deal.level in ("steal", "good"):
                out.append(deal)
    usual = lambda d: (d.typical or d.baseline or d.offer.price)
    return sorted(out, key=lambda d: (d.level != "steal", d.offer.price / usual(d)))


def _already(db: Database, chat: str, deal: Deal, now: datetime, repeat_days: int) -> bool:
    row = db.conn.execute("SELECT price, ts FROM personal_sent WHERE chat_id = ? AND dest = ? ORDER BY ts DESC LIMIT 1",
                          (chat, deal.offer.destination)).fetchone()
    if not row:
        return False
    fresh = now - datetime.fromisoformat(row[1]) < timedelta(days=repeat_days)
    return fresh and deal.offer.price > row[0] * 0.9  # znowu tylko, gdy co najmniej 10% taniej


def message(cfg: dict, deals: list[Deal], now: datetime) -> str:
    blocks = []
    for d in deals:
        f = public.facts(cfg, d, now)
        keep = [f[0]] + [x for x in f[1:] if x.startswith(("✈️", "🎒", "🧳", "📉", "⚠️", "✅", "🕒"))][:4]
        blocks.append("\n".join([public.title(cfg, d), *keep, public.buy(d.offer, "osobisty")]))
    head = "🎯 <b>Okazja dla Ciebie</b>" if len(deals) == 1 else f"🎯 <b>Okazje dla Ciebie ({len(deals)})</b>"
    foot = [public.AD_NOTE, "<i>Zmiana ustawień: /ustawienia · wyłączenie: /stop</i>"]
    return "\n\n".join([head, *blocks, "\n".join(foot)])


def run(cfg: dict, db: Database, env: dict, now: datetime, session=requests) -> dict:
    """Jeden przebieg po skanie. Zwraca liczby do logu."""
    pc = cfg.get("personal", {})
    token, pin = env.get("KAPITAN_BOT_TOKEN"), env.get("SEARCH_PIN")
    done = {"subs": 0, "sent": 0, "removed": 0}
    if not pc.get("enabled", True) or not token or not pin or not cfg.get("search", {}).get("api_url"):
        return done
    start, end = pc.get("hours", [8, 22])
    if not start <= now.hour < end:
        return done
    subs = fetch_subs(cfg, pin, session)
    done["subs"] = len(subs)
    if not subs:
        return done
    db.conn.execute(SCHEMA)
    day = now.date().isoformat()
    cache: dict = {}
    gone = []
    for s in subs:
        chat = str(s.get("chat_id", ""))
        airports = frozenset(s.get("a") or [])
        groups = "".join(sorted(set(s.get("g") or "")))
        if not chat or not airports or not groups:
            continue
        today = db.conn.execute("SELECT COUNT(DISTINCT ts) FROM personal_sent WHERE chat_id = ? AND substr(ts, 1, 10) = ?",
                                (chat, day)).fetchone()[0]
        if today >= pc.get("max_messages_per_day", 3):
            continue
        key = (airports, groups)
        if key not in cache:
            cache[key] = candidates(cfg, db, airports, groups, now)
        budget = float(s.get("b") or 0)
        picks = [d for d in cache[key] if (not budget or d.offer.price <= budget)
                 and not _already(db, chat, d, now, pc.get("repeat_days", 14))][:pc.get("max_per_message", 3)]
        if not picks:
            continue
        status = _send(token, chat, message(cfg, picks, now), session)
        if status == "ok":
            ts = now.isoformat(timespec="seconds")
            db.conn.executemany("INSERT INTO personal_sent (chat_id, dest, price, ts) VALUES (?, ?, ?, ?)",
                                [(chat, d.offer.destination, d.offer.price, ts) for d in picks])
            db.conn.commit()
            done["sent"] += 1
        elif status == "gone":
            gone.append(chat)
        time.sleep(pc.get("pause", 0.05))  # Telegram: do ~30 wiadomości na sekundę
    if gone:
        try:
            remove_subs(cfg, pin, gone, session)
            done["removed"] = len(gone)
        except Exception as exc:  # noqa: BLE001
            log.warning("Nie udało się usunąć subskrypcji: %s", exc)
    return done


def _send(token: str, chat: str, text: str, session=requests) -> str:
    """ok / gone (bot zablokowany, konto usunięte) / error."""
    params = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    for _ in range(2):
        try:
            data = session.post(API.format(token=token, method="sendMessage"), json=params, timeout=30).json()
        except Exception as exc:  # noqa: BLE001
            log.warning("Bot Kapitana: %s", exc)
            return "error"
        if data.get("ok"):
            return "ok"
        code, desc = data.get("error_code"), str(data.get("description", ""))
        if code == 429:
            time.sleep(min(int((data.get("parameters") or {}).get("retry_after", 1)), 30) + 1)
            continue
        if code == 403 or "chat not found" in desc or "user is deactivated" in desc:
            return "gone"
        log.warning("Bot Kapitana: %s", desc)
        return "error"
    return "error"
