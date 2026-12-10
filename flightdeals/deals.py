"""Ocena ofert: czy to STEAL, WARTE UWAGI, czy nic ciekawego."""
from __future__ import annotations

from datetime import date, timedelta

from .airlines import FULL_BAG_LONGHAUL, LOWCOST, airline_name
from .models import Deal, Offer
from .route import parse_route, total_minutes

# Europejskie tanie linie - jeśli to "przewoźnik" lotu do Azji, to jest tylko pierwszy odcinek
# biletów łączonych (przesiadka na własną rękę).
EU_LOWCOST = {"FR", "RK", "RR", "AL", "W6", "W4", "W9", "U2", "EC", "DS", "VY", "V7", "HV", "TO", "LS",
              "EW", "DY", "D8"}

LEVEL_ORDER = {"steal": 2, "good": 1, None: 0}


def thresholds(cfg: dict, group: str, destination: str, cabin: str) -> dict:
    base = dict(cfg["groups"][group].get("thresholds", {}).get(cabin, {}))
    base.update(cfg.get("overrides", {}).get(destination, {}).get(cabin, {}))
    return base


def baggage_status(cfg: dict, offer: Offer) -> str:
    """Czy bagaż rejestrowany jest prawdopodobnie w cenie najtańszej taryfy.

    "included" - biznes albo linia, która na trasach dalekich ma bagaż w ekonomicznej,
    "lowcost"  - tania linia (tylko mały bagaż pod siedzenie),
    "light"    - pozostałe (najtańsza taryfa Light/Basic zwykle bez bagażu rejestrowanego).
    """
    if offer.cabin == "business":
        return "included"
    code = offer.airline.upper()
    bcfg = cfg.get("baggage", {})
    if code in LOWCOST | set(bcfg.get("extra_lowcost", [])):
        return "lowcost"
    if cfg["groups"][offer.group].get("longhaul") and code in FULL_BAG_LONGHAUL | set(bcfg.get("extra_full_bag", [])):
        return "included"
    return "light"


def is_combo(cfg: dict, offer: Offer) -> bool:
    """Lot do Azji "liniami" Ryanair/Wizz = prawie na pewno bilety łączone z samodzielną przesiadką."""
    return bool(cfg["groups"][offer.group].get("longhaul")) and offer.airline.upper() in EU_LOWCOST


def airport_change(offer: Offer) -> str:
    """Zmiana lotniska po drodze (np. „MXP→BGY”) - najbardziej ryzykowny rodzaj biletów łączonych; "" gdy brak."""
    r = parse_route(offer)
    if not r:
        return ""
    pairs = [f"{a}→{b}" for leg in (r.out, r.back) for a, b in leg.airport_changes]
    if pairs:
        return ", ".join(pairs)
    return "po drodze" if r.out.extra_airports or r.back.extra_airports else ""


def is_self_transfer(cfg: dict, offer: Offer) -> bool:
    """Bilety łączone: osobne bilety na odcinki, przesiadka (i bagaż) na własną rękę."""
    return is_combo(cfg, offer) or bool(airport_change(offer))


def steal_blocker(cfg: dict, offer: Offer) -> str:
    """Zmiana lotniska po drodze wyklucza STEAL (chyba że [combo] steal_with_airport_change = true)."""
    if cfg.get("combo", {}).get("steal_with_airport_change"):
        return ""
    return airport_change(offer)


def baggage_text(cfg: dict, offer: Offer) -> str:
    status = baggage_status(cfg, offer)
    extra = bag_cost(cfg, offer)
    name = airline_name(offer.airline)
    if offer.cabin == "business":
        return "biznes: zwykle 2 bagaże rejestrowane (2×23-32 kg) + podręczny"
    if cfg["groups"][offer.group].get("carry_on_only"):
        if status == "lowcost":
            return f"{name or 'tania linia'}: w cenie plecak pod siedzenie (ok. 40×30×20 cm)"
        return "w cenie podręczny 7-8 kg (plecak się zmieści)"
    if status == "included":
        return f"walizka w cenie: zwykle 1 × 23 kg + podręczny 7-8 kg (tak ma {name})" if name else \
            "walizka w cenie: zwykle 1 × 23 kg + podręczny 7-8 kg"
    if status == "lowcost":
        return (f"{name or 'tania linia'}: w cenie tylko mały bagaż pod siedzenie (ok. 40×30×20 cm); "
                f"walizka rejestrowana dodatkowo, zwykle ~{extra:.0f} zł w obie strony")
    who = f"u {name} " if name else ""
    return (f"najtańsza taryfa {who}zwykle bez bagażu rejestrowanego (tylko podręczny 7-8 kg); "
            f"walizka dodatkowo, zwykle ~{extra:.0f} zł w obie strony")


