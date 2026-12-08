"""Powiadomienia: Telegram (wszystko) i SMS przez SMSAPI.pl (tylko STEAL)."""
from __future__ import annotations

import html
import logging
import unicodedata

import requests

from . import links
from .deals import bag_cost, baggage_status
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


def _transfers(o: Offer) -> str:
    if o.transfers is None:
        return ""
    return "bezpośredni" if o.transfers == 0 else f"przesiadki: {o.transfers}"


def _bag_line(cfg: dict, o: Offer) -> str:
    status = baggage_status(cfg, o)
    if status == "included":
        why = "biznes" if o.cabin == "business" else "linia tradycyjna, zwykle w cenie"
        return f"🧳 Bagaż rejestrowany: {why}"
    extra = bag_cost(cfg, o)
    who = "tania linia" if status == "lowcost" else "najtańsza taryfa zwykle bez bagażu"
    return f"🧳 {who} — z bagażem ok. <b>{o.price + extra:.0f} zł</b> (+{extra:.0f})"


def format_deal(cfg: dict, deal: Deal) -> str:
    o = deal.offer
    icon = "🔥 <b>STEAL</b>" if deal.level == "steal" else "👀 Warte uwagi"
    dest = html.escape(name(cfg, o.destination))
    origin = html.escape(name(cfg, o.origin))
    details = ", ".join(x for x in [o.airline, _transfers(o)] if x)
    lines = [
        f"{icon} · {dest} ({o.destination_airport}) · {CABIN_PL[o.cabin]}",
        f"<b>{o.price:.0f} zł</b> w obie strony · z {origin} ({o.origin_airport})",
        f"📅 {o.depart:%d.%m} – {o.ret:%d.%m.%Y} ({o.stay_days} dni)" + (f" · {html.escape(details)}" if details else ""),
        _bag_line(cfg, o),
        f"💡 {html.escape(deal.reason)}",
    ]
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
