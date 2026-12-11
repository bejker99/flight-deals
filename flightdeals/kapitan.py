"""Kapitan Okazja: publiczna strona z okazjami (kapitanokazja.pl).

Te same dane co prywatny dashboard (dashboard.py, bejkerlata.pl), ale tylko to, co przyda się obserwującym:
kafelki z najważniejszym na wierzchu, szczegóły po rozwinięciu, przycisk kanału. Bez Twojego priorytetu,
tabel z alertami, progów, wyszukiwarki z PIN-em i strony "z zagranicy".
"""
from __future__ import annotations

import html
import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import extras, links, posts
from .airlines import NAMES as AIRLINE_NAMES
from .dashboard import CSS, JS, MONTHS_PL, THEME_EARLY, _external_new_tab, _months, _sparkline, card_id, overview
from .db import Database
from .deals import (classify, find_deal, from_elsewhere, is_self_transfer, no_checked_bag, thresholds, typical_price,
                    baggage_text)
from .models import Offer, age_hours
from .notify import (GOOGLE_GAP, STALE_HOURS, carrier_text, combo_text, google_gap, name, name_from, price_diff,
                     price_lines, route_lines, via_home)
from .public import COUNTRY, _stops, flag
from .route import day, total_minutes
from .verify import Verification, summary_lines

log = logging.getLogger(__name__)

DIR = "kapitan"  # podkatalog obok stron dashboardu (data/kapitan/); stąd strona idzie na kapitanokazja.pl
SUB = "www"      # SubID linków partnerskich z tej strony (osobno w statystykach)
PAGES = [("index.html", "🌏 Azja", "asia"), ("europa.html", "☀️ Europa", "europe"), ("daleko.html", "🌴 Daleko", "world")]
FILES = ["logo.svg", "kapitan-180.png", "kapitan-512.png"]  # z web/, potrzebne tej stronie

PUBLIC_CSS = CSS + """
/* --- wygląd 2026: marka, kafelki z najważniejszym na wierzchu, szczegóły po rozwinięciu --- */
.viz-root{max-width:1240px}
.brand{display:flex;align-items:center;gap:10px}.brand img{width:44px;height:44px;border-radius:50%;
box-shadow:0 2px 8px rgba(0,0,0,.15)}.brand h1{font-size:21px;margin:0;letter-spacing:-.01em}
.brand small{display:block;font-size:13px;color:var(--text-secondary);font-weight:500}
.tabs{position:sticky;top:0;z-index:5;margin:-16px -16px 10px;padding:10px 16px;overflow-x:auto;scrollbar-width:none;
background:color-mix(in srgb,var(--surface-0) 88%,transparent);backdrop-filter:blur(10px)}
.tabs::-webkit-scrollbar{display:none}.tabs a{white-space:nowrap;flex:none}
.join{padding:8px 12px;margin:10px 0 4px}.join>span:first-child{font-size:22px}
.intro{margin:6px 0 0;font-size:13px;color:var(--text-secondary)}
h2{font-size:19px;margin:30px 0 12px;letter-spacing:-.01em}
.grid{grid-template-columns:repeat(auto-fill,minmax(285px,1fr));gap:14px;align-items:start}
.card.steal,.card.good,.card.plain{padding:0;overflow:hidden;border-radius:16px;
box-shadow:0 1px 2px rgba(0,0,0,.04),0 4px 14px rgba(0,0,0,.05);transition:transform .15s,box-shadow .15s}
@media (hover:hover){.card.steal:hover,.card.good:hover,.card.plain:hover{transform:translateY(-2px);
box-shadow:0 2px 4px rgba(0,0,0,.05),0 10px 24px rgba(0,0,0,.09)}}
.ch{display:flex;align-items:center;gap:10px;padding:12px 14px;border-bottom:1px solid var(--border)}
.card.steal .ch{background:linear-gradient(115deg,#ffb04c 0%,#ff6a4d 45%,#e2457a 100%);color:#fff;border:0}
.card.good .ch{background:linear-gradient(115deg,#47b8ff 0%,#2f6be0 100%);color:#fff;border:0}
.ch .fl{font-size:30px;line-height:1;flex:none}.noflags .ch .fl{display:none}
.join img{width:34px;height:34px;border-radius:50%;flex:none}
.ch .t{min-width:0}.ch .dest{font-size:18px;font-weight:750;letter-spacing:-.01em;line-height:1.15}
.ch .sub{font-size:12.5px;opacity:.85;line-height:1.3}
.card.plain .ch .sub{color:var(--text-secondary);opacity:1}
.badge{margin-left:auto;flex:none;background:#fff;font-weight:750;font-size:12px;border-radius:99px;padding:4px 10px;
white-space:nowrap;box-shadow:0 2px 6px rgba(0,0,0,.12)}
.card.steal .badge{color:#d4380d}.card.good .badge{color:#2f6be0}
.cb{padding:12px 14px 12px;display:flex;flex-direction:column;gap:8px}
.pr{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.cb .price{font-size:32px;font-weight:800;letter-spacing:-.03em;line-height:1}
.was{font-size:13px;color:var(--text-secondary)}
.off{background:#ffe14d;color:#1d1b3a;font-weight:800;font-size:12.5px;border-radius:6px;padding:2px 7px}
.facts{display:flex;flex-wrap:wrap;gap:5px}.facts span{font-size:12.5px;background:var(--surface-0);
border:1px solid var(--border);border-radius:99px;padding:3px 9px;white-space:nowrap}
.facts span.w{color:var(--caution);border-color:color-mix(in srgb,var(--caution) 40%,transparent)}
.fresh{font-size:12.5px;color:var(--text-secondary)}.fresh.warn{color:var(--caution)}.ok{color:var(--good)}
.cta{display:block;text-align:center;background:var(--series-1);color:#fff;font-weight:700;font-size:15px;padding:11px;
border-radius:11px;text-decoration:none;margin-top:2px}.cta:hover{filter:brightness(1.07)}
.card.steal .cta{background:linear-gradient(115deg,#ff6a4d,#e2457a)}
.alt{font-size:12.5px;color:var(--text-secondary);text-align:center}.alt a{color:var(--series-1);text-decoration:none}
.more{border-top:1px dashed var(--border);margin-top:2px;padding-top:6px}
.more summary{font-size:12.5px;color:var(--text-secondary);list-style:none;text-align:center;padding:2px}
.more summary::-webkit-details-marker{display:none}.more summary::after{content:" ▾"}.more[open] summary::after{content:" ▴"}
.live{color:var(--series-1);text-decoration:none;font-weight:600}
@media (max-width:520px){.join small{display:none}.join b{font-size:13.5px}}
.stats{margin-top:28px}.stats>summary{font-weight:700;font-size:16px;padding:6px 0}
"""

