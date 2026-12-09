"""Linki do wyszukiwarek z wpisanymi datami - żeby od razu sprawdzić/zarezerwować."""
from __future__ import annotations

import re
from contextlib import contextmanager
from urllib.parse import quote

from .models import Offer

# Link partnerski Travelpayouts (config.toml → [affiliate] aviasales): szablon z {url} = zakodowany adres
# strony Aviasales. Pusty = zwykłe linki. Ustawiany przy starcie (app.run → set_affiliate).
# SubID (marker=123.kanal) mówi w raportach Travelpayouts, skąd był zakup: alert / kanal / strona.
AFFILIATE = ""
SUB = ""


def set_affiliate(template: str, sub: str = "alert") -> None:
    global AFFILIATE, SUB
    AFFILIATE, SUB = (template or "").strip(), sub


@contextmanager
def subid(sub: str):
    """Na czas bloku linki dostają inny SubID, np. wpis na publiczny kanał."""
    global SUB
    prev, SUB = SUB, sub
    try:
        yield
    finally:
        SUB = prev


def affiliate(url: str) -> str:
    """Owija link do Aviasales w link partnerski (prowizja od zakupu); inne adresy bez zmian."""
    if not AFFILIATE or "aviasales." not in url:
        return url
    tpl = re.sub(r"(marker=\d+)", rf"\g<1>.{SUB}", AFFILIATE, count=1) if SUB else AFFILIATE
    return tpl.replace("{url}", quote(url, safe=""))


def raw_aviasales(o: Offer) -> str:
    """Dokładna oferta (link ze źródła), a gdy go nie ma (biznes) - wyszukiwanie Aviasales z tymi datami.
    Format: WAW2702HKT1103c1 = WAW→HKT 27.02, powrót 11.03, klasa biznes (c), 1 dorosły."""
    if o.link:
        return o.link
    cls = "c" if o.cabin == "business" else ""
    return (f"https://www.aviasales.com/search/{o.origin_airport}{o.depart:%d%m}{o.destination_airport}"
            f"{o.ret:%d%m}{cls}1?currency=pln")


def aviasales(o: Offer) -> str:
    return affiliate(raw_aviasales(o))


def short_affiliate(url: str, token: str, sub: str, session=None) -> str | None:
    """Krótki link partnerski (np. aviasales.tpx.lt/...) z API Travelpayouts; None, gdy się nie da.
    Projekt (trs) i marker bierzemy z szablonu [affiliate] aviasales."""
    m, t = re.search(r"marker=(\d+)", AFFILIATE), re.search(r"trs=(\d+)", AFFILIATE)
    if not (m and t and token and "aviasales." in url):
        return None
    import requests
    try:
        r = (session or requests).post("https://api.travelpayouts.com/links/v1/create", timeout=20,
                                       headers={"X-Access-Token": token},
                                       json={"trs": int(t.group(1)), "marker": int(m.group(1)), "shorten": True,
                                             "links": [{"url": url, "sub_id": sub}]})
        data = r.json()
    except Exception:  # noqa: BLE001 - brak krótkiego linku to nie błąd, użyjemy długiego
        return None
    found = []

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("partner_url"), str):
                found.append(x["partner_url"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data)
    return found[0] if found and found[0].startswith("https://") else None


def kiwi(o: Offer) -> str:
    cabin = "&cabinClass=BUSINESS-false" if o.cabin == "business" else ""
    return (
        f"https://www.kiwi.com/deep?from={o.origin_airport}&to={o.destination_airport}"
        f"&departure={o.depart:%d-%m-%Y}&return={o.ret:%d-%m-%Y}&lang=pl&currency=PLN{cabin}"
    )


def skyscanner(o: Offer) -> str:
    cabin = "business" if o.cabin == "business" else "economy"
    return (
        f"https://www.skyscanner.pl/transport/loty/{o.origin_airport.lower()}/"
        f"{o.destination_airport.lower()}/{o.depart:%y%m%d}/{o.ret:%y%m%d}/"
        f"?adultsv2=1&cabinclass={cabin}&rtn=1"
    )


def google_flights(o: Offer) -> str:
    q = f"Flights from {o.origin_airport} to {o.destination_airport} on {o.depart.isoformat()} through {o.ret.isoformat()}"
    if o.cabin == "business":
        q += " business class"
    return "https://www.google.com/travel/flights?hl=pl&curr=PLN&q=" + quote(q)
