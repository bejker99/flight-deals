"""Wpisy na publiczny kanał Telegram: krótkie, z ceną w nagłówku - dla obserwujących, nie dla Ciebie.

Twoje prywatne alerty (notify.format_deal) zostają szczegółowe; tu tylko to, co decyduje o kliknięciu:
co, za ile, kiedy, czym, haczyki i link. Linki do Aviasales mają SubID „kanal”.
"""
from __future__ import annotations

import html
from datetime import datetime

from . import extras, links
from .airlines import airline_name
from .deals import airport_change, from_elsewhere, is_error_fare, is_self_transfer, no_checked_bag
from .models import Deal, Offer, age_hours, age_text
from .notify import GOOGLE_GAP, google_gap, name, name_from
from .route import total_minutes

# kraj kierunku (ISO) - do flagi; kierunki spoza listy mogą podać kraj same (odkrycia „gdziekolwiek”)
COUNTRY = {
    "TYO": "JP", "OSA": "JP", "SEL": "KR", "BJS": "CN", "SHA": "CN", "HKG": "HK", "BKK": "TH", "HKT": "TH",
    "SGN": "VN", "HAN": "VN", "DAD": "VN", "DPS": "ID", "CMB": "LK", "MLE": "MV", "DXB": "AE", "NYC": "US",
    "CUN": "MX", "MEX": "MX",
    "BCN": "ES", "MAD": "ES", "AGP": "ES", "PMI": "ES", "ALC": "ES", "VLC": "ES", "TCI": "ES", "LPA": "ES",
    "ROM": "IT", "MIL": "IT", "NAP": "IT", "CTA": "IT", "PMO": "IT", "VCE": "IT", "BLQ": "IT", "BRI": "IT",
    "LIS": "PT", "OPO": "PT", "FAO": "PT", "ATH": "GR", "HER": "GR", "RHO": "GR", "LCA": "CY", "PFO": "CY",
    "MLA": "MT", "TBS": "GE", "KUT": "GE", "RAK": "MA", "AGA": "MA",
}


# Oznaczenie linków partnerskich (rekomendacje UOKiK: link afiliacyjny = korzyść dla autora, trzeba to jasno
# napisać po polsku, przy samej treści, a nie tylko w regulaminie).
AD_NOTE = "<i>ℹ️ Reklama: linki do biletów są afiliacyjne, cena dla Ciebie ta sama.</i>"


def checked_at(ts: str, now: datetime) -> str:
    """'o 14:20' (dziś) albo '09.12 o 14:20' - kiedy sprawdziliśmy cenę w Google Flights."""
    try:
        t = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return ""
    if now.tzinfo is not None and t.tzinfo is not None:
        t = t.astimezone(now.tzinfo)
    return f"o {t:%H:%M}" if t.date() == now.date() else f"{t:%d.%m} o {t:%H:%M}"


def flag(country: str | None) -> str:
    """'JP' → 🇯🇵 (dwie litery regionalne); nieznany kraj → ✈️."""
    if not country or len(country) != 2 or not country.isalpha():
        return "✈️"
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in country.upper())


def _hours(o: Offer) -> str:
    mins = [m for m in total_minutes(o) if m]
    if not mins:
        return ""
    h = round(max(mins) / 60)
    return f"ok. {h} h w jedną stronę" if h >= 2 else ""


def _stops(o: Offer) -> str:
    if o.transfers is None:
        return ""
    return "bez przesiadek" if o.transfers == 0 else ("1 przesiadka" if o.transfers == 1 else f"{o.transfers} przesiadki")


def title(cfg: dict, deal: Deal, country: str | None = None) -> str:
    o = deal.offer
    icon = "🔥" if deal.level == "steal" else "👀"
    if is_error_fare(cfg, deal):
        icon = "⚡ BŁĄD CENOWY? "
    biz = " biznes" if o.cabin == "business" else ""
    where = html.escape(name(cfg, o.destination))
    return (f"{icon}{flag(country or COUNTRY.get(o.destination))} <b>{where}{biz} za {o.price:.0f} zł</b> "
            f"w obie strony")