# bez aplikacji na telefon (to zostaje w prywatnym widoku) i bez wzmianki o automacie
# flagi-emoji: Windows (poza Firefoksem) pokazuje zamiast nich litery "VN", "KR" - wtedy chowamy flagi
NOFLAGS_EARLY = ("try{var u=navigator.userAgent;if(/Windows/.test(u)&&!/Firefox/.test(u))"
                 "document.documentElement.classList.add('noflags')}catch(e){}")
FLAG_CHECK = """try{const c=document.createElement('canvas');c.width=c.height=24;const x=c.getContext('2d');
x.font='18px sans-serif';x.fillText('🇵🇱',0,20);const d=x.getImageData(0,0,24,24).data;let red=false;
for(let i=0;i<d.length;i+=4){if(d[i]>150&&d[i+1]<90&&d[i+2]<90&&d[i+3]>100){red=true;break}}
if(!red)document.documentElement.classList.add('noflags')}catch(e){}
"""
PUBLIC_JS = FLAG_CHECK + (JS.replace("if('serviceWorker' in navigator)navigator.serviceWorker.register('sw.js').catch(()=>{});", "")
             .replace("' h - automat na GitHubie mógł stanąć. Ceny poniżej mogą być nieaktualne.'",
                      "' h. Ceny poniżej mogą być nieaktualne.'"))

HOWTO = """<details class="card" style="margin-top:24px"><summary><b>Skąd te ceny?</b></summary>
<ul class="muted" style="padding-left:18px;margin:8px 0 0">
<li>Co pół godziny sprawdzam ceny lotów z Polski i porównuję je z typową ceną na każdej trasie.
<b>🔥 Okazja</b> = wyraźnie taniej niż zwykle, <b>👀 Warto</b> = dobra cena.</li>
<li>Cena to bilet w obie strony dla 1 osoby. Sprawdzam je co pół godziny, ale Aviasales podaje ceny
z wyszukiwań innych osób: 🕒 mówi, kiedy ktoś ostatnio widział daną cenę. ✅ znaczy, że potwierdziłem ją na żywo
w Google Flights. Ceny lotów szybko się zmieniają, więc przed zakupem sprawdź w linku - tam zobaczysz cenę
z tej chwili.</li>
<li><b>🎒 / 🧳</b> mówi, czy w cenie jest walizka. To typowe zasady linii, nie konkretnej taryfy.</li>
<li><b>🧩 Bilety łączone</b> = osobne bilety na odcinki: gdy pierwszy lot się spóźni, następny przepada bez zwrotu.</li>
<li>Linki do biletów, eSIM i atrakcji są partnerskie: jeśli coś kupisz, dostaję małą prowizję, a Ty płacisz tyle samo.
To utrzymuje tę stronę i kanał.</li>
</ul></details>"""


