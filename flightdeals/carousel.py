"""Karuzele na Instagram i Threads: zestawienia do przesyłania znajomym („Wyślij temu, z kim lecisz”).

Instagram najmocniej nagradza posty wysyłane w wiadomościach, a karuzele mają najwięcej interakcji. Trzy razy
w tygodniu (dzień → rodzaj w [carousel] days):
  cheap  - „Gdzie polecisz za mniej niż 300 zł?” (Europa, najtańsze aktualne ceny z Polski)
  far    - „5 najtańszych dalekich lotów z Polski” (Azja, Dubaj, Ameryka, egzotyka)
  city   - „Top 5 lotów z <miasto>” (co tydzień inne lotnisko)
Slajdy: okładka z listą → 5 kart (ten sam wygląd co zwykłe karty) → slajd końcowy. Rano kolejka, krok workflow
rysuje slajdy, wieczorem (najlepsza pora) publikacja na Instagramie i Threads. Tylko świeże ceny (do 72 h).
"""
from __future__ import annotations

import html
import json
import logging
import re
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from . import social
from .db import Database
from .deals import effective_price, find_deal, is_self_transfer, typical_price
from .models import Deal
from .notify import STALE_HOURS, is_stale, name_from
from .public import flag

log = logging.getLogger(__name__)

W, H = social.W, social.H
SCHEMA = """CREATE TABLE IF NOT EXISTS carousels (
    id TEXT PRIMARY KEY, ts TEXT, kind TEXT, payload TEXT, status TEXT, images TEXT, tries INTEGER DEFAULT 0,
    media_id TEXT, info TEXT, th_status TEXT, th_media TEXT, th_info TEXT, tg_status TEXT)"""
DAYS = {"1": "cheap", "3": "far", "5": "city"}  # wtorek, czwartek, sobota
CITY_ORDER = ["WAW", "KRK", "KTW", "GDN", "WRO", "POZ"]


def _table(db: Database) -> None:
    db.conn.execute(SCHEMA)
    if "tg_status" not in {r[1] for r in db.conn.execute("PRAGMA table_info(carousels)")}:
        db.conn.execute("ALTER TABLE carousels ADD COLUMN tg_status TEXT")


# --- wybór -----------------------------------------------------------------------------------------
def _best(cfg: dict, db: Database, gkey: str, dest: str, now: datetime, origins: set | None = None,
          strict: bool = False) -> Deal | None:
    """Najtańsza świeża oferta do kierunku (opcjonalnie tylko z tych lotnisk), jako Deal z oceną."""
    stale = cfg.get("freshness", {}).get("stale_hours", STALE_HOURS)
    offers = [o for o in db.latest_offers(dest, "economy")
              if not is_stale(o, now, stale) and not is_self_transfer(cfg, o) and (not origins or o.origin in origins)]
    if not offers:
        return None
    hist = cfg["history"]
    baseline = db.baseline(dest, "economy", now.date(), hist["window_days"], hist["min_days"])
    typical = typical_price(cfg, db, dest, "economy", now.date())
    deal = find_deal(cfg, gkey, dest, "economy", offers, baseline, typical)
    if deal is not None or strict:  # strict: tylko prawdziwa okazja (🔥/👀 wg progów)
        return deal
    o = min(offers, key=lambda x: (effective_price(cfg, x), x.depart))
    return Deal(level="good", offer=o, effective_price=effective_price(cfg, o), baseline=baseline, reason="",
                typical=typical)