def facts(cfg: dict, deal: Deal, now: datetime) -> list[str]:
    o = deal.offer
    frm = f"z {html.escape(name_from(cfg, o.origin_airport if from_elsewhere(cfg, o) else o.origin))}"
    lines = [f"📅 {o.depart:%d.%m}-{o.ret:%d.%m}.{o.ret:%Y} ({o.stay_days} dni) · {frm}"]
    carrier = airline_name(o.airline) or o.airline
    trip = " · ".join(x for x in [html.escape(carrier or ""), _stops(o), _hours(o)] if x)
    if trip:
        lines.append(f"✈️ {trip}")
    if o.cabin == "business":
        lines.append("🧳 klasa biznes - bagaż i fotel rozkładany w cenie")
    elif cfg["groups"].get(o.group, {}).get("carry_on_only"):
        lines.append("🎒 w cenie mały plecak pod siedzenie")
    elif no_checked_bag(cfg, o):
        cost = cfg["groups"].get(o.group, {}).get("bag_cost")
        lines.append("🎒 tylko bagaż podręczny" + (f" (walizka ok. +{cost:.0f} zł)" if cost else ""))
    else:
        lines.append("🧳 walizka w cenie")
    usual = deal.typical or deal.baseline
    if usual and usual > o.price * 1.05:
        lines.append(f"📉 zwykle ~{usual:.0f} zł - taniej o {1 - o.price / usual:.0%}")
    if is_error_fare(cfg, deal):
        lines.append("⚡ To wygląda na błąd w cenie. Takie bilety znikają w kilkanaście minut, a linia może je anulować "
                     "(wtedy oddaje pieniądze). Kupuj od razu, ale hotel i urlop rezerwuj dopiero, gdy bilet jest "
                     "potwierdzony (1-2 dni). Nie dzwoń do linii z pytaniem o cenę.")
    if is_self_transfer(cfg, o):
        change = airport_change(o)
        lines.append("⚠️ bilety łączone" + (f" ze zmianą lotniska ({html.escape(change)})" if change and change != "po drodze"
                                            else " ze zmianą lotniska" if change else "")
                     + " - przesiadka na własne ryzyko")
    v = deal.verification
    gap = google_gap(o, v)
    if v is not None and getattr(v, "price", None) is not None and gap is not None and gap < GOOGLE_GAP:
        when = checked_at(getattr(v, "ts", ""), now)
        lines.append(f"✅ sprawdzone w Google Flights{' ' + when if when else ''}: {v.price:.0f} zł")
    else:
        h = age_hours(o, now)
        if h is not None:
            lines.append(f"🕒 cena {age_text(h)} - tanie bilety szybko znikają")
    if deal.alternatives:
        alts = ", ".join(f"{a.depart:%d.%m}-{a.ret:%d.%m} {a.price:.0f} zł" for a in deal.alternatives[:2])
        lines.append(f"📆 inne terminy: {alts}")
    return lines


def buy(o: Offer, sub: str = "kanal") -> str:
    with links.subid(sub):
        avia = links.aviasales(o)
    return (f'👉 <a href="{html.escape(avia)}">Kup w Aviasales</a> · '
            f'<a href="{html.escape(links.google_flights(o))}">sprawdź w Google Flights</a>')


def footer(cfg: dict, page: str = "") -> str:
    # publiczna strona (kapitanokazja.pl), a dopóki jej nie ma - dashboard
    url = cfg.get("site", {}).get("public_url") or cfg["notify"].get("dashboard_url")
    if not url:
        return ""
    url = url.rstrip("/") + "/" + page
    return f'<a href="{html.escape(url)}">📈 Wszystkie ceny i historia</a>'


def deal_post(cfg: dict, deal: Deal, now: datetime, page: str = "", country: str | None = None) -> str:
    """Jedna okazja = jeden wpis."""
    parts = [title(cfg, deal, country), *facts(cfg, deal, now), "", buy(deal.offer)]
    extra = extras.channel_line(country or COUNTRY.get(deal.offer.destination), deal.offer.destination)
    if extra:
        parts.append(extra)
    f = footer(cfg, page)
    return "\n".join(parts + ([f] if f else []) + [AD_NOTE])


def batch_post(cfg: dict, deals: list[Deal], now: datetime, page: str = "") -> str:
    """Kilka 👀 naraz - każda okazja w skrócie (nagłówek, termin, haczyk, link)."""
    blocks = []
    for d in deals:
        f = facts(cfg, d, now)
        keep = [f[0]] + [x for x in f[1:] if x.startswith(("✈️", "🎒", "📉", "⚠️"))][:3]
        blocks.append("\n".join([title(cfg, d), *keep, buy(d.offer)]))
    f = footer(cfg, page)
    return "\n\n".join(blocks + ["\n".join(([f] if f else []) + [AD_NOTE])])