COUNTRY_PL = {"JP": "Japonia", "KR": "Korea Płd.", "CN": "Chiny", "HK": "Hongkong", "TH": "Tajlandia", "VN": "Wietnam",
              "ID": "Indonezja", "LK": "Sri Lanka", "MV": "Malediwy", "AE": "Emiraty", "US": "USA", "MX": "Meksyk",
              "ES": "Hiszpania", "IT": "Włochy", "PT": "Portugalia", "GR": "Grecja", "CY": "Cypr", "MT": "Malta",
              "GE": "Gruzja", "MA": "Maroko"}


def pl_dates(d1: date, d2: date) -> str:
    """10-16 sty / 28 lut - 6 mar (krótko, do kafelka)."""
    if d1.month == d2.month:
        return f"{d1.day}-{d2.day} {MONTHS_PL[d2.month - 1]}"
    return f"{d1.day} {MONTHS_PL[d1.month - 1]} - {d2.day} {MONTHS_PL[d2.month - 1]}"


def seen_text(hours: float) -> str:
    """Aviasales zna cenę z czyjegoś wyszukiwania - piszemy, kiedy ktoś ją widział (my sprawdzamy co 30 min)."""
    if hours < 1:
        return "ktoś widział tę cenę niecałą godzinę temu"
    if hours < 48:
        return f"ktoś widział tę cenę {hours:.0f} h temu"
    return f"ktoś widział tę cenę {hours / 24:.0f} dni temu"


def _hours_short(o: Offer) -> str:
    mins = [m for m in total_minutes(o) if m]
    if not mins:
        return ""
    h = max(mins) / 60
    return f"{h:.0f} h" if h >= 2 else f"{h:.1f} h".replace(".", ",")


