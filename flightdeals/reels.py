"""Codzienny reels Kapitana Okazji: wybór okazji dnia → wideo (reel.py, krok workflow z przeglądarką) →
Instagram Reels, Threads (wideo) i MP4 na Twój prywatny Telegram (do ręcznego wrzucenia na TikToka).

Raz dziennie od [reels] hour wybieramy najlepszą okazję z aktualną ceną: 🔥 przed 🎯 i 👀, potem największy
rabat względem zwykłej ceny. Nie powtarzamy miasta z ostatnich `avoid_days` dni. Gdy dziś nic nowego nie
wpadło, bierzemy najlepszą wciąż aktualną cenę z ostatnich 3 dni - reels idzie codziennie.
Publikacja jak przy kartach: wideo musi być już na stronie (bejkerlata.pl/ig/<id>.mp4), więc rysuje je jeden
przebieg, a publikuje następny. Instagram przetwarza wideo chwilę - kontener sprawdzamy w kolejnych przebiegach.
"""
from __future__ import annotations

import html
import json
import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from . import extras, links, social, threads
from .db import Database
from .public import flag

log = logging.getLogger(__name__)

SCHEMA = """CREATE TABLE IF NOT EXISTS reels (
    id TEXT PRIMARY KEY, day TEXT, ts TEXT, payload TEXT, status TEXT, video TEXT, container TEXT,
    tries INTEGER DEFAULT 0, media_id TEXT, info TEXT, th_status TEXT, th_info TEXT, tg_status TEXT, slot TEXT)"""
THUMB_MS = 5700  # okładka: klatka z pełną kartą (bez samolotu na treści)
SLEEP = time.sleep  # testy podmieniają


def _table(db: Database) -> None:
    db.conn.execute(SCHEMA)
    if "slot" not in {r[1] for r in db.conn.execute("PRAGMA table_info(reels)")}:
        db.conn.execute("ALTER TABLE reels ADD COLUMN slot TEXT")  # starsze bazy: NULL = wieczorny


def slot_for(cfg: dict, now: datetime) -> str | None:
    """Wieczór (Instagram, Threads, TikTok) albo południe (tylko TikTok: drugi film dziennie)."""
    rc = cfg.get("reels", {})
    if now.hour >= rc.get("hour", 18):
        return "evening"
    noon = rc.get("noon", {})
    if noon.get("enabled") and noon.get("hour", 10) <= now.hour < noon.get("until", 13):
        return "noon"
    return None


def _discount(p: dict) -> float:
    return 1 - p["price"] / p["usual"] if p.get("usual") else 0.0


# --- wybór -----------------------------------------------------------------------------------

def pick(cfg: dict, db: Database, now: datetime, cands=None, slot: str | None = None) -> dict | None:
    """Okazja na reels w tej porze dnia albo None (już jest / nie ta pora / nic aktualnego).
    Południowy film (TikTok): mocna okazja z kanału albo z aktualnych cen, na zmianę daleki lot i Europa."""
    rc = cfg.get("reels", {})
    slot = slot or slot_for(cfg, now)
    if not rc.get("enabled") or slot is None:
        return None
    _table(db)
    day = now.date().isoformat()
    if slot == "evening" and day in rc.get("skip_evening", []):  # ręcznie: tego dnia bez wieczornego reelsa
        return None
    if db.conn.execute("SELECT 1 FROM reels WHERE day = ? AND COALESCE(slot, 'evening') = ?", (day, slot)).fetchone():
        return None
    since = (now.date() - timedelta(days=rc.get("avoid_days", 3))).isoformat()
    recent = {json.loads(p)["city"] for (p,) in db.conn.execute("SELECT payload FROM reels WHERE day >= ?", (since,))}
    if cands is None:
        cands = _candidates(cfg, db, now, fallback=slot == "evening")
    pool = [p for p in cands if p["city"] not in recent and not p.get("warn") and not obscure(cfg, p)]
    key = lambda p: (social.KIND_ORDER.get(p["kind"], 9), -_discount(p), p["price"])  # noqa: E731
    if slot == "noon":
        least = rc.get("noon", {}).get("min_discount", 0.25)
        pool = [p for p in pool if p["kind"] in ("steal", "discover") or _discount(p) >= least]
        return _noon(cfg, db, now, pool, recent, key)
    if slot == "evening" and far_due(cfg, db, now):  # raz na kilka dni daleki lot zamiast kolejnej Europy
        far = [p for p in pool if is_far(cfg, p)]
        if far:
            return min(far, key=key)
        far = [p for p in far_from_db(cfg, db, now) if p["city"] not in recent]  # już w dobrej kolejności
        if far:
            return far[0]
    pool.sort(key=key)
    return pool[0] if pool else None


