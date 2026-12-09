from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class Offer:
    """Jedna oferta lotu w obie strony (cena za 1 osobę)."""

    source: str
    cabin: str  # "economy" | "business"
    group: str
    origin: str  # kod miasta/lotniska, o który pytaliśmy (np. WAW)
    origin_airport: str  # konkretne lotnisko z odpowiedzi (np. WMI)
    destination: str
    destination_airport: str
    depart: date
    ret: date
    price: float
    airline: str = ""
    transfers: int | None = None      # max(przesiadki tam, przesiadki z powrotem)
    link: str = ""
    transfers_to: int | None = None
    transfers_back: int | None = None
    duration_to: int | None = None    # minuty, łącznie z przesiadkami
    duration_back: int | None = None
    seller: str = ""                  # agencja (dla biznesu API podaje sprzedawcę, nie linię)
    found_at: str = ""                # kiedy ktoś znalazł tę cenę na Aviasales (ISO, UTC); "" = nie wiadomo

    @property
    def stay_days(self) -> int:
        return (self.ret - self.depart).days

    @property
    def key(self) -> str:
        return "|".join(
            [self.cabin, self.origin_airport, self.destination_airport,
             self.depart.isoformat(), self.ret.isoformat()]
        )


@dataclass
class Deal:
    """Najlepsza oferta dla kierunku + klasy, z oceną i alternatywnymi terminami."""

    level: str  # "steal" | "good"
    offer: Offer
    effective_price: float
    baseline: float | None
    reason: str
    alternatives: list[Offer] = field(default_factory=list)
    verification: object | None = None  # verify.Verification (Google Flights), jeśli sprawdzono
    home_alt: Offer | None = None       # najtańsza z Warszawy, gdy najlepsza jest z innego miasta
    bag_alt: Offer | None = None        # najtańsza z walizką w cenie, gdy najlepsza jest bez
    typical: float | None = None        # typowa cena z >= 14 dni historii (bezpiecznik progów)
    combo_alt: Offer | None = None      # najtańsza bez biletów łączonych, gdy najlepsza to bilety łączone


def age_hours(o: Offer, now: datetime) -> float | None:
    """Ile godzin temu cena została znaleziona (None, gdy źródło nie podało)."""
    if not o.found_at:
        return None
    try:
        found = datetime.fromisoformat(o.found_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    return max(0.0, (now - found).total_seconds() / 3600)


def age_text(hours: float | None) -> str:
    """'sprzed 5 h', 'sprzed 3 dni' - do pokazania przy cenie."""
    if hours is None:
        return "wiek ceny nieznany"
    if hours < 1:
        return "sprzed niecałej godziny"
    if hours < 48:
        return f"sprzed {hours:.0f} h"
    return f"sprzed {hours / 24:.0f} dni"
