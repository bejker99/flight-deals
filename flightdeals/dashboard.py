"""Dashboard: jeden samodzielny plik HTML (bez zewnętrznych zależności) generowany po każdym uruchomieniu."""
from __future__ import annotations

import html
from datetime import date, datetime, timedelta
from pathlib import Path

from . import links
from .db import Database
from .deals import bag_cost, baggage_text, from_elsewhere, no_checked_bag, thresholds
from .notify import carrier_text, name, name_from, travel_text
from .verify import Verification, summary_lines

CSS = """
.viz-root{color-scheme:light;--surface-0:#f4f4f2;--surface-1:#fff;--border:#e2e2de;--text-primary:#191919;
--text-secondary:#666;--series-1:#257de0;--ref:#9c9c9c;--good:#008a17;--steal:#c2410c;--grid:#ececea}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
--surface-0:#111;--surface-1:#191919;--border:#2c2c2c;--text-primary:#efefef;--text-secondary:#9c9c9c;
--series-1:#338ced;--ref:#6b6b6b;--good:#0aac23;--steal:#f47230;--grid:#262626}}
*{box-sizing:border-box}body{margin:0}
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
.kv{font-size:13.5px;margin-top:4px}.verify{font-size:13.5px;margin-top:8px;padding:8px 10px;border-radius:8px;background:var(--surface-0)}.warn{color:var(--steal)}details summary{cursor:pointer}
.links{margin-top:6px}.links a{color:var(--series-1);text-decoration:none;margin-right:10px;font-size:13px}
svg{display:block;width:100%;height:auto;margin-top:6px}
svg text{fill:var(--text-secondary);font-size:10px}
.tip{position:fixed;pointer-events:none;background:var(--surface-1);border:1px solid var(--border);border-radius:8px;
padding:4px 8px;font-size:12px;display:none;box-shadow:0 2px 8px rgba(0,0,0,.15);z-index:9}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:6px 4px;border-bottom:1px solid var(--border)}
th{color:var(--text-secondary);font-weight:500}@media (max-width:480px){.pct{display:none}td,th{padding:6px 3px}}.num{font-variant-numeric:tabular-nums;white-space:nowrap}.nw{white-space:nowrap}
.months{display:grid;grid-template-columns:repeat(auto-fill,minmax(46px,1fr));gap:3px;margin-top:4px}
.mo{border:1px solid var(--border);border-radius:6px;padding:2px 3px;text-align:center;font-size:11px;
font-variant-numeric:tabular-nums;color:var(--text-secondary)}
.mo b{display:block;font-size:12px;color:var(--text-primary);font-weight:500}
.mo.best{border-color:var(--series-1);border-width:2px}.mo.best b{font-weight:700}
.mo.good b{color:var(--good)}.mo.steal b{color:var(--steal)}
.tabs{display:flex;gap:6px;margin-bottom:8px}.tabs a{padding:6px 12px;border-radius:99px;border:1px solid var(--border);
color:var(--text-primary);text-decoration:none;font-size:14px;background:var(--surface-1)}
.tabs a.on{border-color:var(--series-1);color:var(--series-1);font-weight:600}
.stale{display:none;margin:10px 0;padding:10px 12px;border-radius:10px;border:2px solid var(--steal);color:var(--steal);
font-weight:600}
"""

JS = """
const gen=new Date(document.body.dataset.generated);const ageH=(Date.now()-gen)/36e5;
if(ageH>3){const b=document.querySelector('.stale');b.textContent='⚠️ Dane nie były odświeżane od '+Math.floor(ageH)+
' h — automat na GitHubie mógł stanąć. Ceny poniżej mogą być nieaktualne.';b.style.display='block'}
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
"""

W, H, PAD_L, PAD_R, PAD_T, PAD_B = 300, 90, 34, 6, 8, 16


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