def _card(cfg: dict, db: Database, gkey: str, dest: str, cabin: str, alert_by_key: dict,
          today: date, since: str, compare: dict | None = None) -> str:
    """Kafelek: na wierzchu cena i to, co decyduje o kliknięciu; reszta w rozwijanych szczegółach."""
    hist = cfg["history"]
    abroad = bool(cfg.get("_abroad"))
    offers = db.latest_offers(dest, cabin)
    cab = " · biznes" if cabin == "business" else ""
    title = f'{html.escape(name(cfg, dest))}{cab}'
    cid = card_id(dest, cabin)
    if not offers:
        if cabin == "business":
            return ""  # brak danych dla biznesu to norma - nie zaśmiecamy
        return (f'<div class="card" id="{cid}"><div class="dest">{title}</div>'
                f'<div class="muted">Brak ofert w ostatnim skanie.</div></div>')
    series = db.conn.execute(
        "SELECT day, price FROM daily_min WHERE destination=? AND cabin=? AND day>=? ORDER BY day",
        (dest, cabin, since)).fetchall()
    th = thresholds(cfg, gkey, dest, cabin)
    base = db.baseline(dest, cabin, today, hist["window_days"], hist["min_days"])
    typical = typical_price(cfg, db, dest, cabin, today)
    deal = find_deal(cfg, gkey, dest, cabin, offers, base, typical)
    best = deal.offer if deal else offers[0]  # ta sama oferta, o której jest alert

    alert = alert_by_key.get(f"{cabin}|{dest}")

    recent = (today - timedelta(days=3)).isoformat()
    vrow = (db.conn.execute(  # najpierw sprawdzenie właśnie tej oferty, inaczej najnowsze dla kierunku
        "SELECT ts, key, data FROM verifications WHERE key = ? AND ts >= ? ORDER BY ts DESC LIMIT 1",
        (best.key, recent)).fetchone() or db.conn.execute(
        "SELECT ts, key, data FROM verifications WHERE destination = ? AND cabin = ? AND ts >= ? ORDER BY ts DESC LIMIT 1",
        (dest, cabin, recent)).fetchone())
    vobj = Verification.from_json(vrow[2]) if vrow else None
    v_same = vobj if vrow and vrow[1] == best.key else None  # linia z Google tylko dla tych samych dat
    e = html.escape
    stale_h = cfg.get("freshness", {}).get("stale_hours", STALE_HOURS)
    age = age_hours(best, datetime.now(timezone.utc))
    stale = age is not None and age > stale_h and not (v_same is not None and v_same.price is not None)
    # --- na wierzchu: tylko to, co decyduje o kliknięciu ---------------------------------------
    lvl = alert[0] if alert else None
    country = COUNTRY.get(dest, "")
    badge = {"steal": '<span class="badge">🔥 Okazja</span>', "good": '<span class="badge">👀 Warto</span>'}.get(lvl, "")
    frm_name = name_from(cfg, best.origin_airport if from_elsewhere(cfg, best) else best.origin)
    cname = COUNTRY_PL.get(country, "")
    sub = " · ".join(x for x in [cname if cname != name(cfg, dest) else "", f"z {e(frm_name)}"] if x)
    usual = typical or base
    was = ""
    if usual and usual >= best.price * 1.15:
        was = (f'<span class="was">zwykle {usual:.0f} zł</span>'
               f'<span class="off">-{(1 - best.price / usual) * 100:.0f}%</span>')
    carrier = AIRLINE_NAMES.get((best.airline or "").upper()) or ""
    trip = " · ".join(x for x in [carrier, _stops(best), _hours_short(best)] if x)
    if best.cabin == "business":
        bag = '<span>💺 biznes, bagaż w cenie</span>'
    elif cfg["groups"][gkey].get("carry_on_only"):
        bag = '<span>🎒 plecak w cenie</span>'
    elif no_checked_bag(cfg, best):
        bag = '<span class="w">🎒 bez walizki</span>'
    else:
        bag = '<span>🧳 walizka w cenie</span>'
    facts = [f'<span>🗓️ {pl_dates(best.depart, best.ret)} · {best.stay_days} dni</span>']
    if trip:
        facts.append(f'<span>✈️ {e(trip)}</span>')
    facts.append(bag)
    confirmed = v_same is not None and v_same.price is not None and google_gap(best, v_same) is not None \
        and google_gap(best, v_same) < GOOGLE_GAP
    # Google sprawdzał te daty i wyszło wyraźnie drożej - mówimy to wprost (uczciwiej niż samo "Google 241 zł" w linku)
    pricier = (v_same is not None and v_same.price is not None and not confirmed
               and (google_gap(best, v_same) or 0) >= GOOGLE_GAP)
    g_note = f" · w Google Flights {v_same.price:.0f} zł" if pricier else ""
    if confirmed:
        fresh = f'<div class="fresh ok">✅ potwierdzone w Google Flights ({v_same.price:.0f} zł)</div>'
    elif stale:
        fresh = f'<div class="fresh warn">🕒 {seen_text(age)}, mogła już zniknąć{g_note}</div>'
    elif age is not None:
        fresh = f'<div class="fresh{" warn" if pricier else ""}">🕒 {seen_text(age)}{g_note}</div>'
    else:
        fresh = ""
    top_warn = []
    if is_self_transfer(cfg, best):
        top_warn.append("⚠️ bilety łączone - przesiadka na własne ryzyko")
    if abroad and via_home(cfg, best):
        top_warn.append(f"⚠️ przesiadka w Polsce ({via_home(cfg, best)})")
    cmp_line = ""
    if compare is not None and (dest, cabin) in compare:
        d = compare[(dest, cabin)] - best.price
        cmp_line = (f'<div class="fresh">🇵🇱 z Polski {compare[(dest, cabin)]:.0f} zł → '
                    + (f'<b class="ok">taniej o {d:.0f} zł</b>' if d > 0 else f'drożej o {-d:.0f} zł') + '</div>')
    g_price = f" {v_same.price:.0f} zł" if v_same is not None and v_same.price is not None else ""
    alts = [f'<a href="{e(links.google_flights(best))}">Google{g_price}</a>',
            f'<a href="{e(links.kiwi(best))}">Kiwi</a>', f'<a href="{e(links.skyscanner(best))}">Skyscanner</a>']
    top = (f'<div class="ch"><span class="fl">{flag(country) if country else "✈️"}</span>'
           f'<div class="t"><div class="dest">{title}</div><div class="sub">{sub}</div></div>{badge}</div>'
           f'<div class="cb"><div class="pr"><span class="price{" old" if stale else ""}">{best.price:.0f} zł</span>{was}</div>'
           f'<div class="facts">{"".join(facts)}</div>{fresh}{cmp_line}'
           + "".join(f'<div class="fresh warn">{e(x)}</div>' for x in top_warn)
           + f'<a class="cta" href="{e(links.aviasales(best))}">Zobacz bilety · {best.price:.0f} zł</a>'
           f'<div class="alt">Porównaj: {" · ".join(alts)}</div>')

    # --- szczegóły (rozwijane) ----------------------------------------------------------------
    rows = [
        f'<div class="kv">📅 {day(best.depart)} - {day(best.ret)}.{best.ret:%Y} ({best.stay_days} dni) · '
        f'{e(best.origin_airport)} → {e(best.destination_airport)}</div>',
        f'<div class="kv">✈️ {e(carrier_text(cfg, best, v_same))}</div>',
    ]
    rl = route_lines(best)
    if rl:
        rows.append('<div class="route">' + "".join(
            f'<div class="{"warn" if x.startswith("⚠️") else ""}">{e(x)}</div>' for x in rl) + '</div>')
    ct = combo_text(cfg, best)
    if ct:
        rows.append(f'<div class="kv warn">{e(ct)}</div>')
        calt = deal.combo_alt if deal else None
        if calt is not None:
            rows.append(f'<div class="kv muted">   na jednym bilecie najtaniej: <b>{calt.price:.0f} zł</b> '
                        f'({price_diff(calt.price, best.price)}) - {e(carrier_text(cfg, calt))}, '
                        f'{calt.depart:%d.%m}-{calt.ret:%d.%m}</div>')
    rows.append(f'<div class="kv">🧳 {e(baggage_text(cfg, best))}</div>')
    # ceny dla tych dat według źródeł (+ szczegóły z Google, jeśli sprawdzono właśnie tę ofertę)
    plines = [x for x in price_lines(best, v_same, short=True, stale_hours=stale_h)
              if not x.startswith("⚠️ To stara cena")]  # ostrzeżenie jest już pod ceną
    details = summary_lines(v_same, best.price)[1:] if v_same is not None and v_same.price is not None else []
    rows.append('<div class="verify"><div class="muted" style="font-size:12px">Ceny dla tych dat</div>'
                + "".join(f'<div class="{"warn" if x.startswith("⚠️") else ""}">{e(x)}</div>' for x in plines)
                + "".join(f'<div class="muted">{e(x)}</div>' for x in details) + '</div>')
    if vrow and v_same is None:  # Google sprawdzał inne daty (np. wczorajszą najtańszą)
        _, _, _, vdep, vret = vrow[1].split("|")
        when = f"{vrow[0][8:10]}.{vrow[0][5:7]} {vrow[0][11:16]}"
        lines = summary_lines(vobj, vobj.price or best.price)
        rows.append(f'<div class="verify"><div class="muted" style="font-size:12px">Google Flights, sprawdzone {when} '
                    f'dla innych dat: {vdep[8:10]}.{vdep[5:7]}-{vret[8:10]}.{vret[5:7]}</div>'
                    + "".join(f"<div>{e(x)}</div>" for x in lines[:1]) + '</div>')
    # do porównania: ile kosztuje wersja "bez kompromisów"
    if best is not offers[0]:
        o0 = offers[0]
        rows.append(f'<div class="kv muted">💸 Taniej, ale podróż ponad {cfg["groups"][gkey].get("steal_max_travel_hours", 24)} h: '
                    f'<b>{o0.price:.0f} zł</b> ({price_diff(o0.price, best.price)}) - {e(carrier_text(cfg, o0))}, '
                    f'{o0.depart:%d.%m}-{o0.ret:%d.%m}</div>')
    bag_alt = None
    if no_checked_bag(cfg, best):
        alt = bag_alt = next((o for o in offers if not no_checked_bag(cfg, o)), None)
        if alt:
            home_too = not from_elsewhere(cfg, alt) and from_elsewhere(cfg, best) and not abroad
            rows.append(f'<div class="kv muted">🧳 Z walizką w cenie{" i z Warszawy" if home_too else ""} najtaniej: '
                        f'<b>{alt.price:.0f} zł</b> ({price_diff(alt.price, best.price)}) - {e(carrier_text(cfg, alt))}, '
                        f'{alt.depart:%d.%m}-{alt.ret:%d.%m}'
                        + (f', z {e(alt.origin_airport)}' if from_elsewhere(cfg, alt) else '') + '</div>')
    if from_elsewhere(cfg, best) and not abroad:
        alt = next((o for o in offers if not from_elsewhere(cfg, o)), None)
        if alt and alt is not bag_alt:
            rows.append(f'<div class="kv muted">🏠 Z Warszawy najtaniej: <b>{alt.price:.0f} zł</b> '
                        f'({price_diff(alt.price, best.price)}) - {e(carrier_text(cfg, alt))}, '
                        f'{alt.depart:%d.%m}-{alt.ret:%d.%m}</div>')
    if abroad and via_home(cfg, best):
        rows.append(f'<div class="kv warn">⚠️ Przesiadka w Polsce ({e(via_home(cfg, best))}) - nie da się wsiąść '
                    f'dopiero tam: pominięcie pierwszego odcinka anuluje resztę biletu</div>')
    extra = extras.channel_line(country, dest, SUB)
    if extra:
        rows.append(f'<div class="kv">{extra}</div>')
    loty = cfg.get("_loty") or {}
    if dest in loty:  # strona kierunku: ceny ze wszystkich lotnisk, historia, miesiące
        rows.append(f'<div class="kv"><a class="live" href="{e(loty[dest])}">📈 {e(name(cfg, dest))}: '
                    f'ceny ze wszystkich lotnisk i historia</a></div>')
    rows.append(_months(db.month_min(dest, cabin),
                        lambda eff, lg: classify(cfg, gkey, dest, cabin, eff, base, typical, lg)[0],
                        best.destination_airport, cabin))
    if len(series) >= 7:  # wykres ma sens dopiero przy tygodniu historii
        refs = [(float(th[k]), f"{th[k]:.0f}") for k in ("good", "steal") if k in th]
        rows.append(_sparkline(series, refs))
    return (f'<div class="card {lvl or "plain"}" id="{cid}">{top}'
            f'<details class="more"><summary>Szczegóły, inne terminy i ceny</summary>{"".join(rows)}</details>'
            '</div></div>')


