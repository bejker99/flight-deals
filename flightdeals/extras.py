"""Dodatki pod okazją: 📶 eSIM (Yesim) do krajów spoza roamingu UE, 🎟️ atrakcje (Klook) w Azji i dalej,
🚗 wynajem auta (DiscoverCars) tam, gdzie bez auta trudno (wyspy, Sycylia, Algarve, Gruzja...).
Do tego ✈️ odszkodowania za opóźniony lot (AirHelp) - na stronie i raz w tygodniu w zestawieniu na kanale.

Linki partnerskie robi API Travelpayouts (links/v1/create) - raz na adres i SubID, potem są w bazie
(kv „partner:<sub>:<adres>”). Gdy API odmówi (np. program nieaktywny), zapisujemy powód
(„partner_err:...”), próbujemy znowu następnego dnia, a dodatku po prostu nie ma w poście.
"""
from __future__ import annotations

import html
import logging
from datetime import datetime
from urllib.parse import quote

from . import links

log = logging.getLogger(__name__)

# Roaming jak w domu (UE + Islandia, Liechtenstein, Norwegia) - tam eSIM niepotrzebny.
EU_ROAMING = set("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE "
                 "IS LI NO".split())

# Strony krajów potwierdzone w yesim.app/llms.txt (09.12.2026). Inne kraje → polska strona główna.
YESIM_COUNTRY = {
    "AU": "australia", "CA": "canada", "CN": "china", "EG": "egypt", "CH": "switzerland", "JP": "japan",
    "MX": "mexico", "MA": "morocco", "TH": "thailand", "TN": "tunisia", "TR": "turkey",
    "AE": "united-arab-emirates", "GB": "united-kingdom", "US": "united-states", "VN": "vietnam",
}
YESIM_HOME = "https://yesim.app/pl/"

# Klook (wycieczki, bilety, transfery) - tylko dalekie kierunki, gdzie ma sensowną ofertę.
KLOOK_CITY = {
    "TYO": "Tokyo", "OSA": "Osaka", "SEL": "Seoul", "BJS": "Beijing", "SHA": "Shanghai", "HKG": "Hong Kong",
    "BKK": "Bangkok", "HKT": "Phuket", "SGN": "Ho Chi Minh City", "HAN": "Hanoi", "DAD": "Da Nang",
    "DPS": "Bali", "CMB": "Sri Lanka", "MLE": "Maldives", "DXB": "Dubai", "NYC": "New York", "CUN": "Cancun",
}


# Wynajem auta ma sens: wyspy i regiony, gdzie komunikacja publiczna słabo dociera do plaż i atrakcji.
CAR_DEST = {"TCI", "LPA", "PMI", "CTA", "PMO", "FAO", "AGP", "ALC", "HER", "RHO", "LCA", "PFO", "MLA", "KUT", "TBS",
            "AGA", "DPS", "CMB", "CUN", "OPO", "LIS", "BRI", "NAP"}
CAR_URL = "https://www.discovercars.com/"
AIRHELP_URL = "https://www.airhelp.com/pl/"


def car_url(iata: str | None) -> str | None:
    return CAR_URL if (iata or "").upper() in CAR_DEST else None


def airhelp(sub: str = "www") -> str | None:
    """Link partnerski AirHelp (odszkodowanie do 600 € za opóźniony lub odwołany lot) albo None."""
    return links.partner(AIRHELP_URL, sub)


def esim_url(country: str | None) -> str | None:
    c = (country or "").upper()
    if len(c) != 2 or c in EU_ROAMING:
        return None
    slug = YESIM_COUNTRY.get(c)
    return f"https://yesim.app/country/{slug}/" if slug else YESIM_HOME


def klook_url(iata: str | None) -> str | None:
    city = KLOOK_CITY.get((iata or "").upper())
    return f"https://www.klook.com/search/result/?query={quote(city)}" if city else None


def links_for(country: str | None, iata: str | None, sub: str) -> list[tuple[str, str, str]]:
    """[(emoji, opis, link partnerski)] - tylko te, dla których jest gotowy link partnerski."""
    out = []
    for emoji, label, url in (("📶", "internet (eSIM)", esim_url(country)),
                              ("🎟️", "atrakcje i wycieczki", klook_url(iata)),
                              ("🚗", "auto na miejscu", car_url(iata))):
        link = links.partner(url, sub) if url else None
        if link:
            out.append((emoji, label, link))
    return out


def channel_line(country: str | None, iata: str | None, sub: str = "kanal") -> str:
    """Linia HTML na kanał Telegram albo pusty tekst."""
    parts = [f'{e} <a href="{html.escape(link)}">{label}</a>' for e, label, link in links_for(country, iata, sub)]
    return "🧳 Na miejscu: " + " · ".join(parts) if parts else ""


def warm(cfg: dict, db, now: datetime, sub: str = "kanal") -> int:
    """Raz dziennie przygotuj linki dla wszystkich kierunków z config.toml; zwraca liczbę gotowych."""
    key = f"extras_warm:{now.date().isoformat()}"
    if db.get(key):
        return 0
    from .public import COUNTRY
    dests = {d for g in cfg.get("groups", {}).values() for d in g.get("destinations", [])}
    n = sum(len(links_for(COUNTRY.get(d), d, sub)) for d in sorted(dests))
    n += sum(1 for s in (sub, "www") if airhelp(s))
    db.set(key, str(n))
    return n


class Partners:
    """Funkcja (adres, SubID) → link partnerski, z pamięcią w bazie."""

    def __init__(self, db, token: str, now: datetime, session=None, create=None):
        self.db, self.token, self.session = db, token, session
        self.day = now.date().isoformat()
        self.create = create or links.create_partner

    def __call__(self, url: str, sub: str) -> str | None:
        key = f"partner:{sub}:{url}"
        hit = self.db.get(key)
        if hit:
            return hit
        err = self.db.get("partner_err:" + key[8:])
        if err and err.startswith(self.day):
            return None
        link, why = self.create(url, self.token, sub, self.session)
        if link:
            self.db.set(key, link)
            return link
        log.warning("Link partnerski dla %s: %s", url, why)
        self.db.set("partner_err:" + key[8:], f"{self.day} {why}")
        return None
