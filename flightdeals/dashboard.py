"""Dashboard: jeden samodzielny plik HTML (bez zewnętrznych zależności) generowany po każdym uruchomieniu."""
from __future__ import annotations

import html
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from . import links
from .db import Database
from .deals import LEVEL_ORDER, abroad_saving_ok, baggage_text, classify, find_deal, from_elsewhere, no_checked_bag, thresholds, typical_price
from .airlines import NAMES as AIRLINE_NAMES
from .models import Offer, age_hours, age_text
from .route import day
from .notify import (GOOGLE_GAP, STALE_HOURS, carrier_text, combo_text, google_gap, name, name_from, price_diff,
                     price_lines, route_lines, via_home)
from .deals import is_self_transfer
from .public import COUNTRY, _stops, flag
from .route import total_minutes
from .verify import Verification, google_airports, summary_lines

# ciemny motyw: ręcznie (przycisk 🌙/☀️, zapamiętany w przeglądarce) albo automatycznie wg ustawień telefonu
DARK_VARS = """color-scheme:dark;--surface-0:#111;--surface-1:#191919;--border:#2c2c2c;--text-primary:#efefef;
--text-secondary:#9c9c9c;--series-1:#338ced;--ref:#6b6b6b;--good:#0aac23;--steal:#f47230;--grid:#262626;--caution:#e3b341"""