def join_banner(cfg: dict, root: str = "") -> str:
    """Przycisk do publicznego kanału (tam są linki do biletów) - na każdej zakładce, pod nagłówkiem.
    `root` = droga do katalogu strony (np. "../" dla stron w loty/)."""
    ch = cfg.get("channel", {}).get("username", "")
    if not ch:
        return ""
    return (f'<a class="join" href="https://t.me/{html.escape(ch)}" target="_blank" rel="noopener">'
            f'<img src="{root}logo.svg" alt=""><span><b>Okazje na bieżąco na Telegramie</b>'
            f'<small>Kanał Kapitana Okazji: nowe tanie loty od razu, gdy się pojawią</small></span>'
            f'<em>Dołącz</em></a>') + bot_banner(cfg)


def helpful_box() -> str:
    """Przydatne po zakupie: odszkodowanie za opóźniony lot (AirHelp, link partnerski)."""
    ah = extras.airhelp(SUB)
    if not ah:
        return ""
    return (f'<details class="card" style="margin-top:12px"><summary><b>Lot opóźniony albo odwołany?</b></summary>'
            f'<p class="muted" style="margin:8px 0 0">Gdy lot z UE albo do UE (linią z UE) przyleci 3 h lub więcej po czasie '
            f'albo zostanie odwołany krótko przed wylotem, możesz dostać 250-600 € odszkodowania, niezależnie od ceny '
            f'biletu. <a href="{html.escape(ah)}">Sprawdź swój lot w AirHelp</a> (link partnerski).</p></details>')


