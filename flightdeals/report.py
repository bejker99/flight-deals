"""Cotygodniowy raport na Twój prywatny Telegram (poniedziałek rano): co poszło w świat i co zarobiło.

Nasze liczby (okazje, posty na Instagramie/Threads, reelsy) są w bazie. Sprzedaż bierzemy z API statystyk
Travelpayouts (statistics/v1). Jego pola sprawdzamy raz (get_fields_list) i zapisujemy w bazie (kv
tp_stats_fields), a zapytanie składamy z pól, które naprawdę są. Gdy API odmówi, raport idzie bez sprzedaży,
a powód zostaje w kv tp_stats_err.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import date, datetime, timedelta

import requests

from .db import Database

log = logging.getLogger(__name__)

STATS = "https://api.travelpayouts.com/statistics/v1"
# pola sprawdzone w get_fields_list (10.12.2026): date, created_at_day, paid_profit_eur, processing_profit_eur,
# price_eur, campaign_name_en, state (paid/processing/cancelled), sub_id, type (action = rezerwacja), is_bot.
# execute_query wymaga filtra po polu "date" (inaczej HTTP 400 "filter by date is absent").
DATE_FIELDS = ("date", "created_at_day", "booked_at", "created_at")
PROFIT_FIELDS = ("paid_profit_eur", "paid_profit_usd", "paid_profit", "profit")
PENDING_FIELDS = ("processing_profit_eur", "processing_profit_usd")
PRICE_FIELDS = ("price_eur", "price_usd", "price")
NAME_FIELDS = ("campaign_name_en", "campaign_name", "campaign_id")
STATE_FIELDS = ("state", "action_state")


META = {"name", "type", "description", "title", "format"}


def _names(raw) -> list[str]:
    """Nazwy pól z odpowiedzi get_fields_list (format nieznany: lista nazw, {pole: typ} albo [{name, type}])."""
    out = []

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("name"), str):
                out.append(x["name"])
                return  # opis jednego pola (typ, filtry) - dalej nie schodzimy
            for k, v in x.items():
                if k in META:
                    continue
                if isinstance(v, str) or (isinstance(v, dict) and "type" in v and "name" not in v):
                    out.append(k)
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                out.append(v) if isinstance(v, str) else walk(v)
    walk(raw)
    return list(dict.fromkeys(out))


def fields(db: Database, token: str, session=None) -> list[str]:
    cached = db.get("tp_stats_fields")
    if cached:
        return _names(json.loads(cached))
    r = (session or requests).get(f"{STATS}/get_fields_list", headers={"X-Access-Token": token}, timeout=30)
    if r.status_code != 200:
        raise ValueError(f"get_fields_list: HTTP {r.status_code} {r.text[:200]}")
    data = r.json()
    db.set("tp_stats_fields", json.dumps(data, ensure_ascii=False)[:20000])
    return _names(data)


def sales(db: Database, token: str, since: date, until: date, session=None) -> list[dict] | None:
    """Akcje (rezerwacje) z okresu albo None, gdy się nie da."""
    try:
        have = fields(db, token, session)
        pick = lambda opts: next((f for f in opts if f in have), None)  # noqa: E731
        when, profit, pend, price, name, state = (pick(DATE_FIELDS), pick(PROFIT_FIELDS), pick(PENDING_FIELDS),
                                                  pick(PRICE_FIELDS), pick(NAME_FIELDS), pick(STATE_FIELDS))
        if not when:
            raise ValueError(f"brak pola daty wśród: {have[:40]}")
        want = [f for f in (when, profit, pend, price, name, state, "sub_id" if "sub_id" in have else None) if f]
        filters = [{"field": when, "op": "ge", "value": since.isoformat()},
                   {"field": when, "op": "lt", "value": until.isoformat()}]
        if "type" in have:
            filters.append({"field": "type", "op": "eq", "value": "action"})  # tylko rezerwacje, bez kliknięć
        if "is_bot" in have:
            filters.append({"field": "is_bot", "op": "eq", "value": False})
        body = {"fields": want, "filters": filters,
                "sort": [{"field": when, "order": "desc"}], "offset": 0, "limit": 1000}
        r = (session or requests).post(f"{STATS}/execute_query", headers={"X-Access-Token": token}, json=body, timeout=30)
        if r.status_code != 200:
            raise ValueError(f"execute_query: HTTP {r.status_code} {r.text[:300]}")
        data = r.json()
        rows = data.get("results") if isinstance(data, dict) else data
        if rows is None and isinstance(data, dict):
            rows = next((v for v in data.values() if isinstance(v, list)), None)
        if not isinstance(rows, list):
            raise ValueError(f"nieznana odpowiedź: {str(data)[:300]}")
        db.set("tp_stats_err", "")
        return [{"profit": (float(x.get(profit) or 0) if profit else 0.0) + (float(x.get(pend) or 0) if pend else 0.0),
                 "price": float(x.get(price) or 0) if price else 0.0,
                 "name": str(x.get(name) or "?"), "sub": str(x.get("sub_id") or "-"), "state": str(x.get(state) or "")}
                for x in rows if isinstance(x, dict)]
    except Exception as exc:  # noqa: BLE001 - raport idzie i bez sprzedaży
        db.set("tp_stats_err", f"{datetime.now():%Y-%m-%d %H:%M} {exc}"[:500])
        log.warning("Statystyki Travelpayouts: %s", exc)
        return None


def ours(db: Database, since: date, until: date) -> dict:
    """Nasze liczby z bazy za okres [since, until)."""
    days = [(since + timedelta(d)).isoformat() for d in range((until - since).days)]
    kv = lambda k: sum(int(db.get(f"{k}:{d}") or 0) for d in days)  # noqa: E731
    lv = Counter(level for (level,) in db.conn.execute(
        "SELECT level FROM alerts WHERE ts >= ? AND ts < ?", (since.isoformat(), until.isoformat())))
    reels = 0
    try:
        reels = db.conn.execute("SELECT COUNT(*) FROM reels WHERE status = 'posted' AND day >= ? AND day < ?",
                                (since.isoformat(), until.isoformat())).fetchone()[0]
    except Exception:  # noqa: BLE001 - tabela powstaje przy pierwszym reelsie
        pass
    return {"steal": lv["steal"], "good": lv["good"], "discover": lv["discover"], "ig": kv("ig_posts"),
            "threads": kv("threads_posts"), "reels": reels}


SUB_PL = {"kanal": "kanał", "threads": "Threads", "strona": "bejkerlata.pl", "www": "kapitanokazja.pl", "alert": "Twoje alerty", "bot": "bot",
          "szukaj": "wyszukiwarka", "osobisty": "bot Kapitana (osobiste alerty)", "-": "bez SubID"}


def snapshot(db: Database, channel, now: datetime) -> int | None:
    """Raz dziennie liczba obserwujących kanał (kv members:RRRR-MM-DD), do zmiany tydzień do tygodnia w raporcie."""
    key = f"members:{now.date().isoformat()}"
    if db.get(key):
        return int(db.get(key))
    if channel is None or not getattr(channel, "enabled", False):
        return None
    try:
        n = int(channel._api("getChatMemberCount", chat_id=channel.chat_id)["result"])
    except Exception as exc:  # noqa: BLE001 - to tylko statystyka
        log.warning("Obserwujący kanał: %s", exc)
        return None
    db.set(key, str(n))
    return n


def members(db: Database, since: date, until: date) -> tuple[int, int | None, date | None] | None:
    """(stan na koniec okresu, zmiana od najstarszego zapisu w okresie, dzień tego zapisu) albo None."""
    days = [since + timedelta(d) for d in range((until - since).days + 1)]
    have = [(d, int(db.get(f"members:{d.isoformat()}"))) for d in days if db.get(f"members:{d.isoformat()}")]
    if not have:
        return None
    (d0, n0), (_, n1) = have[0], have[-1]
    return (n1, n1 - n0, d0) if d0 != have[-1][0] else (n1, None, None)


def text(o: dict, s: list[dict] | None, since: date, until: date, m: tuple | None = None) -> str:
    end = until - timedelta(days=1)
    lines = [f"📊 <b>Tydzień {since:%d.%m}-{end:%d.%m}</b>", ""]
    if m:
        n, diff, d0 = m
        lines.append(f"👥 Kanał: {n} obserwujących" + ("" if diff is None else
                     f" ({diff:+d} {'w tydzień' if d0 == since else f'od {d0:%d.%m}'})"))
    lines += [f"✈️ Okazje: 🔥 {o['steal']} · 👀 {o['good']} · 🎯 {o['discover']}",
              f"📸 Instagram: {o['ig']} kart, {o['reels']} reelsów · 🧵 Threads: {o['threads']}"]
    if s is None:
        lines += ["", "💰 Sprzedaż: brak danych z Travelpayouts (sprawdź panel)."]
    elif not s:
        lines += ["", "💰 Sprzedaż: 0 rezerwacji w tym tygodniu."]
    else:
        total = sum(x["profit"] for x in s if x["state"] != "cancelled")
        wait = sum(1 for x in s if x["state"] == "processing")
        lines += ["", f"💰 Rezerwacje: {len(s)}" + (f" (czeka na potwierdzenie: {wait})" if wait else "")
                  + f" · prowizja: {total:.2f} €"]
        by = Counter()
        for x in s:
            if x["state"] != "cancelled":
                by[(x["name"], SUB_PL.get(x["sub"].split(".")[-1], x["sub"]))] += x["profit"]
        for (name, sub), p in by.most_common(8):
            lines.append(f"• {name} · {sub}: {p:.2f} €")
    lines += ["", "Szczegóły i kliknięcia: panel Travelpayouts → Statystyki."]
    return "\n".join(lines)


def weekly(cfg: dict, db: Database, env: dict, now: datetime, tg, session=None, channel=None) -> bool:
    """W poniedziałek od 9:00 raport za poprzedni tydzień (pon-niedz), raz. Zwraca, czy wysłano."""
    rc = cfg.get("report", {})
    if not rc.get("enabled", True) or tg is None or not getattr(tg, "enabled", False):
        return False
    if now.weekday() != 0 or now.hour < rc.get("hour", 9):
        return False
    key = f"report_week:{now:%G-%V}"
    if db.get(key):
        return False
    until = now.date()
    since = until - timedelta(days=7)
    token = env.get("TRAVELPAYOUTS_TOKEN", "")
    s = sales(db, token, since, until, session) if token else None
    # wynik sprzedaży zostaje też w bazie (podgląd bez Telegrama)
    db.set(f"report_sales:{now:%G-%V}", "brak danych" if s is None else
           f"rezerwacje: {len(s)}, prowizja: {sum(x['profit'] for x in s if x['state'] != 'cancelled'):.2f} EUR")
    snapshot(db, channel, now)
    if tg.send(text(ours(db, since, until), s, since, until, members(db, since, until)), silent=True):
        db.set(key, now.isoformat(timespec="seconds"))
        return True
    return False


def probe(db: Database, env: dict) -> None:
    """Raz: lista pól API statystyk i próbne zapytanie o sprzedaż z 30 dni (wynik w kv), bez wysyłania czegokolwiek."""
    if not env.get("TRAVELPAYOUTS_TOKEN"):
        return
    if not db.get("tp_stats_query_test:2"):  # :2 = po poprawce filtra daty
        today = date.today()
        s = sales(db, env["TRAVELPAYOUTS_TOKEN"], today - timedelta(days=30), today + timedelta(days=1))
        db.set("tp_stats_query_test:2", "błąd (tp_stats_err)" if s is None else f"ok, rezerwacji: {len(s)}")
    if db.get("tp_stats_probe"):
        return
    try:
        have = fields(db, env["TRAVELPAYOUTS_TOKEN"])
        log.info("Statystyki Travelpayouts: pola %s", have[:30])
    except Exception as exc:  # noqa: BLE001
        db.set("tp_stats_err", f"pola: {exc}"[:500])
    db.set("tp_stats_probe", "1")