def pick(cfg: dict, db: Database, kind: str, now: datetime) -> dict | None:
    """Zestawienie (tytuł, podtytuł, 5 pozycji) albo None, gdy za mało ofert."""
    cc = cfg.get("carousel", {})
    n = cc.get("items", 5)
    groups = cfg["groups"]
    origins = None
    if kind == "cheap":
        limit = cc.get("cheap_max", 300)
        pool = [("europe", d) for d in groups.get("europe", {}).get("destinations", [])]
        title, sub = f"Gdzie polecisz za mniej niż {limit} zł?", "Najtańsze loty z Polski w obie strony, ceny z tego tygodnia"
    elif kind == "far":
        pool = [(g, d) for g in ("asia", "world") for d in groups.get(g, {}).get("destinations", [])]
        title, sub = f"{n} najtańszych dalekich lotów z Polski", "Bilety w obie strony, ceny z tego tygodnia"
    elif kind == "city":
        order = [c for c in cc.get("cities", CITY_ORDER) if c in cfg["origins"]["main"] + cfg["origins"].get("secondary", [])]
        if not order:
            return None
        city = order[now.isocalendar()[1] % len(order)]
        origins = {city}
        pool = [(g, d) for g, grp in groups.items() for d in grp.get("destinations", [])
                if "economy" in grp.get("cabins", ["economy"]) and city in grp.get("origins", [city])]
        frm = name_from(cfg, city)
        title, sub = f"Top {n} lotów z {frm}", "Najlepsze ceny w tym tygodniu, bilety w obie strony"
    else:
        return None
    deals = [d for g, dest in pool if (d := _best(cfg, db, g, dest, now, origins)) is not None]
    if kind == "cheap":
        deals = sorted([d for d in deals if d.offer.price <= cc.get("cheap_max", 300)], key=lambda d: d.offer.price)
    elif kind == "far":
        deals.sort(key=lambda d: d.offer.price)
    else:  # z miasta: najpierw największa obniżka względem zwykłej ceny, potem cena
        deals.sort(key=lambda d: (d.offer.price / (d.typical or d.baseline or d.offer.price * 1.0), d.offer.price))
    picked, per_country = [], {}
    for d in deals:  # różnorodnie: najwyżej 2 kierunki z jednego kraju
        cc_ = social.COUNTRY.get(d.offer.destination, d.offer.destination)
        if per_country.get(cc_, 0) < 2:
            picked.append(d)
            per_country[cc_] = per_country.get(cc_, 0) + 1
    deals = sorted(picked[:n], key=lambda d: d.offer.price)
    if kind == "cheap" and deals:  # okrągły próg tuż nad najdroższą pozycją: „mniej niż 200 zł” brzmi mocniej
        top = max(d.offer.price for d in deals)
        limit = next((x for x in (100, 150, 200, 250) if top < x), cc.get("cheap_max", 300))
        title = f"Gdzie polecisz za mniej niż {limit} zł?"
    if len(deals) < cc.get("min_items", 4):
        return None
    items = []
    for i, d in enumerate(deals, 1):
        p = social.deal_payload(cfg, d)
        p["badge"] = f"🏆 #{i} z {len(deals)}"
        items.append(p)
    return {"kind": kind, "title": title, "sub": sub, "items": items, "date": now.date().isoformat(),
            "city": sorted(origins)[0] if origins else ""}


def enqueue(cfg: dict, db: Database, now: datetime) -> str | None:
    """Rano w dniu karuzeli: zestawienie do kolejki (raz dziennie). Zwraca id albo None."""
    cc = cfg.get("carousel", {})
    if not cc.get("enabled") or not cfg.get("instagram", {}).get("enabled"):
        return None
    kind = cc.get("days", DAYS).get(str(now.weekday()))
    if not kind or now.hour < cc.get("prepare_hour", 9):
        return None
    _table(db)
    day = now.date().isoformat()
    if db.get("carousel_day") == day:
        return None
    db.set("carousel_day", day)
    c = pick(cfg, db, kind, now)
    if c is None:
        log.info("Karuzela %s: za mało świeżych ofert - pomijam", kind)
        return None
    cid = f"{now:%Y%m%d}-car-{kind}"
    db.conn.execute("INSERT OR IGNORE INTO carousels (id, ts, kind, payload, status) VALUES (?, ?, ?, ?, 'new')",
                    (cid, now.isoformat(timespec="seconds"), kind, json.dumps(c, ensure_ascii=False)))
    db.conn.commit()
    return cid


# --- slajdy ------------------------------------------------------------------------------------------
BG = "radial-gradient(120% 80% at 90% 0%,#ffd37a 0%,#ff8a5b 28%,#d9487f 55%,#3d2a8f 100%)"
BASE_CSS = f"""*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:{W}px;height:{H}px}}
body{{font-family:"Inter",sans-serif;color:#fff;overflow:hidden;background:{BG}}}
i{{font-style:normal;font-family:"Noto Color Emoji"}}
.wrap{{position:relative;height:100%;padding:64px 76px 56px;display:flex;flex-direction:column}}
.top{{display:flex;align-items:center;gap:20px}}
.top img{{width:104px;height:104px;border-radius:50%;border:5px solid #fff;box-shadow:0 6px 18px rgba(0,0,0,.2)}}
.brand{{font-weight:900;font-size:36px;line-height:1.05}}
.brand small{{display:block;font-weight:600;font-size:25px;opacity:.9;margin-top:4px}}"""