def bot_banner(cfg: dict) -> str:
    """Przycisk do bota z osobistymi alertami (gdy w configu jest jego nazwa)."""
    bot = cfg.get("personal", {}).get("bot", "")
    if not bot:
        return ""
    return (f'<a class="join" href="https://t.me/{html.escape(bot)}?start=www" target="_blank" rel="noopener">'
            f'<span style="font-size:26px;line-height:1">🎯</span><span><b>Alerty z Twojego lotniska</b>'
            f'<small>Wybierz lotnisko, kierunki i budżet - bot napisze tylko o tym, co pasuje</small></span>'
            f'<em>Ustaw</em></a>')


LOTY = "loty/"  # strony z kierunkami i lotniskami (seo.py), w podkatalogu


def _nav(cfg: dict, current: str, root: str = "") -> str:
    groups = cfg.get("_all_groups", cfg["groups"])
    tabs = [f'<a href="{root}{f}"{" class=\"on\"" if f == current else ""}>{label}</a>'
            for f, label, g in PAGES if g in groups]
    if cfg.get("_loty") is not None:  # wszystkie kierunki i lotniska (strony w loty/)
        on = " class=\"on\"" if current == LOTY else ""
        tabs.append(f'<a href="{root}{LOTY}"{on}>✈️ Wszystkie kierunki</a>')
    return f'<nav class="tabs">{"".join(tabs)}</nav>' if len(tabs) > 1 else ""


