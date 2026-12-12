"""Tło reelsów: krótkie wideo z miasta z Pixabay albo Pexels.

Licencje obu serwisów pozwalają używać nagrań za darmo, także komercyjnie i bez podpisu. Klucz API (darmowy):
sekret PIXABAY_API_KEY albo PEXELS_API_KEY (Pexels wstrzymał wydawanie nowych kluczy w 12.2026). Bez klucza
albo gdy nic nie pasuje, reels ma zwykłe kolorowe tło jak dotąd. Szukamy po angielskiej nazwie miasta, najpierw
samego miejsca, potem ujęć z lotu ptaka, i nie powtarzamy nagrania dla miasta (kv pexels_used:<kod>).
Poziome nagrania ffmpeg przycina do pionu (środek kadru). Wyniki wyszukiwania Pixabay trzymamy 24 h
(wymóg ich API) w kv pixabay:<zapytanie>.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import requests

from .db import Database

log = logging.getLogger(__name__)

API = "https://api.pexels.com/videos/search"
PIXABAY = "https://pixabay.com/api/videos/"
MAX_BYTES = 80 * 1024 * 1024
# kod miasta (IATA) → zapytanie po angielsku
EN = {
    "BJS": "Beijing", "SHA": "Shanghai", "HKG": "Hong Kong", "BKK": "Bangkok", "HKT": "Phuket", "SEL": "Seoul",
    "TYO": "Tokyo", "OSA": "Osaka", "SGN": "Ho Chi Minh City", "HAN": "Hanoi", "DAD": "Da Nang",
    "BCN": "Barcelona", "MAD": "Madrid", "AGP": "Malaga", "PMI": "Mallorca", "ALC": "Alicante", "VLC": "Valencia",
    "TCI": "Tenerife", "LPA": "Gran Canaria", "ROM": "Rome", "MIL": "Milan", "NAP": "Naples", "CTA": "Sicily",
    "PMO": "Palermo", "VCE": "Venice", "BLQ": "Bologna", "BRI": "Bari", "LIS": "Lisbon", "OPO": "Porto",
    "FAO": "Algarve", "ATH": "Athens", "HER": "Crete", "RHO": "Rhodes", "LCA": "Cyprus", "PFO": "Cyprus coast",
    "MLA": "Malta", "TBS": "Tbilisi", "KUT": "Georgia mountains", "RAK": "Marrakech", "AGA": "Agadir",
    "DPS": "Bali", "CMB": "Sri Lanka", "MLE": "Maldives", "DXB": "Dubai", "NYC": "New York", "CUN": "Cancun",
    # częste odkrycia (nazwy z autouzupełniania nic nie mówią wyszukiwarce nagrań)
    "SID": "Cape Verde beach", "BVC": "Cape Verde", "RAI": "Cape Verde", "VXE": "Cape Verde", "ACE": "Lanzarote",
    "FUE": "Fuerteventura", "FNC": "Madeira", "LAX": "Los Angeles", "CHI": "Chicago", "RMO": "Chisinau",
    "STO": "Stockholm", "TAT": "Tatra mountains", "BJL": "Gambia beach",
}


def queries(p: dict) -> list[str]:
    q = EN.get(p.get("dest") or "")
    if not q:  # odkrycia spoza listy: nazwa miasta (często taka sama po angielsku)
        q = p.get("city") or ""
    return [q, f"{q} aerial"] if q else []  # najpierw samo miejsce (plaże, ulice); dron nad morzem to często sama woda


def choose(videos: list[dict], used: set) -> tuple[int, str] | None:
    """Pierwsze nieużyte pionowe nagranie (6-60 s) z plikiem MP4 jak najbliżej 1080x1920."""
    for v in videos:
        if v.get("id") in used or not 6 <= (v.get("duration") or 0) <= 60:
            continue
        files = [f for f in v.get("video_files") or [] if f.get("file_type") == "video/mp4" and f.get("link")
                 and (f.get("height") or 0) >= (f.get("width") or 1) and 1280 <= (f.get("height") or 0) <= 2160]
        if files:
            best = min(files, key=lambda f: abs(f["height"] - 1920))
            return v["id"], best["link"]
    return None


def choose_pixabay(hits: list[dict], used: set) -> tuple[str, str] | None:
    """Pixabay: najpierw pion, potem poziom (przytniemy) - plik o wysokości >= 1080, możliwie mały."""
    best = None
    for v in hits:
        vid = f"px{v.get('id')}"
        if vid in used or not 6 <= (v.get("duration") or 0) <= 60:
            continue
        files = [f for f in (v.get("videos") or {}).values() if isinstance(f, dict) and f.get("url")
                 and (f.get("height") or 0) >= 1080 and (f.get("size") or 0) <= MAX_BYTES]
        portrait = [f for f in files if f["height"] > f["width"]]
        pick = min(portrait or files, key=lambda f: f["height"], default=None)
        if pick is None:
            continue
        if portrait:
            return vid, pick["url"]
        best = best or (vid, pick["url"])
    return best


def _pixabay(db: Database, s, key: str, q: str) -> list[dict]:
    ck = f"pixabay:{q}"
    cached = json.loads(db.get(ck) or "null")
    if cached and cached.get("at", "") > (datetime.now() - timedelta(hours=24)).isoformat():
        return cached["hits"]
    r = s.get(PIXABAY, timeout=30, params={"key": key, "q": q, "per_page": 30, "safesearch": "true"})
    if r.status_code != 200:
        raise ValueError(f"Pixabay HTTP {r.status_code}")
    hits = r.json().get("hits") or []
    db.set(ck, json.dumps({"at": datetime.now().isoformat(), "hits": hits})[:200000])
    return hits


def fetch(db: Database, p: dict, dest: Path, key: str = "", session=None, pixabay_key: str = "") -> Path | None:
    """Pobierz tło do `dest` (plik .mp4); None, gdy się nie da - wtedy reels ma zwykłe tło."""
    if not key and not pixabay_key:
        return None
    s = session or requests
    ukey = f"pexels_used:{p.get('dest') or p.get('city')}"
    used = set(json.loads(db.get(ukey) or "[]"))
    try:
        for q in queries(p):
            if pixabay_key:
                hit = choose_pixabay(_pixabay(db, s, pixabay_key, q), used)
            else:
                r = s.get(API, headers={"Authorization": key}, timeout=30,
                          params={"query": q, "orientation": "portrait", "size": "medium", "per_page": 20})
                if r.status_code != 200:
                    raise ValueError(f"Pexels HTTP {r.status_code}")
                hit = choose(r.json().get("videos") or [], used)
            if hit is None:
                continue
            vid, link = hit
            with s.get(link, stream=True, timeout=60) as resp:
                resp.raise_for_status()
                size = 0
                with open(dest, "wb") as f:
                    for chunk in resp.iter_content(1 << 16):
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise ValueError("za duży plik")
                        f.write(chunk)
            db.set(ukey, json.dumps(([*used, vid])[-12:]))
            log.info("Tło wideo %s dla %s (%s)", vid, p.get("city"), q)
            return dest
    except Exception as exc:  # noqa: BLE001 - tło to dodatek
        log.warning("Tło wideo: %s", exc)
        dest.unlink(missing_ok=True)
    return None
