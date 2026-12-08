"""Potwierdzanie ofert w Google Flights przez SerpApi (https://serpapi.com, darmowe 250 zapytań/mies.).

Daje to, czego nie ma w danych z cache: aktualną cenę, wszystkie linie na trasie, czas KAŻDEJ
przesiadki (i czy nocna), ocenę Google (cena niska/typowa/wysoka + typowy przedział).

Jedno zapytanie = lot w obie strony; szczegóły dostajemy dla lotu TAM (powrót kosztowałby drugie zapytanie).
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime

import requests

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

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @staticmethod
    def from_json(s: str) -> "Verification":
        d = json.loads(s)
        d["layovers"] = [Layover(**x) for x in d.get("layovers", [])]
        return Verification(**d)


def parse(payload: dict) -> Verification | None:
    if payload.get("error"):
        raise RuntimeError(f"SerpApi: {payload['error']}")
    options = (payload.get("best_flights") or []) + (payload.get("other_flights") or [])
    options = [o for o in options if o.get("price")]
    insights = payload.get("price_insights") or {}
    rng = insights.get("typical_price_range") or [None, None]
    if not options:
        return Verification(price=None, price_level=insights.get("price_level", ""))
    best = min(options, key=lambda o: o["price"])
    airlines: list[str] = []
    for seg in best.get("flights") or []:
        a = seg.get("airline")
        if a and a not in airlines:
            airlines.append(a)
    notes = []
    for ext in (best.get("extensions") or []) + [e for s in best.get("flights") or [] for e in (s.get("extensions") or [])]:
        low = str(ext).lower()
        if any(k in low for k in ("bag", "self transfer", "separate ticket")) and ext not in notes:
            notes.append(str(ext))
    return Verification(
        price=float(best["price"]),
        price_level=insights.get("price_level", ""),
        typical_low=float(rng[0]) if rng and rng[0] else None,
        typical_high=float(rng[1]) if len(rng) > 1 and rng[1] else None,
        airlines=airlines,
        total_minutes=best.get("total_duration"),
        layovers=[
            Layover(airport=l.get("name", ""), code=l.get("id", ""), minutes=int(l.get("duration") or 0),
                    overnight=bool(l.get("overnight")))
            for l in best.get("layovers") or []
        ],
        notes=notes,
    )


class Verifier:
    def __init__(self, api_key: str | None, cfg: dict, db: Database, session: requests.Session | None = None):
        self.key = api_key
        self.cfg = cfg.get("verify", {})
        self.db = db
        self.session = session or requests.Session()

    @property
    def enabled(self) -> bool:
        return bool(self.key) and self.cfg.get("enabled", True)

    def _budget_ok(self, now: datetime) -> bool:
        day, month = now.date().isoformat(), now.strftime("%Y-%m")
        used_day = self.db.conn.execute("SELECT COUNT(*) FROM verifications WHERE substr(ts,1,10) = ?", (day,)).fetchone()[0]
        used_month = self.db.conn.execute("SELECT COUNT(*) FROM verifications WHERE substr(ts,1,7) = ?", (month,)).fetchone()[0]
        return used_day < self.cfg.get("max_per_day", 7) and used_month < self.cfg.get("max_per_month", 230)

    def cached(self, offer: Offer, max_age_hours: float, now: datetime) -> Verification | None:
        row = self.db.conn.execute(
            "SELECT ts, data FROM verifications WHERE key = ? ORDER BY ts DESC LIMIT 1", (offer.key,)
        ).fetchone()
        if not row:
            return None
        if (now - datetime.fromisoformat(row[0])).total_seconds() > max_age_hours * 3600:
            return None
        return Verification.from_json(row[1])

    def verify(self, offer: Offer, now: datetime) -> Verification | None:
        if not self.enabled:
            return None
        hit = self.cached(offer, self.cfg.get("cache_hours", 20), now)
        if hit:
            return hit
        if not self._budget_ok(now):
            log.info("Limit zapytań do Google Flights wyczerpany — pomijam %s", offer.key)
            return None
        params = {
            "engine": "google_flights",
            "departure_id": offer.origin_airport,
            "arrival_id": offer.destination_airport,
            "outbound_date": offer.depart.isoformat(),
            "return_date": offer.ret.isoformat(),
            "type": 1,
            "travel_class": 3 if offer.cabin == "business" else 1,
            "adults": 1,
            "currency": "PLN",
            "hl": "en",
            "gl": "pl",
            "api_key": self.key,
        }
        try:
            resp = self.session.get(URL, params=params, timeout=60)
            result = parse(resp.json())
        except Exception as exc:  # noqa: BLE001
            log.warning("Google Flights (SerpApi) %s: %s", offer.key, exc)
            return None
        result.ts = now.isoformat(timespec="seconds")
        self.db.conn.execute(
            "INSERT INTO verifications (ts, key, destination, cabin, data) VALUES (?, ?, ?, ?, ?)",
            (result.ts, offer.key, offer.destination, offer.cabin, result.to_json()),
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

LEVEL_PL = {"low": "✅ Google: cena NISKA", "typical": "Google: cena typowa", "high": "Google: cena wysoka"}


def _h(minutes: int | None) -> str:
    if not minutes:
        return "?"
    h, m = divmod(int(minutes), 60)
    return f"{h}h {m:02d}m" if m else f"{h}h"


def layover_text(v: Verification) -> str:
    if not v.layovers:
        return "bez przesiadek" if v.price else ""
    parts = []
    for l in v.layovers:
        warn = " ⚠️" if l.minutes >= 8 * 60 else ""
        night = " 🌙" if l.overnight else ""
        parts.append(f"{_h(l.minutes)} w {l.code or l.airport}{night}{warn}")
    return "przesiadka " + ", ".join(parts)


def summary_lines(v: Verification, cache_price: float) -> list[str]:
    """Linie do powiadomienia / dashboardu (bez HTML)."""
    if v.price is None:
        return ["🔎 Google Flights: brak lotów dla tych dat — oferta mogła zniknąć"]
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
        lvl = (lvl + " · " if lvl else "") + f"typowo {v.typical_low:.0f}–{v.typical_high:.0f} zł"
    if lvl:
        lines.append(lvl)
    tam = f"Tam: {', '.join(v.airlines)}" if v.airlines else "Tam"
    tam += f" · {_h(v.total_minutes)} w podróży"
    lt = layover_text(v)
    if lt:
        tam += f" · {lt}"
    lines.append(tam)
    if v.notes:
        lines.append("ℹ️ " + "; ".join(v.notes))
    return lines