HOWTO = """<details class="card" style="margin-top:12px"><summary><b>Jak czytać ten dashboard</b></summary>
<ul class="muted" style="padding-left:18px;margin:8px 0 0">
<li><b>Cena</b> = najtańszy bilet w obie strony dla 1 osoby z ostatniego skanu (pobyt {stay}).</li>
<li><b>Z progami porównuję sam bilet</b> — nic nie doliczam. Decyzja jest Twoja, a przy każdej ofercie widzisz:
<b>🧳 bez walizki</b> = najtańsza taryfa prawdopodobnie nie ma bagażu rejestrowanego (do Azji zwykle +{bag_asia} zł w obie strony; Europa — lecisz z plecakiem, więc tego nie oznaczam),
<b>📍 z innego miasta</b> = wylot nie z Warszawy (np. „z KRK”).</li>
<li><b>Bagaż</b> to typowe zasady danej linii, nie dane z konkretnej taryfy — przy zakupie zawsze sprawdź.</li>
<li><b>Przewoźnik</b>: linia pierwszego odcinka. Ryanair/Wizz w lotach do Azji = prawie na pewno bilety łączone
(sam się przesiadasz, odbierasz i nadajesz bagaż). W klasie biznes źródło podaje tylko sprzedawcę (agencję).</li>
<li><b>Czas</b> = czas samego lotu w każdą stronę i liczba przesiadek. Źródło nie podaje, ile trwa czekanie na przesiadce
— sprawdzisz to w linkach (Google Flights pokazuje to najczytelniej).</li>
<li><b>🔎 Google Flights</b>: okazje (i codziennie najlepsza oferta do Tokio) są sprawdzane na żywo — aktualna cena,
wszystkie linie, <b>czas każdej przesiadki</b> (🌙 nocna, ⚠️ ponad 8h) i ocena Google (niska/typowa/wysoka). Cena i szczegóły — dla lotu tam i powrotu.</li>
<li><b>📆 Miesiące</b>: najtańsza cena do oceny dla wylotu w danym miesiącu, z ostatniego skanu — od razu widać, kiedy lecieć najtaniej. Kolor = przekracza próg, ramka = najtańszy miesiąc; najedź/dotknij, żeby zobaczyć daty.</li><li><b>Wykres</b>: najniższa cena do oceny każdego dnia; linie przerywane = progi 🔥 steal i 👀 warte uwagi.</li>
<li><b>Typowo</b> = mediana najniższych cen z 60 dni (pojawi się po tygodniu zbierania danych).</li>
</ul></details>"""


MONTHS_PL = ["sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru"]


def _months(rows: list[tuple], th: dict) -> str:
    """Pasek: najtańszy bilet wg miesiąca wylotu, z ostatniego skanu."""
    if len(rows) < 2:
        return ""
    best = min(r[1] for r in rows)
    cells = []
    for month, eff, price, dep, ret, orig, nobag in rows:
        y, m = int(month[:4]), int(month[5:7])
        cls = "steal" if eff <= th.get("steal", -1) else "good" if eff <= th.get("good", -1) else ""
        if eff == best:
            cls += " best"
        tip = (f"{MONTHS_PL[m - 1]} {y}: {price:.0f} zł{' · bez walizki' if nobag else ''} · "
               f"{orig} {dep[8:10]}.{dep[5:7]}–{ret[8:10]}.{ret[5:7]}")
        cells.append(f'<div class="mo {cls.strip()}" title="{html.escape(tip)}">{MONTHS_PL[m - 1]}'
                     f'{"" if m != 1 else " " + str(y)[2:]}<b>{eff:.0f}</b></div>')
    return ('<div class="kv">📆 Najtaniej wg miesiąca wylotu <span class="muted">(ramka = najtaniej)</span>'
            f'<div class="months">{"".join(cells)}</div></div>')


