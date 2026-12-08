"""Pełna trasa z linku Aviasales.

Link oferty z Travelpayouts (`...?t=...`) koduje cały bilet:
    <przewoźnik 2 zn.> [<wylot 10 cyfr><przylot 10 cyfr><czas 6 cyfr><lotniska po 3 litery>] x2 _<hash>
Czasy wylotu/przylotu to lokalne godziny zapisane jak znacznik UNIX (bez strefy), a "czas" to
CAŁKOWITY czas podróży w minutach — razem z przesiadkami. Lotniska to kolejne porty na trasie;
jeśli jest ich więcej niż (przesiadki + 2), po drodze trzeba zmienić lotnisko (np. MXP → BGY).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from .models import Offer

_LEG = r"(\d{10})(\d{10})(\d{6})((?:[A-Z]{3})+)"
_TOKEN = re.compile(r"^[A-Z0-9]{2}" + _LEG + _LEG + r"$")

# lotniska w tym samym mieście — przejazd między nimi = "zmiana lotniska"
METRO = {
    "WAW": "Warszawa", "WMI": "Warszawa", "MXP": "Mediolan", "BGY": "Mediolan", "LIN": "Mediolan",
    "LHR": "Londyn", "LGW": "Londyn", "STN": "Londyn", "LTN": "Londyn", "LCY": "Londyn",
    "CDG": "Paryż", "ORY": "Paryż", "BVA": "Paryż", "BRU": "Bruksela", "CRL": "Bruksela",
    "FCO": "Rzym", "CIA": "Rzym", "NRT": "Tokio", "HND": "Tokio", "KIX": "Osaka", "ITM": "Osaka",
    "ICN": "Seul", "GMP": "Seul", "PEK": "Pekin", "PKX": "Pekin", "PVG": "Szanghaj", "SHA": "Szanghaj",
    "BKK": "Bangkok", "DMK": "Bangkok", "IST": "Stambuł", "SAW": "Stambuł", "DXB": "Dubaj", "DWC": "Dubaj",
    "BER": "Berlin", "FRA": "Frankfurt", "HHN": "Frankfurt", "VCE": "Wenecja", "TSF": "Wenecja",
    "BCN": "Barcelona", "GRO": "Barcelona", "REU": "Barcelona", "ARN": "Sztokholm", "NYO": "Sztokholm",
    "OSL": "Oslo", "TRF": "Oslo", "CPH": "Kopenhaga", "MMX": "Kopenhaga",
}

AIRPORT_NAMES = {
    "NRT": "Narita", "HND": "Haneda", "KIX": "Kansai", "ITM": "Itami", "ICN": "Incheon", "GMP": "Gimpo",
    "PEK": "Capital", "PKX": "Daxing", "PVG": "Pudong", "SHA": "Hongqiao", "BKK": "Suvarnabhumi",
    "DMK": "Don Mueang", "WMI": "Modlin", "WAW": "Chopin", "BGY": "Bergamo", "MXP": "Malpensa", "LIN": "Linate",
    "FCO": "Fiumicino", "CIA": "Ciampino", "TSF": "Treviso", "GRO": "Girona", "REU": "Reus",
    "TFS": "Teneryfa Płd.", "TFN": "Teneryfa Płn.",
}

DAYS_PL = ["pon", "wt", "śr", "czw", "pt", "sob", "nd"]


@dataclass
class Leg:
    depart: datetime          # czas lokalny wylotu
    arrive: datetime          # czas lokalny przylotu
    total_minutes: int        # cała podróż w jedną stronę, z przesiadkami
    airports: list[str] = field(default_factory=list)
    airport_changes: list[tuple[str, str]] = field(default_factory=list)
    extra_airports: int = 0   # ile razy trzeba zmienić lotnisko (gdy nie wiemy dokładnie gdzie)


@dataclass
class Route:
    out: Leg
    back: Leg

    @property
    def return_from_other_airport(self) -> str | None:
        """Powrót z innego lotniska niż przylot (np. przylot NRT, powrót z HND)."""
        a, b = self.out.airports[-1], self.back.airports[0]
        return b if a != b else None


def _local(ts: str) -> datetime:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).replace(tzinfo=None)


def _leg(dep: str, arr: str, total: str, chain: str, transfers: int | None) -> Leg:
    airports = [chain[i:i + 3] for i in range(0, len(chain), 3)]
    changes = [(a, b) for a, b in zip(airports[1:-1], airports[2:-1])
               if a != b and METRO.get(a) and METRO.get(a) == METRO.get(b)]
    extra = 0
    if transfers is not None:
        extra = max(0, len(airports) - (transfers + 2))
    return Leg(_local(dep), _local(arr), int(total), airports, changes, max(extra, len(changes)))


def parse_route(offer: Offer) -> Route | None:
    """Trasa z linku oferty albo None (np. biznes z innego źródła nie ma linku)."""
    if not offer.link or "t=" not in offer.link:
        return None
    try:
        token = parse_qs(urlparse(offer.link).query).get("t", [""])[0].split("_")[0]
        m = _TOKEN.match(token)
        if not m:
            return None
        g = m.groups()
        return Route(_leg(*g[0:4], offer.transfers_to), _leg(*g[4:8], offer.transfers_back))
    except (ValueError, OverflowError, OSError):
        return None


def fmt_minutes(minutes: int) -> str:
    h, m = divmod(int(minutes), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def day(d) -> str:
    return f"{DAYS_PL[d.weekday()]} {d:%d.%m}"


def leg_text(leg: Leg, air_minutes: int | None, transfers: int | None) -> str:
    """'WAW → HEL → HKG · 26h 45m w podróży (lot 13h 45m, czekanie 13h 00m) · przylot pt 14.05 07:15'"""
    path = " → ".join(leg.airports)
    dest = leg.airports[-1]
    if dest in AIRPORT_NAMES:
        path += f" ({AIRPORT_NAMES[dest]})"
    parts = [path]
    if transfers == 0 or len(leg.airports) == 2:
        parts.append(f"{fmt_minutes(leg.total_minutes)}, bez przesiadek")
    else:
        detail = ""
        if air_minutes and leg.total_minutes > air_minutes:
            detail = f" (lot {fmt_minutes(air_minutes)}, czekanie {fmt_minutes(leg.total_minutes - air_minutes)})"
        parts.append(f"{fmt_minutes(leg.total_minutes)} w podróży{detail}")
    parts.append(f"przylot {day(leg.arrive)} {leg.arrive:%H:%M}")
    return " · ".join(parts)


def warnings(route: Route) -> list[str]:
    out = []
    for label, leg in (("tam", route.out), ("z powrotem", route.back)):
        if leg.airport_changes:
            pairs = ", ".join(f"{a}→{b}" for a, b in leg.airport_changes)
            out.append(f"⚠️ {label}: zmiana lotniska po drodze ({pairs}) — przejazd na własną rękę")
        elif leg.extra_airports:
            out.append(f"⚠️ {label}: po drodze zmiana lotniska — przejazd na własną rękę")
        if leg.total_minutes >= 24 * 60:
            out.append(f"⚠️ {label}: ponad dobę w podróży ({fmt_minutes(leg.total_minutes)})")
    other = route.return_from_other_airport
    if other:
        nm = f" ({AIRPORT_NAMES[other]})" if other in AIRPORT_NAMES else ""
        out.append(f"⚠️ powrót z innego lotniska: {other}{nm}, przylot był na {route.out.airports[-1]}")
    return out


def total_minutes(offer: Offer) -> tuple[int | None, int | None]:
    r = parse_route(offer)
    return (r.out.total_minutes, r.back.total_minutes) if r else (None, None)
