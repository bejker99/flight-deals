"""Sprawdza publiczny kanał Telegram z config.toml ([channel] chat) i (opcjonalnie) wysyła wpis powitalny.

Uruchamiane ręcznie z GitHub Actions (workflow „Kanał Telegram”) — token bota jest tylko w sekretach.
"""
from __future__ import annotations

import json
import os
import sys
import time
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

WELCOME = """👋 <b>Cześć! Tu trafiają okazje na loty z Polski</b>
🌏 <b>Azja</b> — Japonia, Korea, Chiny, Hongkong, Tajlandia, Wietnam; w ekonomicznej i w biznesie.
☀️ <b>Europa</b> — Hiszpania, Włochy, Portugalia, Grecja, Cypr, Malta, Gruzja, Maroko.
🌴 <b>Daleko</b> — Bali, Sri Lanka, Malediwy, Dubaj, Nowy Jork, Cancún.
🎯 <b>Odkrycia</b> — zaskakująco tanie loty z polskich lotnisk dokądkolwiek, spoza tej listy.

🔥 <b>Okazja</b> — wyraźnie poniżej typowej ceny na tej trasie, sprawdzona i świeża.
👀 <b>Warte uwagi</b> (Azja i Daleko) — dobra cena, choć jeszcze nie rekordowa.
📊 Codziennie wieczorem (bez dźwięku) — zestawienie najtańszych aktualnych cen.

🔍 Każda oferta jest sprawdzana automatycznie: kiedy ktoś znalazł tę cenę, czy jest walizka w cenie, ile trwa podróż, czy to nie bilety łączone ze zmianą lotniska. Ostrzeżenia piszę wprost.
⏱️ Tanie bilety znikają szybko — przed zakupem sprawdź cenę w linku.

📈 Wszystkie aktualne ceny i historia: <a href="{site}">{host}</a>
ℹ️ Linki do Aviasales są partnerskie: przy zakupie dostaję małą prowizję, Ty nie płacisz więcej."""


def api(token: str, method: str, **params) -> dict:
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}",
                                 data=json.dumps(params).encode(), headers={"Content-Type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:  # Telegram zwraca opis błędu w treści
            return json.load(e)
        except urllib.error.URLError as e:  # nie udało się połączyć — zapytanie nie wyszło, można ponowić
            print(f"Telegram {method}: {e.reason} — ponawiam")
            time.sleep(5 * (attempt + 1))
    return {"ok": False, "description": "brak połączenia z Telegramem"}


def main() -> int:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    chat = cfg.get("channel", {}).get("chat", "")
    site = cfg["notify"].get("dashboard_url", "")
    if not token or not chat:
        print("::error::Brak TELEGRAM_BOT_TOKEN albo [channel] chat w config.toml")
        return 1
    me = api(token, "getMe")["result"]
    info = api(token, "getChat", chat_id=chat)
    if not info.get("ok"):
        print(f"::error::Bot nie widzi kanału {chat}: {info.get('description')}")
        return 1
    member = api(token, "getChatMember", chat_id=chat, user_id=me["id"]).get("result", {})
    can_post = member.get("status") == "administrator" and member.get("can_post_messages")
    print(f"Kanał: {info['result'].get('title')} ({chat}, nr {info['result'].get('id')}); "
          f"bot @{me['username']}: {member.get('status')}, "
          f"publikowanie: {'tak' if can_post else 'NIE'}")
    if not can_post:
        print("::error::Bot nie jest administratorem kanału z prawem publikowania wiadomości")
        return 1
    edit = os.environ.get("EDIT_ID", "").strip()
    if edit:  # podmiana treści wpisu powitalnego (tylko wpis bota o tym numerze)
        text = WELCOME.format(site=site, host=urllib.parse.urlparse(site).netloc or site)
        res = api(token, "editMessageText", chat_id=chat, message_id=int(edit), text=text, parse_mode="HTML",
                  disable_web_page_preview=True)
        print(f"Wpis nr {edit}:", "zaktualizowany" if res.get("ok") else f"błąd — {res.get('description')}")
        return 0 if res.get("ok") else 1
    if os.environ.get("POST_WELCOME") == "true":
        text = WELCOME.format(site=site, host=urllib.parse.urlparse(site).netloc or site)
        res = api(token, "sendMessage", chat_id=chat, text=text, parse_mode="HTML", disable_web_page_preview=True)
        if not res.get("ok"):
            print(f"::error::Wpis powitalny: {res.get('description')}")
            return 1
        mid = res["result"]["message_id"]
        pin = api(token, "pinChatMessage", chat_id=chat, message_id=mid, disable_notification=True)
        print(f"Wpis powitalny wysłany (nr {mid}), przypięty: {'tak' if pin.get('ok') else pin.get('description')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
