"""„Gdziekolwiek z Polski”: najtańsze loty z polskich lotnisk w dowolne miejsce (spoza stałej listy kierunków).

Co skan (co 30 min) po jednym zapytaniu na lotnisko (/aviasales/v3/get_latest_prices bez celu - zwraca też
odległość i kiedy cenę znaleziono). Okazja = świeża cena wyraźnie niska jak na tę odległość
([discover] bands) albo, gdy jest już historia, dużo niższa niż zwykle na tym kierunku.
Na kanał: najwyżej `max_per_day` wpisów dziennie, jeden na uruchomienie, tylko w ciągu dnia.
"""
from __future__ import annotations

import html
import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import requests

from . import extras, links, posts, public, social
from .db import Database
from .models import Deal, Offer, age_hours, age_text
from .notify import name_from

log = logging.getLogger(__name__)

CABIN = "discover"   # osobna „klasa” w daily_min - historia cen odkryć nie miesza się ze stałymi kierunkami
# lotniska krajowe - lot po Polsce to nie „odkrycie” (gdy autouzupełnianie nie poda kraju)
POLAND = {"WAW", "WMI", "KRK", "KTW", "GDN", "WRO", "POZ", "IEG", "SZZ", "LUZ", "RZE", "BZG", "LCJ", "SZY", "RDO"}
DEFAULT_BANDS = [[800, 100], [1500, 120], [2500, 160], [3500, 250], [5000, 600], [7000, 1400], [9000, 2000],
                 [99999, 2600]]


@dataclass
class Find:
    offer: Offer
    distance: int
    name: str
    country: str
    usual: float | None = None


def band_limit(cfg: dict, km: int) -> float:
    for upto, limit in cfg.get("discover", {}).get("bands", DEFAULT_BANDS):
        if km <= upto:
            return float(limit)
    return 0.0


# Nazwy z autouzupełniania, które po polsku brzmią obco albo nic nie mówią (lotnisko zamiast wyspy)
NAME_FIX = {"SID": "Wyspa Sal", "LAX": "Los Angeles", "ACE": "Lanzarote", "VXE": "São Vicente", "FUE": "Fuerteventura",
            "RMO": "Kiszyniów"}


def fix_name(code: str | None, name: str) -> str:
    return NAME_FIX.get(code or "", name)


