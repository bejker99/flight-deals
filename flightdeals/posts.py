"""Wpisy z okazjami na publicznym kanale: zapis, oznaczanie „nieaktualne” i statystyki do strony.

Po każdym skanie sprawdzamy okazje z ostatnich dni: jeśli w aktualnych danych nie ma już nic w podobnej cenie
(dwa skany z rzędu, żeby jedna dziura w danych nie oznaczyła żywej okazji), bot edytuje wpis na kanale:
przekreśla nagłówek i dopisuje „❌ Nieaktualne”. Edycja nie wysyła powiadomienia.
"""
from __future__ import annotations

import html
import logging
from datetime import datetime, timedelta
from urllib.parse import quote

from . import links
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


def loud(cfg: dict, db: Database, now: datetime, error_fare: bool = False) -> bool:
    """Czy wpis ma dzwonić. Najwyżej `loud_per_day` (2) dźwiękowe wpisy dziennie i tylko w dzień - reszta cicho
    (badania kanałów: przy częstszych powiadomieniach ludzie wyciszają kanał). Błąd cenowy dzwoni zawsze (w dzień)."""
    ch = cfg.get("channel", {})
    start, end = ch.get("loud_hours", [8, 22])
    if not start <= now.hour < end:
        return False
    key = f"loud:{now.date().isoformat()}"
    n = int(db.get(key) or 0)
    if not error_fare and n >= ch.get("loud_per_day", 2):
        return False
    db.set(key, str(n + 1))
    return True


def share_button(cfg: dict, channel, msg_id: int | None, hint: str) -> bool:
    """Pod wpisem przycisk „📤 Wyślij znajomemu” - otwiera wybór czatu z linkiem do tego wpisu."""
    user = cfg.get("channel", {}).get("username", "")
    if not msg_id or not user or not getattr(channel, "enabled", False):
        return False
    url = (f"https://t.me/share/url?url={quote(f'https://t.me/{user}/{msg_id}', safe='')}"
           f"&text={quote(hint, safe='')}")
    try:
        channel._api("editMessageReplyMarkup", chat_id=channel.chat_id, message_id=int(msg_id),
                     reply_markup={"inline_keyboard": [[{"text": "📤 Wyślij znajomemu", "url": url}]]})
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Przycisk udostępniania: %s", exc)
        return False


POLL_OPTIONS = ["🌏 Azja (Japonia, Tajlandia, Wietnam)", "☀️ Ciepła Europa (Hiszpania, Włochy, Grecja)",
                "🏝️ Wyspy (Kanary, Malta, Cypr)", "🌴 Egzotyka (Bali, Malediwy, Meksyk)", "🗽 Nowy Jork i Dubaj",
                "🏙️ City break na weekend"]
SEASON = {12: "zimą", 1: "zimą", 2: "zimą", 3: "wiosną", 4: "wiosną", 5: "wiosną", 6: "latem", 7: "latem",
          8: "latem", 9: "jesienią", 10: "jesienią", 11: "jesienią"}