def _head(cfg: dict, title: str, desc: str, page: str, root: str = "", noindex: bool = False) -> str:
    """Meta, ikony i adres kanoniczny. `page` względem katalogu strony (np. "loty/bangkok.html"),
    `root` = droga do tego katalogu, `noindex` = strona za uboga w dane, żeby ją pokazywać w Google."""
    base = (cfg.get("site", {}).get("public_url") or "").rstrip("/")
    e = html.escape
    meta = [f'<title>{e(title)}</title>', f'<meta name="description" content="{e(desc)}">',
            f'<meta property="og:title" content="{e(title)}">', f'<meta property="og:description" content="{e(desc)}">',
            '<meta property="og:type" content="website">', '<meta property="og:locale" content="pl_PL">',
            f'<link rel="icon" type="image/svg+xml" href="{root}logo.svg">',
            f'<link rel="apple-touch-icon" href="{root}kapitan-180.png">',
            '<meta name="theme-color" content="#f4f4f2" media="(prefers-color-scheme: light)">',
            '<meta name="theme-color" content="#111111" media="(prefers-color-scheme: dark)">']
    if base:
        url = f"{base}/" + page.removesuffix("index.html")  # katalog zamiast .../index.html
        meta += [f'<link rel="canonical" href="{e(url)}">', f'<meta property="og:url" content="{e(url)}">',
                 f'<meta property="og:image" content="{e(base)}/kapitan-512.png">']
        if noindex:
            meta.append('<meta name="robots" content="noindex">')
    else:  # podgląd pod tymczasowym adresem: jeszcze nie do wyszukiwarek
        meta.append('<meta name="robots" content="noindex,nofollow">')
    return "".join(meta)


social_months = ["", "stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia",
                 "września", "października", "listopada", "grudnia"]


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n == 1:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def trust_line(cfg: dict, db: Database, now: datetime) -> str:
    """Liczby, które budują zaufanie: ile cen dziś sprawdziłem, ile okazji poszło na kanał i o ile były tańsze."""
    since24 = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    found = 0
    for (info,) in db.conn.execute("SELECT info FROM runs WHERE kind = 'scan' AND ok = 1 AND ts >= ?", (since24,)):
        m = re.search(r"ofert: (\d+)", info or "")
        found += int(m.group(1)) if m else 0
    dests = len({d for g in cfg.get("_all_groups", cfg["groups"]).values() for d in g["destinations"]})
    parts = []
    if found:
        parts.append(f"w ostatniej dobie przejrzałem {found:,} cen lotów do {dests} kierunków".replace(",", " "))
    st = posts.stats(db)
    if st["count"] >= cfg.get("site", {}).get("trust_min_posts", 15) and st["since"]:
        since = datetime.fromisoformat(st["since"])
        txt = (f"od {since.day} {social_months[since.month]} {st['count']} "
               f"{_plural(st['count'], 'okazja', 'okazje', 'okazji')} na kanale")
        if st["avg_drop"]:
            txt += f", średnio {st['avg_drop']:.0%} taniej niż zwykle"
        parts.append(txt)
    if not parts:
        return ""
    text = " · ".join(parts)
    return f'<p class="intro" style="margin-top:-6px">📊 {html.escape(text[0].upper() + text[1:])}</p>'