def bag_cost(cfg: dict, offer: Offer) -> float:
    if baggage_status(cfg, offer) == "included":
        return 0.0
    return float(cfg["groups"][offer.group].get("bag_cost", 0))


def effective_price(cfg: dict, offer: Offer) -> float:
    """Cena do porównań z progami = sam bilet. Brak walizki i wylot spoza Warszawy pokazujemy
    tylko jako informację - nic nie doliczamy."""
    return float(offer.price)


def from_elsewhere(cfg: dict, offer: Offer) -> bool:
    """Wylot spoza głównego lotniska (inne miasto w Polsce albo za granicą)."""
    return offer.origin not in cfg["origins"]["main"]


def no_checked_bag(cfg: dict, offer: Offer) -> bool:
    """Taryfa prawdopodobnie bez walizki rejestrowanej - i to ma znaczenie (nie dotyczy lotów z plecakiem)."""
    return (offer.cabin != "business" and not cfg["groups"][offer.group].get("carry_on_only")
            and baggage_status(cfg, offer) != "included")


def leg_minutes(offer: Offer) -> list[int]:
    """Czas podróży tam i z powrotem: całkowity (z przesiadkami) z linku; bez linku - sam czas lotu."""
    return [t or a for t, a in zip(total_minutes(offer), (offer.duration_to, offer.duration_back)) if t or a]


def too_long_for_steal(cfg: dict, offer: Offer) -> bool:
    """Podróż w którąś stronę dłuższa niż `steal_max_travel_hours` - taka oferta nie jest STEAL."""
    h = cfg["groups"][offer.group].get("steal_max_travel_hours")
    return bool(h) and any(m > h * 60 for m in leg_minutes(offer))


def is_valid(cfg: dict, offer: Offer, today: date) -> bool:
    if not (cfg["stay_min_days"] <= offer.stay_days <= cfg["stay_max_days"]):
        return False
    max_h = cfg["groups"][offer.group].get("max_travel_hours")
    if max_h and any(m > max_h * 60 for m in leg_minutes(offer)):
        return False
    if offer.depart < today + timedelta(days=cfg["min_days_ahead"]):
        return False
    if offer.depart > today + timedelta(days=cfg["max_days_ahead"]):
        return False
    return True


def typical_price(cfg: dict, db, dest: str, cabin: str, today: date) -> float | None:
    """Typowa cena do bezpiecznika progów - dopiero gdy jest >= `typical_min_days` dni historii."""
    hist = cfg["history"]
    if not hist.get("typical_min_drop"):
        return None
    return db.baseline(dest, cabin, today, hist["window_days"], hist.get("typical_min_days", 14))


def usual_price(cfg: dict, eff: float, typical: float | None) -> bool:
    """Cena niewiele niższa od typowej (gdy znamy już typową z >= 14 dni) - próg kwotowy wtedy nie wystarcza."""
    min_drop = cfg["history"].get("typical_min_drop")
    return bool(typical and min_drop) and eff > typical * (1 - min_drop)


def _classify(cfg, group, destination, cabin, eff, baseline, typical):
    th = thresholds(cfg, group, destination, cabin)
    hist = cfg["history"]
    by_threshold = not usual_price(cfg, eff, typical)
    drop = 1 - eff / baseline if baseline else None
    if by_threshold and "steal" in th and eff <= th["steal"]:
        return "steal", f"poniżej progu {th['steal']:.0f} zł"
    if drop is not None and drop >= hist["steal_drop"]:
        return "steal", f"{drop:.0%} taniej niż zwykle (~{baseline:.0f} zł)"
    if by_threshold and "good" in th and eff <= th["good"]:
        return "good", f"poniżej progu {th['good']:.0f} zł"
    if drop is not None and drop >= hist["good_drop"]:
        return "good", f"{drop:.0%} taniej niż zwykle (~{baseline:.0f} zł)"
    return None, ""