def overview(cfg: dict, db: Database) -> list[dict]:
    """Każdy kierunek+klasa: najtańsza cena "do oceny" z ostatniego skanu i odległość od progu 👀.
    Priorytet najpierw, potem od najbliższych okazji."""
    prio = cfg.get("priority", [])
    out = []
    for gkey, group in cfg["groups"].items():
        for dest in group["destinations"]:
            for cabin in group["cabins"]:
                rows = db.month_min(dest, cabin)
                if not rows:
                    continue
                month, eff, price, dep, ret, orig, nobag = min(rows, key=lambda r: r[1])
                th = thresholds(cfg, gkey, dest, cabin)
                good = th.get("good")
                out.append({"group": gkey, "dest": dest, "cabin": cabin, "eff": eff, "price": price,
                            "month": month, "depart": dep, "ret": ret, "origin": orig, "good": good,
                            "steal": th.get("steal"), "gap": (eff - good) if good else None, "nobag": bool(nobag),
                            "prio": dest in prio})
    out.sort(key=lambda r: (not r["prio"], prio.index(r["dest"]) if r["prio"] else 0,
                            r["prio"] and r["cabin"] != "economy",
                            r["gap"] / r["good"] if r["good"] else 9))
    return out


def gap_text(r: dict) -> str:
    if r["gap"] is None:
        return ""
    if r["steal"] is not None and r["eff"] <= r["steal"]:
        return "🔥 poniżej progu steal"
    if r["gap"] <= 0:
        return "👀 poniżej progu"
    return f"brakuje {r['gap']:.0f} zł ({r['gap'] / r['good']:.0%})"