def _nbsp(text: str) -> str:
    """Jednoliterowe „z”, „w”, „i” nie zostają na końcu linii (polska typografia)."""
    return re.sub(r"(?<!\S)([aiouwzAIOUWZ]) ", "\\1&nbsp;", text)


def cover_html(cfg: dict, c: dict) -> str:
    e = html.escape
    rows = "".join(
        f'<div class="row"><span class="n">{i}</span><i>{flag(p["country"])}</i><b>{e(p["city"])}</b>'
        f'<span class="pr">{social._price(p["price"])} zł</span></div>' for i, p in enumerate(c["items"], 1))
    size = 92 if len(c["title"]) <= 34 else 80 if len(c["title"]) <= 44 else 70
    return f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><style>{BASE_CSS}
h1{{font-family:"Inter Display","Inter";font-weight:900;font-size:{size}px;line-height:1;letter-spacing:-.03em;margin-top:70px;
 text-shadow:0 6px 24px rgba(0,0,0,.18)}}
.sub{{font-size:36px;font-weight:650;margin-top:22px;opacity:.95}}
.list{{margin-top:56px;background:rgba(255,255,255,.16);border:2px solid rgba(255,255,255,.35);border-radius:34px;padding:18px 34px}}
.row{{display:flex;align-items:center;gap:22px;font-size:52px;padding:24px 0;border-bottom:2px solid rgba(255,255,255,.2)}}
.row:last-child{{border-bottom:0}}
.row .n{{width:64px;height:64px;border-radius:50%;background:#fff;color:#d9487f;font-weight:900;font-size:36px;
 display:flex;align-items:center;justify-content:center;flex:none}}
