"""Strony pod wyszukiwarki: kierunek (loty/bangkok.html), lotnisko wylotu (loty/z-krakowa.html) i spis (loty/).

Każda strona to prawdziwe dane z bazy: najtańsza oferta z każdego polskiego lotniska, historia cen, typowa cena,
najtańsze miesiące wylotu. Strona z za małą ilością danych dostaje noindex i nie trafia do mapy strony
(Google karze za masowe strony bez treści). Styl, nagłówek i przycisk kanału jak na zakładkach (kapitan.py).
"""
from __future__ import annotations

import html
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import links
from .airlines import NAMES as AIRLINE_NAMES
from .dashboard import MONTHS_IN, THEME_EARLY, _external_new_tab, _months, _sparkline
from .db import Database
from .deals import (classify, find_deal, is_self_transfer, no_checked_bag, steal_blocker, too_long_for_steal,
                    typical_price)
from .models import Offer, age_hours, age_text
from .notify import name, name_from
from .public import COUNTRY, _stops, flag

# Dopełniacz nazw kierunków (z [names] w config.toml): "do Bangkoku", "ceny lotów do Aten".
# Nazwy nieodmienne zostają bez zmian (Tokio, Bari, Ho Chi Minh). Brak wpisu = mianownik.
DEST_GEN = {
    "Pekin": "Pekinu", "Szanghaj": "Szanghaju", "Hongkong": "Hongkongu", "Bangkok": "Bangkoku", "Phuket": "Phuket",
    "Seul": "Seulu", "Tokio": "Tokio", "Osaka": "Osaki", "Ho Chi Minh": "Ho Chi Minh", "Hanoi": "Hanoi",
    "Da Nang": "Da Nang", "Barcelona": "Barcelony", "Madryt": "Madrytu", "Malaga": "Malagi", "Majorka": "Majorki",
    "Alicante": "Alicante", "Walencja": "Walencji", "Teneryfa": "Teneryfy", "Gran Canaria": "Gran Canarii",
    "Rzym": "Rzymu", "Mediolan": "Mediolanu", "Neapol": "Neapolu", "Katania": "Katanii", "Palermo": "Palermo",
    "Wenecja": "Wenecji", "Bolonia": "Bolonii", "Bari": "Bari", "Lizbona": "Lizbony", "Porto": "Porto",
    "Faro": "Faro", "Ateny": "Aten", "Kreta": "Krety", "Rodos": "Rodos", "Larnaka": "Larnaki", "Pafos": "Pafos",
    "Malta": "Malty", "Tbilisi": "Tbilisi", "Kutaisi": "Kutaisi", "Marrakesz": "Marrakeszu", "Agadir": "Agadiru",
    "Bali": "Bali", "Sri Lanka": "Sri Lanki", "Malediwy": "Malediwów", "Dubaj": "Dubaju",
    "Nowy Jork": "Nowego Jorku", "Cancún": "Cancún",
}
# Na wyspy i do krajów-wysp latamy "na" (biernik): "loty na Majorkę", "na Bali", "na Malediwy".
DEST_NA = {
    "Majorka": "Majorkę", "Teneryfa": "Teneryfę", "Gran Canaria": "Gran Canarię", "Kreta": "Kretę",
    "Rodos": "Rodos", "Malta": "Maltę", "Bali": "Bali", "Sri Lanka": "Sri Lankę", "Malediwy": "Malediwy",
    "Phuket": "Phuket",
}

GROUP_PAGE = {"asia": "index.html", "europe": "europa.html", "world": "daleko.html"}
GROUP_ICON = {"asia": "🌏", "europe": "☀️", "world": "🌴"}
MIN_HISTORY_DAYS = 7   # strona kierunku do Google: aktualna oferta i tydzień historii cen...
MIN_MONTHS = 3         # ...albo ceny w co najmniej 3 miesiącach wylotu
MIN_ORIGIN_ROWS = 5    # strona lotniska do Google: aktualne ceny do co najmniej 5 kierunków
CHART_DAYS = 120       # wykres: najniższa cena dnia z tylu dni
RELATED = 6            # tyle podobnych kierunków na dole strony

_PL = str.maketrans({"ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n", "ó": "o", "ś": "s", "ź": "z", "ż": "z",
                     "Ą": "a", "Ć": "c", "Ę": "e", "Ł": "l", "Ń": "n", "Ó": "o", "Ś": "s", "Ź": "z", "Ż": "z"})


def slug(text: str) -> str:
    """'Gdańsk' → 'gdansk', 'Ho Chi Minh' → 'ho-chi-minh', 'Cancún' → 'cancun' (ASCII, małe litery, myślniki)."""
    t = unicodedata.normalize("NFKD", text.translate(_PL))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def dest_gen(cfg: dict, code: str) -> str:
    """Dopełniacz nazwy kierunku ("Bangkoku"); nieznany - mianownik."""
    n = name(cfg, code)
    return DEST_GEN.get(n, n)


