"""Threads (konto kapitanokazja): ten sam obrazek co na Instagramie + krótki tekst z klikalnym linkiem do biletów.

Token Threads żyje 60 dni. Pierwszy zdobywasz raz (tryb threads-auth z kodem z okna autoryzacji), potem
przebieg odnawia go co tydzień. Trzymamy go w bazie ZASZYFROWANEGO (gałąź data jest publiczna) kluczem
z sekretu THREADS_APP_SECRET.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

import requests

from . import extras, links, social
from .db import Database
from .public import flag

log = logging.getLogger(__name__)

API = "https://graph.threads.com"
LIMIT = 480  # Threads: 500 znaków (emoji liczą się jak bajty UTF-8) - trochę zapasu
REFRESH_DAYS = 7


class ThreadsError(Exception):
    pass


# --- token ------------------------------------------------------------------------------------

def _fernet(secret: str):
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"threads|" + secret.encode()).digest()))


def save_token(db: Database, secret: str, token: str, expires_in: int | None, now: datetime) -> None:
    db.set("threads_token", _fernet(secret).encrypt(token.encode()).decode())
    db.set("threads_token_at", now.isoformat(timespec="seconds"))
    if expires_in:
        db.set("threads_token_exp", (now + timedelta(seconds=int(expires_in))).isoformat(timespec="seconds"))


def load_token(db: Database, secret: str) -> str:
    enc = db.get("threads_token")
    if not enc or not secret:
        return ""
    try:
        return _fernet(secret).decrypt(enc.encode()).decode()
    except Exception:  # noqa: BLE001 - inny sekret niż przy zapisie
        log.warning("Threads: nie da się odczytać tokenu (zmieniony THREADS_APP_SECRET?)")
        return ""


def _req(method: str, path: str, token: str = "", **params) -> dict:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        r = requests.request(method, f"{API}/{path}", headers=headers,
                             **({"data": params} if method == "POST" else {"params": params}), timeout=60)
    except requests.RequestException as exc:
        raise ThreadsError(f"brak połączenia ({type(exc).__name__})") from None
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code != 200 or "error" in body:
        err = body.get("error", {}) if isinstance(body.get("error"), dict) else {}
        raise ThreadsError(f"HTTP {r.status_code}: {err.get('message') or body.get('error_message') or r.text[:200]}")
    return body


def auth_url(cfg: dict) -> str:
    tc = cfg["threads"]
    return "https://threads.com/oauth/authorize?" + urlencode({
        "client_id": tc["app_id"], "redirect_uri": tc["redirect_uri"], "response_type": "code",
        "scope": "threads_basic,threads_content_publish"})


def exchange_code(cfg: dict, db: Database, secret: str, code: str, now: datetime) -> str:
    """Kod z okna autoryzacji → token krótki → token 60-dniowy (zapisany). Zwraca nazwę konta."""
    tc = cfg["threads"]
    code = code.strip().split("#")[0]
    short = _req("POST", "oauth/access_token", client_id=tc["app_id"], client_secret=secret,
                 grant_type="authorization_code", redirect_uri=tc["redirect_uri"], code=code)
    long = _req("GET", "access_token", grant_type="th_exchange_token", client_secret=secret,
                access_token=short["access_token"])
    save_token(db, secret, long["access_token"], long.get("expires_in"), now)
    me = _req("GET", "v1.0/me", long["access_token"], fields="id,username")
    db.set("threads_user_id", str(me["id"]))
    return me.get("username", "?")


def refresh(db: Database, secret: str, token: str, now: datetime) -> str:
    """Co REFRESH_DAYS dni: token ważny znowu 60 dni. Zwraca aktualny token."""
    at = db.get("threads_token_at")
    if at and now - datetime.fromisoformat(at) < timedelta(days=REFRESH_DAYS):
        return token
    new = _req("GET", "refresh_access_token", grant_type="th_refresh_token", access_token=token)
    save_token(db, secret, new["access_token"], new.get("expires_in"), now)
    log.info("Threads: token odnowiony")
    return new["access_token"]


def days_left(db: Database, now: datetime) -> float | None:
    exp = db.get("threads_token_exp")
    return (datetime.fromisoformat(exp) - now).total_seconds() / 86400 if exp else None


# --- tekst ------------------------------------------------------------------------------------

def length(text: str) -> int:
    """Jak liczy Threads: emoji (i inne znaki spoza podstawowych) jako bajty UTF-8."""
    return sum(len(ch.encode()) if ord(ch) > 0x2000 else 1 for ch in text)


def text(cfg: dict, p: dict, link: str, extra: list | tuple = ()) -> str:
    """Tekst posta. `extra` = [(emoji, opis, link)] - eSIM/atrakcje; wypadają pierwsze, gdy brak miejsca."""
    ch = cfg.get("channel", {}).get("username", "")
    head = "⚡ BŁĄD CENOWY?" if p.get("error") else {"steal": "🔥", "good": "👀", "discover": "🎯"}[p["kind"]]
    d1, d2 = date.fromisoformat(p["depart"]), date.fromisoformat(p["ret"])
    lines = [f"{head} {p['city']} {flag(p['country'])} za {social._price(p['price'])} zł w obie strony!",
             f"🗓️ {d1:%d.%m}-{d2:%d.%m.%Y} ({social._days(p['stay'])}) · {p['from']}"]
    trip = [p["stops"]] + [t for _, t in p["pills"][1:]]
    if trip:
        lines.append("✈️ " + " · ".join(x for x in trip if x))
    if p.get("usual"):
        lines.append(f"📉 zwykle ~{social._price(p['usual'])} zł, taniej o {1 - p['price'] / p['usual']:.0%}")
    if p.get("warn"):
        lines.append(f"⚠️ {p['warn']}")
    more = [f"{e} {label[0].upper() + label[1:]}: {url}" for e, label, url in extra] if link else []
    foot = [f"Więcej okazji: t.me/{ch}"] if ch else []
    full = list(lines)

    def build():
        return "\n".join(lines + [""] + ([f"👉 Bilety: {link} (link afiliacyjny, reklama)"] if link else []) + more + foot)
    out = build()
    while length(out) > LIMIT and more:  # najpierw rezygnujemy z dodatków
        more.pop()
        out = build()
    while length(out) > LIMIT and len(lines) > 2:  # potem tniemy szczegóły od końca
        lines.pop()
        out = build()
    if length(out) > LIMIT:  # link nadal się nie mieści - odsyłamy na kanał, tam jest pełny link do biletów
        lines = full
        tail = ["", f"👉 Link do biletów: t.me/{ch}" if ch else ""]
        while length("\n".join(lines + tail)) > LIMIT and len(lines) > 2:
            lines.pop()
        return "\n".join(lines + tail).strip()
    return out


def search_url(url: str) -> str:
    """Link do wyszukiwania Aviasales na te same daty, bez długich parametrów konkretnej oferty (~70 znaków)."""
    head = url.split("?", 1)[0]
    return head + "?currency=pln" if "/search/" in head else url


# --- publikacja -------------------------------------------------------------------------------

def publish_video(token: str, uid: str, video_url: str, body: str, wait: float = 5) -> str:
    return publish_one(token, uid, video_url, body, wait, video=True)


def publish_one(token: str, uid: str, image_url: str, body: str, wait: float = 5, video: bool = False) -> str:
    media = dict(media_type="VIDEO", video_url=image_url) if video else dict(media_type="IMAGE", image_url=image_url)
    cid = _req("POST", f"v1.0/{uid}/threads", token, text=body, topic_tag="tanieloty", **media)["id"]
    for _ in range(24 if video else 12):  # Threads zaleca ~30 s na przetworzenie (wideo bywa dłużej)
        time.sleep(wait)
        st = _req("GET", f"v1.0/{cid}", token, fields="status,error_message")
        if st.get("status") == "FINISHED":
            break
        if st.get("status") in ("ERROR", "EXPIRED"):
            raise ThreadsError(f"Threads nie przyjął {'wideo' if video else 'obrazka'} ({st.get('status')}: {st.get('error_message', '')})")
    return _req("POST", f"v1.0/{uid}/threads_publish", token, creation_id=cid)["id"]


def publish_text(token: str, uid: str, body: str, link: str = "", wait: float = 3) -> str:
    """Post bez obrazka (np. powitalny); link_attachment = podgląd linku pod tekstem."""
    extra = {"link_attachment": link} if link else {}
    cid = _req("POST", f"v1.0/{uid}/threads", token, media_type="TEXT", text=body, **extra)["id"]
    time.sleep(wait)
    return _req("POST", f"v1.0/{uid}/threads_publish", token, creation_id=cid)["id"]


def intro(cfg: dict, db: Database, env: dict, now: datetime, tg=None, post=publish_text) -> str | None:
    """Raz: post powitalny z [threads] intro (do przypięcia na profilu). Link do niego idzie na prywatny Telegram,
    bo przypiąć trzeba ręcznie (API Threads tego nie umie). Zwraca id posta, gdy właśnie wyszedł."""
    tc = cfg.get("threads", {})
    body = (tc.get("intro") or "").strip()
    secret = env.get("THREADS_APP_SECRET", "")
    if not tc.get("enabled") or not body or not secret or db.get("threads_intro"):
        return None
    tries = int(db.get("threads_intro_tries") or 0)
    start, end = tc.get("hours", [8, 23])
    if tries >= 3 or not (start <= now.hour < end):
        return None
    token = load_token(db, secret)
    if not token:
        return None
    uid = db.get("threads_user_id") or ""
    try:
        media = post(token, uid, body, tc.get("intro_link", ""))
    except ThreadsError as exc:
        db.set("threads_intro_tries", str(tries + 1))
        db.set("threads_intro_err", str(exc)[:300])
        log.warning("Threads: post powitalny - %s", exc)
        return None
    db.set("threads_intro", media)
    try:
        link = _req("GET", f"v1.0/{media}", token, fields="permalink").get("permalink", "")
    except ThreadsError:
        link = ""
    log.info("Threads: post powitalny %s %s", media, link)
    if tg is not None:
        tg.send("📌 Post powitalny jest na Threads" + (f": {link}" if link else "")
                + "\nPrzypnij go: ⋯ przy poście → Przypnij do profilu.", silent=True)
    return media


def publish(cfg: dict, db: Database, env: dict, now: datetime, ready=social.image_ready, post=publish_one,
            shorten=links.short_affiliate) -> int:
    """Karty już narysowane (te same co na Instagram) → Threads. Zwraca liczbę postów."""
    tc = cfg.get("threads", {})
    secret = env.get("THREADS_APP_SECRET", "")
    if not tc.get("enabled") or not secret:
        return 0
    social._table(db)
    token = load_token(db, secret)
    if not token:
        return 0
    token = refresh(db, secret, token, now)
    start, end = tc.get("hours", [8, 23])
    if not (start <= now.hour < end):
        return 0
    uid = db.get("threads_user_id") or ""
    day_key = f"threads_posts:{now.date().isoformat()}"
    done = int(db.get(day_key) or 0)
    since = (now - timedelta(hours=tc.get("max_age_hours", 12))).isoformat(timespec="seconds")
    rows = db.conn.execute("SELECT id, kind, payload, image FROM social WHERE image IS NOT NULL "
                           "AND th_status IS NULL AND status != 'failed' AND ts >= ?", (since,)).fetchall()
    rows.sort(key=lambda r: (social.KIND_ORDER.get(r[1], 9), -int(r[0][:12])))
    base = cfg.get("instagram", {}).get("image_base", "").rstrip("/") + "/"
    sent = 0
    for pid, kind, payload, image in rows:
        if done + sent >= tc.get("max_per_day", 5) or sent >= tc.get("max_per_run", 1):
            break
        url = base + image
        if not ready(url):
            continue
        p = json.loads(payload)
        link, kind_link = "", "bez linku"
        if p.get("url"):
            link = shorten(p["url"], env.get("TRAVELPAYOUTS_TOKEN", ""), "threads") or ""
            kind_link = "krótki link"
            if not link:  # bez skracania: link partnerski do wyszukiwania (krótszy niż do konkretnej oferty)
                with links.subid("threads"):
                    link = links.affiliate(search_url(p["url"]))
                kind_link = "link do wyszukiwania"
        try:
            extra = extras.links_for(p.get("country"), p.get("dest"), "threads") if link else []
            media = post(token, uid, url, text(cfg, p, link, extra))
        except ThreadsError as exc:
            log.warning("Threads: %s - %s", pid, exc)
            db.conn.execute("UPDATE social SET th_tries = COALESCE(th_tries, 0) + 1, th_info = ?, th_status = "
                            "CASE WHEN COALESCE(th_tries, 0) + 1 >= 3 THEN 'failed' ELSE NULL END WHERE id = ?",
                            (str(exc)[:300], pid))
            db.conn.commit()
            break
        db.conn.execute("UPDATE social SET th_status = 'posted', th_media = ?, th_info = ? WHERE id = ?",
                        (media, f"{now.isoformat(timespec='seconds')} · {kind_link}", pid))
        db.conn.commit()
        sent += 1
        log.info("Threads: opublikowano %s", pid)
    if sent:
        db.set(day_key, str(done + sent))
    return sent
