"""Ocena ofert: czy to STEAL, WARTE UWAGI, czy nic ciekawego."""
from __future__ import annotations

from datetime import date, timedelta

from .airlines import FULL_BAG_LONGHAUL, LOWCOST, airline_name
from .models import Deal, Offer

# Europejskie tanie linie — jeśli to "przewoźnik" lotu do Azji, to jest tylko pierwszy odcinek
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

    "included" — biznes albo linia, która na trasach dalekich ma bagaż w ekonomicznej,
    "lowcost"  — tania linia (tylko mały bagaż pod siedzenie),
    "light"    — pozostałe (najtańsza taryfa Light/Basic zwykle bez bagażu rejestrowanego).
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


def baggage_text(cfg: dict, offer: Offer) -> str:
    status = baggage_status(cfg, offer)
    extra = bag_cost(cfg, offer)
    name = airline_name(offer.airline)
    if offer.cabin == "business":
        return "biznes: zwykle 2 bagaże rejestrowane (2×23–32 kg) + podręczny"
    if cfg["groups"][offer.group].get("carry_on_only"):
        if status == "lowcost":
            return (f"{name or 'tania linia'}: plecak pod siedzenie (ok. 40×30×20 cm) w cenie — "
                    "lecisz bez walizki, więc nic nie doliczam")
        return "w cenie podręczny 7–8 kg (plecak się zmieści) — lecisz bez walizki, więc nic nie doliczam"
    if status == "included":
        return f"w cenie: zwykle 1 bagaż rejestrowany 23 kg + podręczny 7–8 kg (typowo u {name})"
    if status == "lowcost":
        return (f"{name or 'tania linia'}: w cenie tylko mały bagaż pod siedzenie (ok. 40×30×20 cm); "
                f"walizka rejestrowana ~{extra:.0f} zł w obie strony — doliczona do oceny")
    who = f"u {name} " if name else ""
    return (f"najtańsza taryfa {who}zwykle bez bagażu rejestrowanego (tylko podręczny 7–8 kg); "
            f"bagaż ~{extra:.0f} zł w obie strony — doliczony do oceny")


def bag_cost(cfg: dict, offer: Offer) -> float:
    if baggage_status(cfg, offer) == "included":
        return 0.0
    return float(cfg["groups"][offer.group].get("bag_cost", 0))


def origin_penalty(cfg: dict, offer: Offer) -> float:
    """Dopłata "za dojazd": lotniska za granicą mają własny koszt, krajowe spoza Warszawy — z grupy."""
    own = cfg.get("origin_penalty", {})
    if offer.origin in own:
        return float(own[offer.origin])
    if offer.origin not in cfg["origins"]["main"]:
        return float(cfg["groups"][offer.group].get("secondary_origin_penalty", 0))
    return 0.0


def effective_price(cfg: dict, offer: Offer) -> float:
    """Cena do porównań: bilet + szacowany bagaż + dopłata za dojazd na lotnisko spoza Warszawy."""
    return offer.price + bag_cost(cfg, offer) + origin_penalty(cfg, offer)


def price_basis(cfg: dict, group: str) -> str:
    """Jak opisać cenę "do oceny" w danej grupie."""
    return "z plecakiem" if cfg["groups"][group].get("carry_on_only") else "z bagażem"


def is_valid(cfg: dict, offer: Offer, today: date) -> bool:
    if not (cfg["stay_min_days"] <= offer.stay_days <= cfg["stay_max_days"]):
        return False
    max_h = cfg["groups"][offer.group].get("max_travel_hours")
    if max_h:
        for d in (offer.duration_to, offer.duration_back):
            if d and d > max_h * 60:
                return False
    if offer.depart < today + timedelta(days=cfg["min_days_ahead"]):
        return False
    if offer.depart > today + timedelta(days=cfg["max_days_ahead"]):
        return False
    return True


def classify(cfg: dict, group: str, destination: str, cabin: str, eff: float,
             baseline: float | None) -> tuple[str | None, str]:
    th = thresholds(cfg, group, destination, cabin)
    hist = cfg["history"]
    if "steal" in th and eff <= th["steal"]:
        return "steal", f"poniżej progu {th['steal']:.0f} zł"
    if baseline:
        drop = 1 - eff / baseline
        if drop >= hist["steal_drop"]:
            return "steal", f"{drop:.0%} taniej niż zwykle (~{baseline:.0f} zł)"
    if "good" in th and eff <= th["good"]:
        return "good", f"poniżej progu {th['good']:.0f} zł"
    if baseline:
        drop = 1 - eff / baseline
        if drop >= hist["good_drop"]:
            return "good", f"{drop:.0%} taniej niż zwykle (~{baseline:.0f} zł)"
    return None, ""


def find_deal(cfg: dict, group: str, destination: str, cabin: str,
              offers: list[Offer], baseline: float | None) -> Deal | None:
    """Z listy (już przefiltrowanych) ofert dla kierunku + klasy wybierz najlepszą okazję."""
    if not offers:
        return None
    ranked = sorted(offers, key=lambda o: (effective_price(cfg, o), o.depart))
    best = ranked[0]
    eff = effective_price(cfg, best)
    level, reason = classify(cfg, group, destination, cabin, eff, baseline)
    if not level:
        return None
    alts: list[Offer] = []
    n_alts = cfg.get("notify", {}).get("alternatives_per_deal", 2)
    for o in ranked[1:]:
        if len(alts) >= n_alts:
            break
        o_level, _ = classify(cfg, group, destination, cabin, effective_price(cfg, o), baseline)
        if not o_level:
            break
        # inne terminy — pomijamy prawie identyczne daty
        if all(abs((o.depart - x.depart).days) >= 3 for x in [best, *alts]):
            alts.append(o)
    return Deal(level=level, offer=best, effective_price=eff, baseline=baseline,
                reason=reason, alternatives=alts)