def weekly_poll(cfg: dict, db: Database, channel, tg, now: datetime) -> bool:
    """Raz w tygodniu (niedziela po 12:00) ankieta na kanale, bez dźwięku. Poprzednią zamykamy, a wyniki idą
    do Ciebie prywatnie - wiadomo, czego ludzie szukają."""
    pc = cfg.get("channel", {}).get("poll", {})
    if not pc.get("enabled", True) or channel is None or not getattr(channel, "enabled", False):
        return False
    if now.weekday() != pc.get("weekday", 6) or now.hour < pc.get("hour", 12):
        return False
    week = f"{now.isocalendar()[0]}-{now.isocalendar()[1]}"
    if db.get("poll_week") == week:
        return False
    old = db.get("poll_msg")
    if old:
        try:
            res = channel._api("stopPoll", chat_id=channel.chat_id, message_id=int(old))["result"]
            total = res.get("total_voter_count", 0)
            lines = [f"{o['text']}: {o['voter_count']}" for o in sorted(res.get("options", []), key=lambda o: -o["voter_count"])]
            if tg is not None and getattr(tg, "enabled", False):
                tg.send(f"🗳️ Wyniki ankiety z kanału ({total} głosów):\n" + "\n".join(html.escape(x) for x in lines),
                        silent=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("Zamknięcie ankiety: %s", exc)
    q = f"✈️ Dokąd najchętniej polecisz {SEASON[(now.month % 12) + 1]}? Zaznacz wszystko, co Cię kusi."
    try:
        r = channel._api("sendPoll", chat_id=channel.chat_id, question=q[:300],
                         options=[{"text": o} for o in pc.get("options", POLL_OPTIONS)], is_anonymous=True,
                         allows_multiple_answers=True, disable_notification=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("Ankieta na kanale: %s", exc)
        db.set("poll_week", week)  # nie próbujemy co pół godziny
        return False
    db.set("poll_week", week)
    db.set("poll_msg", str(r["result"]["message_id"]))
    return True


# --- „Nadal aktualne”: gdy przez dobę nic nowego nie weszło na kanał ---------------------------------
def still_picks(cfg: dict, db: Database, now: datetime) -> list[Deal]:
    """Najlepsze ceny, które wciąż są w systemie (świeże, 🔥/👀 według progów): najwyżej `far` dalekich
    i reszta z Europy, po 1 kierunku z kraju, najpierw 🔥, potem najbliżej progu."""
    from . import carousel
    from .deals import thresholds
    from .public import COUNTRY
    sc = cfg.get("channel", {}).get("still", {})
    far_groups = cfg.get("reels", {}).get("far_groups", ["asia", "world"])
    cands = []
    for g, grp in cfg["groups"].items():
        for dest in grp.get("destinations", []):
            d = carousel._best(cfg, db, g, dest, now, strict=True)
            if d is None or d.offer.cabin != "economy":
                continue
            good = thresholds(cfg, g, dest, "economy").get("good") or d.offer.price
            cands.append((d.level != "steal", d.effective_price / good, g in far_groups, d))
    cands.sort(key=lambda x: (x[0], x[1]))
    out, countries, n_far = [], set(), 0
    for _, _, far, d in cands:
        c = COUNTRY.get(d.offer.destination, d.offer.destination)
        if c in countries or (far and n_far >= sc.get("far", 2)):
            continue
        out.append(d)
        countries.add(c)
        n_far += far
        if len(out) >= sc.get("items", 5):
            break
    return sorted(out, key=lambda d: d.offer.price)  # wybór wg jakości, na liście od najtańszej


def still_post(cfg: dict, deals: list[Deal], now: datetime) -> str:
    from . import public
    from .notify import name, name_from
    lines = ["🔁 <b>Nadal aktualne</b> - te ceny wciąż są w systemie (w obie strony, za osobę):", ""]
    for d in deals:
        o = d.offer
        mark = "🔥" if d.level == "steal" else "👀"
        with links.subid("kanal"):
            url = links.aviasales(o)
        lines.append(f"{mark} {public.flag(public.COUNTRY.get(o.destination))} <b>{html.escape(name(cfg, o.destination))} "
                     f"{o.price:.0f} zł</b> · {o.depart:%d.%m}-{o.ret:%d.%m} · z {html.escape(name_from(cfg, o.origin))} · "
                     f'<a href="{html.escape(url)}">kup</a>')
    lines += ["", "Ceny z ostatnich dni - przed zakupem sprawdź w linku."]
    foot = public.footer(cfg)
    if foot:
        lines.append(foot)
    lines.append(public.AD_NOTE)
    return "\n".join(lines)


def still_valid(cfg: dict, db: Database, channel, now: datetime) -> int:
    """Raz dziennie (w `hours`), gdy przez ostatnią dobę na kanał nie weszła żadna nowa okazja: jeden cichy wpis
    z najlepszymi cenami, które wciąż obowiązują. Zwraca liczbę kierunków we wpisie (0 = nic)."""
    sc = cfg.get("channel", {}).get("still", {})
    if not sc.get("enabled") or channel is None or not getattr(channel, "enabled", False):
        return 0
    start, end = sc.get("hours", [12, 15])
    day = now.date().isoformat()
    if not start <= now.hour < end or db.get("still_day") == day:
        return 0
    _table(db)
    since = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    if db.conn.execute("SELECT 1 FROM channel_posts WHERE ts >= ? AND kind IN ('deal', 'discover')", (since,)).fetchone():
        db.set("still_day", day)  # dziś coś weszło - nie trzeba
        return 0
    deals = still_picks(cfg, db, now)
    if len(deals) < sc.get("min_items", 3):
        return 0
    text = still_post(cfg, deals, now)
    if not channel.send(text, silent=True):
        return 0
    db.set("still_day", day)
    msg_id = getattr(channel, "last_id", None)
    from .public import title
    track(db, msg_id, text, [(d, title(cfg, d)) for d in deals], now, kind="still")
    share_button(cfg, channel, msg_id, "Tanie loty z Polski ✈️ " + ", ".join(
        f"{d.offer.destination} {d.offer.price:.0f} zł" for d in deals[:3]))
    return len(deals)