CSS = """
.viz-root{color-scheme:light;--surface-0:#f4f4f2;--surface-1:#fff;--border:#e2e2de;--text-primary:#191919;
--text-secondary:#666;--series-1:#257de0;--ref:#9c9c9c;--good:#008a17;--steal:#c2410c;--grid:#ececea;--caution:#9a6700}
:root[data-theme="dark"] .viz-root{""" + DARK_VARS + """}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .viz-root{""" + DARK_VARS + """}}
*{box-sizing:border-box}body{margin:0;background:#f4f4f2}
:root[data-theme="dark"] body{background:#111}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) body{background:#111}}
.head{display:flex;align-items:center;justify-content:space-between;gap:8px}
.theme{flex:none;width:40px;height:40px;border-radius:99px;border:1px solid var(--border);background:var(--surface-1);
color:var(--text-primary);font-size:19px;line-height:1;cursor:pointer;padding:0}
a{color:inherit}
.viz-root{font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:var(--surface-0);
color:var(--text-primary);padding:16px;max-width:1100px;margin:0 auto;min-height:100vh}
h1{font-size:22px;margin:4px 0 2px}h2{font-size:17px;margin:28px 0 10px}
.muted{color:var(--text-secondary);font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px}
.card{background:var(--surface-1);border:1px solid var(--border);border-radius:12px;padding:12px 14px}
.row{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.dest{font-weight:600}.price{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}
.chip{display:inline-flex;align-items:center;gap:4px;font-size:12px;font-weight:600;border-radius:99px;padding:2px 8px;
border:1px solid currentColor}
.chip.steal{color:var(--steal)}.chip.good{color:var(--good)}
.kv{font-size:13.5px;margin-top:4px}.verify{font-size:13.5px;margin-top:8px;padding:8px 10px;border-radius:8px;background:var(--surface-0)}.warn{color:var(--caution)}details summary{cursor:pointer}
.links{margin-top:8px;display:flex;flex-wrap:wrap;gap:6px}.links a{color:var(--series-1);text-decoration:none;font-size:14px;
padding:7px 11px;border:1px solid var(--border);border-radius:8px}
.links a.primary{background:var(--series-1);border-color:var(--series-1);color:#fff;font-weight:600}
a.rowlink{text-decoration:none;color:inherit;display:block}tr.hit td{background:color-mix(in srgb,var(--good) 10%,transparent)}
.route{font-size:13.5px;margin-top:4px}.route div{margin-top:2px}
svg{display:block;width:100%;height:auto;margin-top:6px}
svg text{fill:var(--text-secondary);font-size:10px}
.tip{position:fixed;pointer-events:none;background:var(--surface-1);border:1px solid var(--border);border-radius:8px;
padding:4px 8px;font-size:12px;display:none;box-shadow:0 2px 8px rgba(0,0,0,.15);z-index:9}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:6px 4px;border-bottom:1px solid var(--border)}
th{color:var(--text-secondary);font-weight:500}@media (max-width:480px){td,th{padding:6px 3px}}.pct{font-size:11px}.num{font-variant-numeric:tabular-nums;white-space:nowrap}.nw{white-space:nowrap}
.months{display:grid;grid-template-columns:repeat(auto-fill,minmax(46px,1fr));gap:3px;margin-top:4px}
a.mo{text-decoration:none;display:block}.mo{border:1px solid var(--border);border-radius:6px;padding:2px 3px;text-align:center;font-size:11px;
font-variant-numeric:tabular-nums;color:var(--text-secondary)}
.mo b{display:block;font-size:12px;color:var(--text-primary);font-weight:500}
.mo.best{border-color:var(--series-1);border-width:2px}.mo.best b{font-weight:700}
.mo.good b{color:var(--good)}.mo.steal b{color:var(--steal)}
.tabs{display:flex;gap:6px;margin-bottom:8px}.tabs a{padding:6px 12px;border-radius:99px;border:1px solid var(--border);
color:var(--text-primary);text-decoration:none;font-size:14px;background:var(--surface-1)}
.tabs a.on{border-color:var(--series-1);color:var(--series-1);font-weight:600}
.price.old{opacity:.5}
.join{display:flex;align-items:center;gap:10px;margin:4px 0 12px;padding:10px 12px;border-radius:12px;text-decoration:none;
color:var(--text-primary);background:var(--surface-1);border:1px solid var(--series-1)}
.join>span:first-child{font-size:26px}.join b{display:block;font-size:14px}.join small{display:block;font-size:12px;
color:var(--text-secondary)}.join em{margin-left:auto;font-style:normal;font-weight:700;color:#fff;background:#229ED9;
padding:6px 14px;border-radius:99px;white-space:nowrap}
.stale{display:none;margin:10px 0;padding:10px 12px;border-radius:10px;border:2px solid var(--steal);color:var(--steal);
font-weight:600}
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

# aplikacja na telefon (PWA): pliki z katalogu web/ trafiają na stronę obok HTML-i
PWA_HEAD = ('<link rel="manifest" href="manifest.webmanifest">'
            '<link rel="icon" type="image/png" href="favicon.png">'
            '<link rel="apple-touch-icon" href="apple-touch-icon.png">'
            '<meta name="apple-mobile-web-app-capable" content="yes">'
            '<meta name="mobile-web-app-capable" content="yes">'
            '<meta name="apple-mobile-web-app-title" content="Loty">'
            '<meta name="apple-mobile-web-app-status-bar-style" content="default">'
            '<meta name="theme-color" content="#f4f4f2" media="(prefers-color-scheme: light)">'
            '<meta name="theme-color" content="#111111" media="(prefers-color-scheme: dark)">')

# przed narysowaniem strony - bez mignięcia jasnym tłem
THEME_EARLY = "try{var t=localStorage.getItem('theme');if(t)document.documentElement.dataset.theme=t}catch(e){}"

JS = """
(function(){const btn=document.getElementById('theme');if(!btn)return;const root=document.documentElement;
const mq=window.matchMedia('(prefers-color-scheme: dark)');
const dark=()=>root.dataset.theme?root.dataset.theme==='dark':mq.matches;
const label=()=>{const d=dark();btn.textContent=d?'☀️':'🌙';btn.title=d?'Włącz jasny motyw':'Włącz ciemny motyw'};
btn.addEventListener('click',()=>{const t=dark()?'light':'dark';root.dataset.theme=t;
try{localStorage.setItem('theme',t)}catch(e){}label()});mq.addEventListener('change',label);label()})();
const gen=new Date(document.body.dataset.generated);const ageH=(Date.now()-gen)/36e5;
if(ageH>3){const b=document.querySelector('.stale');b.textContent='⚠️ Dane nie były odświeżane od '+Math.floor(ageH)+
' h - automat na GitHubie mógł stanąć. Ceny poniżej mogą być nieaktualne.';b.style.display='block'}
const tip=document.querySelector('.tip');
document.querySelectorAll('svg[data-pts]').forEach(svg=>{
  const pts=JSON.parse(svg.dataset.pts);const dot=svg.querySelector('.hover');
  svg.addEventListener('pointermove',e=>{
    const r=svg.getBoundingClientRect();const x=(e.clientX-r.left)/r.width*300;
    let best=pts[0];for(const p of pts){if(Math.abs(p[0]-x)<Math.abs(best[0]-x))best=p}
    dot.setAttribute('cx',best[0]);dot.setAttribute('cy',best[1]);dot.style.display='';
    tip.textContent=best[2]+': '+best[3]+' zł';tip.style.display='block';
    tip.style.left=Math.min(e.clientX+12,innerWidth-140)+'px';tip.style.top=(e.clientY-34)+'px';});
  svg.addEventListener('pointerleave',()=>{tip.style.display='none';dot.style.display='none'});
});
try{const c=document.createElement('canvas');c.width=c.height=24;const x=c.getContext('2d');x.font='18px sans-serif';
x.fillText('🇵🇱',0,20);const d=x.getImageData(0,0,24,24).data;let red=false;
for(let i=0;i<d.length;i+=4){if(d[i]>150&&d[i+1]<90&&d[i+2]<90&&d[i+3]>100){red=true;break}}
if(!red)document.documentElement.classList.add('noflags')}catch(e){}
if('serviceWorker' in navigator)navigator.serviceWorker.register('sw.js').catch(()=>{});
"""

W, H, PAD_L, PAD_R, PAD_T, PAD_B = 300, 90, 34, 6, 8, 16

COUNTRY_PL = {"JP": "Japonia", "KR": "Korea Płd.", "CN": "Chiny", "HK": "Hongkong", "TH": "Tajlandia", "VN": "Wietnam",
              "ID": "Indonezja", "LK": "Sri Lanka", "MV": "Malediwy", "AE": "Emiraty", "US": "USA", "MX": "Meksyk",
              "ES": "Hiszpania", "IT": "Włochy", "PT": "Portugalia", "GR": "Grecja", "CY": "Cypr", "MT": "Malta",
              "GE": "Gruzja", "MA": "Maroko"}


def pl_dates(d1: date, d2: date) -> str:
    """10-16 sty / 28 lut - 6 mar (krótko, do kafelka)."""
    if d1.month == d2.month:
        return f"{d1.day}-{d2.day} {MONTHS_PL[d2.month - 1]}"
    return f"{d1.day} {MONTHS_PL[d1.month - 1]} - {d2.day} {MONTHS_PL[d2.month - 1]}"


def _hours_short(o: Offer) -> str:
    mins = [m for m in total_minutes(o) if m]
    if not mins:
        return ""
    h = max(mins) / 60
    return f"{h:.0f} h" if h >= 2 else f"{h:.1f} h".replace(".", ",")


def _sparkline(series: list[tuple[str, float]], refs: list[tuple[float, str]]) -> str:
    """Najniższa cena dnia (jedna seria) + przerywane linie progów."""
    if not series:
        return ""
    values = [v for _, v in series] + [r for r, _ in refs]
    lo, hi = min(values), max(values)
    if hi - lo < 1:
        hi, lo = hi + 50, lo - 50
    pad = (hi - lo) * 0.08
    lo, hi = lo - pad, hi + pad
    n = len(series)

    def x(i):
        return PAD_L + (W - PAD_L - PAD_R) * (i / (n - 1) if n > 1 else 0.5)

    def y(v):
        return PAD_T + (H - PAD_T - PAD_B) * (1 - (v - lo) / (hi - lo))

    parts = [f'<line x1="{PAD_L}" x2="{W - PAD_R}" y1="{H - PAD_B}" y2="{H - PAD_B}" stroke="var(--grid)"/>']
    for val, label in refs:
        yy = y(val)
        parts.append(f'<line x1="{PAD_L}" x2="{W - PAD_R}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="var(--ref)" '
                     f'stroke-dasharray="3 3" stroke-width="1"/>'
                     f'<text x="{PAD_L - 4}" y="{yy + 3:.1f}" text-anchor="end">{label}</text>')
    pts = [(round(x(i), 1), round(y(v), 1), d[8:10] + "." + d[5:7], f"{v:.0f}") for i, (d, v) in enumerate(series)]
    if n > 1:
        path = " ".join(f"{'M' if i == 0 else 'L'}{px},{py}" for i, (px, py, *_ ) in enumerate(pts))
        parts.append(f'<path d="{path}" fill="none" stroke="var(--series-1)" stroke-width="2" '
                     f'stroke-linejoin="round" stroke-linecap="round"/>')
    lx, ly = pts[-1][0], pts[-1][1]
    parts.append(f'<circle cx="{lx}" cy="{ly}" r="4" fill="var(--series-1)" stroke="var(--surface-1)" stroke-width="2"/>')
    parts.append(f'<text x="{PAD_L}" y="{H - 3}">{series[0][0][8:10]}.{series[0][0][5:7]}</text>'
                 f'<text x="{W - PAD_R}" y="{H - 3}" text-anchor="end">{series[-1][0][8:10]}.{series[-1][0][5:7]}</text>')
    parts.append('<circle class="hover" r="5" fill="var(--series-1)" stroke="var(--surface-1)" stroke-width="2" '
                 'style="display:none"/>')
    data = html.escape(str([[p[0], p[1], p[2], p[3]] for p in pts]).replace("'", '"'))
    return (f'<svg viewBox="0 0 {W} {H}" data-pts="{data}" role="img" '
            f'aria-label="Najniższa cena dnia, ostatnie {n} dni">{"".join(parts)}</svg>')


HOWTO = """<details class="card" style="margin-top:24px"><summary><b>Jak czytać ten dashboard</b></summary>
<ul class="muted" style="padding-left:18px;margin:8px 0 0">
<li><b>Cena</b> = najtańszy bilet w obie strony dla 1 osoby (pobyt {stay}). Pochodzi z wyszukiwań innych osób
z ostatnich dni (Aviasales trzyma je do ~7 dni) - 🕒 przy cenie widać, kiedy ktoś ją znalazł; ceny starsze niż
{stale_days} dni są przygaszone i nie mogą być 🔥 STEAL bez potwierdzenia w Google. Przed zakupem sprawdź w linku. <b>💰 Ceny dla tych dat</b> pokazują, co wiem z każdego źródła:
<b>▶ Aviasales</b> otwiera ten bilet (w biznesie: wyszukiwanie tych dat - szukaj podanego sprzedawcy),
<b>Google</b> - cena na żywo, jeśli sprawdzałem (⚠️ gdy wyraźnie drożej: tańsza cena pewnie zniknęła).
Kiwi i Skyscanner tylko wyszukują te daty - ich cen nie pobieram, mogą być inne (inni sprzedawcy i opłaty).</li>
<li><b>Z progami porównuję sam bilet</b> - nic nie doliczam. Decyzja jest Twoja; przy ofercie widzisz:
<b>🧳 bez walizki</b> = najtańsza taryfa prawdopodobnie nie ma bagażu rejestrowanego (do Azji zwykle +{bag_asia} zł
w obie strony; do Europy lecisz z plecakiem, więc tego nie oznaczam), <b>📍 wylot z …</b> = nie z Warszawy.
Obok jest wtedy najtańsza oferta z walizką w cenie / z Warszawy, do porównania.</li>
<li><b>🛫 Tam / 🛬 Powrót</b> = trasa z lotniskami po drodze, cały czas podróży (z czekaniem na przesiadkach) i godzina
przylotu (czas lokalny). ⚠️ ostrzega przed zmianą lotniska po drodze, podróżą ponad dobę i powrotem z innego lotniska.
Oferty, gdzie podróż w jedną stronę trwa dłużej niż {max_h} h, pomijam.</li>
<li><b>Progi</b> są osobne dla grup kierunków (Japonia, Korea/Chiny/Hongkong, Tajlandia/Wietnam, Włochy, Hiszpania…) -
widać je na dole każdej karty. <b>🔥 Steal</b> tylko wtedy, gdy podróż w każdą stronę trwa do {steal_h} h; dłuższa
dostaje najwyżej 👀. Po {guard_days} dniach zbierania danych cena poniżej progu liczy się jako okazja tylko wtedy,
gdy jest też co najmniej {guard_pct} niższa niż typowa na tej trasie.</li>
<li><b>Bagaż</b> i <b>przewoźnik</b> to typowe zasady linii pierwszego odcinka, nie dane konkretnej taryfy.
Ryanair/Wizz w locie do Azji = bilety łączone (sam się przesiadasz i nadajesz bagaż). W biznesie źródło podaje tylko sprzedawcę.</li>
<li><b>🧩 Bilety łączone</b> = osobne bilety na odcinki: gdy pierwszy lot się spóźni, następny przepada bez zwrotu.
Oferta ze <b>zmianą lotniska po drodze</b> (np. MXP→BGY) jest najwyżej 👀 - nigdy 🔥 i bez SMS-a. Przy takiej ofercie
widać też najtańszą na jednym bilecie.</li>
{google}<li><b>📆 Miesiące</b>: najtańszy bilet przy wylocie w danym miesiącu. Kolor = poniżej progu, ramka = najtańszy miesiąc.
Dotknij miesiąca, żeby otworzyć Google Flights z tymi datami.</li>
<li>{chart}<b>Typowo</b> = mediana najniższych cen z 60 dni (pojawi się po tygodniu zbierania danych).</li>
</ul></details>"""

GOOGLE_HOWTO = """<li><b>🔎 Google Flights</b>: okazje (i codziennie najlepsza oferta do Tokio) sprawdzam na żywo - aktualna cena,
wszystkie linie, czas każdej przesiadki (🌙 nocna, ⚠️ ponad 8h) i ocena Google (niska/typowa/wysoka).</li>
"""


MONTHS_PL = ["sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru"]
MONTHS_IN = ["w styczniu", "w lutym", "w marcu", "w kwietniu", "w maju", "w czerwcu", "w lipcu", "w sierpniu",
             "we wrześniu", "w październiku", "w listopadzie", "w grudniu"]


def _months(rows: list[tuple], rate, dest_ap: str, cabin: str) -> str:
    """Pasek: najtańszy bilet wg miesiąca wylotu, z ostatniego skanu. `rate(cena, długa_podróż)` → poziom."""
    if len(rows) < 2:
        return ""
    best = min(r[1] for r in rows)
    cells = []
    for month, eff, price, dep, ret, orig, nobag, long_trip in rows:
        y, m = int(month[:4]), int(month[5:7])
        cls = rate(eff, bool(long_trip)) or ""
        if eff == best:
            cls += " best"
        tip = (f"{MONTHS_PL[m - 1]} {y}: {price:.0f} zł{' · bez walizki' if nobag else ''}"
               f"{' · podróż ponad dobę' if long_trip else ''} · "
               f"z {orig} {dep[8:10]}.{dep[5:7]}-{ret[8:10]}.{ret[5:7]}")
        href = links.google_flights(_stub(orig, dest_ap, dep, ret, cabin))
        cells.append(f'<a class="mo {cls.strip()}" href="{html.escape(href)}" title="{html.escape(tip)}">{MONTHS_PL[m - 1]}'
                     f'{"" if m != 1 else " \'" + str(y)[2:]}<b>{eff:.0f}</b></a>')
    return ('<div class="kv">📆 Najtaniej wg miesiąca wylotu <span class="muted">(dotknij → te daty w Google Flights)</span>'
            f'<div class="months">{"".join(cells)}</div></div>')


def _stub(origin: str, dest: str, dep: str, ret: str, cabin: str) -> Offer:
    return Offer("", cabin, "", origin, origin, dest, dest, date.fromisoformat(dep), date.fromisoformat(ret), 0)


def overview(cfg: dict, db: Database, today: date | None = None) -> list[dict]:
    """Każdy kierunek+klasa: najtańsza cena z ostatniego skanu, jej ocena (jak w alertach) i odległość od progu 👀.
    Priorytet najpierw, potem od najbliższych okazji."""
    prio = cfg.get("priority", [])
    today = today or date.today()
    hist = cfg["history"]
    out = []
    for gkey, group in cfg["groups"].items():
        for dest in group["destinations"]:
            for cabin in group["cabins"]:
                rows = db.month_min(dest, cabin)
                if not rows:
                    continue
                month, eff, price, dep, ret, orig, nobag, long_trip = min(rows, key=lambda r: r[1])
                th = thresholds(cfg, gkey, dest, cabin)
                good = th.get("good")
                base = db.baseline(dest, cabin, today, hist["window_days"], hist["min_days"])
                typical = typical_price(cfg, db, dest, cabin, today)
                level, reason = classify(cfg, gkey, dest, cabin, eff, base, typical, bool(long_trip))
                # jak w alercie: STEAL z krótszą podróżą może być droższy niż najtańsza (długa) oferta
                deal = find_deal(cfg, gkey, dest, cabin, db.latest_offers(dest, cabin), base, typical)
                alt_deal = deal.offer if deal and LEVEL_ORDER[deal.level] > LEVEL_ORDER[level] else None
                if alt_deal is not None:
                    level, reason = deal.level, deal.reason
                out.append({"group": gkey, "dest": dest, "cabin": cabin, "eff": eff, "price": price,
                            "month": month, "depart": dep, "ret": ret, "origin": orig, "good": good,
                            "steal": th.get("steal"), "gap": (eff - good) if good else None, "nobag": bool(nobag),
                            "long": bool(long_trip), "steal_h": group.get("steal_max_travel_hours"),
                            "level": level, "reason": reason, "typical": typical, "prio": dest in prio,
                            "alt_deal": alt_deal})
    out.sort(key=lambda r: (not r["prio"], prio.index(r["dest"]) if r["prio"] else 0,
                            r["prio"] and r["cabin"] != "economy",
                            r["gap"] / r["good"] if r["good"] else 9))
    return out


def gap_text(r: dict) -> str:
    if r.get("alt_deal") is not None:
        a = r["alt_deal"]
        return (f"🔥 steal: {a.price:.0f} zł ({a.depart:%d.%m}-{a.ret:%d.%m}) - "
                f"tańsze oferty mają podróż ponad {r['steal_h']} h")
    if r["level"] == "steal":
        return "🔥 steal: " + r["reason"]
    if r["level"] == "good":
        if r["long"] and r["steal"] is not None and r["eff"] <= r["steal"]:
            return f"👀 cena jak na steal, ale podróż ponad {r['steal_h']} h"
        return "👀 " + r["reason"]
    if r["gap"] is None:
        return ""
    if r["gap"] <= 0:
        return f"poniżej progu, ale to zwykła cena (typowo ~{r['typical']:.0f} zł)"
    return f"brakuje {r['gap']:.0f} zł ({r['gap'] / r['good']:.0%})"


def card_id(dest: str, cabin: str) -> str:
    return f"c-{dest}-{cabin}"


def _card(cfg: dict, db: Database, gkey: str, dest: str, cabin: str, alert_by_key: dict,
          today: date, since: str, compare: dict | None = None) -> str:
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
    if stale:
        fresh = f'<div class="fresh warn">🕒 cena {age_text(age)} - mogła już zniknąć</div>'
    elif confirmed:
        fresh = f'<div class="fresh ok">✅ potwierdzone w Google Flights ({v_same.price:.0f} zł)</div>'
    elif age is not None:
        fresh = f'<div class="fresh">🕒 cena {age_text(age)}</div>'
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
    live = ""
    alts = [f'<a href="{e(links.google_flights(best))}">Google{g_price}</a>',
            f'<a href="{e(links.kiwi(best))}">Kiwi</a>', f'<a href="{e(links.skyscanner(best))}">Skyscanner</a>']
    if (cfg.get("search") or {}).get("api_url"):  # cena na żywo z Google dla tych dat - w wyszukiwarce
        q = urlencode({"from": best.origin_airport, "from_name": f"{ORIGIN_NAMES.get(best.origin_airport) or name(cfg, best.origin_airport)} ({best.origin_airport})",
                       "from_airports": google_airports(best.origin_airport), "to": best.destination_airport, "to_city": dest, "from_city": best.origin,
                       "to_name": f"{name(cfg, dest)} ({best.destination_airport})",
                       "to_airports": google_airports(best.destination_airport), "cabin": cabin, "mode": "dates",
                       "out": best.depart.isoformat(), "ret": best.ret.isoformat(), "go": "1"})
        live = f'<div class="kv"><a class="live" href="{SEARCH_PAGE}?{e(q)}">🔄 Sprawdź tę cenę na żywo</a></div>'
    else:
        live = ""
    top = (f'<div class="ch"><span class="fl">{flag(country) if country else "✈️"}</span>'
           f'<div class="t"><div class="dest">{title}</div><div class="sub">{sub}</div></div>{badge}</div>'
           f'<div class="cb"><div class="pr"><span class="price{" old" if stale else ""}">{best.price:.0f} zł</span>{was}</div>'
           f'<div class="facts">{"".join(facts)}</div>{fresh}{cmp_line}'
           + "".join(f'<div class="fresh warn">{e(x)}</div>' for x in top_warn)
           + f'<a class="cta" href="{e(links.aviasales(best))}">Zobacz bilety · {best.price:.0f} zł</a>'
           f'<div class="alt">Porównaj: {" · ".join(alts)}</div>')

    # --- szczegóły (rozwijane) ----------------------------------------------------------------
    rows = [live,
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
    rows.append(_months(db.month_min(dest, cabin),
                        lambda eff, lg: classify(cfg, gkey, dest, cabin, eff, base, typical, lg)[0],
                        best.destination_airport, cabin))
    if len(series) >= 7:  # wykres ma sens dopiero przy tygodniu historii
        refs = [(float(th[k]), f"{th[k]:.0f}") for k in ("good", "steal") if k in th]
        rows.append(_sparkline(series, refs))
    steal_h = cfg["groups"][gkey].get("steal_max_travel_hours")
    ref_note = " · ".join(f"{lbl} ≤ {th[k]:.0f} zł{note}" for k, lbl, note in (
        ("steal", "🔥 steal", f" (podróż do {steal_h} h)" if steal_h else ""), ("good", "👀 warte uwagi", ""))
        if k in th)
    typ = f" · typowo {base:.0f} zł" if base else ""
    if typical:
        typ += f" · okazja tylko ≥ {cfg['history']['typical_min_drop']:.0%} poniżej typowej"
    rows.append(f'<div class="muted" style="font-size:12px;margin-top:4px">Progi: {e(ref_note)}{typ}</div>')
    return (f'<div class="card {lvl or "plain"}" id="{cid}">{top}'
            f'<details class="more"><summary>Szczegóły, inne terminy i ceny</summary>{"".join(rows)}</details>'
            '</div></div>')


ABROAD_PAGE = "zagranica.html"
SEARCH_PAGE = "szukaj.html"
ORIGIN_NAMES = {"WAW": "Warszawa", "WMI": "Modlin", "KRK": "Kraków", "KTW": "Katowice", "GDN": "Gdańsk",
                "WRO": "Wrocław", "POZ": "Poznań", "BER": "Berlin", "VNO": "Wilno", "PRG": "Praga", "VIE": "Wiedeń"}
# zakładki: (plik, etykieta, grupa z config.toml albo None = "z zagranicy", "search" = wyszukiwarka)
PAGES = [("index.html", "🌏 Azja", "asia"), ("europa.html", "☀️ Europa", "europe"), ("daleko.html", "🌴 Daleko", "world"),
         (ABROAD_PAGE, "🌍 Z zagranicy", None),
         (SEARCH_PAGE, "🔎 Szukaj", "search")]


def page_for_group(group: str) -> str:
    return next((f for f, _, g in PAGES if g == group), "index.html")


def view(cfg: dict, group: str) -> dict:
    """Konfiguracja zawężona do jednej grupy - jedna zakładka dashboardu."""
    return {**cfg, "groups": {group: cfg["groups"][group]}, "_all_groups": cfg["groups"], "_page": page_for_group(group)}


def _nav(cfg: dict, current: str) -> str:
    groups = cfg.get("_all_groups", cfg["groups"])
    tabs = []
    for f, label, g in PAGES:
        if g is None and not cfg.get("abroad", {}).get("enabled"):
            continue
        if g not in (None, "search") and g not in groups:
            continue
        on = ' class="on"' if f == current else ""
        tabs.append(f'<a href="{f}"{on}>{label}</a>')
    return f'<nav class="tabs">{"".join(tabs)}</nav>' if len(tabs) > 1 else ""


def join_banner(cfg: dict) -> str:
    """Przycisk do publicznego kanału (tam są linki do biletów) - na każdej zakładce, pod menu."""
    ch = cfg.get("channel", {}).get("username", "")
    if not ch:
        return ""
    return (f'<a class="join" href="https://t.me/{html.escape(ch)}" target="_blank" rel="noopener">'
            f'<span>🧑‍✈️</span><span><b>Okazje na bieżąco na Telegramie</b>'
            f'<small>Kanał Kapitana Okazji: nowe tanie loty od razu, gdy się pojawią</small></span>'
            f'<em>Dołącz</em></a>')


def render(cfg: dict, db: Database, now: datetime, compare: dict | None = None) -> str:
    """compare: {(dest, cabin): cena do oceny z Polski} - tylko na stronie "z zagranicy"."""
    abroad = bool(cfg.get("_abroad"))
    page = ABROAD_PAGE if abroad else cfg.get("_page", "index.html")
    dests = {d for g in cfg["groups"].values() for d in g["destinations"]}
    today = now.date()
    since = (today - timedelta(days=cfg["history"]["window_days"])).isoformat()
    recent_alerts = db.conn.execute(
        "SELECT key, level, price, ts FROM alerts WHERE ts >= ? ORDER BY ts DESC",
        ((now - timedelta(days=7)).isoformat(),),
    ).fetchall()
    recent_alerts = [r for r in recent_alerts if r[0].split("|", 1)[1] in dests]  # tylko kierunki tej zakładki
    alert_by_key = {k: (lvl, p, ts) for k, lvl, p, ts in recent_alerts}
    prio = cfg.get("priority", [])
    bag_asia = cfg.get("_all_groups", cfg["groups"]).get("asia", {}).get("bag_cost", 0)

    last_scan = (db.get("last_scan", "") or "")
    scan_when = f"{last_scan[8:10]}.{last_scan[5:7]} {last_scan[11:16]}" if last_scan else "-"
    google = GOOGLE_HOWTO if cfg.get("_verifier_enabled") else ""
    max_h = cfg.get("_all_groups", cfg["groups"]).get("asia", {}).get("max_travel_hours", "?")
    group_label = " · ".join(g["name"] for g in cfg["groups"].values())
    out = [f'<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>Kapitan Okazja - tanie loty z Polski</title>{PWA_HEAD}<style>{CSS}</style>'
           f'<script>{THEME_EARLY}</script></head>'
           f'<body data-generated="{now.isoformat()}"><div class="viz-root">'
           f'<div class="tip"></div>{_nav(cfg, page)}'
           f'<div class="head"><div class="brand"><img src="logo.svg" alt=""><h1>Kapitan Okazja'
           f'<small>{"Wylot z zagranicy" if abroad else "Tanie loty z Polski"} · {html.escape(group_label)}</small></h1></div>'
           f'<button class="theme" id="theme" type="button" aria-label="Zmień motyw: jasny / ciemny">🌙</button></div>'
           f'{join_banner(cfg)}<div class="stale"></div>'
           f'<p class="intro">Bilety w obie strony, cena za 1 osobę · aktualizacja {scan_when}</p>']
    if abroad:
        airports = ", ".join(html.escape(name(cfg, k)) for k in cfg["origins"]["secondary"])
        out.append(f'<p class="muted">Loty do Azji z lotnisk za granicą: {airports}. Dojazd na lotnisko jest po Twojej '
                   f'stronie. Kolumna <b>vs 🇵🇱</b> porównuje z najtańszym biletem z Polski (na zielono = taniej z zagranicy). '
                   f'Okazja i alert tylko, gdy taniej o co najmniej {cfg.get("abroad", {}).get("min_saving_pln", 0):.0f} zł '
                   f'i {cfg.get("abroad", {}).get("min_saving_pct", 0):.0%} - inaczej dojazd się nie opłaca.</p>')

    ov = overview(cfg, db, today)
    order = {(r["dest"], r["cabin"]): i for i, r in enumerate(ov)}

    def price_of(r):
        a = r.get("alt_deal")
        return a.price if a is not None else r["eff"]

    def cheaper_at_home(r):  # strona "z zagranicy": nie wyraźnie taniej niż z Polski → to nie okazja (i alertu nie będzie)
        pl = compare.get((r["dest"], r["cabin"])) if compare is not None else None
        return pl is not None and not abroad_saving_ok(cfg, price_of(r), pl)

    def is_hit(r):
        return r["level"] is not None and not cheaper_at_home(r)

    rank = []  # tabela "jak daleko do okazji" - trafia na stronę pod okazjami
    if ov:
        rank.append('<h2>📊 Jak daleko do okazji</h2><div class="muted" style="margin-bottom:6px">Najtańszy bilet '
                    'na każdym kierunku vs próg 👀 warte uwagi. Najbliżej okazji na górze; dotknij wiersza, '
                    'żeby zobaczyć szczegóły.</div>')

        def ov_rows(rows):
            res = []
            for r in rows:
                a = r.get("alt_deal")
                if a is not None:  # w wierszu ta sama oferta, o której był alert (STEAL z krótszą podróżą)
                    r = {**r, "eff": a.price, "origin": a.origin_airport, "nobag": no_checked_bag(cfg, a),
                         "depart": a.depart.isoformat(), "ret": a.ret.isoformat()}
                biz = " biznes" if r["cabin"] == "business" else ""
                star = "⭐ " if r["prio"] else ""
                frm = "" if r["origin"] in ("WMI", "WAW") else f'<br>z {html.escape(r["origin"])}'
                hit = is_hit(r)
                if r["level"] is not None and not hit:
                    gap = '<span class="muted">z 🇵🇱 taniej</span>'
                elif hit:
                    gap = "🔥 steal" if r["level"] == "steal" else "👀 okazja"
                elif r["gap"] is not None and r["gap"] <= 0:
                    gap = '<span class="muted">zwykła cena</span>'
                elif r["gap"] is not None:
                    gap = f'{r["gap"]:.0f}&nbsp;zł<br><span class="muted pct">{r["gap"] / r["good"]:.0%}</span>'
                else:
                    gap = ""
                vs = ""
                if compare is not None:
                    pl = compare.get((r["dest"], r["cabin"]))
                    if pl is not None:
                        d = r["eff"] - pl
                        vs = (f'<br><span style="color:var(--good);font-size:11px">−{-d:.0f} vs 🇵🇱</span>' if d < 0
                              else f'<br><span class="muted" style="font-size:11px">+{d:.0f} vs 🇵🇱</span>')
                nb = '<br><span class="warn" style="font-size:11px">bez walizki</span>' if r["nobag"] else ""
                href = f'#{card_id(r["dest"], r["cabin"])}'
                res.append(f'<tr{" class=\"hit\"" if hit else ""}>'
                           f'<td><a class="rowlink" href="{href}">{star}{html.escape(name(cfg, r["dest"]))}'
                           f'<span class="muted">{biz}</span></a></td>'
                           f'<td class="num"><a class="rowlink" href="{href}"><b>{r["eff"]:.0f}&nbsp;zł</b>{nb}{vs}</a></td>'
                           f'<td class="num">{gap}</td>'
                           f'<td class="nw">{r["depart"][8:10]}.{r["depart"][5:7]}-{r["ret"][8:10]}.{r["ret"][5:7]}'
                           f'<span class="muted">{frm}</span></td></tr>')
            return "".join(res)

        head = '<table><tr><th>Kierunek</th><th>Cena</th><th>Brakuje</th><th>Kiedy</th></tr>'
        rank.append('<div style="overflow-x:auto">' + head + ov_rows(ov[:5]) + '</table></div>')
        if len(ov) > 5:
            rank.append(f'<details><summary class="muted" style="padding:6px 0">Pokaż wszystkie ({len(ov)})</summary>'
                        + '<div style="overflow-x:auto">' + head + ov_rows(ov[5:]) + '</table></div></details>')

    sent_html = []
    if recent_alerts:
        now_by_key = {f'{r["cabin"]}|{r["dest"]}': r for r in ov}
        sent_html.append('<h2>Wysłane okazje (7 dni)</h2><div class="muted" style="margin-bottom:6px">Historia '
                         'alertów: cena z chwili wysłania i cena teraz. Nowy alert przychodzi dopiero przy spadku '
                         'o ≥ 5% (min. 20 zł), lepszej ocenie albo po tygodniu.</div>')
        sent_html.append('<table><tr><th>Wysłano</th><th>Kierunek</th><th>W alercie</th><th>Teraz</th></tr>')
        for key, lvl, price, ts in sorted(recent_alerts, key=lambda r: r[0].split("|", 1)[1] not in prio):
            cabin, dest = key.split("|", 1)
            chip = "🔥 STEAL" if lvl == "steal" else "👀 Warte uwagi"
            biz = " (biznes)" if cabin == "business" else ""
            r = now_by_key.get(key)
            if r is None:
                now_txt = '<span class="muted">brak w skanie</span>'
            else:
                cur = price_of(r)
                d = cur - price
                diff = "" if abs(d) < 1 else f' <span class="muted">({"+" if d > 0 else "−"}{abs(d):.0f})</span>'
                state = ("" if is_hit(r) else '<br><span class="muted" style="font-size:11px">już nie okazja</span>')
                now_txt = f'{cur:.0f}&nbsp;zł{diff}{state}'
            sent_html.append(f'<tr><td>{ts[8:10]}.{ts[5:7]} {ts[11:16]}</td>'
                       f'<td><a class="rowlink" href="#{card_id(dest, cabin)}">{html.escape(name(cfg, dest))}{biz}</a></td>'
                       f'<td class="num">{price:.0f}&nbsp;zł <span class="chip {lvl}">{chip.split()[0]}</span></td>'
                       f'<td class="num">{now_txt}</td></tr>')
        sent_html.append('</table>')

    def cards_for(pairs):
        pairs = sorted(pairs, key=lambda p: order.get((p[1], p[2]), 999))  # najbliżej okazji pierwsze
        return "".join(_card(cfg, db, g, d, c, alert_by_key, today, since, compare) for g, d, c in pairs)

    all_pairs = [(g, d, c) for g, grp in cfg["groups"].items() for d in grp["destinations"] for c in grp["cabins"]]
    # układ: ⭐ priorytet → okazje teraz → tabela "jak daleko" → wysłane → pozostałe kierunki
    top = [p for p in all_pairs if p[1] in prio]
    if top:
        out.append(f'<h2>⭐ Priorytet</h2><div class="grid">{cards_for(top)}</div>')
    hits = [(r["group"], r["dest"], r["cabin"]) for r in ov if not r["prio"] and is_hit(r)]
    if hits:
        out.append(f'<h2>🔥 Okazje teraz</h2><div class="grid">{cards_for(hits)}</div>')
    elif ov:
        near = next((r for r in ov if not r["prio"] and r["gap"] is not None and r["gap"] > 0), None)
        hint = (f' Najbliżej: <b>{html.escape(name(cfg, near["dest"]))}'
                f'{" biznes" if near["cabin"] == "business" else ""}</b>, brakuje {near["gap"]:.0f} zł.') if near else ""
        out.append(f'<h2>🔥 Okazje teraz</h2><div class="muted">Teraz brak okazji.{hint}</div>')
    for gkey, group in cfg["groups"].items():
        pairs = [p for p in all_pairs if p[0] == gkey and p[1] not in prio and p not in hits]
        if pairs:
            label = f"✈️ {group['name']}: pozostałe kierunki" if hits else f"✈️ {group['name']}"
            out.append(f'<h2>{html.escape(label)}</h2><div class="grid">{cards_for(pairs)}</div>')
    if rank or sent_html:  # tabele dla dociekliwych - zwinięte, żeby nie zaśmiecać strony
        out.append('<details class="card stats"><summary>📊 Tabele: jak daleko do okazji i wysłane alerty</summary>'
                   + "".join(rank) + "".join(sent_html) + '</details>')

    out.append(HOWTO.format(stale_days=f'{cfg.get("freshness", {}).get("stale_hours", STALE_HOURS) / 24:.0f}', stay=f'{cfg["stay_min_days"]}-{cfg["stay_max_days"]} dni', bag_asia=bag_asia,
                            google=google, max_h=max_h,
                            steal_h=cfg.get("_all_groups", cfg["groups"]).get("asia", {}).get("steal_max_travel_hours", "?"),
                            guard_days=cfg["history"].get("typical_min_days", 14),
                            guard_pct=f'{cfg["history"].get("typical_min_drop", 0):.0%}',
                            chart=("<b>Wykres</b>: najniższa cena każdego dnia; linie przerywane = progi 🔥 steal i "
                                   "👀 warte uwagi. " if "<svg" in "".join(out) else "")))
    out.append(f'<p class="muted" style="margin-top:16px;font-size:12px">Źródło: Travelpayouts/Aviasales. '
               f'Strona wygenerowana {now:%d.%m.%Y %H:%M}. {"Ostatni skan z zagranicy" if cfg.get("_abroad") else "Ostatni skan (Azja i Europa razem)"}: '
               f'{html.escape(db.get("last_scan_info", "") or "-")}.</p>')
    out.append(f'<script>{JS}</script></div></body></html>')
    return _external_new_tab("".join(out))


def _external_new_tab(page: str) -> str:
    """Linki do wyszukiwarek otwierają się w nowej karcie - strona z lotami zostaje."""
    return re.sub(r'<a (?![^>]*target=)([^>]*href="https?://)', r'<a target="_blank" rel="noopener" \1', page)


SEARCH_CSS = """
.sform{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;margin-top:8px}
.sform label{display:block;font-size:12px;color:var(--text-secondary);margin-bottom:3px}
.sform input,.sform select{width:100%;padding:9px 10px;border:1px solid var(--border);border-radius:8px;font:inherit;
background:var(--surface-1);color:var(--text-primary)}
.sform .wide{grid-column:1/-1}.sform .pair{display:flex;gap:8px;flex-wrap:wrap}.sform .pair>div{flex:1 1 150px;min-width:0}.sform .pair>div.stay{flex:0 1 84px}
.radio{display:flex;gap:6px;flex-wrap:wrap}.radio label{display:flex;align-items:center;gap:6px;margin:0;padding:8px 12px;
border:1px solid var(--border);border-radius:99px;cursor:pointer;color:var(--text-primary);font-size:14px;background:var(--surface-1)}
.radio input{width:auto;margin:0}.check{display:flex;align-items:center;gap:8px;font-size:14px}.check input{width:auto}
.ac{position:relative}.sugg{position:absolute;left:0;right:0;top:100%;z-index:5;display:flex;flex-direction:column;
background:var(--surface-1);border:1px solid var(--border);border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.15);overflow:hidden}
.sugg:empty{display:none}.sugg button{text-align:left;padding:9px 10px;border:0;border-bottom:1px solid var(--border);
background:none;color:var(--text-primary);font:inherit;font-size:14px;cursor:pointer}
.go{padding:11px 18px;border-radius:10px;border:0;background:var(--series-1);color:#fff;font:inherit;font-weight:600;cursor:pointer}
.links button{color:var(--series-1);background:none;font:inherit;font-size:14px;padding:7px 11px;border:1px solid var(--border);
border-radius:8px;cursor:pointer}
.logo{width:20px;height:20px;vertical-align:middle;margin-right:6px;border-radius:4px;background:#fff}
.card.oldc .price{opacity:.5}.retbox .gcard{margin-top:8px;background:var(--surface-0)}
#pinbox,#apiwarn{display:none}
.cal{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;margin-top:8px;max-width:520px}
.cal .cw{font-size:11px;color:var(--text-secondary);text-align:center}
.cal .cd{display:flex;flex-direction:column;align-items:center;padding:5px 0;border:1px solid var(--border);border-radius:7px;
background:var(--surface-1);color:var(--text-primary);font:inherit;font-size:13px;cursor:pointer;min-height:40px}
.cal .cd i{font-style:normal;font-size:10px;color:var(--text-secondary)}.cal .cd b{font-weight:600}
.cal .cd.e{border-color:transparent;background:none;cursor:default}
.cal .cd.low{background:color-mix(in srgb,var(--good) 12%,var(--surface-1))}
.cal .cd.best{background:color-mix(in srgb,var(--good) 30%,var(--surface-1));border-color:var(--good)}
"""


def render_search(cfg: dict, now: datetime) -> str:
    """Strona 🔎 Szukaj: formularz + wyniki z serwera wyszukiwarki (web/szukaj.js)."""
    api = (cfg.get("search") or {}).get("api_url", "")
    airlines = sorted(([n, c] for c, n in AIRLINE_NAMES.items()), key=lambda a: a[0].lower())
    airlines += [["Star Alliance", "STAR_ALLIANCE"], ["SkyTeam", "SKYTEAM"], ["oneworld", "ONEWORLD"]]
    import json
    opts = "".join(f'<option value="{html.escape(n)} ({c})">' for n, c in airlines)
    page = [
        f'<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>Szukaj lotów</title>{PWA_HEAD}<style>{CSS}{SEARCH_CSS}</style><script>{THEME_EARLY}</script></head>'
        f'<body data-generated="{now.isoformat()}" data-api="{html.escape(api)}"><div class="viz-root">'
        f'<div class="tip"></div>{_nav(cfg, SEARCH_PAGE)}'
        f'<div class="head"><h1>🔎 Szukaj lotów</h1>'
        f'<button class="theme" id="theme" type="button" aria-label="Zmień motyw: jasny / ciemny">🌙</button></div>'
        f'<div class="stale"></div>'
        f'<div class="muted">Dowolny kierunek i termin. <b>Google Flights</b> - ceny na żywo z liniami i przesiadkami '
        f'(zużywa limit, widać ile zostało); <b>Aviasales</b> - za darmo, ceny z pamięci (do ~7 dni), często najtańsze '
        f'od pośredników. Przy elastycznych datach najpierw Aviasales szuka najtańszych terminów, a Google sprawdzasz '
        f'jednym kliknięciem.</div>',
        '<div class="card warn" id="apiwarn" style="margin-top:10px">Serwer wyszukiwarki nie jest jeszcze podłączony - '
        'formularz pokaże na razie tylko linki do wyszukiwarek.</div>',
        '<div class="card" id="pinbox" style="margin-top:10px"><b>🔒 PIN</b> <span class="muted" id="pinmsg"></span>'
        '<div class="pair" style="display:flex;gap:8px;margin-top:6px"><input id="pin" type="password" inputmode="numeric" '
        'autocomplete="current-password" placeholder="PIN" style="flex:1;padding:9px 10px;border:1px solid var(--border);'
        'border-radius:8px;font:inherit;background:var(--surface-1);color:var(--text-primary)">'
        '<button type="button" class="go" id="pinsave">Zapisz</button></div></div>',
        '<form id="sform" class="sform" autocomplete="off">'
        '<div class="ac"><label for="from">Skąd</label><input id="from" placeholder="np. Warszawa">'
        '<input type="hidden" id="from_code"><div class="sugg" id="from_list"></div></div>'
        '<div class="ac"><label for="to">Dokąd</label><input id="to" placeholder="np. Tokio, Bali, NRT">'
        '<input type="hidden" id="to_code"><div class="sugg" id="to_list"></div></div>'
        '<div><label for="cabin">Klasa</label><select id="cabin" name="cabin">'
        '<option value="economy">Ekonomiczna</option><option value="premium">Premium ekonomiczna</option>'
        '<option value="business">Biznes</option><option value="first">Pierwsza</option></select></div>'
        '<div><label for="airline">Przewoźnik (opcjonalnie)</label><input id="airline" name="airline" list="airline_list" '
        'placeholder="dowolny - np. Qatar Airways"><datalist id="airline_list">' + opts + '</datalist></div>'
        '<div class="wide"><label>Daty</label><div class="radio">'
        '<label><input type="radio" name="mode" value="dates"> Konkretne daty</label>'
        '<label><input type="radio" name="mode" value="flex" checked> Elastyczne (miesiąc)</label></div></div>'
        '<div id="f_dates" class="pair wide"><div><label for="out">Wylot</label><input type="date" id="out" name="out"></div>'
        '<div><label for="ret">Powrót</label><input type="date" id="ret" name="ret"></div></div>'
        '<div id="f_flex" class="pair wide"><div><label for="month">Miesiąc wylotu</label>'
        '<input type="month" id="month" name="month"></div>'
        '<div class="stay"><label for="stay_min">Pobyt od (dni)</label><input type="number" id="stay_min" name="stay_min" '
        'min="1" max="60" inputmode="numeric" placeholder="7"></div>'
        '<div class="stay"><label for="stay_max">do (dni)</label><input type="number" id="stay_max" name="stay_max" '
        'min="1" max="60" inputmode="numeric" placeholder="14"></div></div>'
        '<div class="wide muted" id="f_flex_hint" style="font-size:12px;margin-top:-4px">Np. 5-14 = każda długość '
        'pobytu od 5 do 14 dni (5, 6, … 9 … 14). Pokażę 5 najtańszych par dat z całego miesiąca.</div>'
        '<div><label for="stops">Przesiadki</label><select id="stops" name="stops"><option value="0">Dowolne</option>'
        '<option value="1">Bez przesiadek</option><option value="2">Maks. 1</option><option value="3">Maks. 2</option></select></div>'
        '<div class="wide check" id="f_google"><input type="checkbox" id="google" name="google" checked>'
        '<label for="google" style="margin:0;font-size:14px;color:var(--text-primary)">Sprawdź też w Google Flights na żywo '
        '<span class="muted">(1 z limitu; powtórka w ciągu 6 h za darmo)</span></label></div>'
        '<div class="wide"><button class="go" type="submit">Szukaj</button> '
        '<span class="muted" id="budget" style="margin-left:8px;font-size:13px"></span></div></form>',
        '<div id="results" style="margin-top:14px"></div>',
        f'<script type="application/json" id="airlines">{json.dumps(airlines, ensure_ascii=False)}</script>',
        f'<script>{JS}</script><script src="szukaj.js"></script></div></body></html>',
    ]
    return _external_new_tab("".join(page))


def write_search(cfg: dict, path: Path, now: datetime) -> None:
    path.write_text(render_search(cfg, now), encoding="utf-8")


def write(cfg: dict, db: Database, path: Path, now: datetime, compare: dict | None = None) -> None:
    path.write_text(render(cfg, db, now, compare), encoding="utf-8")
