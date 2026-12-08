"""Powiadomienia: Telegram (wszystko) i SMS przez SMSAPI.pl (tylko STEAL)."""
from __future__ import annotations

import html
import logging
import unicodedata

import requests

from . import links
from .airlines import airline_name
from .deals import bag_cost, baggage_status, baggage_text, from_elsewhere, is_combo, no_checked_bag
from .db import Database
from .models import Deal, Offer

log = logging.getLogger(__name__)

CABIN_PL = {"economy": "ekonomiczna", "business": "biznes"}


class Telegram:
    """Wysyła wiadomości do Twojego czatu z botem.

    Jeśli nie podasz TELEGRAM_CHAT_ID, wystarczy napisać cokolwiek do bota —
    przy najbliższym uruchomieniu odczytamy ID czatu i zapamiętamy je w bazie.
    """

    def __init__(self, token: str, chat_id: str | None, db: Database,
                 session: requests.Session | None = None):
        self.token = token
        self.db = db
        self.session = session or requests.Session()
        self.chat_id = chat_id or db.get("telegram_chat_id")
        if self.token and not self.chat_id:
            self.chat_id = self._discover_chat_id()

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def _api(self, method: str, **params) -> dict:
        resp = self.session.post(f"https://api.telegram.org/bot{self.token}/{method}",
                                 json=params, timeout=30)
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method}: {data.get('description')}")
        return data

    def _discover_chat_id(self) -> str | None:
        try:
            updates = self._api("getUpdates").get("result", [])
        except Exception as exc:  # noqa: BLE001
            log.warning("Nie udało się odczytać czatu Telegrama: %s", exc)
            return None
        try:
            me = self._api("getMe")["result"]
            log.info("Bot: @%s (%s); oczekujące aktualizacje: %d %s", me.get("username"), me.get("first_name"),
                     len(updates), [sorted(k for k in u if k != "update_id") for u in updates][:5])
        except Exception as exc:  # noqa: BLE001
            log.warning("getMe: %s", exc)
        for upd in reversed(updates):
            msg = upd.get("message") or upd.get("edited_message") or upd.get("my_chat_member") or {}
            chat = msg.get("chat") or {}
            if chat.get("type") == "private" and chat.get("id"):
                chat_id = str(chat["id"])
                self.db.set("telegram_chat_id", chat_id)
                log.info("Zapamiętano czat Telegrama: %s", chat_id)
                return chat_id
        try:
            bot = "@" + self._api("getMe")["result"]["username"]
        except Exception:  # noqa: BLE001
            bot = "swojego bota"
        log.warning("Brak wiadomości do bota — otwórz %s (https://t.me/%s) i napisz /start.",
                    bot, bot.lstrip("@"))
        return None

    def send(self, text: str) -> None:
        if not self.enabled:
            log.info("[Telegram wyłączony] %s", text)
            return
        for chunk in _chunks(text, 3900):
            self._api("sendMessage", chat_id=self.chat_id, text=chunk, parse_mode="HTML",
                      disable_web_page_preview=True)


class SmsApi:
    """SMSAPI.pl — https://www.smsapi.pl (token OAuth z panelu)."""

    def __init__(self, token: str | None, to: str | None, session: requests.Session | None = None):
        self.token = token
        self.to = to
        self.session = session or requests.Session()

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.to)

    def send(self, text: str) -> None:
        if not self.enabled:
            log.info("[SMS wyłączony] %s", text)
            return
        resp = self.session.post(
            "https://api.smsapi.pl/sms.do",
            headers={"Authorization": f"Bearer {self.token}"},
            data={"to": self.to, "message": text, "format": "json", "encoding": "utf-8"},
            timeout=30,
        )
        data = resp.json()
        if resp.status_code != 200 or "error" in data:
            raise RuntimeError(f"SMSAPI: {data}")


# --- formatowanie -------------------------------------------------------------

def _chunks(text: str, size: int) -> list[str]:
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > size and cur:
            parts.append(cur)
            cur = ""
        cur += line + "\n"
    if cur:
        parts.append(cur)
    return parts


def name(cfg: dict, code: str) -> str:
    return cfg.get("names", {}).get(code, code)


# dopełniacz nazw lotnisk wylotu: "z Warszawy", "do Berlina"
GENITIVE = {"WAW": "Warszawy", "WMI": "Warszawy-Modlina", "KRK": "Krakowa", "KTW": "Katowic", "GDN": "Gdańska",
            "WRO": "Wrocławia", "POZ": "Poznania", "BER": "Berlina", "VNO": "Wilna", "PRG": "Pragi",
            "VIE": "Wiednia"}


def name_from(cfg: dict, code: str) -> str:
    return GENITIVE.get(code) or name(cfg, code)


def fmt_duration(minutes: int | None) -> str:
    if not minutes:
        return "?"
    h, m = divmod(int(minutes), 60)
    return f"{h}h {m:02d}m" if m else f"{h}h"


def _stops(n: int | None) -> str:
    if n is None:
        return ""
    return "bez przesiadek" if n == 0 else ("1 przesiadka" if n == 1 else f"{n} przesiadki")