def _noon(cfg: dict, db: Database, now: datetime, pool: list[dict], recent: set, key) -> dict | None:
    """Południe (TikTok): na zmianę daleki lot i Europa. Najpierw mocne okazje z kanału, a gdy ich brak -
    aktualne ceny z bazy (🔥 w Europie według progów; daleki lot w granicach far_from_db)."""
    if not cfg.get("reels", {}).get("noon", {}).get("from_prices", True):
        pool.sort(key=key)
        return pool[0] if pool else None
    last = db.conn.execute("SELECT payload FROM reels WHERE slot = 'noon' AND day < ? ORDER BY day DESC LIMIT 1",
                           (now.date().isoformat(),)).fetchone()
    want_far = not (last and is_far(cfg, json.loads(last[0])))

    def far_opts():
        ch = sorted([p for p in pool if is_far(cfg, p)], key=key)
        return ch + [p for p in far_from_db(cfg, db, now) if p["city"] not in recent]

    def near_opts():
        ch = sorted([p for p in pool if not is_far(cfg, p)], key=key)
        return ch + sorted([p for p in near_from_db(cfg, db, now) if p["city"] not in recent], key=key)

    for opts in ((far_opts, near_opts) if want_far else (near_opts, far_opts)):
        got = opts()
        if got:
            return got[0]
    return None


def _with_site(cfg: dict, p: dict) -> dict:
    """Lot z aktualnych cen (mógł nie być na kanale): w opisie strona kierunku z ceną i przyciskiem zakupu."""
    from .seo import slug
    base = (cfg.get("site", {}).get("public_url") or "").rstrip("/")
    if base:
        p["site"] = f"{base.split('://')[-1]}/loty/{slug(p['city'])}.html"
    return p


def near_from_db(cfg: dict, db: Database, now: datetime) -> list[dict]:
    """Europa z aktualnych cen: tylko to, co progi uznają za 🔥."""
    from . import carousel
    out = []
    for g, grp in cfg["groups"].items():
        if g in cfg.get("reels", {}).get("far_groups", ["asia", "world"]):
            continue
        for dest in grp.get("destinations", []):
            d = carousel._best(cfg, db, g, dest, now, strict=True)
            if d is not None and d.level == "steal" and d.offer.cabin == "economy":
                p = _with_site(cfg, social.deal_payload(cfg, d))
                if not p.get("warn"):
                    out.append(p)
    return out


# Odkrycia (spoza naszych kierunków), które liczą się jako daleki lot: tylko miejsca, które każdy kojarzy.
FAR_KNOWN = ["LAX", "SFO", "LAS", "MIA", "CHI", "WAS", "BOS", "YTO", "YVR", "YMQ", "MEX", "HAV", "PUJ", "RIO", "BUE",
             "LIM", "CPT", "ZNZ", "MRU", "SEZ", "NBO", "SYD", "MEL", "AKL", "SIN", "KUL", "TPE", "MNL", "DEL", "GOI",
             "KTM", "DOH", "AUH", "HNL", "PPT"]


