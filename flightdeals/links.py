"""Linki do wyszukiwarek z wpisanymi datami — żeby od razu sprawdzić/zarezerwować."""
from __future__ import annotations

from urllib.parse import quote

from .models import Offer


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
