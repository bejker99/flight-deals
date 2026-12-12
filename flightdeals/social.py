"""Instagram: karta z okazją (obrazek) + opis, publikowane automatycznie na koncie Kapitana Okazji.

Jak to działa (Instagram pobiera obrazek z publicznego adresu, więc trwa to dwa przebiegi):
  1. okazja idzie na kanał Telegram → trafia do kolejki `social` (tu: enqueue_deal / enqueue_find),
  2. krok workflow „Karty na Instagram” rysuje kartę (render_pending → data/ig/<id>.jpg),
     strona z kartą trafia na bejkerlata.pl/ig/ razem z dashboardem,
  3. kolejne uruchomienie (~30 min) publikuje ją przez Instagram API (publish).
"""
from __future__ import annotations

import base64
import html
import json
import logging
import re
import time
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from . import links
from .airlines import airline_name
from .db import Database
from .deals import from_elsewhere, is_error_fare, is_self_transfer, no_checked_bag
from .models import Deal, Offer
from .notify import name, name_from
from .public import COUNTRY, _hours, _stops, flag

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
W, H = 1080, 1350  # 4:5 - największy format w feedzie
API = "https://graph.facebook.com/v27.0"

SCHEMA = """CREATE TABLE IF NOT EXISTS social (
    id TEXT PRIMARY KEY, ts TEXT, kind TEXT, payload TEXT, status TEXT, image TEXT,
    tries INTEGER DEFAULT 0, media_id TEXT, info TEXT)"""

MONTHS = ["", "stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia", "września",
          "października", "listopada", "grudnia"]
KIND_ORDER = {"steal": 0, "discover": 1, "good": 2}


def _table(db: Database) -> None:
    db.conn.execute(SCHEMA)
    cols = {r[1] for r in db.conn.execute("PRAGMA table_info(social)")}
    for col, typ in [("th_status", "TEXT"), ("th_tries", "INTEGER DEFAULT 0"), ("th_media", "TEXT"), ("th_info", "TEXT")]:
        if col not in cols:
            db.conn.execute(f"ALTER TABLE social ADD COLUMN {col} {typ}")


def pl_dates(d1: date, d2: date) -> str:
    """10-16 stycznia / 28 lutego - 6 marca."""
    if d1.month == d2.month:
        return f"{d1.day}-{d2.day} {MONTHS[d2.month]}"
    return f"{d1.day} {MONTHS[d1.month]} - {d2.day} {MONTHS[d2.month]}"


def _days(n: int) -> str:
    return "1 dzień" if n == 1 else f"{n} dni"