def place(db: Database, code: str, session: requests.Session | None = None) -> tuple[str, str]:
    """(nazwa po polsku, kod kraju) - z autouzupełniania Travelpayouts, zapamiętane w bazie."""
    cached = db.get(f"place:{code}")
    if cached:
        d = json.loads(cached)
        return fix_name(code, d["name"]), d["country"]
    name, country = code, ""
    try:
        r = (session or requests).get("https://autocomplete.travelpayouts.com/places2",
                                      params={"term": code, "locale": "pl", "types[]": ["city", "airport"]}, timeout=15)
        items = r.json() if r.status_code == 200 else []
        hit = next((i for i in items if i.get("code") == code), None) or \
            next((i for i in items if i.get("city_code") == code), None)
        if hit:
            name = hit.get("city_name") if hit.get("type") == "airport" and hit.get("city_name") else hit.get("name", code)
            country = hit.get("country_code") or ("PL" if hit.get("country_name") == "Polska" else "")
            db.set(f"place:{code}", json.dumps({"name": name, "country": country}, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 - bez nazwy pokażemy kod
        log.info("Nazwa %s niedostępna: %s", code, exc)
    return fix_name(code, name), country


def to_offer(item: dict) -> Offer | None:
    try:
        dep = date.fromisoformat(str(item.get("depart_date", ""))[:10])
        ret = date.fromisoformat(str(item.get("return_date", ""))[:10])
        price = float(item["value"])
    except (KeyError, ValueError, TypeError):
        return None
    org, dst = item.get("origin") or "", item.get("destination") or ""
    n = item.get("number_of_changes")
    return Offer("travelpayouts", "economy", "discover", org, org, dst, dst, dep, ret, price,
                 transfers=n if isinstance(n, int) else None, seller=item.get("gate") or "",
                 found_at=item.get("found_at") or "")


def find(cfg: dict, db: Database, items: list[dict], now: datetime, session=None) -> list[Find]:
    """Najlepsza oferta na kierunek z całej Polski → okazje według pasm odległości albo historii."""
    dc = cfg.get("discover", {})
    today = now.date()
    tracked = {d for g in cfg["groups"].values() for d in g["destinations"]}
    home = set(cfg["origins"]["main"]) | set(cfg["origins"].get("secondary", []))
    best: dict[str, tuple[Offer, int]] = {}
    for it in items:
        o = to_offer(it)
        if o is None or o.destination in tracked or o.destination in home or o.destination in POLAND:
            continue
        if not (dc.get("stay_min_days", 3) <= o.stay_days <= dc.get("stay_max_days", 21)):
            continue
        if not (today + timedelta(days=cfg["min_days_ahead"]) <= o.depart <= today + timedelta(days=cfg["max_days_ahead"])):
            continue
        h = age_hours(o, now)
        if h is None or h > dc.get("max_age_hours", 48):
            continue
        km = int(it.get("distance") or 0)
        if o.destination not in best or o.price < best[o.destination][0].price:
            best[o.destination] = (o, km)
    out = []
    hist = cfg["history"]
    for dest, (o, km) in best.items():
        db.update_daily_min(today, dest, CABIN, o.price)
        usual = db.baseline(dest, CABIN, today, hist["window_days"], dc.get("history_min_days", 14))
        cheap_for_distance = km > 0 and o.price <= band_limit(cfg, km)
        cheap_for_route = usual is not None and o.price <= usual * (1 - dc.get("drop", 0.4))
        if usual is not None and o.price > usual * 0.9:
            continue  # tu zawsze tak tanio - to nie odkrycie
        if not (cheap_for_distance or cheap_for_route):
            continue
        name, country = place(db, dest, session)
        if country == "PL":
            continue
        out.append(Find(o, km, name, country, usual))
    out.sort(key=lambda f: f.offer.price / max(band_limit(cfg, f.distance) or f.offer.price, 1))
    return out


def should_post(db: Database, f: Find, now: datetime, repeat_days: int = 14) -> bool:
    row = db.conn.execute("SELECT price, ts FROM alerts WHERE key = ?", (f"discover|{f.offer.destination}",)).fetchone()
    if row is None:
        return True
    price, ts = row
    return (now - datetime.fromisoformat(ts) > timedelta(days=repeat_days)) or f.offer.price <= price * 0.85


def post(cfg: dict, f: Find, now: datetime) -> str:
    o = f.offer
    lines = [f"🎯{public.flag(f.country)} <b>{html.escape(f.name)} za {o.price:.0f} zł</b> w obie strony",
             f"📅 {o.depart:%d.%m}-{o.ret:%d.%m}.{o.ret:%Y} ({o.stay_days} dni) · z {html.escape(name_from(cfg, o.origin))}"]
    trip = " · ".join(x for x in [public._stops(o), f"ok. {f.distance:,} km".replace(",", " ") if f.distance else ""] if x)
    if trip:
        lines.append(f"✈️ {trip}")
    if f.usual:
        lines.append(f"📉 zwykle ~{f.usual:.0f} zł - taniej o {1 - o.price / f.usual:.0%}")
    h = age_hours(o, now)
    lines.append(f"🕒 cena {age_text(h)} - tanie bilety szybko znikają; bagaż sprawdź przy zakupie")
    lines += ["", public.buy(o)]
    extra = extras.channel_line(f.country, o.destination)
    if extra:
        lines.append(extra)
    foot = public.footer(cfg)
    return "\n".join(lines + ([foot] if foot else []) + [public.AD_NOTE])


def run_discover(cfg: dict, db: Database, client, channel, now: datetime) -> int:
    """Zwraca liczbę wysłanych wpisów."""
    dc = cfg.get("discover", {})
    if not dc.get("enabled") or channel is None or not channel.enabled:
        return 0
    items = []
    for origin in dc.get("origins", cfg["origins"]["main"] + cfg["origins"].get("secondary", [])):
        try:
            items += client.latest_anywhere(origin)
        except Exception as exc:  # noqa: BLE001 - odkrycia to dodatek, nie psują skanu
            log.warning("Odkrycia z %s: %s", origin, exc)
    finds = find(cfg, db, items, now)
    log.info("Odkrycia: %d ofert, %d okazji", len(items), len(finds))
    start, end = dc.get("hours", [8, 22])
    if not finds or not (start <= now.hour < end):
        return 0
    day = now.date().isoformat()
    done = int(db.get(f"discover_posts:{day}") or 0)
    sent = 0
    for f in finds:
        if done + sent >= dc.get("max_per_day", 3) or sent >= dc.get("max_per_run", 1):
            break
        if not should_post(db, f, now, dc.get("repeat_days", 14)):
            continue
        if channel.send(post(cfg, f, now), silent=True):  # odkrycia bez dźwięku - dzwonią tylko najlepsze okazje
            posts.share_button(cfg, channel, getattr(channel, "last_id", None),
                               f"{f.name} za {f.offer.price:.0f} zł w obie strony ✈️")
            db.record_alert(f"discover|{f.offer.destination}", "discover", f.offer.price, now)
            try:  # do statystyk strony (odkryć nie oznaczamy jako nieaktualne - nie skanujemy tych kierunków)
                posts.track(db, None, "", [(Deal("discover", f.offer, f.offer.price, None, "", typical=f.usual), "")], now,
                            kind="discover")
            except Exception as exc:  # noqa: BLE001
                log.warning("Zapis odkrycia: %s", exc)
            social.enqueue(cfg, db, social.find_payload(cfg, f), now)
            sent += 1
    if sent:
        db.set(f"discover_posts:{day}", str(done + sent))
    return sent