def to_dest(cfg: dict, code: str) -> str:
    """'do Bangkoku', 'na Majorkę' - dokąd lecimy."""
    n = name(cfg, code)
    return f"na {DEST_NA[n]}" if n in DEST_NA else f"do {DEST_GEN.get(n, n)}"


def zl(x: float) -> str:
    return f"{x:.0f} zł"


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n == 1:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


@dataclass
class Dest:
    """Wszystko, co wiemy o kierunku (klasa ekonomiczna), liczone raz dla stron kierunków i lotnisk."""
    code: str
    group: str
    origins: list[str]
    offers: list[Offer]
    per_origin: dict[str, Offer]         # najtańsza oferta z każdego lotniska (kolejność od najtańszej)
    base: float | None                   # typowa cena (mediana dziennych minimów z 60 dni)
    typical: float | None                # to samo z >= 14 dni (bezpiecznik progów)
    series: list[tuple[str, float]]
    months: list[tuple]
    low: tuple[float, str] | None        # najniższa cena w historii i dzień
    first_day: str | None
    file: str = ""
    deal: object | None = None
    biz: list[Offer] = field(default_factory=list)
    biz_base: float | None = None

    @property
    def best(self) -> Offer | None:
        return self.offers[0] if self.offers else None

    @property
    def indexable(self) -> bool:
        return bool(self.offers) and (len(self.series) >= MIN_HISTORY_DAYS or len(self.months) >= MIN_MONTHS)


def origins_of(cfg: dict, group: dict) -> list[str]:
    o = cfg["origins"]
    return list(group.get("origins", o["main"] + o.get("secondary", [])))


def collect(cfg: dict, db: Database, today: date) -> dict[str, Dest]:
    hist = cfg["history"]
    since = (today - timedelta(days=CHART_DAYS)).isoformat()
    out: dict[str, Dest] = {}
    for gkey, group in cfg["groups"].items():
        for dest in group["destinations"]:
            if dest in out:
                continue
            offers = db.latest_offers(dest, "economy")
            per: dict[str, Offer] = {}
            for o in offers:  # już od najtańszej
                per.setdefault(o.origin, o)
            base = db.baseline(dest, "economy", today, hist["window_days"], hist["min_days"])
            typical = typical_price(cfg, db, dest, "economy", today)
            series = db.conn.execute("SELECT day, price FROM daily_min WHERE destination=? AND cabin='economy' "
                                     "AND day>=? ORDER BY day", (dest, since)).fetchall()
            low = db.conn.execute("SELECT price, day FROM daily_min WHERE destination=? AND cabin='economy' "
                                  "ORDER BY price, day LIMIT 1", (dest,)).fetchone()
            first = db.conn.execute("SELECT MIN(day) FROM daily_min WHERE destination=? AND cabin='economy'",
                                    (dest,)).fetchone()[0]
            d = Dest(dest, gkey, origins_of(cfg, group), offers, per, base, typical, series,
                     db.month_min(dest, "economy"), tuple(low) if low else None, first)
            d.deal = find_deal(cfg, gkey, dest, "economy", offers, base, typical) if offers else None
            if "business" in group.get("cabins", []):
                d.biz = db.latest_offers(dest, "business")
                d.biz_base = db.baseline(dest, "business", today, hist["window_days"], hist["min_days"])
            out[dest] = d
    return out


def level_of(cfg: dict, d: Dest, o: Offer) -> str | None:
    """Ocena jak w alertach: 🔥 / 👀 albo None."""
    return classify(cfg, d.group, d.code, "economy", o.price, d.base, d.typical,
                    too_long_for_steal(cfg, o), steal_blocker(cfg, o))[0]


def deal_mark(cfg: dict, d: Dest, o: Offer) -> str:
    lvl = level_of(cfg, d, o)
    if lvl == "steal":
        return '<span class="tag steal">🔥 Okazja</span>'
    if lvl == "good":
        return '<span class="tag good">👀 Warto</span>'
    usual = d.typical or d.base
    if usual and o.price <= usual * 0.9:
        return f'<span class="tag">taniej niż zwykle o {(1 - o.price / usual) * 100:.0f}%</span>'
    return ""


def pl_dates(o: Offer, today: date) -> str:
    from .kapitan import pl_dates as short
    year = f" {o.ret.year}" if o.ret.year != today.year else ""
    return f"{short(o.depart, o.ret)}{year} · {o.stay_days} dni"


def trip_text(cfg: dict, o: Offer, now: datetime) -> str:
    parts = [AIRLINE_NAMES.get((o.airline or "").upper()) or "", _stops(o)]
    if is_self_transfer(cfg, o):
        parts.append("bilety łączone")
    h = age_hours(o, now)
    if h is not None:
        parts.append(f"cena {age_text(h)}")
    return " · ".join(p for p in parts if p)