def is_far(cfg: dict, p: dict) -> bool:
    """Daleki lot: kierunek z grup Azja/Daleko albo szeroko znane odkrycie (far_known, np. Los Angeles, Zanzibar)."""
    rc = cfg.get("reels", {})
    far = {d for g in rc.get("far_groups", ["asia", "world"]) for d in cfg["groups"].get(g, {}).get("destinations", [])}
    return p.get("dest") in far or p.get("dest") in set(rc.get("far_known", FAR_KNOWN))


def obscure(cfg: dict, p: dict) -> bool:
    """Mało znane egzotyczne odkrycie (np. Wyspy Zielonego Przylądka): na kanale tak, w reelsie nie -
    na filmie ma działać nazwa, którą każdy kojarzy. Tanie odkrycia w Europie (Poprad, Sztokholm) zostają."""
    rc = cfg.get("reels", {})
    return (p.get("kind") == "discover" and p["price"] >= rc.get("obscure_price", 700)
            and p.get("dest") not in set(rc.get("far_known", FAR_KNOWN)))


def far_due(cfg: dict, db: Database, now: datetime) -> bool:
    """Czy pora na daleki lot: przez ostatnie far_every_days - 1 dni żaden reels nie był daleki."""
    n = cfg.get("reels", {}).get("far_every_days", 3)
    if not n:
        return False
    _table(db)
    since = (now.date() - timedelta(days=n - 1)).isoformat()
    return not any(is_far(cfg, json.loads(p)) for (p,) in
                   db.conn.execute("SELECT payload FROM reels WHERE day >= ? AND day < ?", (since, now.date().isoformat())))


def far_from_db(cfg: dict, db: Database, now: datetime) -> list[dict]:
    """Gdy na kanale nie było dalekiej okazji: aktualne ceny z Azji/Daleko, które progi uznają za 🔥 albo 👀.
    Gdy takich nie ma: najbliższe progu 👀 (najwyżej far_near razy powyżej), żeby nie wypaść z dalekich lotów.
    Kolejność: kierunki „marzeń” (far_dream, np. Tokio, Bali) mają fory dream_bonus, ale tylko w tych samych
    granicach ceny - droższe niż limit nie wchodzą nigdy."""
    from . import carousel
    from .deals import effective_price, is_valid, thresholds, too_long_for_steal
    rc = cfg.get("reels", {})
    dream, bonus = set(rc.get("far_dream", [])), rc.get("dream_bonus", 0.1)
    deals, near = [], []
    for g in rc.get("far_groups", ["asia", "world"]):
        for dest in cfg["groups"].get(g, {}).get("destinations", []):
            d = carousel._best(cfg, db, g, dest, now, strict=True)
            if d is not None:
                score = effective_price(cfg, d.offer) / (thresholds(cfg, g, dest, "economy").get("good") or d.offer.price)
                deals.append((score - (bonus if dest in dream else 0), d))
                continue
            d = carousel._best(cfg, db, g, dest, now)
            good = thresholds(cfg, g, dest, "economy").get("good")
            if d is None or not good or not is_valid(cfg, d.offer, now.date()) or too_long_for_steal(cfg, d.offer):
                continue
            ratio = effective_price(cfg, d.offer) / good
            if ratio <= rc.get("far_near", 1.1):
                near.append((ratio - (bonus if dest in dream else 0), d))
    picked = [d for _, d in sorted(deals or near, key=lambda x: x[0])]
    out = [_with_site(cfg, social.deal_payload(cfg, d)) for d in picked if d.offer.cabin == "economy"]
    return [p for p in out if not p.get("warn")]


def _candidates(cfg: dict, db: Database, now: datetime, fallback: bool = True) -> list[dict]:
    """Okazje z kanału z dziś (aktualna cena), odkrycia z dziś; gdy pusto - z ostatnich 3 dni."""
    out = list(social.candidates(cfg, db, now, hours=24))
    social._table(db)
    since = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    for (payload,) in db.conn.execute("SELECT payload FROM social WHERE kind = 'discover' AND ts >= ? "
                                      "AND status != 'failed'", (since,)):
        out.append(json.loads(payload))
    if not out and fallback:
        out = list(social.candidates(cfg, db, now, hours=72))
    from .discover import fix_name
    for p in out:
        name = fix_name(p.get("dest"), p["city"])
        if name != p["city"]:
            p["city"], p["hashtag"] = name, social._tag(name)
    return out


