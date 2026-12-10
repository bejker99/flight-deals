"""Potwierdzanie ofert w Google Flights przez SerpApi (https://serpapi.com, darmowe 250 zapytań/mies.).

Daje to, czego nie ma w danych z cache: aktualną cenę, wszystkie linie na trasie, czas KAŻDEJ
przesiadki (i czy nocna), ocenę Google (cena niska/typowa/wysoka + typowy przedział).

Ceny są zawsze za lot w obie strony. Google zwraca szczegóły lotu TAM (i cenę za całość) w pierwszym zapytaniu,
a szczegóły POWROTU (dla wybranego lotu tam) w drugim. Drugie zapytanie robimy tylko, gdy okazja naprawdę idzie
dalej (add_return) - odrzucona okazja kosztuje 1 zapytanie zamiast 2.
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime

import requests

from .airlines import airline_name
from .db import Database
from .models import Offer

log = logging.getLogger(__name__)

URL = "https://serpapi.com/search.json"


@dataclass
class Layover:
    airport: str
    code: str
    minutes: int
    overnight: bool = False


@dataclass
class Verification:
    price: float | None               # najtańsza cena w Google dla tych dat (obie strony)
    price_level: str = ""             # low / typical / high
    typical_low: float | None = None
    typical_high: float | None = None
    airlines: list[str] = field(default_factory=list)
    total_minutes: int | None = None  # cała podróż TAM, z przesiadkami
    layovers: list[Layover] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # np. "Self transfer", "Checked baggage for a fee"
    ts: str = ""
    ret_airlines: list[str] = field(default_factory=list)
    ret_total_minutes: int | None = None
    ret_layovers: list[Layover] = field(default_factory=list)
    has_return: bool = False
    airline: str = ""                 # linia z oferty (kod IATA), jeśli źródło ją podało
    airline_seen: bool | None = None  # czy Google w ogóle ma loty tej linii w te daty (None = nie sprawdzano)
    ret_token: str = ""               # departure_token do zapytania o powrót (add_return)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @staticmethod
    def from_json(s: str) -> "Verification":
        d = json.loads(s)
        d["layovers"] = [Layover(**x) for x in d.get("layovers", [])]
        d["ret_layovers"] = [Layover(**x) for x in d.get("ret_layovers", [])]
        return Verification(**d)


def _cheapest(payload: dict) -> dict | None:
    options = (payload.get("best_flights") or []) + (payload.get("other_flights") or [])
    options = [o for o in options if o.get("price")]
    return min(options, key=lambda o: o["price"]) if options else None


def _airlines(option: dict) -> list[str]:
    out: list[str] = []
    for seg in option.get("flights") or []:
        a = seg.get("airline")
        if a and a not in out:
            out.append(a)
    return out


def _layovers(option: dict) -> list[Layover]:
    return [Layover(airport=l.get("name", ""), code=l.get("id", ""), minutes=int(l.get("duration") or 0),
                    overnight=bool(l.get("overnight"))) for l in option.get("layovers") or []]


def _notes(option: dict) -> list[str]:
    notes: list[str] = []
    for ext in (option.get("extensions") or []) + [e for s in option.get("flights") or [] for e in (s.get("extensions") or [])]:
        low = str(ext).lower()
        if any(k in low for k in ("bag", "self transfer", "separate ticket")) and ext not in notes:
            notes.append(str(ext))
    return notes


def apply_return(v: Verification, payload: dict) -> None:
    """Uzupełnij o lot POWROTNY (odpowiedź na zapytanie z departure_token)."""
    if payload.get("error"):
        raise RuntimeError(f"SerpApi: {payload['error']}")
    best = _cheapest(payload)
    if not best:
        return
    v.has_return = True
    v.price = float(best["price"])  # cena łączna tam + powrót dla wybranych lotów
    v.ret_airlines = _airlines(best)
    v.ret_total_minutes = best.get("total_duration")
    v.ret_layovers = _layovers(best)
    for n in _notes(best):
        if n not in v.notes:
            v.notes.append(n)


def flies(option: dict, code: str) -> bool:
    """Czy w tej opcji leci linia `code` (po numerze lotu „CA 910” albo po nazwie linii)."""
    name = airline_name(code).lower()
    for seg in option.get("flights") or []:
        if str(seg.get("flight_number") or "").replace(" ", "").upper()[:2] == code.upper():
            return True
        if name and name != code.lower() and name in str(seg.get("airline") or "").lower():
            return True
    return False


def parse(payload: dict, airline: str = "") -> Verification | None:
    if payload.get("error"):
        raise RuntimeError(f"SerpApi: {payload['error']}")
    options = (payload.get("best_flights") or []) + (payload.get("other_flights") or [])
    options = [o for o in options if o.get("price")]
    insights = payload.get("price_insights") or {}
    rng = insights.get("typical_price_range") or [None, None]
    if not options:
        return Verification(price=None, price_level=insights.get("price_level", ""))
    best = min(options, key=lambda o: o["price"])
    v = Verification(
        price=float(best["price"]),
        price_level=insights.get("price_level", ""),
        typical_low=float(rng[0]) if rng and rng[0] else None,
        typical_high=float(rng[1]) if len(rng) > 1 and rng[1] else None,
        airlines=_airlines(best),
        total_minutes=best.get("total_duration"),
        layovers=_layovers(best),
        notes=_notes(best),
    )
    if airline:
        # Google przez API nie widzi części taryf (np. Air China, które w przeglądarce są w zakładce „Najtaniej”);
        # jeśli tej linii w ogóle nie ma w wynikach, Google nie może potwierdzić ani podważyć ceny ze źródła
        v.airline, v.airline_seen = airline, any(flies(o, airline) for o in options)
    v.ret_token = best.get("departure_token") or ""  # do zapytania o powrót
    return v


# kody miast (np. w klasie biznes źródło podaje tylko miasto) → lotniska, bo Google Flights nie zna "TYO"
CITY_AIRPORTS = {"TYO": "NRT,HND", "OSA": "KIX,ITM", "SEL": "ICN,GMP", "BJS": "PEK,PKX", "SHA": "PVG,SHA",
                 "MIL": "MXP,LIN,BGY", "ROM": "FCO,CIA", "TCI": "TFS,TFN"}


def google_airports(code: str) -> str:
    return CITY_AIRPORTS.get(code, code)


class Verifier:
    def __init__(self, api_key: str | None, cfg: dict, db: Database, session: requests.Session | None = None):
        self.key = api_key
        self.cfg = cfg.get("verify", {})
        self.db = db
        self.session = session or requests.Session()
        self.over_budget = False  # ostatnie verify() pominięte przez limit (a nie: Google nic nie znalazł)

    @property
    def enabled(self) -> bool:
        return bool(self.key) and self.cfg.get("enabled", True)

    def _budget_ok(self, now: datetime, need: int = 2) -> bool:
        day, month = now.date().isoformat(), now.strftime("%Y-%m")
        q = "SELECT COALESCE(SUM(COALESCE(calls, 1)), 0) FROM verifications WHERE substr(ts,1,{n}) = ?"
        used_day = self.db.conn.execute(q.format(n=10), (day,)).fetchone()[0]
        used_month = self.db.conn.execute(q.format(n=7), (month,)).fetchone()[0]
        # sprawdzenie = 1 zapytanie (cena + lot tam), z powrotem 2
        return (used_day + need <= self.cfg.get("max_calls_per_day", 8)
                and used_month + need <= self.cfg.get("max_calls_per_month", 240))

    def cached(self, offer: Offer, max_age_hours: float, now: datetime) -> Verification | None:
        row = self.db.conn.execute(
            "SELECT ts, data FROM verifications WHERE key = ? ORDER BY ts DESC LIMIT 1", (offer.key,)
        ).fetchone()
        if not row:
            return None
        if (now - datetime.fromisoformat(row[0])).total_seconds() > max_age_hours * 3600:
            return None
        return Verification.from_json(row[1])

    def _params(self, offer: Offer) -> dict:
        return {
            "engine": "google_flights",
            "departure_id": google_airports(offer.origin_airport),
            "arrival_id": google_airports(offer.destination_airport),
            "outbound_date": offer.depart.isoformat(),
            "return_date": offer.ret.isoformat(),
            "type": 1,
            "travel_class": 3 if offer.cabin == "business" else 1,
            "adults": 1,
            "currency": "PLN",
            "hl": "en",
            "gl": "pl",
            "sort_by": 2,          # jak zakładka „Najtaniej” - domyślne „Najlepsze” pomija część tanich lotów
            "deep_search": "true", # pełne wyniki jak w przeglądarce (ten sam koszt, wolniej)
            "api_key": self.key,
        }

    def add_return(self, offer: Offer, v: Verification, now: datetime) -> bool:
        """Drugie zapytanie: szczegóły lotu powrotnego - tylko dla okazji, która naprawdę idzie dalej."""
        if not self.enabled or v is None or v.has_return or not v.ret_token or not v.ts:
            return False
        if (now - datetime.fromisoformat(v.ts)).total_seconds() > 3600:  # token z Google szybko wygasa
            return False
        if not self._budget_ok(now, need=1):
            log.info("Limit zapytań - bez szczegółów powrotu dla %s", offer.key)
            return False
        ok = False
        try:
            apply_return(v, self.session.get(URL, params={**self._params(offer), "departure_token": v.ret_token},
                                             timeout=90).json())
            ok = v.has_return
        except Exception as exc:  # noqa: BLE001
            log.warning("Google Flights (powrót) %s: %s", offer.key, exc)
        self.db.conn.execute(
            "UPDATE verifications SET data = ?, calls = COALESCE(calls, 1) + 1 WHERE key = ? AND ts = ?",
            (v.to_json(), offer.key, v.ts))
        self.db.conn.commit()
        return ok

    def verify(self, offer: Offer, now: datetime, with_return: bool = True) -> Verification | None:
        self.over_budget = False
        if not self.enabled:
            return None
        hit = self.cached(offer, self.cfg.get("cache_hours", 20), now)
        if hit:
            return hit
        if not self._budget_ok(now, need=2 if with_return else 1):
            log.info("Limit zapytań do Google Flights wyczerpany - pomijam %s", offer.key)
            self.over_budget = True
            return None
        params = self._params(offer)
        calls = 0
        try:
            calls += 1
            result = parse(self.session.get(URL, params=params, timeout=90).json(), offer.airline)
            token = result.ret_token if result is not None else ""
            if token and with_return:
                calls += 1
                ret_payload = self.session.get(URL, params={**params, "departure_token": token}, timeout=90).json()
                apply_return(result, ret_payload)
        except Exception as exc:  # noqa: BLE001
            log.warning("Google Flights (SerpApi) %s: %s", offer.key, exc)
            if "result" not in locals():
                # nieudane zapytanie też zużywa limit SerpApi - zapisujemy je (bez danych), żeby limit się zgadzał
                self.db.conn.execute(
                    "INSERT INTO verifications (ts, key, destination, cabin, data, calls) VALUES (?, ?, '', ?, '{}', ?)",
                    (now.isoformat(timespec="seconds"), "failed:" + offer.key, offer.cabin, calls))
                self.db.conn.commit()
                return None
        result.ts = now.isoformat(timespec="seconds")
        self.db.conn.execute(
            "INSERT INTO verifications (ts, key, destination, cabin, data, calls) VALUES (?, ?, ?, ?, ?, ?)",
            (result.ts, offer.key, offer.destination, offer.cabin, result.to_json(), calls),
        )
        self.db.conn.commit()
        return result

    def latest_for(self, destination: str, cabin: str) -> tuple[str, Verification] | None:
        row = self.db.conn.execute(
            "SELECT key, data FROM verifications WHERE destination = ? AND cabin = ? ORDER BY ts DESC LIMIT 1",
            (destination, cabin),
        ).fetchone()
        return (row[0], Verification.from_json(row[1])) if row else None


# --- formatowanie ----------------------------------------------------------------

BLIND_GAP = 0.30  # Google drożej o tyle → jego najtańszy lot to inny lot niż ten z oferty (jak GOOGLE_GAP w notify)

LEVEL_PL = {"low": "✅ Google: cena NISKA", "typical": "Google: cena typowa", "high": "Google: cena wysoka"}


def _h(minutes: int | None) -> str:
    if not minutes:
        return "?"
    h, m = divmod(int(minutes), 60)
    return f"{h}h {m:02d}m" if m else f"{h}h"


def layover_text(layovers: list[Layover]) -> str:
    if not layovers:
        return "bez przesiadek"
    parts = []
    for l in layovers:
        warn = " ⚠️" if l.minutes >= 8 * 60 else ""
        night = " 🌙" if l.overnight else ""
        parts.append(f"{_h(l.minutes)} w {l.code or l.airport}{night}{warn}")
    return "przesiadka " + ", ".join(parts)


def summary_lines(v: Verification, cache_price: float) -> list[str]:
    """Linie do powiadomienia / dashboardu (bez HTML)."""
    if v.price is None:
        return ["🔎 Google Flights: brak lotów dla tych dat - oferta mogła zniknąć"]
    if v.airline_seen is False:  # szczegóły dotyczyłyby innych linii - nie pokazujemy ich jako „tego” lotu
        return [f"🔎 Google Flights nie pokazuje lotów {airline_name(v.airline)} w te daty - nie potwierdzi tej ceny "
                f"(z innymi liniami najtaniej {v.price:.0f} zł)"]
    if cache_price and v.price >= cache_price * (1 + BLIND_GAP):
        return [f"🔎 Google Flights: najtaniej {v.price:.0f} zł (drożej o {v.price - cache_price:.0f} zł) - "
                "to inny lot niż w ofercie; szczegóły w linku"]
    diff = v.price - cache_price
    if abs(diff) < 0.03 * cache_price:
        price_txt = f"{v.price:.0f} zł (potwierdzona)"
    elif diff > 0:
        price_txt = f"{v.price:.0f} zł (drożej o {diff:.0f} zł)"
    else:
        price_txt = f"{v.price:.0f} zł (taniej o {-diff:.0f} zł)"
    lines = [f"🔎 Google Flights: {price_txt}"]
    lvl = LEVEL_PL.get(v.price_level, "")
    if v.typical_low and v.typical_high:
        lvl = (lvl + " · " if lvl else "") + f"typowo {v.typical_low:.0f}-{v.typical_high:.0f} zł"
    if lvl:
        lines.append(lvl)
    lines.append(f"🛫 Tam: {', '.join(v.airlines) or '?'} · {_h(v.total_minutes)} w podróży · {layover_text(v.layovers)}")
    if v.has_return:
        lines.append(f"🛬 Powrót: {', '.join(v.ret_airlines) or '?'} · {_h(v.ret_total_minutes)} w podróży · "
                     f"{layover_text(v.ret_layovers)}")
    elif v.ret_token:  # powrotu nie pobieraliśmy (oszczędzamy limit na okazje, które idą dalej)
        lines.append("🛬 Powrót: szczegóły w linku")
    else:
        lines.append("🛬 Powrót: szczegółów nie udało się pobrać - sprawdź w linku")
    if v.notes:
        lines.append("ℹ️ " + "; ".join(v.notes))
    return lines