def travel_text(o: Offer) -> str:
    """'tam 10h 40m lotu, 1 przesiadka · z powrotem ...'.

    Uwaga: z porównania lotów bezpośrednich i z przesiadką wynika, że API podaje sam czas w powietrzu
    (bez czekania na przesiadkach), więc długości przesiadki stąd nie znamy.
    """
    if o.duration_to is None and o.duration_back is None:
        return _stops(o.transfers) if o.transfers is not None else ""
    there = ", ".join(x for x in [fmt_duration(o.duration_to) + " lotu", _stops(o.transfers_to)] if x)
    back = ", ".join(x for x in [fmt_duration(o.duration_back) + " lotu", _stops(o.transfers_back)] if x)
    return f"tam {there} · z powrotem {back}"


def carrier_text(cfg: dict, o: Offer, verification=None) -> str:
    if o.cabin == "business" and not o.airline:
        airlines = list(dict.fromkeys((getattr(verification, "airlines", None) or [])
                                      + (getattr(verification, "ret_airlines", None) or [])))
        if airlines:
            return " + ".join(airlines) + " (wg Google Flights)"
        seller = f" Sprzedawca biletu: {o.seller}." if o.seller else ""
        return ("linia nieznana — przy biznesie źródło podaje tylko, kto sprzedaje bilet, nie kto leci."
                f"{seller} Linię pokaże Google Flights (link niżej).")
    name = airline_name(o.airline)
    label = f"{name} ({o.airline})" if name and name != o.airline else o.airline
    if is_combo(cfg, o):
        return f"{label} na 1. odcinku — prawdopodobnie bilety łączone (przesiadka i bagaż na własną rękę)"
    return label


def _transfers(o: Offer) -> str:
    if o.transfers is None:
        return ""
    return "bezpośredni" if o.transfers == 0 else f"przesiadki: {o.transfers}"


def _bag_line(cfg: dict, o: Offer) -> str:
    extra = bag_cost(cfg, o)
    total = f" → z walizką ok. {o.price + extra:.0f} zł" if no_checked_bag(cfg, o) and extra else ""
    head = "<b>Bez walizki rejestrowanej</b> — " if no_checked_bag(cfg, o) else ""
    return f"🧳 {head}{html.escape(baggage_text(cfg, o))}{total}"


def format_deal(cfg: dict, deal: Deal) -> str:
    o = deal.offer
    icon = "🔥 <b>STEAL</b>" if deal.level == "steal" else "👀 Warte uwagi"
    if cfg.get("_abroad"):
        icon = "🌍 " + icon
    dest = html.escape(name(cfg, o.destination))
    lines = [
        f"{icon} · {dest} ({o.destination_airport}) · {CABIN_PL[o.cabin]}",
        f"<b>{o.price:.0f} zł</b> w obie strony · z {html.escape(name_from(cfg, o.origin))} ({o.origin_airport})",
        f"📅 {o.depart:%d.%m} – {o.ret:%d.%m.%Y} ({o.stay_days} dni)",
        f"✈️ {html.escape(carrier_text(cfg, o, deal.verification))}",
    ]
    travel = travel_text(o)
    if travel:
        lines.append(f"⏱ {html.escape(travel)}")
    lines.append(_bag_line(cfg, o))
    if from_elsewhere(cfg, o):
        where = "za granicą — dojazd po Twojej stronie" if cfg.get("_abroad") else "nie z Warszawy"
        lines.append(f"📍 <b>Wylot z {html.escape(name_from(cfg, o.origin))}</b> ({where})")
    pl = cfg.get("_compare", {}).get((o.destination, o.cabin))
    if pl is not None:
        diff = pl - deal.effective_price
        lines.append(f"🇵🇱 z Polski najlepiej {pl:.0f} zł → " +
                     (f"<b>taniej o {diff:.0f} zł</b>" if diff > 0 else f"drożej o {-diff:.0f} zł"))
    lines.append(f"💡 {html.escape(deal.reason)}")
    if deal.verification is not None:
        from .verify import summary_lines
        lines += [html.escape(x) for x in summary_lines(deal.verification, o.price)]
    if deal.alternatives:
        alts = ", ".join(
            f"{a.depart:%d.%m}–{a.ret:%d.%m} {a.price:.0f} zł"
            + ("" if a.origin_airport == o.origin_airport else f" ({a.origin_airport})")
            for a in deal.alternatives
        )
        lines.append(f"Inne terminy: {html.escape(alts)}")
    lines.append(
        f'<a href="{html.escape(links.kiwi(o))}">Kiwi</a> · '
        f'<a href="{html.escape(links.skyscanner(o))}">Skyscanner</a> · '
        f'<a href="{html.escape(links.google_flights(o))}">Google Flights</a>'
        + (f' · <a href="{html.escape(o.link)}">Aviasales</a>' if o.link else "")
    )
    return "\n".join(lines)


def ascii_text(text: str) -> str:
    """SMS bez polskich znaków = 160 znaków zamiast 70."""
    text = text.replace("ł", "l").replace("Ł", "L")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def format_sms(cfg: dict, deal: Deal) -> str:
    o = deal.offer
    cabin = "BIZNES " if o.cabin == "business" else ""
    return ascii_text(
        f"STEAL {cabin}{name(cfg, o.origin_airport)}-{name(cfg, o.destination)} "
        f"{o.price:.0f} zl {o.depart:%d.%m}-{o.ret:%d.%m}. Szczegoly na Telegramie."
    )[:160]