.row i{{font-size:50px}}
.row b{{font-weight:800;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.row .pr{{margin-left:auto;font-weight:900;white-space:nowrap}}
.swipe{{margin-top:auto;align-self:flex-end;background:#fff;color:#1d1b3a;font-weight:900;font-size:38px;
 padding:20px 34px;border-radius:999px;box-shadow:0 10px 30px rgba(0,0,0,.18)}}
</style></head><body><div class="wrap">
<div class="top"><img src="{social._logo()}"><div class="brand">Kapitan Okazja<small>tanie loty z Polski</small></div></div>
<h1>{_nbsp(e(c["title"]))}</h1><div class="sub">{_nbsp(e(c["sub"]))}</div>
<div class="list">{rows}</div>
<div class="swipe">Przesuń <i>👉</i></div>
</div></body></html>"""


def end_html(cfg: dict) -> str:
    ch = html.escape(cfg.get("channel", {}).get("username", "kapitanokazja"))
    bot = cfg.get("personal", {}).get("bot", "")
    bot_row = (f'<div class="box"><i>🎯</i><div>Alerty tylko z Twojego lotniska<br><b>t.me/{html.escape(bot)}</b></div></div>'
               if bot else "")
    return f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><style>{BASE_CSS}
h1{{font-family:"Inter Display","Inter";font-weight:900;font-size:110px;line-height:1;letter-spacing:-.03em}}
.mid{{flex:1;display:flex;flex-direction:column;justify-content:center;padding-bottom:40px}}
.lead{{font-size:42px;font-weight:650;margin-top:26px;line-height:1.25}}
.box{{margin-top:34px;background:#fff;color:#1d1b3a;border-radius:30px;padding:28px 34px;display:flex;align-items:center;gap:24px;
 box-shadow:0 10px 30px rgba(0,0,0,.18)}}
.box i{{font-size:56px}}
.box div{{font-size:36px;font-weight:650;line-height:1.3}}
.box b{{font-weight:900;color:#d9487f}}
</style></head><body><div class="wrap">
<div class="top"><img src="{social._logo()}"><div class="brand">Kapitan Okazja<small>tanie loty z Polski</small></div></div>
<div class="mid"><h1>Lecicie razem? <i>✈️</i></h1>
<div class="lead">Wyślij to osobie, z którą chcesz polecieć, i zapisz na później.</div>
<div class="box"><i>👉</i><div>{social._cta(cfg, ch)}</div></div>
{bot_row}
<div class="box"><i>🔔</i><div>Obserwuj, żeby nie przegapić<br><b>nowe okazje codziennie</b></div></div></div>
</div></body></html>"""


def slides_html(cfg: dict, c: dict) -> list[str]:
    return [cover_html(cfg, c), *[social.card_html(cfg, p) for p in c["items"]], end_html(cfg)]


def pending(db: Database) -> int:
    _table(db)
    return db.conn.execute("SELECT COUNT(*) FROM carousels WHERE status = 'new'").fetchone()[0]


def render_pending(cfg: dict, db: Database, out: Path) -> int:
    from playwright.sync_api import sync_playwright  # tylko w kroku workflow z przeglądarką
    _table(db)
    rows = db.conn.execute("SELECT id, payload FROM carousels WHERE status = 'new'").fetchall()
    if not rows:
        return 0
    out.mkdir(parents=True, exist_ok=True)
    done = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        for cid, payload in rows:
            names = []
            try:
                for i, doc in enumerate(slides_html(cfg, json.loads(payload)), 1):
                    page.set_content(doc, wait_until="load")
                    page.wait_for_timeout(250)
                    name = f"{cid}-{i}.jpg"
                    page.screenshot(path=str(out / name), type="jpeg", quality=90)
                    names.append(name)
            except Exception as exc:  # noqa: BLE001
                log.warning("Karuzela %s: %s", cid, exc)
                db.conn.execute("UPDATE carousels SET status = 'failed', info = ? WHERE id = ?", (str(exc)[:300], cid))
                continue
            db.conn.execute("UPDATE carousels SET status = 'rendered', images = ? WHERE id = ?", (json.dumps(names), cid))
            done += 1
        browser.close()
    db.conn.commit()
    return done


# --- teksty -----------------------------------------------------------------------------------------
def _line(i: int, p: dict, with_from: bool = True) -> str:
    d1, d2 = datetime.fromisoformat(p["depart"]), datetime.fromisoformat(p["ret"])
    where = f"{p['from']}, " if with_from else ""
    return f"{i}. {flag(p['country'])} {p['city']} {social._price(p['price'])} zł ({where}{d1:%d.%m}-{d2:%d.%m})"


def caption(cfg: dict, c: dict) -> str:
    ch = cfg.get("channel", {}).get("username", "")
    lines = [f"✈️ {c['title']}", "", *[_line(i, p, not c.get("city")) for i, p in enumerate(c["items"], 1)], "",
             "Ceny w obie strony za 1 osobę. Takie ceny potrafią zniknąć w kilka godzin.",
             (f"👉 Bilety i aktualne ceny: {social.site(cfg)} (link w bio)" if social.site(cfg) else
              "👉 Linki do biletów: kanał na Telegramie" + (f" t.me/{ch}" if ch else "") + " (link w bio)"),
             *([f"🔔 Alerty na bieżąco na Telegramie: t.me/{ch}"] if social.site(cfg) and ch else []),
             "📤 Wyślij temu, z kim chcesz polecieć", ""]
    tags = {"far": "dalekiepodróże"}
    lines.append(" ".join(f"#{t}" for t in dict.fromkeys([tags.get(c["kind"], "tanieloty"), "tanielatanie", "podróże",
                                                           "wakacje", "loty"])))
    return "\n".join(lines)


def tiktok_text(cfg: dict, c: dict) -> str:
    """Opis do pokazu zdjęć na TikToku (tryb zdjęć)."""
    ch = cfg.get("channel", {}).get("username", "")
    items = [_line(i, p, not c.get("city")) for i, p in enumerate(c["items"], 1)]
    tags = ["tanieloty", "podróże", "wakacje", "dalekiepodróże" if c["kind"] == "far" else "tanielatanie", "fyp"]
    return "\n".join([f"✈️ {c['title']}", *items, "",
                      "Zapisz i wyślij temu, z kim lecisz 📤" +
                      (f" Bilety i ceny: {social.site(cfg)}" if social.site(cfg) else "") +
                      (f" Alerty: t.me/{ch}" if ch else ""),
                      " ".join(f"#{t}" for t in tags)])


def tiktok_title(cfg: dict, c: dict) -> str:
    """Krótki, chwytliwy tytuł (pole „Dodaj chwytliwy tytuł” w trybie zdjęć TikToka)."""
    first = c["items"][0]
    price = social._price(first["price"])
    if c["kind"] == "far":
        return f"{first['city']} za {price} zł? Najtańsze dalekie loty z Polski 👇"
    if c["kind"] == "city" and c.get("city"):
        from .seo import DEST_GEN, to_dest
        known = first.get("dest") and (first["city"] in DEST_GEN or to_dest(cfg, first["dest"]) != f"do {first['dest']}")
        frm, n = name_from(cfg, c["city"]), len(c["items"])
        if not known:  # nazwa spoza słownika odmian: bez ryzyka „do Gdzieś”
            return f"Top {n} lotów z {frm}, od {price} zł w obie strony 👇"
        return f"Z {frm} {to_dest(cfg, first['dest'])} za {price} zł? Top {n} lotów 👇"
    return f"{c['title']} 👇"


def send_tiktok(cfg: dict, tg, urls: list[str], c: dict) -> None:
    """Slajdy jako album na prywatny Telegram + gotowy opis: na TikToku wrzucasz je w trybie zdjęć."""
    media = [{"type": "photo", "media": u} for u in urls[:10]]
    media[0]["caption"] = ("📸 Na TikToka jako zdjęcia (Dodaj → Zdjęcia, zaznacz po kolei). "
                           "Tytuł i opis w kolejnych wiadomościach.")
    tg._api("sendMediaGroup", chat_id=tg.chat_id, media=media)
    tg._api("sendMessage", chat_id=tg.chat_id, text=tiktok_title(cfg, c))
    tg._api("sendMessage", chat_id=tg.chat_id, text=tiktok_text(cfg, c), disable_web_page_preview=True)


def threads_text(cfg: dict, c: dict) -> str:
    from .threads import LIMIT, length
    ch = cfg.get("channel", {}).get("username", "")
    items = [_line(i, p, not c.get("city")) for i, p in enumerate(c["items"], 1)]
    foot = [f"Linki do biletów: t.me/{ch}"] if ch else []
    while items:
        out = "\n".join([f"✈️ {c['title']}", *items, "", *foot])
        if length(out) <= LIMIT:
            return out
        items.pop()
    return "\n".join([f"✈️ {c['title']}", *foot])


# --- publikacja ---------------------------------------------------------------------------------------
def ig_carousel(token: str, acc: str, urls: list[str], text: str, wait: float = 3) -> str:
    kids = [social._call("POST", f"{acc}/media", token, image_url=u, is_carousel_item="true")["id"] for u in urls]
    cid = social._call("POST", f"{acc}/media", token, media_type="CAROUSEL", children=",".join(kids), caption=text)["id"]
    for _ in range(20):
        st = social._call("GET", cid, token, fields="status_code").get("status_code")
        if st == "FINISHED":
            break
        if st in ("ERROR", "EXPIRED"):
            raise social.InstagramError(f"Instagram nie przyjął karuzeli ({st})")
        time.sleep(wait)
    return social._call("POST", f"{acc}/media_publish", token, creation_id=cid)["id"]


def th_carousel(token: str, uid: str, urls: list[str], text: str, wait: float = 5) -> str:
    from .threads import ThreadsError, _req
    kids = [_req("POST", f"v1.0/{uid}/threads", token, media_type="IMAGE", image_url=u, is_carousel_item="true")["id"]
            for u in urls]
    time.sleep(wait)
    cid = _req("POST", f"v1.0/{uid}/threads", token, media_type="CAROUSEL", children=",".join(kids), text=text,
               topic_tag="tanieloty")["id"]
    for _ in range(12):
        time.sleep(wait)
        st = _req("GET", f"v1.0/{cid}", token, fields="status,error_message")
        if st.get("status") == "FINISHED":
            break
        if st.get("status") in ("ERROR", "EXPIRED"):
            raise ThreadsError(f"Threads nie przyjął karuzeli ({st.get('status')}: {st.get('error_message', '')})")
    return _req("POST", f"v1.0/{uid}/threads_publish", token, creation_id=cid)["id"]


def publish(cfg: dict, db: Database, env: dict, now: datetime, ready=social.image_ready, ig=ig_carousel,
            th=th_carousel, th_token=None, tg=None) -> dict:
    """Gotowe karuzele z dziś: od razu na prywatny Telegram (do TikToka), wieczorem Instagram, potem Threads."""
    cc = cfg.get("carousel", {})
    done = {"ig": 0, "threads": 0, "tiktok": 0}
    if not cc.get("enabled"):
        return done
    _table(db)
    day = now.date().isoformat()
    db.conn.execute("UPDATE carousels SET status = 'expired' WHERE status IN ('new', 'rendered') AND substr(ts, 1, 10) < ?",
                    (day,))
    db.conn.commit()
    start, end = cc.get("hours", [17, 22])
    in_hours = start <= now.hour < end
    want_tg = cc.get("tiktok", True) and tg is not None and getattr(tg, "enabled", False)
    if not in_hours and not want_tg:
        return done
    base = cfg.get("instagram", {}).get("image_base", "").rstrip("/") + "/"
    rows = db.conn.execute("SELECT id, payload, images, status, th_status, tg_status FROM carousels "
                           "WHERE substr(ts, 1, 10) = ? AND images IS NOT NULL", (day,)).fetchall()
    for cid, payload, images, status, th_status, tg_status in rows:
        c, urls = json.loads(payload), [base + x for x in json.loads(images)]
        if not (in_hours or (want_tg and tg_status is None)):
            continue
        if not all(ready(u) for u in urls[:1] + urls[-1:]):
            log.info("Karuzela %s: slajdów jeszcze nie ma na stronie", cid)
            continue
        if want_tg and tg_status is None:
            try:
                send_tiktok(cfg, tg, urls, c)
                db.conn.execute("UPDATE carousels SET tg_status = 'sent' WHERE id = ?", (cid,))
                done["tiktok"] += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("Karuzela %s: Telegram: %s", cid, exc)
                db.conn.execute("UPDATE carousels SET tg_status = 'failed' WHERE id = ?", (cid,))
            db.conn.commit()
        if not in_hours:
            continue
        token = env.get("INSTAGRAM_TOKEN", "")
        if status == "rendered" and cfg.get("instagram", {}).get("publish") and token:
            try:
                media = ig(token, social.account_id(cfg, db, token), urls, caption(cfg, c))
                db.conn.execute("UPDATE carousels SET status = 'posted', media_id = ?, info = ? WHERE id = ?",
                                (media, now.isoformat(timespec="seconds"), cid))
                done["ig"] += 1
            except social.InstagramError as exc:
                log.warning("Karuzela IG %s: %s", cid, exc)
                db.conn.execute("UPDATE carousels SET tries = tries + 1, info = ?, status = CASE WHEN tries + 1 >= 3 "
                                "THEN 'failed' ELSE status END WHERE id = ?", (str(exc)[:300], cid))
            db.conn.commit()
        if th_status is None and cfg.get("threads", {}).get("enabled"):
            from . import threads
            tok = th_token if th_token is not None else (
                threads.load_token(db, env.get("THREADS_APP_SECRET", "")) if env.get("THREADS_APP_SECRET") else "")
            if tok:
                try:
                    m = th(tok, db.get("threads_user_id") or "", urls[:10], threads_text(cfg, c))
                    db.conn.execute("UPDATE carousels SET th_status = 'posted', th_media = ? WHERE id = ?", (m, cid))
                    done["threads"] += 1
                except Exception as exc:  # noqa: BLE001
                    log.warning("Karuzela Threads %s: %s", cid, exc)
                    db.conn.execute("UPDATE carousels SET th_status = 'failed', th_info = ? WHERE id = ?",
                                    (str(exc)[:300], cid))
                db.conn.commit()
    return done


def prune(db: Database, out: Path, now: datetime, keep_days: int = 7) -> None:
    _table(db)
    cutoff = (now - timedelta(days=keep_days)).isoformat(timespec="seconds")
    for (images,) in db.conn.execute("SELECT images FROM carousels WHERE ts < ? AND images IS NOT NULL", (cutoff,)):
        for name in json.loads(images):
            (out / name).unlink(missing_ok=True)
    db.conn.execute("DELETE FROM carousels WHERE ts < ?", (cutoff,))
    db.conn.commit()


def index_html(db: Database) -> str:
    """Podgląd na bejkerlata.pl/ig/ - ostatnie karuzele (slajdy w poziomie)."""
    _table(db)
    rows = db.conn.execute("SELECT id, ts, status, images, th_status, info FROM carousels ORDER BY ts DESC LIMIT 4").fetchall()
    if not rows:
        return ""
    out = ['<h2>🎠 Karuzele</h2>']
    for cid, ts, status, images, th, info in rows:
        imgs = "".join(f'<img src="{html.escape(x)}" loading="lazy" style="width:180px;aspect-ratio:4/5;border-radius:8px;'
                       f'object-fit:cover;flex:none">' for x in json.loads(images or "[]"))
        out.append(f'<div class="it" style="margin-bottom:16px"><p><b>{html.escape(cid)}</b> · Instagram: '
                   f'<b>{html.escape(social.STATUS_PL.get(status, status))}</b> · Threads: <b>{"✅" if th == "posted" else "❌" if th == "failed" else "-"}</b>'
                   f' · {html.escape(ts[:16].replace("T", " "))}</p><div style="display:flex;gap:8px;overflow-x:auto">'
                   f'{imgs or "slajdy w drodze…"}</div></div>')
    return "".join(out)