def termin_cell(cfg: dict, o: Offer, now: datetime) -> str:
    """Komórka tabeli: daty w jednej linii, pod nimi długość pobytu, linia, przesiadki i wiek ceny."""
    from .kapitan import pl_dates as short
    year = f" {o.ret.year}" if o.ret.year != now.date().year else ""
    small = " · ".join(x for x in [f"{o.stay_days} dni", trip_text(cfg, o, now)] if x)
    return (f'<td><span class="nw">{html.escape(short(o.depart, o.ret) + year)}</span>'
            f'<span class="sm">{html.escape(small)}</span></td>')


def origin_label(cfg: dict, o: Offer | None, code: str) -> str:
    n = name(cfg, code)
    if o is not None and o.origin_airport and o.origin_airport != code:
        n += f" ({o.origin_airport})"
    return n


# --- wygląd ---------------------------------------------------------------------------------------------
SEO_CSS = """
.viz-root{max-width:860px}
.top{display:flex;align-items:center;justify-content:space-between;gap:8px}
a.brand{text-decoration:none;color:inherit}.brand .bt{font-weight:750;font-size:17px;line-height:1.15}
.brand .bt small{display:block;font-size:12.5px;color:var(--text-secondary);font-weight:500}
.brand img{width:38px;height:38px}
.crumbs{font-size:12.5px;color:var(--text-secondary);margin:12px 0 0}.crumbs a{color:var(--series-1);text-decoration:none}
h1.page{font-size:26px;line-height:1.2;margin:6px 0 8px;letter-spacing:-.02em}
.lead{font-size:15.5px;margin:0 0 6px}
.deal{margin:10px 0;padding:10px 12px;border-radius:12px;color:#fff;font-weight:650;
background:linear-gradient(115deg,#ff6a4d,#e2457a)}.deal.good{background:linear-gradient(115deg,#47b8ff,#2f6be0)}
.deal a{color:#fff}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:14px 0 4px}
.tile{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;padding:10px 12px}
.tile small{display:block;font-size:12px;color:var(--text-secondary)}.tile b{font-size:21px;letter-spacing:-.02em}
.tile span{display:block;font-size:12px;color:var(--text-secondary)}
@media (max-width:520px){.tiles{gap:6px}.tile{padding:8px 9px}.tile b{font-size:18px}}
.box{background:var(--surface-1);border:1px solid var(--border);border-radius:14px;padding:6px 12px 10px;margin-top:6px}
table.offers td,table.offers th{padding:8px 4px;vertical-align:top}
table.offers td.p{font-weight:750;font-size:15.5px;white-space:nowrap;text-align:right}
table.offers th.r{text-align:right}table.offers td:first-child{width:34%}
table.offers td.p a.go{display:block;margin-top:5px;text-align:center}
table.offers tr.best td.p{color:var(--series-1)}
.sm{display:block;font-size:12px;color:var(--text-secondary);margin-top:1px}
a.go{display:inline-block;background:var(--series-1);color:#fff;font-weight:650;font-size:13px;padding:6px 10px;
border-radius:9px;text-decoration:none;white-space:nowrap}
a.dl{color:var(--series-1);text-decoration:none;font-weight:600}
.tag{display:inline-block;font-size:11.5px;font-weight:650;border-radius:8px;padding:1px 7px;margin-top:4px;
background:color-mix(in srgb,var(--good) 14%,transparent);color:var(--good);line-height:1.35}
.tag.steal{background:color-mix(in srgb,var(--steal) 15%,transparent);color:var(--steal)}
.tag.good{background:color-mix(in srgb,var(--series-1) 14%,transparent);color:var(--series-1)}
.faq details{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;padding:10px 12px;margin-top:8px}
.faq summary{font-weight:650}.faq p{margin:8px 0 0;font-size:14.5px}
.chips{display:flex;flex-wrap:wrap;gap:6px}.chips a{background:var(--surface-1);border:1px solid var(--border);
border-radius:99px;padding:6px 12px;text-decoration:none;font-size:14px;white-space:nowrap}
.chips a b{color:var(--series-1);font-weight:650}
.cols{columns:2 260px;column-gap:16px}.cols li{break-inside:avoid;margin:3px 0}
ul.plain{list-style:none;padding:0;margin:6px 0}
.foot{margin-top:24px;font-size:12px}
"""