def render(cfg: dict, db: Database, now: datetime) -> str:
    """Jedna zakładka (grupa kierunków) publicznej strony."""
    page = cfg.get("_page", "index.html")
    cfg = {**cfg, "priority": []}  # Twój priorytet (np. Tokio) to sprawa prywatna - tu wszystkie kierunki równo
    today = now.date()
    since = (today - timedelta(days=cfg["history"]["window_days"])).isoformat()
    last_scan = db.get("last_scan", "") or ""
    scan_when = f"{last_scan[8:10]}.{last_scan[5:7]} {last_scan[11:16]}" if last_scan else "-"
    group_label = " · ".join(g["name"] for g in cfg["groups"].values())
    title = f"Kapitan Okazja - tanie loty z Polski: {group_label}"
    desc = (f"Tanie loty z Polski ({group_label}): okazje sprawdzane co pół godziny, ceny w obie strony, "
            "terminy i linki do biletów.")
    out = [f'<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'{_head(cfg, title, desc, page)}<style>{PUBLIC_CSS}</style><script>{THEME_EARLY}{NOFLAGS_EARLY}</script></head>'
           f'<body data-generated="{now.isoformat()}"><div class="viz-root"><div class="tip"></div>{_nav(cfg, page)}'
           f'<div class="head"><div class="brand"><img src="logo.svg" alt=""><h1>Kapitan Okazja'
           f'<small>Tanie loty z Polski · {html.escape(group_label)}</small></h1></div>'
           f'<button class="theme" id="theme" type="button" aria-label="Zmień motyw: jasny / ciemny">🌙</button></div>'
           f'{join_banner(cfg)}<div class="stale"></div>'
           f'<p class="intro">Bilety w obie strony, cena za 1 osobę · aktualizacja {scan_when}</p>'
           f'{trust_line(cfg, db, now)}']

    ov = overview(cfg, db, today)
    order = {(r["dest"], r["cabin"]): i for i, r in enumerate(ov)}
    # znaczek 🔥/👀 tylko przy tym, co jest okazją teraz (nie przy dawnych alertach) - zgodnie z sekcją "Okazje teraz"
    alert_by_key = {f'{r["cabin"]}|{r["dest"]}': (r["level"],) for r in ov if r["level"] is not None}

    def cards_for(pairs):
        pairs = sorted(pairs, key=lambda p: order.get((p[1], p[2]), 999))  # najbliżej okazji pierwsze
        return "".join(_card(cfg, db, g, d, c, alert_by_key, today, since) for g, d, c in pairs)

    all_pairs = [(g, d, c) for g, grp in cfg["groups"].items() for d in grp["destinations"] for c in grp["cabins"]]
    hits = [(r["group"], r["dest"], r["cabin"]) for r in ov if r["level"] is not None]
    if hits:
        out.append(f'<h2>🔥 Okazje teraz</h2><div class="grid">{cards_for(hits)}</div>')
    else:
        out.append('<h2>🔥 Okazje teraz</h2><div class="muted">W tej chwili nie ma tu wyraźnej okazji. '
                   'Najtańsze aktualne ceny są poniżej, a nowe okazje od razu trafiają na kanał.</div>')
    for gkey, group in cfg["groups"].items():
        pairs = [p for p in all_pairs if p[0] == gkey and p not in hits]
        if pairs:
            label = f"✈️ {group['name']}: pozostałe kierunki" if hits else f"✈️ {group['name']}"
            out.append(f'<h2>{html.escape(label)}</h2><div class="grid">{cards_for(pairs)}</div>')
    out.append(HOWTO)
    out.append(helpful_box())
    out.append(f'<p class="muted" style="margin-top:16px;font-size:12px">Ceny: Aviasales (Travelpayouts), '
               f'część potwierdzona w Google Flights. Aktualizacja {now:%d.%m.%Y %H:%M}. '
               f'Reklama: linki do biletów, eSIM i atrakcji są afiliacyjne (dostaję prowizję, cena dla Ciebie ta sama). '
               f'Kanał: <a href="https://t.me/{html.escape(cfg.get("channel", {}).get("username", ""))}">Telegram</a>.'
               + (f' <a href="{LOTY}">Wszystkie kierunki i lotniska</a>.' if cfg.get("_loty") is not None else "")
               + '</p>')
    out.append(f'<script>{PUBLIC_JS}</script></div></body></html>')
    return _external_new_tab("".join(out))


def write_all(cfg: dict, db: Database, out_dir: Path, now: datetime) -> list[str]:
    """Wszystkie zakładki do out_dir (np. data/kapitan/); linki partnerskie z SubID "www".
    Do tego strony kierunków i lotnisk w loty/ (seo.py) - ich błąd nie psuje zakładek."""
    out_dir.mkdir(parents=True, exist_ok=True)
    done = []
    seo_pages: list[tuple[str, bool]] = []  # (ścieżka względem out_dir, do Google?)
    loty = None                              # kierunek → adres jego strony (link z kafelka)
    with links.subid(SUB):
        try:
            from . import seo
            seo_pages, slugs = seo.write_all(cfg, db, out_dir / "loty", now)
            loty = {d: f"loty/{f}" for d, f in slugs.items()}
        except Exception:  # noqa: BLE001
            log.exception("Strony kierunków (loty/): błąd")
        for f, _, g in PAGES:
            if g in cfg["groups"]:
                v = {**cfg, "groups": {g: cfg["groups"][g]}, "_all_groups": cfg["groups"], "_page": f, "_loty": loty}
                (out_dir / f).write_text(render(v, db, now), encoding="utf-8")
                done.append(f)
    base = (cfg.get("site", {}).get("public_url") or "").rstrip("/")
    if base:  # dla Google: mapa strony + robots.txt (tylko pod prawdziwym adresem)
        urls = "".join(f"<url><loc>{html.escape(base)}/{'' if f == 'index.html' else f}</loc>"
                       f"<lastmod>{now:%Y-%m-%d}</lastmod><changefreq>hourly</changefreq></url>" for f in done)
        # strony z kierunkami: tylko te z wystarczającą ilością danych (reszta ma noindex)
        urls += "".join(f"<url><loc>{html.escape(base)}/{f.removesuffix('index.html')}</loc>"
                        f"<lastmod>{now:%Y-%m-%d}</lastmod><changefreq>daily</changefreq></url>"
                        for f, ok in seo_pages if ok)
        (out_dir / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>'
                                             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                             f"{urls}</urlset>\n", encoding="utf-8")
        (out_dir / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n", encoding="utf-8")
    return done
