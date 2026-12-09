"""Klient Travelpayouts / Aviasales Data API (ceny z cache wyszukiwań użytkowników Aviasales).

Ekonomiczna: /aviasales/v3/prices_for_dates
Biznes:      /aviasales/v3/get_latest_prices z trip_class=1 (prices_for_dates nie obsługuje klasy)

API zwraca ceny z ostatnich dni, więc nie są to ceny "na żywo" — dlatego okazje
warto potwierdzić (linki do Kiwi/Skyscanner/Google w powiadomieniu).
"""
from __future__ import annotations

import logging
import time
from datetime import date

import requests

from .models import Offer

log = logging.getLogger(__name__)

BASE_URL = "https://api.travelpayouts.com"


class TravelpayoutsError(RuntimeError):
    pass


def _to_date(value) -> date | None:
    if not value or not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


class TravelpayoutsClient:
    def __init__(self, token: str, currency: str = "pln", session: requests.Session | None = None,
                 pause: float = 0.3, max_retries: int = 3, economy_found_at: bool = True):
        if not token:
            raise TravelpayoutsError("Brak TRAVELPAYOUTS_TOKEN")
        self.currency = currency
        self.session = session or requests.Session()
        self.session.headers.update({"X-Access-Token": token, "Accept-Encoding": "gzip"})
        self.pause = pause
        self.max_retries = max_retries
        self.requests_made = 0
        self.economy_found_at = economy_found_at  # +1 zapytanie na trasę: kiedy znaleziono każdą cenę

    def _get(self, path: str, params: dict) -> dict:
        url = BASE_URL + path
        for attempt in range(self.max_retries + 1):
            if self.pause:
                time.sleep(self.pause)
            self.requests_made += 1
            try:
                resp = self.session.get(url, params=params, timeout=30)
            except requests.RequestException as exc:
                if attempt == self.max_retries:
                    raise TravelpayoutsError(f"{path}: {exc}") from exc
                time.sleep(2 ** attempt)
                continue
            if resp.status_code in (401, 403):
                raise TravelpayoutsError(f"{path}: HTTP {resp.status_code} — sprawdź token")
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == self.max_retries:
                    raise TravelpayoutsError(f"{path}: HTTP {resp.status_code}")
                time.sleep(5 * (attempt + 1))
                continue
            if resp.status_code != 200:
                raise TravelpayoutsError(f"{path}: HTTP {resp.status_code}: {resp.text[:200]}")
            try:
                payload = resp.json()
            except ValueError as exc:
                raise TravelpayoutsError(f"{path}: odpowiedź nie jest JSON-em: {resp.text[:120]}") from exc
            if not isinstance(payload, dict):
                raise TravelpayoutsError(f"{path}: nieoczekiwany format odpowiedzi")
            if payload.get("success") is False:
                raise TravelpayoutsError(f"{path}: {payload.get('error') or payload}")
            return payload
        raise TravelpayoutsError(f"{path}: brak odpowiedzi")

    # ------------------------------------------------------------------------
    def economy_round_trips(self, origin: str, destination: str, group: str) -> list[Offer]:
        payload = self._get(
            "/aviasales/v3/prices_for_dates",
            {
                "origin": origin,
                "destination": destination,
                "one_way": "false",
                "direct": "false",
                "unique": "false",
                "sorting": "price",
                "limit": 1000,
                "page": 1,
                "currency": self.currency,
            },
        )
        found = self._economy_found_at(origin, destination) if self.economy_found_at else {}
        return parse_v3(payload, origin, destination, group, found)

    def _economy_found_at(self, origin: str, destination: str) -> dict:
        """prices_for_dates nie podaje, kiedy cenę znaleziono — get_latest_prices zwraca te same oferty z found_at.
        Błąd tu nie psuje skanu: wtedy po prostu nie znamy wieku cen."""
        try:
            payload = self._get(
                "/aviasales/v3/get_latest_prices",
                {"origin": origin, "destination": destination, "one_way": "false", "period_type": "year",
                 "trip_class": 0, "sorting": "price", "limit": 1000, "page": 1, "currency": self.currency},
            )
        except Exception as exc:  # noqa: BLE001
            log.info("Wiek cen %s-%s niedostępny: %s", origin, destination, exc)
            return {}
        return {(i.get("depart_date"), i.get("return_date"), _int(i.get("value"))): i.get("found_at") or ""
                for i in payload.get("data") or [] if i.get("found_at")}

    def latest_anywhere(self, origin: str) -> list[dict]:
        """Najtańsze loty w obie strony z `origin` w dowolne miejsce (surowe dane: destination, value,
        depart_date, return_date, found_at, distance, number_of_changes, gate)."""
        payload = self._get(
            "/aviasales/v3/get_latest_prices",
            {"origin": origin, "one_way": "false", "period_type": "year", "trip_class": 0, "sorting": "price",
             "limit": 1000, "page": 1, "currency": self.currency},
        )
        return [i for i in payload.get("data") or [] if isinstance(i, dict)]

    def business_round_trips(self, origin: str, destination: str, group: str) -> list[Offer]:
        payload = self._get(
            "/aviasales/v3/get_latest_prices",
            {
                "origin": origin,
                "destination": destination,
                "one_way": "false",
                "period_type": "year",
                "trip_class": 1,
                "sorting": "price",
                "show_to_affiliates": "false",
                "limit": 1000,
                "page": 1,
                "currency": self.currency,
            },
        )
        return parse_v2_latest(payload, origin, destination, group, cabin="business")


