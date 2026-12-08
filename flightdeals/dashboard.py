"""Dashboard: jeden samodzielny plik HTML (bez zewnętrznych zależności) generowany po każdym uruchomieniu."""
from __future__ import annotations

import html
from datetime import date, datetime, timedelta
from pathlib import Path

from . import links
from .db import Database
from .deals import bag_cost, baggage_status, thresholds
from .models import Offer
from .notify import CABIN_PL, name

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
.links a{color:var(--series-1);text-decoration:none;margin-right:10px;font-size:13px}
svg{display:block;width:100%;height:auto;margin-top:6px}
svg text{fill:var(--text-secondary);font-size:10px}
.tip{position:fixed;pointer-events:none;background:var(--surface-1);border:1px solid var(--border);border-radius:8px;
padding:4px 8px;font-size:12px;display:none;box-shadow:0 2px 8px rgba(0,0,0,.15);z-index:9}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:6px 4px;border-bottom:1px solid var(--border)}
th{color:var(--text-secondary);font-weight:500}
"""

JS = """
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


def _best_offers(db: Database, day: date) -> list[tuple]:
    return db.conn.execute(
        """SELECT o.grp, o.destination, o.cabin, o.price, o.effective_price, o.origin, o.origin_airport,
                  o.destination_airport, o.depart, o.ret, o.airline, o.transfers
           FROM observations o
           JOIN (SELECT destination, cabin, MAX(ts) AS t FROM observations GROUP BY destination, cabin) l
             ON o.destination = l.destination AND o.cabin = l.cabin AND o.ts = l.t
           ORDER BY o.destination, o.cabin, o.effective_price"""
    ).fetchall()