def enqueue(cfg: dict, db: Database, now: datetime, cands=None) -> str | None:
    slot = slot_for(cfg, now)
    p = pick(cfg, db, now, cands, slot)
    if not p:
        return None
    rid = f"{now:%Y%m%d}-reel-{social._slug(p['city'])}-{p['price']}" + ("-poludnie" if slot == "noon" else "")
    db.conn.execute("INSERT OR IGNORE INTO reels (id, day, ts, payload, status, slot) VALUES (?, ?, ?, ?, 'new', ?)",
                    (rid, now.date().isoformat(), now.isoformat(timespec="seconds"), json.dumps(p, ensure_ascii=False),
                     slot))
    db.conn.commit()
    log.info("Reels (%s): %s za %s zł", "południe" if slot == "noon" else "wieczór", p["city"], p["price"])
    return p["city"]


# --- wideo (krok workflow z przeglądarką i ffmpeg) -------------------------------------------

def pending(db: Database) -> int:
    _table(db)
    return db.conn.execute("SELECT COUNT(*) FROM reels WHERE status = 'new'").fetchone()[0]


def render_pending(cfg: dict, db: Database, out: Path, pexels_key: str = "", pixabay_key: str = "") -> int:
    from . import reel, stock
    _table(db)
    out.mkdir(parents=True, exist_ok=True)
    done = 0
    use_bg = cfg.get("reels", {}).get("video_bg", True) and (pexels_key or pixabay_key)
    for rid, payload in db.conn.execute("SELECT id, payload FROM reels WHERE status = 'new'").fetchall():
        try:
            p = with_dest(cfg, json.loads(payload))
            (out / rid).mkdir(parents=True, exist_ok=True)
            bg = stock.fetch(db, p, out / rid / "bg.mp4", pexels_key, pixabay_key=pixabay_key) if use_bg else None
            try:
                reel.render(cfg, p, out / f"{rid}.mp4", background=bg)
            except Exception as exc:  # noqa: BLE001 - z tłem nie wyszło: jeszcze raz na zwykłym tle
                if bg is None:
                    raise
                log.warning("Reels %s z tłem wideo: %s - rysuję bez tła", rid, exc)
                reel.render(cfg, p, out / f"{rid}.mp4")
        except Exception as exc:  # noqa: BLE001
            log.warning("Reels %s: %s", rid, exc)
            db.conn.execute("UPDATE reels SET status = 'failed', info = ? WHERE id = ?", (str(exc)[:300], rid))
            continue
        finally:
            import shutil
            shutil.rmtree(out / rid, ignore_errors=True)  # klatki robocze
        db.conn.execute("UPDATE reels SET status = 'rendered', video = ? WHERE id = ?", (f"{rid}.mp4", rid))
        done += 1
    db.conn.commit()
    return done


# --- publikacja ------------------------------------------------------------------------------

def video_ready(url: str) -> bool:
    try:
        r = requests.head(url, timeout=20, allow_redirects=True)
        return r.status_code == 200 and r.headers.get("content-type", "").startswith("video/")
    except requests.RequestException:
        return False


def ig_create(token: str, acc: str, url: str, text: str) -> str:
    return social._call("POST", f"{acc}/media", token, media_type="REELS", video_url=url, caption=text,
                        share_to_feed="true", thumb_offset=str(THUMB_MS))["id"]


def ig_status(token: str, cid: str) -> str:
    return social._call("GET", cid, token, fields="status_code").get("status_code") or ""


def ig_publish(token: str, acc: str, cid: str) -> str:
    return social._call("POST", f"{acc}/media_publish", token, creation_id=cid)["id"]