def parse_v3(payload: dict, origin: str, destination: str, group: str, found: dict | None = None) -> list[Offer]:
    offers = []
    found = found or {}
    for item in payload.get("data") or []:
        depart, ret = _to_date(item.get("departure_at")), _to_date(item.get("return_at"))
        price = item.get("price")
        if not depart or not ret or not price:
            continue
        link = item.get("link") or ""
        offers.append(
            Offer(
                source="travelpayouts",
                cabin="economy",
                group=group,
                origin=origin,
                origin_airport=item.get("origin_airport") or item.get("origin") or origin,
                destination=destination,
                destination_airport=item.get("destination_airport") or item.get("destination") or destination,
                depart=depart,
                ret=ret,
                price=float(price),
                airline=item.get("airline") or "",
                transfers=_max_transfers(item.get("transfers"), item.get("return_transfers")),
                link=("https://www.aviasales.com" + link) if link.startswith("/") else link,
                transfers_to=_int(item.get("transfers")),
                transfers_back=_int(item.get("return_transfers")),
                duration_to=_int(item.get("duration_to")),
                duration_back=_int(item.get("duration_back")),
                found_at=found.get((item.get("departure_at"), item.get("return_at"), _int(price)), ""),
            )
        )
    return offers


def parse_v2_latest(payload: dict, origin: str, destination: str, group: str, cabin: str) -> list[Offer]:
    offers = []
    for item in payload.get("data") or []:
        if item.get("trip_class") not in (None, 1):
            continue
        depart, ret = _to_date(item.get("depart_date")), _to_date(item.get("return_date"))
        price = item.get("value")
        if not depart or not ret or not price:
            continue
        offers.append(
            Offer(
                source="travelpayouts",
                cabin=cabin,
                group=group,
                origin=origin,
                origin_airport=item.get("origin") or origin,
                destination=destination,
                destination_airport=item.get("destination") or destination,
                depart=depart,
                ret=ret,
                price=float(price),
                transfers=_int(item.get("number_of_changes")),
                seller=item.get("gate") or "",
                found_at=item.get("found_at") or "",
            )
        )
    return offers


def _int(v) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _max_transfers(a, b) -> int | None:
    vals = [v for v in (a, b) if isinstance(v, int)]
    return max(vals) if vals else None
