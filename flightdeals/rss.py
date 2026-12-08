"""Okazje z serwisów (Fly4free, Secret Flying, Travel Dealz) przez RSS."""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import requests

log = logging.getLogger(__name__)

ATOM = "{http://www.w3.org/2005/Atom}"
HEADERS = {"User-Agent": "Mozilla/5.0 (personal flight-deals RSS reader)"}


@dataclass
class FeedItem:
    feed: str
    guid: str
    title: str
    link: str
    summary: str


def parse_feed(feed_name: str, xml_text: str) -> list[FeedItem]:
    root = ET.fromstring(xml_text)
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        guid = (it.findtext("guid") or link or title).strip()
        summary = _strip_html(it.findtext("description") or "")
        items.append(FeedItem(feed_name, guid, title, link, summary))
    for it in root.iter(f"{ATOM}entry"):
        title = (it.findtext(f"{ATOM}title") or "").strip()
        link_el = it.find(f"{ATOM}link")
        link = link_el.get("href", "") if link_el is not None else ""
        guid = (it.findtext(f"{ATOM}id") or link or title).strip()
        summary = _strip_html(it.findtext(f"{ATOM}summary") or "")
        items.append(FeedItem(feed_name, guid, title, link, summary))
    return items


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


def _has_any(text: str, keywords: list[str]) -> bool:
    low = text.lower()
    return any(re.search(r"(?<!\w)" + re.escape(k.lower()) + r"(?!\w)", low) for k in keywords)


def matches(text: str, keywords: list[str] | None) -> bool:
    """Brak listy = pasuje wszystko."""
    return True if keywords is None else _has_any(text, keywords)


def classify_item(rss_cfg: dict, feed_cfg: dict, item: FeedItem) -> dict | None:
    """None = nieinteresujące; inaczej {"business": bool, "error_fare": bool}."""
    text = f"{item.title} {item.summary}"
    if not _has_any(text, rss_cfg["destination_keywords"]):
        return None
    if feed_cfg.get("require_origin_keyword") and not _has_any(text, rss_cfg["origin_keywords"]):
        return None
    if feed_cfg.get("require_keywords") and not _has_any(text, feed_cfg["require_keywords"]):
        return None
    if _has_any(item.title, feed_cfg.get("exclude_keywords", [])):
        return None
    return {
        "business": _has_any(text, rss_cfg.get("business_keywords", [])),
        "error_fare": _has_any(text, rss_cfg.get("error_fare_keywords", [])),
    }


def fetch(feed_cfg: dict, session: requests.Session | None = None) -> list[FeedItem]:
    s = session or requests.Session()
    resp = s.get(feed_cfg["url"], headers=HEADERS, timeout=30)
    resp.raise_for_status()
    return parse_feed(feed_cfg["name"], resp.text)