def tiktok_text(cfg: dict, p: dict) -> str:
    """Opis do wklejenia na TikToku (i podpis wideo na Telegramie)."""
    ch = cfg.get("channel", {}).get("username", "")
    d1, d2 = date.fromisoformat(p["depart"]), date.fromisoformat(p["ret"])
    head = {"steal": "🔥", "good": "👀", "discover": "🎯"}.get(p["kind"], "✈️")
    tags = " ".join(f"#{t}" for t in dict.fromkeys(["tanieloty", "podróże", "wakacje", p.get("hashtag") or "", "fyp"]) if t)
    return (f"{head} {p['city']} {flag(p['country'])} za {social._price(p['price'])} zł w obie strony! "
            f"{social.pl_dates(d1, d2)}, {p['from']}." +
            (f" Bilet i aktualna cena: {p['site']} ✈️" if p.get("site") else
             f" Bilety i aktualne ceny: {social.site(cfg)} ✈️" if social.site(cfg) else f" Link do biletów: t.me/{ch} ✈️" if ch else "")
            + (f" Alerty: t.me/{ch}" if ch and (p.get("site") or social.site(cfg)) else "")
            + f"\n{tags}")


def publish(cfg: dict, db: Database, env: dict, now: datetime, tg=None, ready=video_ready, ig=None, th=None) -> dict:
    """Jeden krok publikacji gotowych reelsów. Zwraca, co się stało (do logu i testów)."""
    rc = cfg.get("reels", {})
    done = {"ig": 0, "threads": 0, "telegram": 0}
    if not rc.get("enabled"):
        return done
    _table(db)
    ig = ig or {"create": ig_create, "status": ig_status, "publish": ig_publish}
    limit = (now - timedelta(hours=rc.get("max_age_hours", 20))).isoformat(timespec="seconds")
    db.conn.execute("UPDATE reels SET status = 'expired' WHERE status IN ('new', 'rendered', 'container') AND ts < ?",
                    (limit,))
    db.conn.commit()
    base = cfg.get("instagram", {}).get("image_base", "").rstrip("/") + "/"
    start, end = rc.get("hours", [17, 23])
    in_hours = start <= now.hour < end
    rows = db.conn.execute("SELECT id, payload, status, video, container, tries, th_status, tg_status, slot FROM reels "
                           "WHERE video IS NOT NULL AND ts >= ? ORDER BY ts", (limit,)).fetchall()
    for rid, payload, status, video, cid, tries, th_status, tg_status, slot in rows:
        p, url = json.loads(payload), base + video
        if not ready(url):
            continue
        noon = slot == "noon"
        if noon:  # południowy film jest tylko na TikToka (Instagram i Threads dostają jeden dziennie)
            status = th_status = "tiktok"
        # Instagram Reels
        token = env.get("INSTAGRAM_TOKEN", "")
        if rc.get("publish") and token and in_hours and status in ("rendered", "container"):
            try:
                acc = social.account_id(cfg, db, token)
                if status == "rendered":
                    cid = ig["create"](token, acc, url, social.caption(cfg, p))
                    db.conn.execute("UPDATE reels SET status = 'container', container = ? WHERE id = ?", (cid, rid))
                    db.conn.commit()
                st = ""
                for _ in range(rc.get("polls", 8)):
                    st = ig["status"](token, cid)
                    if st in ("FINISHED", "ERROR", "EXPIRED"):
                        break
                    SLEEP(6)
                if st == "FINISHED":
                    media = ig["publish"](token, acc, cid)
                    db.conn.execute("UPDATE reels SET status = 'posted', media_id = ?, info = ? WHERE id = ?",
                                    (media, now.isoformat(timespec="seconds"), rid))
                    done["ig"] += 1
                    log.info("Reels: opublikowano %s", rid)
                elif st in ("ERROR", "EXPIRED"):
                    raise social.InstagramError(f"Instagram nie przyjął wideo ({st})")
                # IN_PROGRESS: sprawdzimy w następnym przebiegu
            except social.InstagramError as exc:
                log.warning("Reels %s: %s", rid, exc)
                db.conn.execute("UPDATE reels SET tries = tries + 1, info = ?, container = NULL, status = "
                                "CASE WHEN tries + 1 >= 3 THEN 'failed' ELSE 'rendered' END WHERE id = ?",
                                (str(exc)[:300], rid))
            db.conn.commit()
        # Threads (wideo) - tylko gdy tej okazji nie było tam dziś jako karty
        if rc.get("threads", True) and th_status is None and in_hours:
            done["threads"] += _threads(cfg, db, env, now, rid, p, url, th)
        # Prywatny Telegram: MP4 + gotowy opis do TikToka
        if rc.get("telegram", True) and tg_status is None and tg is not None and getattr(tg, "enabled", False):
            try:
                head = ("🎬 TikTok na południe - wrzuć najlepiej 12:00-13:00. Opis:" if noon else
                        "🎬 Reels na dziś - na TikToka wrzuć najlepiej 19:00-21:00. Opis:")
                tg._api("sendVideo", chat_id=tg.chat_id, video=url, supports_streaming=True,
                        caption=head + "\n\n" + tiktok_text(cfg, p))
                db.conn.execute("UPDATE reels SET tg_status = 'sent'" + (", status = 'tiktok'" if noon else "") +
                                " WHERE id = ?", (rid,))
                done["telegram"] += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("Reels %s: Telegram: %s", rid, exc)
            db.conn.commit()
    return done