def _card(cfg: dict, db: Database, gkey: str, dest: str, cabin: str, alert_by_key: dict,
          today: date, since: str) -> str:
    hist = cfg["history"]
    offers = db.latest_offers(dest, cabin)
    cab = " · biznes" if cabin == "business" else ""
    title = f'{html.escape(name(cfg, dest))}{cab}'
    if not offers:
        if cabin == "business":
            return ""  # brak danych dla biznesu to norma — nie zaśmiecamy
        return f'<div class="card"><div class="dest">{title}</div><div class="muted">Brak ofert w ostatnim skanie.</div></div>'
    best = offers[0]
    series = db.conn.execute(
        "SELECT day, price FROM daily_min WHERE destination=? AND cabin=? AND day>=? ORDER BY day",
        (dest, cabin, since)).fetchall()
    th = thresholds(cfg, gkey, dest, cabin)
    base = db.baseline(dest, cabin, today, hist["window_days"], hist["min_days"])

    alert = alert_by_key.get(f"{cabin}|{dest}")
    chip = ""
    if alert:
        chip = f'<span class="chip {alert[0]}">{"🔥 STEAL" if alert[0] == "steal" else "👀 Warte uwagi"}</span>'

    if no_checked_bag(cfg, best):
        price_line = f'<span class="muted warn">🧳 bez walizki (zwykle +{bag_cost(cfg, best):.0f} zł)</span>'
    elif cfg["groups"][gkey].get("carry_on_only") and best.cabin != "business":
        price_line = '<span class="muted">plecak w cenie</span>'
    else:
        price_line = '<span class="muted">walizka w cenie</span>'
    vrow = db.conn.execute(
        "SELECT ts, key, data FROM verifications WHERE destination = ? AND cabin = ? AND ts >= ? ORDER BY ts DESC LIMIT 1",
        (dest, cabin, (today - timedelta(days=3)).isoformat())).fetchone()
    vobj = Verification.from_json(vrow[2]) if vrow else None
    v_same = vobj if vrow and vrow[1] == best.key else None  # linia z Google tylko dla tych samych dat
    rows = [
        f'<div class="row"><span class="dest">{title}</span>{chip}</div>',
        f'<div class="row"><span class="price">{best.price:.0f} zł</span>{price_line}</div>',
        f'<div class="kv">📅 {best.origin_airport} → {best.destination_airport} · '
        f'{best.depart:%d.%m}–{best.ret:%d.%m.%Y} ({best.stay_days} dni)</div>',
        f'<div class="kv">✈️ {html.escape(carrier_text(cfg, best, v_same))}</div>',
    ]
    travel = travel_text(best)
    if travel:
        rows.append(f'<div class="kv">⏱ {html.escape(travel)}</div>')
    rows.append(f'<div class="kv">🧳 {html.escape(baggage_text(cfg, best))}</div>')
    if from_elsewhere(cfg, best):
        rows.append(f'<div class="kv warn">📍 wylot z {html.escape(name_from(cfg, best.origin))}, nie z Warszawy</div>')
    if vrow:
        v = vobj
        _, _, _, vdep, vret = vrow[1].split("|")
        same = vrow[1] == best.key
        cache_price = best.price if same else (v.price or best.price)
        when = f"{vrow[0][8:10]}.{vrow[0][5:7]} {vrow[0][11:16]}"
        dates = "" if same else f" · dla {vdep[8:10]}.{vdep[5:7]}–{vret[8:10]}.{vret[5:7]}"
        lines = summary_lines(v, cache_price)
        rows.append(f'<div class="verify"><div class="muted" style="font-size:12px">sprawdzone {when}{dates}</div>'
                    + "".join(f"<div>{html.escape(x)}</div>" for x in lines) + '</div>')
    # alternatywy "bez kompromisów" — żebyś sam ocenił, ile kosztuje walizka / wylot z Warszawy
    if no_checked_bag(cfg, best):
        alt = next((o for o in offers if not no_checked_bag(cfg, o)), None)
        if alt:
            rows.append(f'<div class="kv muted">🧳 Najtańszy z walizką w cenie: <b>{alt.price:.0f} zł</b> '
                        f'(+{alt.price - best.price:.0f}) — {html.escape(carrier_text(cfg, alt))}, '
                        f'{alt.depart:%d.%m}–{alt.ret:%d.%m}'
                        + (f', z {alt.origin_airport}' if from_elsewhere(cfg, alt) else '') + '</div>')
    if from_elsewhere(cfg, best):
        alt = next((o for o in offers if not from_elsewhere(cfg, o)), None)
        if alt:
            rows.append(f'<div class="kv muted">🏠 Najtańszy z Warszawy: <b>{alt.price:.0f} zł</b> '
                        f'(+{alt.price - best.price:.0f}) — {html.escape(carrier_text(cfg, alt))}, '
                        f'{alt.depart:%d.%m}–{alt.ret:%d.%m}</div>')
    rows.append(_months(db.month_min(dest, cabin), th))
    refs = [(float(th[k]), f"{th[k]:.0f}") for k in ("good", "steal") if k in th]
    rows.append(_sparkline(series, refs) if len(series) >= 2 else
                '<div class="muted" style="font-size:12px;margin-top:6px">📈 Wykres cen pojawi się od drugiego dnia.</div>')
    ref_note = " · ".join(f"{lbl} ≤ {th[k]:.0f} zł" for k, lbl in (("steal", "🔥 steal"), ("good", "👀 uwaga")) if k in th)
    typ = f" · typowo {base:.0f} zł" if base else " · typowa cena: po tygodniu"
    rows.append(f'<div class="muted" style="font-size:12px">Progi (sam bilet): {html.escape(ref_note)}{typ}</div>')
    rows.append(f'<div class="links"><a href="{html.escape(links.kiwi(best))}">Kiwi</a>'
                f'<a href="{html.escape(links.skyscanner(best))}">Skyscanner</a>'
                f'<a href="{html.escape(links.google_flights(best))}">Google Flights</a>'
                + (f'<a href="{html.escape(best.link)}">Aviasales</a>' if best.link else "") + '</div>')
    return '<div class="card">' + "".join(rows) + '</div>'