def classify(cfg: dict, group: str, destination: str, cabin: str, eff: float, baseline: float | None,
             typical: float | None = None, long_trip: bool = False, risky: str = "") -> tuple[str | None, str]:
    """Poziom okazji. `typical` - typowa cena z >= 14 dni (bezpiecznik progów), `long_trip` - podróż
    dłuższa niż `steal_max_travel_hours` w którąś stronę, `risky` - zmiana lotniska po drodze (w obu
    przypadkach najwyżej WARTE UWAGI)."""
    level, reason = _classify(cfg, group, destination, cabin, eff, baseline, typical)
    if level == "steal" and long_trip:
        h = cfg["groups"][group].get("steal_max_travel_hours")
        return "good", f"{reason} - ale podróż w jedną stronę trwa ponad {h} h, więc nie STEAL"
    if level == "steal" and risky:
        where = f" ({risky})" if risky != "po drodze" else ""
        return "good", f"{reason} - ale to bilety łączone ze zmianą lotniska{where}, więc nie STEAL"
    return level, reason


def find_deal(cfg: dict, group: str, destination: str, cabin: str, offers: list[Offer],
              baseline: float | None, typical: float | None = None) -> Deal | None:
    """Z listy (już przefiltrowanych) ofert dla kierunku + klasy wybierz najlepszą okazję:
    najtańszą z najwyższym poziomem (STEAL do 24 h podróży wygrywa z tańszą, ale dłuższą podróżą)."""
    ranked = sorted(offers, key=lambda o: (effective_price(cfg, o), o.depart))
    rated = []  # (oferta, poziom, powód) - od najtańszej, aż do pierwszej, która nie jest okazją
    for o in ranked:
        level, reason = classify(cfg, group, destination, cabin, effective_price(cfg, o), baseline,
                                 typical, too_long_for_steal(cfg, o), steal_blocker(cfg, o))
        if not level:
            break
        rated.append((o, level, reason))
    if not rated:
        return None
    top = max(LEVEL_ORDER[lv] for _, lv, _ in rated)
    best, level, reason = next(r for r in rated if LEVEL_ORDER[r[1]] == top)
    eff = effective_price(cfg, best)
    alts: list[Offer] = []
    n_alts = cfg.get("notify", {}).get("alternatives_per_deal", 2)
    for o, _, _ in rated:
        if len(alts) >= n_alts:
            break
        # inne terminy - pomijamy prawie identyczne daty
        if o is not best and all(abs((o.depart - x.depart).days) >= 3 for x in [best, *alts]):
            alts.append(o)
    home_alt = (next((o for o in ranked if not from_elsewhere(cfg, o)), None)
                if from_elsewhere(cfg, best) else None)
    bag_alt = (next((o for o in ranked if not no_checked_bag(cfg, o)), None)
               if no_checked_bag(cfg, best) else None)
    combo_alt = (next((o for o in ranked if not is_self_transfer(cfg, o)), None)
                 if is_self_transfer(cfg, best) else None)
    return Deal(level=level, offer=best, effective_price=eff, baseline=baseline, typical=typical,
                reason=reason, alternatives=alts, home_alt=home_alt, bag_alt=bag_alt, combo_alt=combo_alt)


def abroad_saving_ok(cfg: dict, eff: float, poland: float | None) -> bool:
    """Czy bilet z zagranicy jest na tyle tańszy niż z Polski, że warto dojechać (próg z [abroad])."""
    if poland is None:
        return True  # nie ma z czym porównać
    ab = cfg.get("abroad", {})
    need = max(ab.get("min_saving_pln", 0), ab.get("min_saving_pct", 0) * poland)
    return poland - eff >= max(need, 1)


def is_error_fare(cfg: dict, deal) -> bool:
    """⚡ Prawdopodobny błąd cenowy: STEAL o połowę (domyślnie) taniej niż zwykle i z dużą oszczędnością w złotówkach.
    Zwykłe promocje tanich linii w Europie (40 zł zamiast 150 zł) tu nie wpadają - za mała kwota."""
    ec = cfg.get("error_fare", {})
    if not ec.get("enabled", True) or deal is None or deal.level != "steal":
        return False
    usual = deal.typical or deal.baseline
    if not usual:  # bez historii cen nie wiemy, co jest „zwykle” - nie ogłaszamy błędu na wyrost
        return False
    eff = deal.effective_price
    return eff <= usual * (1 - ec.get("drop", 0.5)) and usual - eff >= ec.get("min_saving_pln", 800)
