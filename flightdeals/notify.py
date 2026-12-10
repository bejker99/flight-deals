"""Powiadomienia: Telegram (wszystko) i SMS przez SMSAPI.pl (tylko STEAL)."""
from __future__ import annotations

import html
import logging
import re
import time
import unicodedata
from datetime import datetime, timezone

import requests

from . import links
from .airlines import airline_name
from .deals import airport_change, baggage_status, baggage_text, from_elsewhere, is_combo, is_error_fare, is_self_transfer, no_checked_bag
from .db import Database
from .models import Deal, Offer, age_hours, age_text
from .route import day, leg_text, parse_route, total_minutes
from .route import warnings as route_warnings

log = logging.getLogger(__name__)

CABIN_PL = {"economy": "ekonomiczna", "business": "biznes"}


class Telegram:
    """Wysyła wiadomości do Twojego czatu z botem.

    Jeśli nie podasz TELEGRAM_CHAT_ID, wystarczy napisać cokolwiek do bota -
    przy najbliższym uruchomieniu odczytamy ID czatu i zapamiętamy je w bazie.
    """

    def __init__(self, token: str, chat_id: str | None, db: Database,
                 session: requests.Session | None = None):
        self.token = token
        self.db = db
        self.session = session or requests.Session()
        self.chat_id = chat_id or db.get("telegram_chat_id")
        self.pause = 1.0
        self.last_id: int | None = None  # numer ostatniej wysłanej wiadomości (gdy była w jednym kawałku)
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
            err = RuntimeError(f"Telegram {method}: {data.get('description')}")
            err.retry_after = (data.get("parameters") or {}).get("retry_after")
            raise err
        return data

    def _send_chunk(self, chunk: str, silent: bool = False) -> dict:
        params = dict(chat_id=self.chat_id, text=chunk, parse_mode="HTML", disable_web_page_preview=True)
        if silent:
            params["disable_notification"] = True
        try:
            return self._api("sendMessage", **params)
        except RuntimeError as exc:  # 429 Too Many Requests - Telegram mówi, ile odczekać
            wait = getattr(exc, "retry_after", None)
            if not wait or wait > 60:
                raise
            time.sleep(wait + 1)
            return self._api("sendMessage", **params)

    def edit(self, message_id: int, text: str) -> bool:
        """Zmienia treść wysłanej wiadomości (np. „nieaktualne” na kanale). Edycja nie wysyła powiadomienia."""
        try:
            self._api("editMessageText", chat_id=self.chat_id, message_id=int(message_id), text=text,
                      parse_mode="HTML", disable_web_page_preview=True)
            return True
        except Exception as exc:  # noqa: BLE001
            if "not modified" in str(exc):
                return True
            log.warning("Nie udało się zmienić wiadomości %s: %s", message_id, exc)
            return False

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
        log.warning("Brak wiadomości do bota - otwórz %s (https://t.me/%s) i napisz /start.",
                    bot, bot.lstrip("@"))
        return None

    def send(self, text: str, silent: bool = False) -> bool:
        """Wysyła wiadomość; zwraca True, gdy doszła. Błąd Telegrama nie przerywa całego przebiegu."""
        if not self.enabled:
            log.info("[Telegram wyłączony] %s", text)
            return False
        self.last_id, chunks = None, _chunks(text, 3900, visible_len)
        for i, chunk in enumerate(chunks):
            if i:
                time.sleep(self.pause)  # bez serii wiadomości naraz - Telegram ogranicza tempo
            try:
                data = self._send_chunk(chunk, silent)
                if i == 0 and len(chunks) == 1:  # numer wiadomości - do późniejszej edycji (tylko całe wpisy)
                    self.last_id = ((data or {}).get("result") or {}).get("message_id")
            except Exception as exc:  # noqa: BLE001
                log.error("Nie wysłano wiadomości na Telegram (część %d): %s", i + 1, exc)
                # pierwsza część doszła = wiadomość dotarła; nie wysyłamy jej ponownie przy kolejnym przebiegu
                return i > 0
        return True