ABROAD_PAGE = "zagranica.html"
# zakładki: (plik, etykieta, grupa z config.toml albo None = "z zagranicy")
PAGES = [("index.html", "🌏 Azja", "asia"), ("europa.html", "☀️ Europa", "europe"), (ABROAD_PAGE, "🌍 Z zagranicy", None)]


def page_for_group(group: str) -> str:
    return next((f for f, _, g in PAGES if g == group), "index.html")


def view(cfg: dict, group: str) -> dict:
    """Konfiguracja zawężona do jednej grupy — jedna zakładka dashboardu."""
    return {**cfg, "groups": {group: cfg["groups"][group]}, "_all_groups": cfg["groups"], "_page": page_for_group(group)}


def _nav(cfg: dict, current: str) -> str:
    groups = cfg.get("_all_groups", cfg["groups"])
    tabs = []
    for f, label, g in PAGES:
        if g is None and not cfg.get("abroad", {}).get("enabled"):
            continue
        if g is not None and g not in groups:
            continue
        on = ' class="on"' if f == current else ""
        tabs.append(f'<a href="{f}"{on}>{label}</a>')
    return f'<nav class="tabs">{"".join(tabs)}</nav>' if len(tabs) > 1 else ""


def render(cfg: dict, db: Database, now: datetime, compare: dict | None = None) -> str:
    """compare: {(dest, cabin): cena do oceny z Polski} — tylko na stronie "z zagranicy"."""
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

    out = [f'<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>Tracker lotów</title><style>{CSS}</style></head>'
           f'<body data-generated="{now.isoformat()}"><div class="viz-root">'
           f'<div class="tip"></div>{_nav(cfg, page)}'
           f'<h1>{"🌍 Wylot z zagranicy" if abroad else "✈️ Tracker lotów"}</h1><div class="stale"></div>'
           f'<div class="muted">Aktualizacja: {now:%d.%m.%Y %H:%M} · ostatni skan: '
           f'{html.escape((db.get("last_scan", "—") or "—")[:16].replace("T", " "))} · '
           f'{html.escape(db.get("last_scan_info", "") or "")}</div>',
           HOWTO.format(stay=f'{cfg["stay_min_days"]}–{cfg["stay_max_days"]} dni', bag_asia=bag_asia)]
    if abroad:
        airports = ", ".join(html.escape(name(cfg, k)) for k in cfg["origins"]["secondary"])
        out.append(f'<p class="muted">Loty do Azji z lotnisk za granicą: {airports}. Ceny to sam bilet — dojazd '
                   f'na lotnisko jest po Twojej stronie. Kolumna <b>vs 🇵🇱</b> porównuje z najtańszym biletem z Polski '
                   f'(na zielono = taniej z zagranicy).</p>')

    out.append('<h2>Okazje z ostatnich 7 dni</h2>')
    if recent_alerts:
        out.append('<table><tr><th>Kiedy</th><th>Kierunek</th><th>Cena</th><th>Ocena</th></tr>')
        for key, lvl, price, ts in sorted(recent_alerts, key=lambda r: r[0].split("|", 1)[1] not in prio):
            cabin, dest = key.split("|", 1)
            chip = "🔥 STEAL" if lvl == "steal" else "👀 Warte uwagi"
            biz = " (biznes)" if cabin == "business" else ""
            out.append(f'<tr><td>{ts[8:10]}.{ts[5:7]} {ts[11:16]}</td><td>{html.escape(name(cfg, dest))}{biz}</td>'
                       f'<td>{price:.0f}&nbsp;zł</td><td><span class="chip {lvl}">{chip}</span></td></tr>')
        out.append('</table>')
    else:
        out.append('<div class="muted">Brak — nic nie przekroczyło progów.</div>')

    ov = overview(cfg, db)
    if ov:
        out.append('<h2>🎯 Jak daleko do okazji</h2><div class="muted" style="margin-bottom:6px">Najtańsza cena '
                   + 'biletu w obie strony z ostatniego skanu vs próg 👀. „bez walizki” i „z KRK” to tylko informacja. '
                   'Najbliżej okazji na górze.</div>')

        def ov_rows(rows):
            res = []
            for r in rows:
                biz = " biznes" if r["cabin"] == "business" else ""
                star = "⭐ " if r["prio"] else ""
                frm = "" if r["origin"] in cfg["origins"]["main"] or r["origin"] in ("WMI", "WAW") else f'<br>z {r["origin"]}'
                if r["gap"] is not None and r["gap"] > 0:
                    gap = f'{r["gap"]:.0f}&nbsp;zł <span class="muted pct">{r["gap"] / r["good"]:.0%}</span>'
                else:
                    gap = html.escape(gap_text(r))
                vs = ""
                if compare is not None:
                    pl = compare.get((r["dest"], r["cabin"]))
                    if pl is None:
                        vs = '<td class="num muted">—</td>'
                    else:
                        d = r["eff"] - pl
                        vs = (f'<td class="num" style="color:var(--good)" title="z Polski {pl:.0f} zł">'
                              f'<b>−{-d:.0f}&nbsp;zł</b></td>' if d < 0 else
                              f'<td class="num muted" title="z Polski {pl:.0f} zł">+{d:.0f}&nbsp;zł</td>')
                nb = '<br><span class="muted warn" style="font-size:11px">bez walizki</span>' if r["nobag"] else ""
                res.append(f'<tr><td>{star}{html.escape(name(cfg, r["dest"]))}<span class="muted">{biz}</span></td>'
                           f'<td class="num"><b>{r["eff"]:.0f}&nbsp;zł</b>{nb}</td><td class="num">{gap}</td>{vs}'
                           f'<td class="nw">{r["depart"][8:10]}.{r["depart"][5:7]}–{r["ret"][8:10]}.{r["ret"][5:7]}'
                           f'<span class="muted">{frm}</span></td></tr>')
            return "".join(res)

        head = ('<table><tr><th>Kierunek</th><th>Cena</th><th>Brakuje</th>'
                + ('<th>vs 🇵🇱</th>' if compare is not None else '') + '<th>Kiedy</th></tr>')
        out.append('<div style="overflow-x:auto">' + head + ov_rows(ov[:10]) + '</table></div>')
        if len(ov) > 10:
            out.append(f'<details><summary class="muted" style="padding:6px 0">Pokaż pozostałe ({len(ov) - 10})</summary>'
                       + '<div style="overflow-x:auto">' + head + ov_rows(ov[10:]) + '</table></div></details>')

    def cards_for(pairs):
        return "".join(_card(cfg, db, g, d, c, alert_by_key, today, since) for g, d, c in pairs)

    all_pairs = [(g, d, c) for g, grp in cfg["groups"].items() for d in grp["destinations"] for c in grp["cabins"]]
    top = [p for p in all_pairs if p[1] in prio]
    top.sort(key=lambda p: prio.index(p[1]))
    if top:
        out.append(f'<h2>⭐ Priorytet</h2><div class="grid">{cards_for(top)}</div>')
    for gkey, group in cfg["groups"].items():
        pairs = [p for p in all_pairs if p[0] == gkey and p[1] not in prio]
        out.append(f'<h2>{html.escape(group["name"])}</h2><div class="grid">{cards_for(pairs)}</div>')

    out.append('<p class="muted" style="margin-top:24px">Źródło: Travelpayouts/Aviasales — ceny znalezione przez '
               'użytkowników w ostatnich ~2 dniach, więc mogły się zmienić. Aktualną cenę sprawdź w linkach.</p>')
    out.append(f'<script>{JS}</script></div></body></html>')
    return "".join(out)


def write(cfg: dict, db: Database, path: Path, now: datetime, compare: dict | None = None) -> None:
    path.write_text(render(cfg, db, now, compare), encoding="utf-8")