def _threads(cfg: dict, db: Database, env: dict, now: datetime, rid: str, p: dict, url: str, post=None) -> int:
    secret = env.get("THREADS_APP_SECRET", "")
    if not cfg.get("threads", {}).get("enabled") or not secret:
        return 0
    social._table(db)
    since = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    for (pl,) in db.conn.execute("SELECT payload FROM social WHERE th_status = 'posted' AND ts >= ?", (since,)):
        q = json.loads(pl)
        if (q["city"], q["price"]) == (p["city"], p["price"]):
            db.conn.execute("UPDATE reels SET th_status = 'skipped', th_info = 'ta okazja była dziś na Threads' "
                            "WHERE id = ?", (rid,))
            db.conn.commit()
            return 0
    token = threads.load_token(db, secret)
    if not token:
        return 0
    link = ""
    if p.get("url"):
        link = links.short_affiliate(p["url"], env.get("TRAVELPAYOUTS_TOKEN", ""), "threads") or ""
    extra = extras.links_for(p.get("country"), p.get("dest"), "threads") if link else []
    try:
        media = (post or threads.publish_video)(token, db.get("threads_user_id") or "", url,
                                                threads.text(cfg, p, link, extra))
    except threads.ThreadsError as exc:
        log.warning("Reels %s: Threads: %s", rid, exc)
        db.conn.execute("UPDATE reels SET th_status = 'failed', th_info = ? WHERE id = ?", (str(exc)[:300], rid))
        db.conn.commit()
        return 0
    db.conn.execute("UPDATE reels SET th_status = 'posted', th_info = ? WHERE id = ?", (media, rid))
    db.conn.commit()
    return 1


# --- porządki i podgląd ----------------------------------------------------------------------

def prune(db: Database, out: Path, now: datetime, keep_days: int = 7) -> None:
    _table(db)
    cutoff = (now - timedelta(days=keep_days)).isoformat(timespec="seconds")
    for (video,) in db.conn.execute("SELECT video FROM reels WHERE ts < ? AND video IS NOT NULL", (cutoff,)).fetchall():
        (out / video).unlink(missing_ok=True)
    db.conn.execute("DELETE FROM reels WHERE ts < ?", (cutoff,))
    db.conn.commit()


STATUS_PL = {"new": "czeka na wideo", "rendered": "gotowy, czeka na publikację", "container": "Instagram przetwarza",
             "posted": "✅ opublikowany", "expired": "przeterminowany", "failed": "❌ błąd",
             "tiktok": "tylko TikTok (południe)"}


