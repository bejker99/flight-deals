"""Tło reelsów: krótkie pionowe wideo z miasta z Pexels.

Licencja Pexels pozwala używać nagrań za darmo, także komercyjnie i bez podpisu. Klucz API (darmowy):
sekret PEXELS_API_KEY. Bez klucza albo gdy nic nie pasuje, reels ma zwykłe kolorowe tło jak dotąd.
Szukamy po angielskiej nazwie miasta, najpierw ujęć z lotu ptaka (mniej ludzi w kadrze), i nie powtarzamy
tego samego nagrania dla miasta (kv pexels_used:<kod>).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import requests

from .db import Database

log = logging.getLogger(__name__)

API = "https://api.pexels.com/videos/search"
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
}


def queries(p: dict) -> list[str]:
    q = EN.get(p.get("dest") or "")
    if not q:  # odkrycia spoza listy: nazwa miasta (często taka sama po angielsku)
        q = p.get("city") or ""
    return [f"{q} aerial", q] if q else []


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


def fetch(db: Database, p: dict, dest: Path, key: str, session=None) -> Path | None:
    """Pobierz tło do `dest` (plik .mp4); None, gdy się nie da - wtedy reels ma zwykłe tło."""
    if not key:
        return None
    s = session or requests
    ukey = f"pexels_used:{p.get('dest') or p.get('city')}"
    used = set(json.loads(db.get(ukey) or "[]"))
    try:
        for q in queries(p):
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
            log.info("Pexels: tło %s dla %s (%s)", vid, p.get("city"), q)
            return dest
    except Exception as exc:  # noqa: BLE001 - tło to dodatek
        log.warning("Pexels: %s", exc)
        dest.unlink(missing_ok=True)
    return None