def page(cfg: dict, *, title: str, desc: str, path: str, indexable: bool, body: str, now: datetime,
         jsonld: list[dict], current: str = "") -> str:
    """Szkielet strony w loty/ (zasoby i zakładki o katalog wyżej)."""
    from .kapitan import NOFLAGS_EARLY, PUBLIC_CSS, PUBLIC_JS, _head, _nav, join_banner
    ld = "".join('<script type="application/ld+json">'
                 + json.dumps(x, ensure_ascii=False).replace("</", "<\\/") + "</script>" for x in jsonld)
    nav_cfg = {**cfg, "_all_groups": cfg["groups"], "_loty": {}}
    return _external_new_tab(
        '<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'{_head(cfg, title, desc, "loty/" + path, root="../", noindex=not indexable)}{ld}'
        f'<style>{PUBLIC_CSS}{SEO_CSS}</style><script>{THEME_EARLY}{NOFLAGS_EARLY}</script></head>'
        f'<body data-generated="{now.isoformat()}"><div class="viz-root"><div class="tip"></div>'
        f'{_nav(nav_cfg, current, root="../")}'
        '<div class="top"><a class="brand" href="../"><img src="../logo.svg" alt=""><span class="bt">Kapitan Okazja'
        '<small>Tanie loty z Polski</small></span></a>'
        '<button class="theme" id="theme" type="button" aria-label="Zmień motyw: jasny / ciemny">🌙</button></div>'
        f'<div class="stale"></div>{body}{join_banner(cfg, root="../")}'
        f'<p class="muted foot">Ceny: Aviasales (Travelpayouts), bilet w obie strony dla 1 osoby. '
        f'Sprawdzam je co pół godziny, ale przed zakupem zobacz aktualną cenę w linku. '
        f'Reklama: linki do biletów są afiliacyjne (dostaję prowizję, cena dla Ciebie ta sama).</p>'
        f'<script>{PUBLIC_JS}</script></div></body></html>')


def crumbs(cfg: dict, items: list[tuple[str, str]]) -> tuple[str, dict]:
    """Okruszki (html) + BreadcrumbList dla Google. items: (nazwa, adres względem loty/ albo "")."""
    base = (cfg.get("site", {}).get("public_url") or "").rstrip("/")
    full = [("Kapitan Okazja", "../")] + items
    parts = [f'<a href="{html.escape(h)}">{html.escape(n)}</a>' if h else html.escape(n) for n, h in full]
    ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": []}
    for i, (n, h) in enumerate(full, 1):
        el = {"@type": "ListItem", "position": i, "name": n}
        if base and h:
            el["item"] = base + "/" + (h[3:] if h.startswith("../") else "loty/" + h.removeprefix("./"))
        ld["itemListElement"].append(el)
    return f'<nav class="crumbs">{" › ".join(parts)}</nav>', ld


def faq_html(qa: list[tuple[str, str]]) -> tuple[str, dict]:
    e = html.escape
    body = "".join(f'<details open><summary>{e(q)}</summary><p>{e(a)}</p></details>' for q, a in qa)
    ld = {"@context": "https://schema.org", "@type": "FAQPage",
          "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                         for q, a in qa]}
    return f'<h2>Najczęstsze pytania</h2><div class="faq">{body}</div>', ld


def updated(db: Database, now: datetime) -> str:
    try:
        t = datetime.fromisoformat(db.get("last_scan", "") or "")
        if now.tzinfo is not None and t.tzinfo is not None:
            t = t.astimezone(now.tzinfo)
    except ValueError:
        t = now
    return f"{t:%d.%m.%Y, %H:%M}"


def _ddmmyyyy(iso: str) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}"


# --- strona kierunku ------------------------------------------------------------------------------------
def months_text(d: Dest) -> tuple[str, str] | None:
    """('w lutym (od 2890 zł) i w marcu (od 3010 zł)', 'w lipcu (od 4200 zł)') z ostatniego skanu."""
    if len(d.months) < 2:
        return None
    rows = sorted(d.months, key=lambda r: r[2])

    def fmt(r):
        return f"{MONTHS_IN[int(r[0][5:7]) - 1]} (od {zl(r[2])})"
    cheap = " i ".join(fmt(r) for r in rows[:2])
    return cheap, fmt(rows[-1])