def index_html(db: Database) -> str:
    """Sekcja na bejkerlata.pl/ig/ - ostatnie reelsy z podglądem."""
    _table(db)
    items = []
    for rid, ts, payload, status, video, info, th, tg in db.conn.execute(
            "SELECT id, ts, payload, status, video, info, th_status, tg_status FROM reels ORDER BY ts DESC LIMIT 7"):
        p = json.loads(payload)
        vid = (f'<video src="{html.escape(video)}" controls muted playsinline preload="none" '
               f'poster=""></video>' if video else '<div class="ph">wideo w drodze…</div>')
        err = f"<br><small>{html.escape(info or '')}</small>" if status == "failed" else ""
        items.append(f'<div class="it">{vid}<p><b>{html.escape(p["city"])} {p["price"]} zł</b> · Instagram: '
                     f'<b>{html.escape(STATUS_PL.get(status, status))}</b> · Threads: <b>{html.escape(th or "-")}</b> · '
                     f'Telegram: <b>{"✅" if tg else "-"}</b> · {html.escape(ts[:16].replace("T", " "))}{err}</p></div>')
    if not items:
        return ""
    return '<h2>🎬 Reels</h2><div class="g">' + "".join(items) + "</div><h2>📸 Karty</h2>"


def with_dest(cfg: dict, p: dict) -> dict:
    """Starsze wpisy nie mają kodu miasta - odczytaj go z polskiej nazwy (potrzebny do szukania tła)."""
    if p.get("dest"):
        return p
    rev = {v: k for k, v in cfg.get("names", {}).items()}
    return {**p, "dest": rev.get(p.get("city", ""), "")}


def sample(cfg: dict, db: Database, env: dict, now: datetime, out: Path, session=None) -> str:
    """Próbka na życzenie: losowa aktualna okazja → reels (z tłem wideo, jeśli jest klucz) → MP4 na prywatny
    Telegram (i ig/probka.mp4 do podglądu). Nic nie publikuje."""
    import random
    import shutil
    from . import reel, stock
    cands = _candidates(cfg, db, now)
    cands = [c for c in cands if not c.get("warn")] or cands
    if not cands:
        return "brak aktualnych okazji"
    p = with_dest(cfg, random.choice(cands))
    work = out / "probka-reels"
    work.mkdir(parents=True, exist_ok=True)
    try:
        bg = stock.fetch(db, p, work / "bg.mp4", env.get("PEXELS_API_KEY", ""), session,
                         pixabay_key=env.get("PIXABAY_API_KEY", ""))
        video = reel.render(cfg, p, work / "probka.mp4", background=bg)
        (out / "ig").mkdir(parents=True, exist_ok=True)
        shutil.copy(video, out / "ig" / "probka.mp4")  # ostatnia próbka do podglądu (nadpisywana)
        token = env.get("TELEGRAM_BOT_TOKEN", "")
        chat = env.get("TELEGRAM_CHAT_ID") or db.get("telegram_chat_id")
        if not token or not chat:
            return "brak Telegrama"
        caption = (f"🎬 Próbka reelsa (nic nie opublikowano): {p['city']} za {p['price']:.0f} zł\n"
                   f"Tło: {'wideo z ' + ('Pixabay' if env.get('PIXABAY_API_KEY') else 'Pexels') if bg else 'zwykłe (brak pasującego nagrania)'}")
        with open(video, "rb") as f:
            r = (session or requests).post(f"https://api.telegram.org/bot{token}/sendVideo", timeout=120,
                                           data={"chat_id": chat, "caption": caption, "supports_streaming": "true"},
                                           files={"video": ("probka.mp4", f, "video/mp4")})
        ok = r.status_code == 200 and r.json().get("ok")
        return f"{p['city']}: {'wysłano' if ok else 'Telegram: ' + r.text[:200]} (tło: {'wideo' if bg else 'zwykłe'})"
    finally:
        shutil.rmtree(work, ignore_errors=True)
