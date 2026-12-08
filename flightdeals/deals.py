"""Ocena ofert: czy to STEAL, WARTE UWAGI, czy nic ciekawego."""
from __future__ import annotations

from datetime import date, timedelta

from .models import Deal, Offer

LEVEL_ORDER = {"steal": 2, "good": 1, None: 0}


def thresholds(cfg: dict, group: str, destination: str, cabin: str) -> dict:
    base = dict(cfg["groups"][group].get("thresholds", {}).get(cabin, {}))
    base.update(cfg.get("overrides", {}).get(destination, {}).get(cabin, {}))
    return base


def baggage_status(cfg: dict, offer: Offer) -> str:
    """"included" | "lowcost" | "legacy_no_bag" — czy bagaż rejestrowany jest prawdopodobnie w cenie."""
    if offer.cabin == "business":
        return "included"
    if offer.airline.upper() in cfg.get("baggage", {}).get("lowcost_airlines", []):
        return "lowcost"
    if cfg["groups"][offer.group].get("legacy_bag_included", True):
        return "included"
    return "legacy_no_bag"


def bag_cost(cfg: dict, offer: Offer) -> float:
    if baggage_status(cfg, offer) == "included":
        return 0.0
    return float(cfg["groups"][offer.group].get("bag_cost", 0))


def effective_price(cfg: dict, offer: Offer) -> float:
    """Cena do porównań: bilet + szacowany bagaż + "kara" za wylot spoza głównego lotniska."""
    price = offer.price + bag_cost(cfg, offer)
    if offer.origin not in cfg["origins"]["main"]:
        price += float(cfg["groups"][offer.group].get("secondary_origin_penalty", 0))
    return price


def is_valid(cfg: dict, offer: Offer, today: date) -> bool:
    if not (cfg["stay_min_days"] <= offer.stay_days <= cfg["stay_max_days"]):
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