def dest_page(cfg: dict, db: Database, d: Dest, all_d: dict[str, Dest], now: datetime) -> str:
    e = html.escape
    today = now.date()
    n, to = name(cfg, d.code), to_dest(cfg, d.code)
    group = cfg["groups"][d.group]
    best = d.best
    usual = d.typical or d.base
    country = COUNTRY.get(d.code, "")
    from .kapitan import COUNTRY_PL
    cname = COUNTRY_PL.get(country, "")
    title = f"Tanie loty {to} z Polski - aktualne ceny i historia | Kapitan Okazja"

    # --- wstęp z liczbami ---
    if best:
        lead = (f"Najtańszy bilet w obie strony {to} kosztuje teraz <b>{zl(best.price)}</b> "
                f"z {e(name_from(cfg, best.origin))} ({e(pl_dates(best, today))}).")
        if usual:
            diff = (1 - best.price / usual) * 100
            lead += f" Typowo ok. {zl(usual)}" + (f", czyli teraz taniej o {diff:.0f}%." if diff >= 5 else ".")
        desc = (f"Loty {to} z Polski od {zl(best.price)} w obie strony (z {name_from(cfg, best.origin)}). "
                f"Ceny z {len(d.per_origin)} {_plural(len(d.per_origin), 'lotniska', 'lotnisk', 'lotnisk')}, "
                "historia cen i najtańsze miesiące. Aktualizacja co pół godziny.")
    else:
        lead = (f"W ostatnim skanie nie znalazłem biletów {to} spełniających moje kryteria. "
                "Sprawdzam ceny co pół godziny, więc zajrzyj później.")
        desc = f"Ceny lotów {to} z polskich lotnisk, historia cen i najtańsze miesiące wylotu."
    crumb, crumb_ld = crumbs(cfg, [("Wszystkie kierunki", "./"), (n, "")])
    out = [crumb, f'<h1 class="page">Tanie loty {e(to)} z Polski</h1>', f'<p class="lead">{lead}</p>']
    if d.deal is not None:
        o = d.deal.offer
        icon = "🔥 Okazja" if d.deal.level == "steal" else "👀 Warto"
        out.append(f'<div class="deal{" good" if d.deal.level == "good" else ""}">{icon}: {zl(o.price)} z '
                   f'{e(name_from(cfg, o.origin))}, {e(pl_dates(o, today))}. '
                   f'<a href="{e(links.aviasales(o))}">Zobacz bilety</a></div>')

    # --- liczby w kafelkach ---
    tiles = []
    if best:
        tiles.append(f'<div class="tile"><small>Teraz od</small><b>{zl(best.price)}</b>'
                     f'<span>z {e(name_from(cfg, best.origin))}</span></div>')
    if usual:
        tiles.append(f'<div class="tile"><small>Typowo</small><b>{zl(usual)}</b><span>mediana z 60 dni</span></div>')
    if d.low:
        tiles.append(f'<div class="tile"><small>Najniżej</small><b>{zl(d.low[0])}</b>'
                     f'<span>{_ddmmyyyy(d.low[1])}</span></div>')
    if tiles:
        out.append(f'<div class="tiles">{"".join(tiles)}</div>')

    # --- tabela: każde lotnisko ---
    rows = []
    for code in sorted(d.origins, key=lambda c: (d.per_origin[c].price if c in d.per_origin else 9e9)):
        o = d.per_origin.get(code)
        if o is None:
            rows.append(f'<tr><td>{e(name(cfg, code))}</td><td class="muted" colspan="2">brak biletu w ostatnim '
                        'skanie</td></tr>')
            continue
        mark = deal_mark(cfg, d, o)
        rows.append(f'<tr{" class=\"best\"" if o is best else ""}><td><b>{e(origin_label(cfg, o, code))}</b>'
                    f'{"<br>" + mark if mark else ""}</td>'
                    f'{termin_cell(cfg, o, now)}'
                    f'<td class="p">{zl(o.price)}<a class="go" href="{e(links.aviasales(o))}">Sprawdź</a></td></tr>')
    out.append(f'<h2>Najtańszy lot {e(to)} z każdego lotniska</h2><div class="box">'
               '<table class="offers"><tr><th>Lotnisko</th><th>Termin</th><th class="r">Cena</th></tr>'
               f'{"".join(rows)}</table>')
    bag = ""
    if group.get("carry_on_only"):
        bag = "W cenie jest mały plecak pod siedzenie, walizka zwykle kosztuje dodatkowo."
    elif best and no_checked_bag(cfg, best):
        bag = (f"Najtańsza taryfa prawdopodobnie nie ma walizki rejestrowanej (zwykle ok. +{group.get('bag_cost', 0):.0f} zł "
               "w obie strony).")
    elif best:
        bag = "Przy najtańszej ofercie walizka jest zwykle w cenie (typowe zasady tej linii)."
    out.append(f'<p class="muted" style="margin:6px 0 0">Cena za 1 osobę w obie strony, pobyt '
               f'{cfg["stay_min_days"]}-{cfg["stay_max_days"]} dni. {bag}</p></div>')

    # --- historia i miesiące ---
    hist = []
    if len(d.series) >= 3:
        refs = [(float(usual), f"{usual:.0f}")] if usual else []
        hist.append(f'<p class="muted" style="margin:4px 0 0">Najniższa cena dnia z ostatnich {len(d.series)} dni'
                    + (', przerywana linia = typowa cena' if usual else '') + '.</p>' + _sparkline(d.series, refs))
    else:
        hist.append('<p class="muted">Historia cen dopiero się zbiera: wykres pojawi się po kilku dniach.</p>')
    if d.low and d.first_day:
        hist.append(f'<p class="muted">Najniższa cena od {_ddmmyyyy(d.first_day)}: <b>{zl(d.low[0])}</b> '
                    f'({_ddmmyyyy(d.low[1])}).</p>')
    out.append(f'<h2>Historia cen {e(to)}</h2><div class="box">{"".join(hist)}</div>')
    mt = months_text(d)
    if mt:
        ap = best.destination_airport if best else d.code
        cal = _months(d.months, lambda eff, lg: classify(cfg, d.group, d.code, "economy", eff, d.base, d.typical, lg)[0],
                      ap, "economy")
        out.append(f'<h2>Kiedy najtaniej lecieć {e(to)}?</h2><div class="box">'
                   f'<p style="margin:6px 0 0">Najtańsze bilety są teraz przy wylocie {e(mt[0])}.</p>{cal}</div>')

    # --- biznes ---
    if d.biz:
        b = d.biz[0]
        txt = (f"Najtańszy bilet w klasie biznes {to}: <b>{zl(b.price)}</b> z {e(name_from(cfg, b.origin))} "
               f"({e(pl_dates(b, today))}).")
        if d.biz_base:
            txt += f" Typowo ok. {zl(d.biz_base)}."
        out.append(f'<h2>Klasa biznes</h2><div class="box"><p style="margin:6px 0">{txt}</p>'
                   f'<a class="go" href="{e(links.aviasales(b))}">Sprawdź biznes</a></div>')

    # --- FAQ z danych ---
    qa = []
    if best:
        a = f"Najtańszy bilet w obie strony z Polski kosztuje teraz od {zl(best.price)} (z {name_from(cfg, best.origin)}, " \
            f"{pl_dates(best, today)})."
        if usual:
            a += f" Typowa najniższa cena z ostatnich 60 dni to ok. {zl(usual)}."
        if d.low and d.first_day:
            a += f" Najtaniej od {_ddmmyyyy(d.first_day)} było {zl(d.low[0])}."
        qa.append((f"Ile kosztuje lot {to}?", a))
    if mt:
        qa.append((f"Kiedy najtaniej lecieć {to}?",
                   f"W aktualnych cenach najtaniej jest przy wylocie {mt[0]}. Najdrożej wypada wylot {mt[1]}."))
    if len(d.per_origin) >= 2:
        po = sorted(d.per_origin.values(), key=lambda o: o.price)
        others = ", ".join(f"z {name_from(cfg, o.origin)} {zl(o.price)}" for o in po[1:4])
        qa.append(("Z jakiego lotniska najtaniej?",
                   f"Teraz najtaniej {to} polecisz z {name_from(cfg, po[0].origin)} ({zl(po[0].price)}). "
                   f"Dla porównania: {others}."))
    if best:
        if group.get("carry_on_only"):
            qa.append(("Czy w cenie jest bagaż?", "Na lotach po Europie w cenie jest mały plecak pod siedzenie. "
                       "Walizkę i większy bagaż podręczny zwykle trzeba dokupić."))
        elif no_checked_bag(cfg, best):
            qa.append(("Czy w cenie jest bagaż?", "Najtańsza taryfa zwykle nie ma walizki rejestrowanej. "
                       f"Dopłata za walizkę w obie strony to zwykle ok. {group.get('bag_cost', 0):.0f} zł."))
        else:
            qa.append(("Czy w cenie jest bagaż?", "Przy najtańszej ofercie walizka rejestrowana jest zwykle w cenie "
                       "(typowe zasady linii, sprawdź przy zakupie)."))
    jsonld = [crumb_ld]
    if len(qa) >= 2:
        fh, fld = faq_html(qa)
        out.append(fh)
        jsonld.append(fld)

    # --- linki: podobne kierunki, zakładka, kanał ---
    same = [x for x in all_d.values() if x.code != d.code and x.file and COUNTRY.get(x.code) == country and country]
    rest = sorted((x for x in all_d.values() if x.code != d.code and x.file and x.group == d.group and x not in same),
                  key=lambda x: x.best.price if x.best else 9e9)
    rel = (same + rest)[:RELATED]
    if rel:
        chips = "".join(f'<a href="{e(x.file)}">{flag(COUNTRY.get(x.code))} {e(name(cfg, x.code))}'
                        + (f' <b>{zl(x.best.price)}</b>' if x.best else "") + '</a>' for x in rel)
        out.append(f'<h2>Podobne kierunki</h2><div class="chips">{chips}</div>')
    gpage = GROUP_PAGE.get(d.group)
    more = []
    if gpage:
        more.append(f'<a href="../{"" if gpage == "index.html" else gpage}">{GROUP_ICON.get(d.group, "")} '
                    f'{e(group["name"])}: wszystkie okazje</a>')
    more.append('<a href="./">✈️ Wszystkie kierunki</a>')
    out.append(f'<div class="chips" style="margin-top:10px">{"".join(more)}</div>')
    where = f"{cname}, " if cname and cname != n else ""
    out.append(f'<p class="muted" style="margin-top:16px">{e(where)}{e(n)} · ostatnia aktualizacja: '
               f'{updated(db, now)}</p>')
    return page(cfg, title=title, desc=desc, path=d.file, indexable=d.indexable, body="".join(out), now=now,
                jsonld=jsonld)