def render(cfg: dict, db: Database, now: datetime) -> str:
    today = now.date()
    hist = cfg["history"]
    since = (today - timedelta(days=hist["window_days"])).isoformat()

    best: dict[tuple[str, str], tuple] = {}
    for row in _best_offers(db, today):
        best.setdefault((row[1], row[2]), row)  # pierwszy = najtańszy z ostatniego skanu

    recent_alerts = db.conn.execute(
        "SELECT key, level, price, ts FROM alerts WHERE ts >= ? ORDER BY ts DESC",
        ((now - timedelta(days=7)).isoformat(),),
    ).fetchall()
    alert_by_key = {k: (lvl, p, ts) for k, lvl, p, ts in recent_alerts}

    out = [f'<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>Tracker lotów</title><style>{CSS}</style></head><body><div class="viz-root">'
           f'<div class="tip"></div>'
           f'<h1>✈️ Tracker lotów</h1>'
           f'<div class="muted">Aktualizacja: {now:%d.%m.%Y %H:%M} · ostatni skan: '
           f'{html.escape(db.get("last_scan", "—") or "—")[:16].replace("T", " ")} · '
           f'{html.escape(db.get("last_scan_info", "") or "")}</div>']

    # --- okazje z ostatniego tygodnia
    out.append('<h2>Okazje z ostatnich 7 dni</h2>')
    if recent_alerts:
        out.append('<table><tr><th>Kiedy</th><th>Kierunek</th><th>Cena</th><th>Ocena</th></tr>')
        for key, lvl, price, ts in recent_alerts:
            cabin, dest = key.split("|", 1)
            chip = "🔥 STEAL" if lvl == "steal" else "👀 Warte uwagi"
            biz = " (biznes)" if cabin == "business" else ""
            out.append(f'<tr><td>{ts[8:10]}.{ts[5:7]} {ts[11:16]}</td><td>{html.escape(name(cfg, dest))}{biz}</td>'
                       f'<td>{price:.0f}&nbsp;zł</td>'
                       f'<td><span class="chip {lvl}">{chip}</span></td></tr>')
        out.append('</table>')
    else:
        out.append('<div class="muted">Brak — nic nie przekroczyło progów.</div>')

    # --- kierunki
    for gkey, group in cfg["groups"].items():
        out.append(f'<h2>{html.escape(group["name"])}</h2><div class="grid">')
        for dest in group["destinations"]:
            for cabin in group["cabins"]:
                row = best.get((dest, cabin))
                series = [(d, p) for d, p in db.conn.execute(
                    "SELECT day, price FROM daily_min WHERE destination=? AND cabin=? AND day>=? ORDER BY day",
                    (dest, cabin, since)).fetchall()]
                th = thresholds(cfg, gkey, dest, cabin)
                base = db.baseline(dest, cabin, today, hist["window_days"], hist["min_days"])
                cab = " · biznes" if cabin == "business" else ""
                if not row:
                    if cabin == "business":
                        continue  # brak danych dla biznesu to norma — nie zaśmiecamy
                    out.append(f'<div class="card"><div class="dest">{html.escape(name(cfg, dest))}{cab}</div>'
                               f'<div class="muted">Brak ofert w ostatnim skanie.</div></div>')
                    continue
                (_, _, _, price, eff, origin, o_ap, d_ap, dep, ret, airline, transfers) = row
                offer = Offer("travelpayouts", cabin, gkey, origin, o_ap, dest, d_ap,
                              date.fromisoformat(dep), date.fromisoformat(ret), price, airline or "", transfers)
                alert = alert_by_key.get(f"{cabin}|{dest}")
                chip = ""
                if alert:
                    chip = (f'<span class="chip {alert[0]}">'
                            f'{"🔥 STEAL" if alert[0] == "steal" else "👀 Warte uwagi"}</span>')
                bag = baggage_status(cfg, offer)
                bag_txt = ("bagaż w cenie" if bag == "included"
                           else f"z bagażem ~{price + bag_cost(cfg, offer):.0f} zł")
                extra = [f"{o_ap} → {d_ap}", f"{offer.depart:%d.%m}–{offer.ret:%d.%m} ({offer.stay_days} dni)"]
                if airline:
                    extra.append(airline)
                if transfers is not None:
                    extra.append("bezpośredni" if transfers == 0 else f"przesiadki: {transfers}")
                typ = f" · typowo {base:.0f} zł" if base else ""
                refs = [(float(th[k]), f'{th[k]:.0f}') for k in ("good", "steal") if k in th]
                ref_note = " · ".join(f"{lbl} ≤ {th[k]:.0f}" for k, lbl in (("steal", "🔥 steal"), ("good", "👀 uwaga")) if k in th)
                out.append(
                    f'<div class="card"><div class="row"><span class="dest">{html.escape(name(cfg, dest))}{cab}</span>{chip}</div>'
                    f'<div class="row"><span class="price">{price:.0f} zł</span>'
                    f'<span class="muted">{html.escape(bag_txt)}{typ}</span></div>'
                    f'<div class="muted">{html.escape(" · ".join(extra))}</div>'
                    f'{_sparkline(series, refs)}'
                    f'<div class="muted" style="font-size:11px">Progi (z bagażem): {html.escape(ref_note)}</div>'
                    f'<div class="links"><a href="{html.escape(links.kiwi(offer))}">Kiwi</a>'
                    f'<a href="{html.escape(links.skyscanner(offer))}">Skyscanner</a>'
                    f'<a href="{html.escape(links.google_flights(offer))}">Google</a></div></div>'
                )
        out.append('</div>')

    out.append('<p class="muted" style="margin-top:24px">Ceny w obie strony, 1 osoba, pobyt '
               f'{cfg["stay_min_days"]}–{cfg["stay_max_days"]} dni. Wykres: najniższa cena dnia „do oceny” '
               '(z bagażem i dopłatą za lotnisko spoza Warszawy); linie przerywane = progi. '
               'Źródło: Travelpayouts/Aviasales (ceny z ostatnich ~2 dni — sprawdź aktualną w linkach).</p>')
    out.append(f'<script>{JS}</script></div></body></html>')
    return "".join(out)


def write(cfg: dict, db: Database, path: Path, now: datetime) -> None:
    path.write_text(render(cfg, db, now), encoding="utf-8")