class SmsApi:
    """SMSAPI.pl - https://www.smsapi.pl (token OAuth z panelu)."""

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

def visible_len(text: str) -> int:
    """Długość tekstu tak, jak liczy ją Telegram (bez znaczników HTML i adresów linków, w jednostkach UTF-16)."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)).encode("utf-16-le")) // 2


def _chunks(text: str, size: int, measure=len) -> list[str]:
    """Dzieli długą wiadomość: najpierw na granicach bloków (pusta linia - np. między ofertami),
    a dopiero blok dłuższy niż limit - na granicach linii."""
    parts, cur = [], ""
    for block in text.split("\n\n"):
        pieces = [block] if measure(block) <= size else _split_lines(block, size, measure)
        for piece in pieces:
            if cur and measure(cur) + measure(piece) + 2 > size:
                parts.append(cur.rstrip("\n"))
                cur = ""
            cur += piece + "\n\n"
    if cur.strip():
        parts.append(cur.rstrip("\n"))
    return parts


def _split_lines(block: str, size: int, measure=len) -> list[str]:
    parts, cur = [], ""
    for line in block.split("\n"):
        if cur and measure(cur) + measure(line) + 1 > size:
            parts.append(cur.rstrip("\n"))
            cur = ""
        cur += line + "\n"
    if cur:
        parts.append(cur.rstrip("\n"))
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
    """Zapas, gdy nie znamy pełnej trasy: sam czas lotu i liczba przesiadek."""
    if o.duration_to is None and o.duration_back is None:
        return _stops(o.transfers) if o.transfers is not None else ""
    there = ", ".join(x for x in [fmt_duration(o.duration_to) + " w powietrzu", _stops(o.transfers_to)] if x)
    back = ", ".join(x for x in [fmt_duration(o.duration_back) + " w powietrzu", _stops(o.transfers_back)] if x)
    return f"tam {there} · z powrotem {back}"


def route_lines(o: Offer) -> list[str]:
    """Trasa w obie strony z całkowitym czasem podróży i ostrzeżeniami (tekst bez HTML)."""
    r = parse_route(o)
    if r is None:
        t = travel_text(o)
        return [f"⏱ {t}"] if t else []
    return ([f"🛫 Tam: {leg_text(r.out, o.duration_to, o.transfers_to)}",
             f"🛬 Powrót: {leg_text(r.back, o.duration_back, o.transfers_back)}"] + route_warnings(r))


def carrier_text(cfg: dict, o: Offer, verification=None) -> str:
    gap = google_gap(o, verification)
    if o.cabin == "business" and not o.airline and (gap is None or gap < GOOGLE_GAP):  # duża różnica = inny lot
        airlines = list(dict.fromkeys((getattr(verification, "airlines", None) or [])
                                      + (getattr(verification, "ret_airlines", None) or [])))
        if airlines:
            return " + ".join(airlines) + " (wg Google Flights)"
        seller = f" (sprzedaje {o.seller})" if o.seller else ""
        return f"linia nieznana{seller} - sprawdź w Google Flights"
    name = airline_name(o.airline)
    label = f"{name} ({o.airline})" if name and name != o.airline else o.airline
    if is_combo(cfg, o):
        return f"{label} na 1. odcinku - prawdopodobnie bilety łączone (przesiadka i bagaż na własną rękę)"
    return label


def _transfers(o: Offer) -> str:
    if o.transfers is None:
        return ""
    return "bezpośredni" if o.transfers == 0 else f"przesiadki: {o.transfers}"


def _bag_line(cfg: dict, o: Offer) -> str:
    head = "<b>Bez walizki rejestrowanej</b> - " if no_checked_bag(cfg, o) else ""
    return f"🧳 {head}{html.escape(baggage_text(cfg, o))}"


def flags(cfg: dict, o: Offer) -> list[str]:
    """Najważniejsze haczyki w kilku słowach - do pierwszej linii (widać ją na ekranie blokady)."""
    out = []
    if no_checked_bag(cfg, o):
        out.append("bez walizki")
    if is_self_transfer(cfg, o):
        out.append("bilety łączone" + (" ze zmianą lotniska" if airport_change(o) else ""))
    longest = max([m for m in total_minutes(o) if m] or [0])
    if longest >= 24 * 60:
        out.append(f"{longest // 60} h w podróży")
    return out


def combo_text(cfg: dict, o: Offer) -> str:
    """Wyjaśnienie biletów łączonych (bez HTML) albo "" - co to znaczy w praktyce."""
    if not is_self_transfer(cfg, o):
        return ""
    change = airport_change(o)
    where = (f"; po drodze zmiana lotniska ({change}) - sam dojeżdżasz między lotniskami" if change and change != "po drodze"
             else "; po drodze zmiana lotniska - sam dojeżdżasz między lotniskami" if change else "")
    return ("🧩 Bilety łączone: każdy odcinek to osobny bilet - gdy pierwszy lot się spóźni, następny przepada "
            "bez zwrotu, bagaż odbierasz i nadajesz sam; na przesiadkę zaplanuj min. 3-4 h" + where)


def via_home(cfg: dict, o: Offer) -> str | None:
    """Lot z zagranicy z przesiadką w Polsce - kusi, żeby wsiąść dopiero tam, ale wtedy linia anuluje resztę biletu."""
    r = parse_route(o)
    if not r:
        return None
    home = set(cfg["origins"].get("main", []) + ["WAW", "WMI", "KRK", "KTW", "GDN", "WRO", "POZ"])
    hit = next((a for a in r.out.airports[1:-1] if a in home), None)
    return hit


def headline(cfg: dict, deal: Deal) -> str:
    """Pierwsza linia - widoczna na ekranie blokady: co, za ile, skąd, kiedy."""
    o = deal.offer
    icon = "🔥 <b>STEAL</b>" if deal.level == "steal" else "👀"
    biz = " biznes" if o.cabin == "business" else ""
    frm = f" · z {html.escape(name_from(cfg, o.origin))}" if from_elsewhere(cfg, o) else ""
    fl = flags(cfg, o)
    extra = f" · ⚠️ {html.escape(', '.join(fl))}" if fl else ""
    return (f"{icon} <b>{html.escape(name(cfg, o.destination))}{biz} {o.price:.0f} zł</b>{frm} · "
            f"{o.depart:%d.%m}-{o.ret:%d.%m}{extra}")


def price_diff(alt: float, best: float) -> str:
    d = alt - best
    return f"+{d:.0f}" if d >= 0 else f"taniej o {-d:.0f}"


def _alt_text(cfg: dict, label: str, alt: Offer, best: Offer) -> str:
    frm = f", z {html.escape(alt.origin_airport)}" if from_elsewhere(cfg, alt) else ""
    return (f"{label}: <b>{alt.price:.0f} zł</b> ({price_diff(alt.price, best.price)}) - "
            f"{html.escape(carrier_text(cfg, alt))}, {alt.depart:%d.%m}-{alt.ret:%d.%m}{frm}")


def format_deal(cfg: dict, deal: Deal, now: datetime | None = None) -> str:
    o = deal.offer
    lines = [
        ("⚡ <b>MOŻLIWY BŁĄD CENOWY</b> - zwykle dużo drożej, może zniknąć w minuty\n" if is_error_fare(cfg, deal) else "")
        + ("🌍 " if cfg.get("_abroad") else "") + headline(cfg, deal),
        f"📅 {day(o.depart)} - {day(o.ret)}.{o.ret:%Y} ({o.stay_days} dni) · bilet w obie strony, "
        f"{html.escape(o.origin_airport)} → {html.escape(o.destination_airport)}",
        f"✈️ {html.escape(carrier_text(cfg, o, deal.verification))}",
    ]
    lines += [html.escape(x) for x in route_lines(o)]
    ct = combo_text(cfg, o)
    if ct:
        lines.append(f"<b>{html.escape(ct.split(':', 1)[0])}</b>:{html.escape(ct.split(':', 1)[1])}")
        if deal.combo_alt is not None and not any(deal.combo_alt is x for x in (deal.bag_alt, deal.home_alt)):
            lines.append(_alt_text(cfg, "   na jednym bilecie najtaniej", deal.combo_alt, o))
    lines.append(_bag_line(cfg, o))
    same_alt = deal.bag_alt is not None and deal.bag_alt is deal.home_alt
    if deal.bag_alt is not None:
        parts = ["z walizką w cenie"] + (["z Warszawy"] if same_alt else []) + (
            ["na jednym bilecie"] if deal.bag_alt is deal.combo_alt else [])
        label = "   " + (", ".join(parts[:-1]) + " i " + parts[-1] if len(parts) > 1 else parts[0]) + " najtaniej"
        lines.append(_alt_text(cfg, label, deal.bag_alt, o))
    if from_elsewhere(cfg, o):
        where = "za granicą - dojazd po Twojej stronie" if cfg.get("_abroad") else "nie z Warszawy"
        lines.append(f"📍 <b>Wylot z {html.escape(name_from(cfg, o.origin))}</b> ({where})")
        if deal.home_alt is not None and not same_alt:
            lines.append(_alt_text(cfg, "   z Warszawy najtaniej", deal.home_alt, o))
    if cfg.get("_abroad") and via_home(cfg, o):
        lines.append(f"⚠️ przesiadka w Polsce ({html.escape(via_home(cfg, o))}) - nie da się wsiąść dopiero tam: "
                     "pominięcie pierwszego odcinka anuluje resztę biletu")
    pl = cfg.get("_compare", {}).get((o.destination, o.cabin))
    if pl is not None:
        diff = pl - deal.effective_price
        lines.append(f"🇵🇱 z Polski najtaniej {pl:.0f} zł → " +
                     (f"<b>taniej o {diff:.0f} zł</b>" if diff > 0 else f"drożej o {-diff:.0f} zł"))
    lines.append(f"💡 {html.escape(deal.reason)}")
    v = deal.verification
    lines += [html.escape(x) for x in price_lines(o, v, short=True, now=now,
                                                  stale_hours=cfg.get("freshness", {}).get("stale_hours", STALE_HOURS))]
    if v is not None and v.price is not None:
        from .verify import summary_lines
        lines += [html.escape(x) for x in summary_lines(v, o.price)[1:]]  # linie, godziny przesiadek, ocena ceny
    if deal.alternatives:
        alts = ", ".join(
            f"{a.depart:%d.%m}-{a.ret:%d.%m} {a.price:.0f} zł"
            + ("" if a.origin_airport == o.origin_airport else f" ({a.origin_airport})")
            + (" ⚠️ ponad dobę" if any(m and m >= 24 * 60 for m in total_minutes(a)) else "")
            for a in deal.alternatives
        )
        lines.append(f"📆 Inne terminy: {html.escape(alts)}")
    g_price = f" {v.price:.0f} zł" if v is not None and v.price is not None else ""
    lines.append(
        f'<a href="{html.escape(links.aviasales(o))}">▶ Aviasales {o.price:.0f} zł</a> · '
        f'<a href="{html.escape(links.google_flights(o))}">Google Flights{g_price}</a> · bez ceny: '
        f'<a href="{html.escape(links.kiwi(o))}">Kiwi</a> · '
        f'<a href="{html.escape(links.skyscanner(o))}">Skyscanner</a>'
    )
    return "\n".join(lines)


GOOGLE_GAP = 0.30  # Google drożej o >= 30% → tańsza cena ze źródła prawdopodobnie już nieaktualna


def google_gap(o: Offer, v) -> float | None:
    """O ile (ułamek) Google Flights jest drożej niż cena ze źródła; None, gdy nie sprawdzano."""
    if v is None or getattr(v, "price", None) is None or not o.price:
        return None
    return v.price / o.price - 1


STALE_HOURS = 72  # domyślnie; w config.toml: [freshness] stale_hours


def is_stale(o: Offer, now: datetime | None = None, stale_hours: float = STALE_HOURS) -> bool:
    h = age_hours(o, now or datetime.now(timezone.utc))
    return h is not None and h > stale_hours


def price_lines(o: Offer, v, short: bool = False, now: datetime | None = None,
                stale_hours: float = STALE_HOURS) -> list[str]:
    """Ceny dla tych dat według źródeł (bez HTML). `v` - sprawdzenie w Google Flights dla tej oferty albo None."""
    seller = f", sprzedawca {o.seller}" if o.seller else ""
    h = age_hours(o, now or datetime.now(timezone.utc))
    age = f"cena {age_text(h)}" if h is not None else "cena z wyszukiwań z ostatnich dni"
    lines = [f"💰 Aviasales: {o.price:.0f} zł{seller} - {age}"
             + ("" if o.link else " (link otwiera wyszukiwanie tych dat)")]
    if h is not None and h > stale_hours and (v is None or v.price is None):
        lines.append("⚠️ To stara cena - mogła już zniknąć. Sprawdź aktualną w linku.")
    if v is None:
        if not short:
            lines.append("🔎 Google Flights: nie sprawdzano (sprawdzam tylko 🔥 i codziennie Tokio)")
    elif v.price is None:
        lines.append("🔎 Google Flights: brak lotów dla tych dat - oferta mogła zniknąć")
    elif getattr(v, "airline_seen", None) is False:
        lines.append(f"🔎 Google Flights nie pokazuje lotów {airline_name(o.airline)} w te daty - nie potwierdzi tej ceny "
                     f"(Google przez API nie widzi wszystkich taryf; z innymi liniami najtaniej {v.price:.0f} zł)")
    else:
        d = v.price - o.price
        cmp = ("ta sama cena" if abs(d) < 0.03 * o.price
               else f"drożej o {d:.0f} zł" if d > 0 else f"taniej o {-d:.0f} zł")
        when = f", sprawdzone {v.ts[8:10]}.{v.ts[5:7]} {v.ts[11:16]}" if getattr(v, "ts", "") else ""
        lines.append(f"🔎 Google Flights: {v.price:.0f} zł na żywo ({cmp}{when})")
        gap = google_gap(o, v)
        if gap is not None and gap >= GOOGLE_GAP:
            lines.append(f"⚠️ Google pokazuje o {gap:.0%} więcej - cena {o.price:.0f} zł mogła już zniknąć albo Google "
                         "jej nie widzi (przez API nie pokazuje wszystkich taryf, np. linii chińskich). Sprawdź w Aviasales.")
    if not short:
        lines.append("🔗 Kiwi, Skyscanner: cen nie pobieram - przyciski tylko wyszukują te daty")
    return lines


FRESHNESS_NOTE = "ℹ️ Ceny z Aviasales mają do kilku dni (wiek przy cenie) - przed zakupem sprawdź w linku."


def ascii_text(text: str) -> str:
    """SMS bez polskich znaków = 160 znaków zamiast 70."""
    text = text.replace("ł", "l").replace("Ł", "L")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def format_sms(cfg: dict, deal: Deal) -> str:
    o = deal.offer
    cabin = "BIZNES " if o.cabin == "business" else ""
    return ascii_text(
        f"{'BLAD CENOWY?' if is_error_fare(cfg, deal) else 'STEAL'} {cabin}{name(cfg, o.origin)}-{name(cfg, o.destination)} "
        f"{o.price:.0f} zl {o.depart:%d.%m}-{o.ret:%d.%m}. Szczegoly na Telegramie."
    )[:160]