# --- strona lotniska ------------------------------------------------------------------------------------
def origin_rows(cfg: dict, code: str, all_d: dict[str, Dest]) -> dict[str, list[tuple[Dest, Offer | None]]]:
    """Grupa → [(kierunek, najtańsza oferta z tego lotniska albo None)], od najtańszej."""
    out: dict[str, list] = {}
    for gkey, group in cfg["groups"].items():
        if code not in origins_of(cfg, group):
            continue
        rows = [(all_d[dest], all_d[dest].per_origin.get(code)) for dest in group["destinations"]]
        out[gkey] = sorted(rows, key=lambda r: r[1].price if r[1] else 9e9)
    return out


def origin_page(cfg: dict, db: Database, code: str, file: str, all_d: dict[str, Dest], now: datetime) -> tuple[str, bool]:
    e = html.escape
    today = now.date()
    frm, n = name_from(cfg, code), name(cfg, code)
    by_group = origin_rows(cfg, code, all_d)
    found = [(d, o) for rows in by_group.values() for d, o in rows if o is not None]
    indexable = len(found) >= MIN_ORIGIN_ROWS
    title = f"Tanie loty z {frm} - najtańsze kierunki teraz | Kapitan Okazja"
    crumb, crumb_ld = crumbs(cfg, [("Wszystkie kierunki", "./"), (f"Z {frm}", "")])
    out = [crumb, f'<h1 class="page">Tanie loty z {e(frm)}</h1>']
    if found:
        cheapest = min(found, key=lambda r: r[1].price)
        deals = [r for r in found if level_of(cfg, r[0], r[1])]
        lead = (f"Z {e(frm)} najtaniej polecisz teraz {e(to_dest(cfg, cheapest[0].code))} za "
                f"<b>{zl(cheapest[1].price)}</b> w obie strony. Aktualne ceny do {len(found)} "
                f"{_plural(len(found), 'kierunku', 'kierunków', 'kierunków')}")
        lead += (f", w tym {len(deals)} {_plural(len(deals), 'okazja', 'okazje', 'okazji')} taniej niż zwykle."
                 if deals else ".")
        main = cfg["origins"]["main"][0] if cfg["origins"]["main"] else ""
        if main and code != main:  # porównanie z Warszawą: gdzie z tego lotniska taniej
            both = [(d, o) for d, o in found if main in d.per_origin]
            cheaper = [(d, o) for d, o in both if o.price < d.per_origin[main].price]
            if both:
                lead += (f" Do {len(cheaper)} z {len(both)} {_plural(len(both), 'kierunku', 'kierunków', 'kierunków')} "
                         f"jest teraz taniej niż z {e(name_from(cfg, main))}.")
        desc = (f"Najtańsze loty z {frm}: {to_dest(cfg, cheapest[0].code)} od {zl(cheapest[1].price)} w obie strony. "
                f"Aktualne ceny do {len(found)} kierunków w Europie i Azji, sprawdzane co pół godziny.")
    else:
        lead = f"W ostatnim skanie nie znalazłem biletów z {e(frm)}. Sprawdzam ceny co pół godziny."
        desc = f"Ceny lotów z {frm} do Europy i Azji, sprawdzane co pół godziny."
    out.append(f'<p class="lead">{lead}</p>')
    for gkey, rows in by_group.items():
        group = cfg["groups"][gkey]
        trs = []
        for d, o in rows:
            label = f'{flag(COUNTRY.get(d.code))} <a class="dl" href="{e(d.file)}">{e(name(cfg, d.code))}</a>'
            if o is None:
                trs.append(f'<tr><td>{label}</td><td class="muted" colspan="2">brak biletu w ostatnim skanie</td></tr>')
                continue
            mark = deal_mark(cfg, d, o)
            trs.append(f'<tr><td>{label}{"<br>" + mark if mark else ""}</td>'
                       f'{termin_cell(cfg, o, now)}'
                       f'<td class="p">{zl(o.price)}<a class="go" href="{e(links.aviasales(o))}">Sprawdź</a></td></tr>')
        out.append(f'<h2>{GROUP_ICON.get(gkey, "✈️")} {e(group["name"])} z {e(frm)}</h2><div class="box">'
                   '<table class="offers"><tr><th>Kierunek</th><th>Termin</th><th class="r">Cena</th></tr>'
                   f'{"".join(trs)}</table></div>')
    out.append('<p class="muted">Cena za 1 osobę w obie strony. 🔥 Okazja i 👀 Warto to te same oceny co na kanale: '
               'porównuję cenę z progami i z typową ceną na tej trasie.</p>')
    others = [c for c in all_origins(cfg) if c != code]
    out.append('<h2>Inne lotniska</h2><div class="chips">'
               + "".join(f'<a href="{e(origin_file(cfg, c))}">z {e(name_from(cfg, c))}</a>' for c in others)
               + '<a href="./">✈️ Wszystkie kierunki</a></div>')
    out.append(f'<p class="muted" style="margin-top:16px">{e(n)} · ostatnia aktualizacja: {updated(db, now)}</p>')
    return page(cfg, title=title, desc=desc, path=file, indexable=indexable, body="".join(out), now=now,
                jsonld=[crumb_ld]), indexable