def _price(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ")


def _tag(text: str) -> str:
    """'Kuala Lumpur' → 'kualalumpur' (hashtagi bez spacji i znaków spoza liter/cyfr)."""
    t = unicodedata.normalize("NFC", text).lower()
    return re.sub(r"[^\w]", "", t)


def site(cfg: dict) -> str:
    """Adres strony do wpisania z palca (np. kapitanokazja.pl) - dla tych, którzy nie mają Telegrama."""
    url = (cfg.get("site", {}).get("public_url") or "").rstrip("/")
    return url.split("://")[-1]


def _slug(text: str) -> str:
    """'Los Ángeles' → 'losangeles': do nazw plików (Instagram nie pobiera adresów z literami spoza ASCII)."""
    t = unicodedata.normalize("NFKD", text.replace("ł", "l").replace("Ł", "L")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", t.lower())


# --- co trafia do kolejki ----------------------------------------------------------------

def deal_payload(cfg: dict, deal: Deal, country: str | None = None) -> dict:
    o = deal.offer
    city = name(cfg, o.destination) + (" biznes" if o.cabin == "business" else "")
    frm = "z " + name_from(cfg, o.origin_airport if from_elsewhere(cfg, o) else o.origin)
    carrier = airline_name(o.airline)
    if carrier.upper() == (o.airline or "").upper():
        carrier = ""  # nieznany kod linii (np. "XQ") nic nie mówi - pomijamy
    pills = [["🗓️", f"{pl_dates(o.depart, o.ret)} · {_days(o.stay_days)}"]]
    trip = " · ".join(x for x in [carrier, _hours(o).replace(" w jedną stronę", "")] if x)
    if trip:
        pills.append(["✈️", trip])
    if o.cabin == "business":
        pills.append(["🥂", "klasa biznes · bagaż w cenie"])
    elif cfg["groups"].get(o.group, {}).get("carry_on_only"):
        pills.append(["🎒", "mały plecak w cenie"])
    elif no_checked_bag(cfg, o):
        pills.append(["🎒", "tylko bagaż podręczny"])
    else:
        pills.append(["🧳", "walizka w cenie"])
    warn = "bilety łączone - przesiadka na własne ryzyko" if is_self_transfer(cfg, o) else ""
    usual = deal.typical or deal.baseline
    if not usual or usual < o.price * 1.15:
        usual = None
    return {"kind": deal.level, "error": is_error_fare(cfg, deal), "city": city,
            "country": country or COUNTRY.get(o.destination, ""),
            "price": round(o.price), "from": frm, "stops": _stops(o), "pills": pills, "usual": usual and round(usual),
            "warn": warn, "depart": o.depart.isoformat(), "ret": o.ret.isoformat(), "stay": o.stay_days,
            "hashtag": _tag(name(cfg, o.destination)), "url": links.raw_aviasales(o),
            "dest": o.destination}


def find_payload(cfg: dict, f) -> dict:
    """Odkrycie „gdziekolwiek z Polski” (discover.Find)."""
    o = f.offer
    pills = [["🗓️", f"{pl_dates(o.depart, o.ret)} · {_days(o.stay_days)}"]]
    if f.distance:
        pills.append(["🌍", f"ok. {_price(f.distance)} km od Polski"])
    usual = f.usual if f.usual and f.usual >= o.price * 1.15 else None
    return {"kind": "discover", "city": f.name, "country": f.country, "price": round(o.price),
            "from": "z " + name_from(cfg, o.origin), "stops": _stops(o), "pills": pills,
            "usual": usual and round(usual), "warn": "", "depart": o.depart.isoformat(), "ret": o.ret.isoformat(),
            "stay": o.stay_days, "hashtag": _tag(f.name), "url": links.raw_aviasales(o),
            "dest": o.destination}


def enqueue(cfg: dict, db: Database, payload: dict, now: datetime) -> None:
    if not cfg.get("instagram", {}).get("enabled"):
        return
    if payload["kind"] == "good" and payload.get("warn"):
        return  # 👀 z biletami łączonymi to słaba wizytówka - zostaje na kanale z pełnym ostrzeżeniem
    _table(db)
    tail = f"-{_slug(payload['city'])[:20]}-{payload['price']}"
    since = (now - timedelta(hours=24)).strftime("%Y%m%d%H%M")
    if db.conn.execute("SELECT 1 FROM social WHERE id LIKE ? AND substr(id, 1, 12) >= ?",
                       (f"%{tail}", since)).fetchone():
        return  # ta sama okazja (miasto + cena) była w kolejce w ciągu doby
    pid = f"{now:%Y%m%d%H%M}{tail}"
    db.conn.execute("INSERT OR IGNORE INTO social (id, ts, kind, payload, status) VALUES (?,?,?,?, 'new')",
                    (pid, now.isoformat(timespec="seconds"), payload["kind"], json.dumps(payload, ensure_ascii=False)))
    db.conn.commit()


# --- opis pod postem -----------------------------------------------------------------------

def caption(cfg: dict, p: dict) -> str:
    ch = cfg.get("channel", {}).get("username", "")
    head = {"steal": "🔥 OKAZJA", "good": "👀 Warto zerknąć", "discover": "🎯 Odkrycie"}[p["kind"]]
    if p.get("error"):
        head = "⚡ BŁĄD CENOWY?"
    d1, d2 = date.fromisoformat(p["depart"]), date.fromisoformat(p["ret"])
    lines = [f"{head}: {p['city']} {flag(p['country'])} za {_price(p['price'])} zł w obie strony!", ""]
    lines.append(f"🗓️ {d1:%d.%m}-{d2:%d.%m.%Y} ({_days(p['stay'])})")
    lines.append(f"🛫 {p['from']}" + (f" · {p['stops']}" if p["stops"] else ""))
    lines += [f"{e} {t}" for e, t in p["pills"][1:]]
    if p.get("usual"):
        lines.append(f"📉 zwykle ~{_price(p['usual'])} zł - taniej o {1 - p['price'] / p['usual']:.0%}")
    if p.get("warn"):
        lines.append(f"⚠️ {p['warn']}")
    if p["kind"] == "discover":
        lines.append("🧳 bagaż i dokładną trasę sprawdź przy zakupie")
    lines += ["", "⏱️ Takie ceny potrafią zniknąć w kilka godzin, więc sprawdź, póki są.",
              (f"👉 Bilet i aktualna cena: {p['site']}" if p.get("site") else
               f"👉 Bilety i aktualne ceny: {site(cfg)} (link w bio)" if site(cfg) else
               "👉 Link do biletów: kanał na Telegramie" + (f" t.me/{ch}" if ch else "") + " (link w bio)"),
              *([f"🔔 Alerty na bieżąco na Telegramie: t.me/{ch}"] if site(cfg) and ch else []),
              "", "Zapisz 🔖 albo wyślij komuś, z kim chcesz polecieć ✈️", ""]
    # Instagram pozwala na najwyżej 5 hashtagów (od 12.2025) - nazwa miejsca + 4 ogólne
    tags = [p.get("hashtag", ""), "tanieloty", "tanielatanie", "podróże", "wakacje"]
    lines.append(" ".join(f"#{t}" for t in list(dict.fromkeys(t for t in tags if t))[:5]))
    return "\n".join(lines)


# --- karta -------------------------------------------------------------------------------------

THEMES = {  # tło, kolor akcentu, napis na plakietce
    "steal": ("radial-gradient(120% 80% at 90% 0%,#ffc46b 0%,#ff7a59 30%,#e2457a 58%,#4a2a8f 100%)", "#ff5a3c", "🔥 OKAZJA"),
    "good": ("radial-gradient(120% 80% at 90% 0%,#7fe3ff 0%,#3aa8f5 30%,#2f6be0 60%,#25307a 100%)", "#2f6be0", "👀 WARTO ZERKNĄĆ"),
    "discover": ("radial-gradient(120% 80% at 90% 0%,#a7f3c9 0%,#2fc9a7 30%,#1d8fa8 60%,#1d2f6e 100%)", "#14917f", "🎯 ODKRYCIE"),
}


def _logo() -> str:
    svg = (ROOT / "web" / "logo.svg").read_bytes()
    return "data:image/svg+xml;base64," + base64.b64encode(svg).decode()


def _cta(cfg: dict, ch: str, accent: str = "") -> str:
    """Dół karty: strona (działa bez Telegrama), pod nią kanał."""
    e = html.escape
    if site(cfg):
        return f'Bilety i aktualne ceny: <b>{e(site(cfg))}</b><br>alerty na Telegramie: t.me/{e(ch)}'
    return f'Linki do biletów na Telegramie:<br><b>t.me/{e(ch)}</b> · link w bio'


def card_html(cfg: dict, p: dict) -> str:
    bg, accent, badge = THEMES[p["kind"]]
    if p.get("error"):
        badge = "⚡ BŁĄD CENOWY"
    if p.get("badge"):  # karuzela: „🏆 #1 z 5”
        badge = p["badge"]
    e = html.escape
    city = p["city"]
    size = 176 if len(city) <= 8 else 150 if len(city) <= 11 else 124 if len(city) <= 14 else 100
    price = _price(p["price"])
    psize = 230 if len(price) <= 3 else 200 if len(price) <= 5 else 170
    rows = len(p["pills"]) + bool(p.get("warn")) + (city.count(" ") > 0 and size <= 124)
    dense = rows >= 4
    ch = cfg.get("channel", {}).get("username", "kapitanokazja")
    sticker = ""
    if p.get("usual"):
        pct = round((1 - p["price"] / p["usual"]) * 100)
        sticker = (f'<div class="sticker"><b>-{pct}%</b><span>zwykle<br><s>{_price(p["usual"])} zł</s></span></div>')
    pills = "".join(f'<div class="pill"><i>{ic}</i>{e(t)}</div>' for ic, t in p["pills"])
    warn = f'<div class="pill warn"><i>⚠️</i>{e(p["warn"])}</div>' if p.get("warn") else ""
    sub = e(p["from"]) + (f' <span class="dot">•</span> {e(p["stops"])}' if p.get("stops") else "")
    return f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><style>
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:{W}px;height:{H}px}}
body{{font-family:"Inter",sans-serif;color:#fff;overflow:hidden;background:{bg}}}
i{{font-style:normal;font-family:"Noto Color Emoji"}}
.path{{position:absolute;inset:0}}
.wrap{{position:relative;height:100%;padding:64px 76px 0;display:flex;flex-direction:column}}
.top{{display:flex;align-items:center;gap:20px}}
.top img{{width:104px;height:104px;border-radius:50%;border:5px solid #fff;box-shadow:0 6px 18px rgba(0,0,0,.2)}}
.brand{{font-weight:900;font-size:36px;line-height:1.05;letter-spacing:-.5px}}
.brand small{{display:block;font-weight:600;font-size:25px;opacity:.9;letter-spacing:0;margin-top:4px}}
.badge{{margin-left:auto;background:#fff;color:{accent};font-weight:900;font-size:32px;padding:14px 26px;border-radius:999px;
 box-shadow:0 6px 18px rgba(0,0,0,.15);white-space:nowrap}}
.badge i{{font-size:30px}}
.dest{{margin-top:{26 if dense else 50}px}}
.flag{{font-size:72px;line-height:1}}
.city{{font-family:"Inter Display","Inter";font-weight:900;font-size:{size}px;line-height:.95;letter-spacing:-.03em;margin-top:12px;
 text-shadow:0 6px 24px rgba(0,0,0,.18)}}
.from{{font-size:44px;font-weight:700;margin-top:16px;opacity:.97}}
.from .dot{{opacity:.6;margin:0 6px}}
.pricebox{{display:flex;align-items:center;gap:20px;margin-top:{28 if dense else 42}px}}
.price{{font-family:"Inter Display","Inter";font-weight:900;font-size:{psize}px;line-height:.82;letter-spacing:-.045em;
 text-shadow:0 10px 34px rgba(0,0,0,.2);white-space:nowrap}}
.price .sp{{display:inline-block;width:.2em}}
.price small{{font-size:{psize // 2}px;letter-spacing:-.02em;margin-left:12px}}
.rt{{font-size:40px;font-weight:800;margin-top:18px;opacity:.97}}
.sticker{{flex:none;margin-left:auto;width:190px;height:190px;border-radius:50%;background:#ffe14d;color:#1d1b3a;
 transform:rotate(10deg);display:flex;flex-direction:column;align-items:center;justify-content:center;
 box-shadow:0 10px 26px rgba(0,0,0,.25);border:6px solid #fff}}
.sticker b{{font-family:"Inter Display","Inter";font-weight:900;font-size:54px;letter-spacing:-.04em;line-height:1}}
.sticker span{{font-size:23px;font-weight:700;text-align:center;line-height:1.15;margin-top:4px}}
.pills{{display:flex;flex-direction:column;align-items:flex-start;gap:{12 if dense else 16}px;margin-top:{28 if dense else 40}px;margin-bottom:32px}}
.pill{{background:rgba(255,255,255,.17);border:2px solid rgba(255,255,255,.33);border-radius:999px;
 padding:{12 if dense else 14}px 28px {12 if dense else 14}px 22px;font-size:{31 if dense else 34}px;font-weight:650;display:flex;align-items:center;gap:14px;backdrop-filter:blur(4px)}}
.pill i{{font-size:32px}}
.pill.warn{{background:rgba(255,225,77,.22);border-color:rgba(255,225,77,.6)}}
.cta{{margin-top:auto;margin-bottom:{48 if dense else 58}px;background:#fff;color:#1d1b3a;border-radius:30px;padding:26px 34px;
 display:flex;align-items:center;gap:22px;box-shadow:0 10px 30px rgba(0,0,0,.18)}}
.cta i{{font-size:50px}}
.cta div{{font-size:31px;font-weight:650;line-height:1.25}}
.cta b{{font-weight:900;color:{accent}}}
</style></head><body>
<svg class="path" viewBox="0 0 {W} {H}"><path d="M-40 1010 C 260 900, 420 560, 760 470 S 1080 330, 1160 180" fill="none"
 stroke="rgba(255,255,255,.2)" stroke-width="7" stroke-dasharray="2 26" stroke-linecap="round"/></svg>
<div class="wrap">
 <div class="top"><img src="{_logo()}"><div class="brand">Kapitan Okazja<small>tanie loty z Polski</small></div>
  <div class="badge">{badge.replace(badge.split()[0], f"<i>{badge.split()[0]}</i>", 1)}</div></div>
 <div class="dest"><div class="flag"><i>{flag(p["country"])}</i></div>
  <div class="city">{e(city)}</div><div class="from">{sub}</div></div>
 <div class="pricebox"><div><div class="price">{price.replace(" ", '<span class="sp"></span>')}<small>zł</small></div><div class="rt">w obie strony</div></div>{sticker}</div>
 <div class="pills">{pills}{warn}</div>
 <div class="cta"><i>👉</i><div>{_cta(cfg, ch, accent)}</div></div>
</div></body></html>"""


# --- rysowanie (krok workflow z przeglądarką) ------------------------------------------------

def pending(db: Database) -> int:
    _table(db)
    return db.conn.execute("SELECT COUNT(*) FROM social WHERE status = 'new'").fetchone()[0]


def render_pending(cfg: dict, db: Database, out: Path) -> int:
    """Rysuje karty z kolejki do out/<id>.jpg (Playwright + Chromium; czcionki Inter i Noto Color Emoji)."""
    from playwright.sync_api import sync_playwright  # tylko tu - zwykły przebieg nie potrzebuje przeglądarki
    _table(db)
    rows = db.conn.execute("SELECT id, payload FROM social WHERE status = 'new' ORDER BY ts").fetchall()
    if not rows:
        return 0
    out.mkdir(parents=True, exist_ok=True)
    done = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        for pid, payload in rows:
            try:
                page.set_content(card_html(cfg, json.loads(payload)), wait_until="load")
                page.wait_for_timeout(300)
                page.screenshot(path=str(out / f"{pid}.jpg"), type="jpeg", quality=90)
            except Exception as exc:  # noqa: BLE001 - jedna zła karta nie blokuje reszty
                log.warning("Karta %s: %s", pid, exc)
                db.conn.execute("UPDATE social SET status = 'failed', info = ? WHERE id = ?", (str(exc)[:300], pid))
                continue
            db.conn.execute("UPDATE social SET status = 'rendered', image = ? WHERE id = ?", (f"{pid}.jpg", pid))
            done += 1
        browser.close()
    db.conn.commit()
    return done


# --- publikacja (zwykły przebieg) -------------------------------------------------------------

class InstagramError(Exception):
    pass


def _call(method: str, path: str, token: str, **params) -> dict:
    """Graph API. Token w nagłówku - nie trafia do adresu ani do logów."""
    try:
        r = requests.request(method, f"{API}/{path}", headers={"Authorization": f"Bearer {token}"},
                             **({"data": params} if method == "POST" else {"params": params}), timeout=60)
    except requests.RequestException as exc:
        raise InstagramError(f"brak połączenia ({type(exc).__name__})") from None
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code != 200 or "error" in body:
        err = body.get("error", {})
        raise InstagramError(f"HTTP {r.status_code}: {err.get('message') or r.text[:200]}"
                             + (f" (kod {err.get('code')}/{err.get('error_subcode')})" if err else ""))
    return body


def account_id(cfg: dict, db: Database, token: str) -> str:
    acc = str(cfg.get("instagram", {}).get("account_id") or db.get("ig_account_id") or "")
    if not acc:
        data = _call("GET", "me/assigned_instagram_accounts", token, fields="id,username").get("data") or []
        if not data:
            raise InstagramError("token nie ma przypisanego konta Instagram")
        acc = str(data[0]["id"])
        db.set("ig_account_id", acc)
    return acc


def publish_one(cfg: dict, token: str, acc: str, image_url: str, text: str, wait: float = 3) -> str:
    """Kontener z obrazkiem → (gdy gotowy) publikacja. Zwraca id posta."""
    cid = _call("POST", f"{acc}/media", token, image_url=image_url, caption=text)["id"]
    for _ in range(10):
        status = _call("GET", cid, token, fields="status_code").get("status_code")
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            raise InstagramError(f"Instagram nie przyjął obrazka ({status})")
        time.sleep(wait)
    return _call("POST", f"{acc}/media_publish", token, creation_id=cid)["id"]


def image_ready(url: str) -> bool:
    try:
        r = requests.head(url, timeout=20, allow_redirects=True)
        return r.status_code == 200 and r.headers.get("content-type", "").startswith("image/")
    except requests.RequestException:
        return False


def publish(cfg: dict, db: Database, token: str, now: datetime, ready=image_ready, post=publish_one) -> int:
    """Publikuje najlepsze narysowane karty (🔥 > 🎯 > 👀, najświeższe), z limitem dziennym. Zwraca liczbę postów."""
    ic = cfg.get("instagram", {})
    _table(db)
    limit = now - timedelta(hours=ic.get("max_age_hours", 12))
    db.conn.execute("UPDATE social SET status = 'expired' WHERE status IN ('new', 'rendered') AND ts < ?",
                    (limit.isoformat(timespec="seconds"),))
    db.conn.commit()
    if not ic.get("publish") or not token:
        return 0
    start, end = ic.get("hours", [8, 22])
    if not (start <= now.hour < end):
        return 0
    day_key = f"ig_posts:{now.date().isoformat()}"
    done = int(db.get(day_key) or 0)
    rows = db.conn.execute("SELECT id, kind, payload, image, tries FROM social WHERE status = 'rendered'").fetchall()
    rows.sort(key=lambda r: (KIND_ORDER.get(r[1], 9), -int(r[0][:12])))
    base = ic.get("image_base", "").rstrip("/") + "/"
    sent = 0
    acc = None
    for pid, kind, payload, image, tries in rows:
        if done + sent >= ic.get("max_per_day", 5) or sent >= ic.get("max_per_run", 1):
            break
        url = base + image
        if not ready(url):
            log.info("Instagram: %s jeszcze nie ma na stronie", image)
            continue
        try:
            acc = acc or account_id(cfg, db, token)
            media = post(cfg, token, acc, url, caption(cfg, json.loads(payload)))
        except InstagramError as exc:
            log.warning("Instagram: %s - %s", pid, exc)
            db.conn.execute("UPDATE social SET tries = tries + 1, info = ?, status = CASE WHEN tries + 1 >= 3 "
                            "THEN 'failed' ELSE status END WHERE id = ?", (str(exc)[:300], pid))
            db.conn.commit()
            break  # błąd konta/tokenu dotyczy wszystkich kart - spróbujemy w następnym przebiegu
        db.conn.execute("UPDATE social SET status = 'posted', media_id = ?, info = ? WHERE id = ?",
                        (media, now.isoformat(timespec="seconds"), pid))
        db.conn.commit()
        sent += 1
        log.info("Instagram: opublikowano %s", pid)
    if sent:
        db.set(day_key, str(done + sent))
    return sent


def prune(db: Database, out: Path, now: datetime, keep_days: int = 7) -> None:
    _table(db)
    cutoff = (now - timedelta(days=keep_days)).isoformat(timespec="seconds")
    old = db.conn.execute("SELECT image FROM social WHERE ts < ? AND image IS NOT NULL", (cutoff,)).fetchall()
    for (image,) in old:
        (out / image).unlink(missing_ok=True)
    db.conn.execute("DELETE FROM social WHERE ts < ?", (cutoff,))
    db.conn.commit()


STATUS_PL = {"new": "czeka na kartę", "rendered": "gotowa, czeka na publikację", "posted": "✅ opublikowana",
             "expired": "przeterminowana (nieopublikowana)", "failed": "❌ błąd"}


def write_index(cfg: dict, db: Database, out: Path, now: datetime) -> None:
    """bejkerlata.pl/ig/ - podgląd kart i opisów (co poszło, co czeka)."""
    _table(db)
    rows = db.conn.execute("SELECT id, ts, payload, status, image, info, th_status FROM social "
                           "ORDER BY ts DESC LIMIT 30").fetchall()
    out.mkdir(parents=True, exist_ok=True)
    pub = "włączona" if cfg.get("instagram", {}).get("publish") else "WYŁĄCZONA (tylko podgląd)"
    from . import carousel, reels  # tu, nie na górze: oba importują social
    reels_html = reels.index_html(db) + carousel.index_html(db)
    items = []
    for pid, ts, payload, status, image, info, th in rows:
        img = f'<img src="{html.escape(image)}" loading="lazy">' if image else '<div class="ph">karta w drodze…</div>'
        extra = f"<br><small>{html.escape(info or '')}</small>" if status == "failed" else ""
        items.append(f'<div class="it">{img}<p>Instagram: <b>{html.escape(STATUS_PL.get(status, status))}</b> · '
                     f'Threads: <b>{"✅" if th == "posted" else "❌" if th == "failed" else "-"}</b> · '
                     f'{html.escape(ts[:16].replace("T", " "))}{extra}</p>'
                     f'<pre>{html.escape(caption(cfg, json.loads(payload)))}</pre></div>')
    (out / "index.html").write_text(f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Kapitan Okazja - karty i reelsy</title><style>
body{{font-family:system-ui,sans-serif;margin:0;padding:16px;background:#f4f2ef;color:#222}}
.g{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:18px}}
.it{{background:#fff;border-radius:14px;padding:10px;box-shadow:0 2px 8px rgba(0,0,0,.08)}}
video{{width:100%;aspect-ratio:9/16;border-radius:8px;background:#222}}
img,.ph{{width:100%;aspect-ratio:4/5;border-radius:8px;object-fit:cover;background:#ddd;display:flex;align-items:center;justify-content:center}}
pre{{white-space:pre-wrap;font:13px/1.4 system-ui,sans-serif;background:#f7f7f7;padding:8px;border-radius:8px}}
</style></head><body><h1>📸 Karty na Instagram</h1>
<p>Publikacja: <b>{pub}</b> · stan z {now:%d.%m %H:%M}</p>
{reels_html}<div class="g">{"".join(items) or "<p>Jeszcze nic - karty powstają, gdy okazja trafia na kanał.</p>"}</div></body></html>""")


def candidates(cfg: dict, db: Database, now: datetime, hours: int = 24):
    """Karty (payload) z okazji, które poszły na kanał w ostatnich `hours` h (🔥 przed 👀), wg aktualnej ceny."""
    from .app import typical_price  # tu, nie na górze: app importuje social
    from .deals import find_deal
    since = (now - timedelta(hours=hours)).isoformat(timespec="seconds")
    rows = db.conn.execute("SELECT key, level FROM alerts WHERE ts >= ? AND key NOT LIKE 'discover|%' "
                           "ORDER BY CASE level WHEN 'steal' THEN 0 ELSE 1 END, ts DESC", (since,)).fetchall()
    hist = cfg["history"]
    for key, _ in rows:
        cabin, dest = key.split("|", 1)
        gkey = next((g for g, grp in cfg["groups"].items() if dest in grp["destinations"]), None)
        offers = db.latest_offers(dest, cabin)
        if not gkey or not offers:
            continue
        deal = find_deal(cfg, gkey, dest, cabin, offers,
                         db.baseline(dest, cabin, now.date(), hist["window_days"], hist["min_days"]),
                         typical_price(cfg, db, dest, cabin, now.date()))
        if deal is not None and not is_self_transfer(cfg, deal.offer):
            yield deal_payload(cfg, deal)


def seed(cfg: dict, db: Database, now: datetime) -> str | None:
    """Karta z najświeższej okazji z kanału. Zwraca miasto albo None. Do pierwszego posta i testów (ig-seed)."""
    for p in candidates(cfg, db, now):
        enqueue(cfg, db, p, now)
        return p["city"]
    return None


def backfill_urls(cfg: dict, db: Database, now: datetime) -> int:
    """Karty sprzed zapisywania linku (do Threads) - dopisz link, jeśli ta sama oferta nadal jest w bazie."""
    _table(db)
    rows = [(pid, json.loads(pl)) for pid, pl in db.conn.execute("SELECT id, payload FROM social")]
    missing = [(pid, p) for pid, p in rows if not p.get("url")]
    if not missing:
        return 0
    fixed = 0
    for c in candidates(cfg, db, now):
        for pid, p in missing:
            if (p["city"], p["price"], p["depart"], p["ret"]) == (c["city"], c["price"], c["depart"], c["ret"]):
                p["url"] = c["url"]
                db.conn.execute("UPDATE social SET payload = ? WHERE id = ?", (json.dumps(p, ensure_ascii=False), pid))
                fixed += 1
    db.conn.commit()
    return fixed