def all_origins(cfg: dict) -> list[str]:
    o = cfg["origins"]
    return list(dict.fromkeys(o["main"] + o.get("secondary", [])))


def origin_file(cfg: dict, code: str) -> str:
    return f"z-{slug(name_from(cfg, code))}.html"


# --- spis -----------------------------------------------------------------------------------------------
def index_page(cfg: dict, db: Database, all_d: dict[str, Dest], now: datetime, indexable: bool) -> str:
    e = html.escape
    crumb, crumb_ld = crumbs(cfg, [("Wszystkie kierunki", "")])
    priced = [d for d in all_d.values() if d.best]
    out = [crumb, '<h1 class="page">Tanie loty z Polski: wszystkie kierunki</h1>',
           f'<p class="lead">Sprawdzam co pół godziny ceny lotów z {len(all_origins(cfg))} polskich lotnisk do '
           f'{len(all_d)} kierunków. Przy każdym: najtańszy bilet z każdego lotniska, historia cen i najtańsze '
           'miesiące wylotu.</p>']
    if priced:
        top = sorted(priced, key=lambda d: (d.best.price / (d.typical or d.base or d.best.price)))[:1][0]
        usual = top.typical or top.base
        if usual and top.best.price < usual:
            out.append(f'<p class="lead">Najbardziej poniżej typowej ceny jest teraz <a class="dl" href="{e(top.file)}">'
                       f'{e(name(cfg, top.code))}</a>: {zl(top.best.price)} zamiast zwykłych {zl(usual)}.</p>')
    out.append('<h2>Z Twojego lotniska</h2><div class="chips">'
               + "".join(f'<a href="{e(origin_file(cfg, c))}">z {e(name_from(cfg, c))}</a>' for c in all_origins(cfg))
               + '</div>')
    for gkey, group in cfg["groups"].items():
        ds = sorted((all_d[x] for x in group["destinations"]), key=lambda d: name(cfg, d.code))
        items = "".join(f'<li>{flag(COUNTRY.get(d.code))} <a class="dl" href="{e(d.file)}">'
                        f'Loty {e(to_dest(cfg, d.code))}</a>'
                        + (f' <span class="muted">od {zl(d.best.price)}</span>' if d.best else "") + '</li>'
                        for d in ds)
        out.append(f'<h2>{GROUP_ICON.get(gkey, "✈️")} {e(group["name"])}</h2>'
                   f'<div class="box"><ul class="plain cols">{items}</ul></div>')
    out.append(f'<p class="muted" style="margin-top:16px">Ostatnia aktualizacja: {updated(db, now)}</p>')
    return page(cfg, title="Tanie loty z Polski - wszystkie kierunki i lotniska | Kapitan Okazja",
                desc=(f"Ceny lotów z {len(all_origins(cfg))} polskich lotnisk do {len(all_d)} kierunków w Europie, "
                      "Azji i dalej: najtańsze bilety teraz, historia cen, najtańsze miesiące."),
                path="index.html", indexable=indexable, body="".join(out), now=now, jsonld=[crumb_ld],
                current="loty/")


def write_all(cfg: dict, db: Database, out_dir: Path, now: datetime) -> tuple[list[tuple[str, bool]], dict[str, str]]:
    """Strony do out_dir (data/kapitan/loty/). Zwraca ([(ścieżka względem katalogu strony, do Google?)],
    {kierunek: plik}). Bez public_url (podgląd) wszystko ma noindex i nic nie idzie do mapy strony."""
    out_dir.mkdir(parents=True, exist_ok=True)
    public = bool((cfg.get("site", {}).get("public_url") or "").strip())
    cfg = {**cfg, "groups": cfg.get("_all_groups", cfg["groups"])}
    all_d = collect(cfg, db, now.date())
    used: set[str] = {"index.html"} | {origin_file(cfg, c) for c in all_origins(cfg)}
    for d in all_d.values():
        f = f"{slug(name(cfg, d.code)) or d.code.lower()}.html"
        if f in used:  # dwa kierunki o tej samej nazwie: dopisujemy kod
            f = f"{f[:-5]}-{d.code.lower()}.html"
        used.add(f)
        d.file = f
    pages: list[tuple[str, bool]] = []
    files: dict[str, str] = {}
    for d in all_d.values():
        files[d.file] = dest_page(cfg, db, d, all_d, now)
        pages.append((d.file, public and d.indexable))
    for c in all_origins(cfg):
        f = origin_file(cfg, c)
        files[f], ok = origin_page(cfg, db, c, f, all_d, now)
        pages.append((f, public and ok))
    any_ok = any(ok for _, ok in pages)
    files["index.html"] = index_page(cfg, db, all_d, now, any_ok)
    pages.insert(0, ("index.html", public and any_ok))
    for f, text in files.items():
        (out_dir / f).write_text(text, encoding="utf-8")
    for old in out_dir.glob("*.html"):  # kierunek usunięty z configu: jego strona znika
        if old.name not in files:
            old.unlink()
    return [(f"loty/{f}", ok) for f, ok in pages], {d.code: d.file for d in all_d.values()}
