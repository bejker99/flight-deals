"""Uruchomienie:  python -m flightdeals [run|scan|test]

  run   - zwykłe uruchomienie (RSS zawsze, skan cen co `scan_every_hours`, podsumowanie wieczorem)
  scan  - jak run, ale z wymuszonym skanem cen
  test  - wysyła testową wiadomość na Telegram (i SMS, jeśli skonfigurowany)
  sms-przyklad - SMS dokładnie taki jak przy prawdziwym STEAL (na podstawie aktualnej oferty do Tokio)

Zmienne środowiskowe (sekrety w GitHub → Settings → Secrets and variables → Actions):
  TRAVELPAYOUTS_TOKEN, TELEGRAM_BOT_TOKEN, [TELEGRAM_CHAT_ID], [SMSAPI_TOKEN, SMS_TO]
  CONFIG (domyślnie config.toml), DATA_DIR (domyślnie data)
"""
from __future__ import annotations

import logging
import os
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .app import run
from .db import Database
from .models import Deal
from .notify import SmsApi, Telegram, format_sms

TZ = ZoneInfo("Europe/Warsaw")


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cmd = argv[1] if len(argv) > 1 else "run"
    with open(os.environ.get("CONFIG", "config.toml"), "rb") as f:
        cfg = tomllib.load(f)
    data_dir = Path(os.environ.get("DATA_DIR", "data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(data_dir / "flightdeals.db")
    adb = Database(data_dir / "flightdeals_abroad.db") if cfg.get("abroad", {}).get("enabled") else None
    now = datetime.now(TZ).replace(microsecond=0)
    env = dict(os.environ)
    try:
        if cmd == "test":
            tg = Telegram(env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID"), db)
            if not tg.enabled:
                print("Telegram nieskonfigurowany: dodaj TELEGRAM_BOT_TOKEN i napisz /start do bota.")
                return 1
            ok = tg.send("✅ Test: tracker lotów ma połączenie z Telegramem.")
            sms = SmsApi(env.get("SMSAPI_TOKEN"), env.get("SMS_TO"))
            if sms.enabled:
                sms.send("Test: tracker lotow ma polaczenie z SMSAPI.")
            print("Wysłano wiadomości testowe." if ok else "Telegram nie przyjął wiadomości - szczegóły w logu wyżej.")
            return 0
        if cmd == "sms-przyklad":
            sms = SmsApi(env.get("SMSAPI_TOKEN"), env.get("SMS_TO"))
            prio = (cfg.get("priority") or ["TYO"])[0]
            offers = db.latest_offers(prio, "economy")
            if not sms.enabled or not offers:
                print("Brak konfiguracji SMS albo ofert w bazie.")
                return 1
            o = offers[0]
            text = format_sms(cfg, Deal(level="steal", offer=o, effective_price=o.price, baseline=None, reason=""))
            sms.send(text)
            print("Wysłano przykładowy SMS:", text)
            return 0
        if cmd == "api-probe":  # diagnostyka: jakie pola zwraca Travelpayouts (np. kiedy cena została znaleziona)
            from collections import Counter
            from .travelpayouts import TravelpayoutsClient
            c = TravelpayoutsClient(env["TRAVELPAYOUTS_TOKEN"])
            prio = (cfg.get("priority") or ["TYO"])[0]
            for path, params in [
                ("/aviasales/v3/prices_for_dates", {"origin": "WAW", "destination": prio, "one_way": "false",
                                                    "sorting": "price", "limit": 1000, "currency": "pln"}),
                ("/aviasales/v3/get_latest_prices", {"origin": "WAW", "destination": prio, "one_way": "false",
                                                     "period_type": "year", "trip_class": 1, "sorting": "price",
                                                     "limit": 1000, "currency": "pln"}),
                ("/aviasales/v3/get_latest_prices", {"origin": "WAW", "destination": prio, "one_way": "false",
                                                     "period_type": "year", "trip_class": 0, "sorting": "price",
                                                     "limit": 1000, "currency": "pln"}),
            ]:
                data = c._get(path, params).get("data") or []
                print(f"== {path} trip_class={params.get('trip_class', '-')}: {len(data)} ofert")
                if data:
                    print("pola:", sorted(data[0]))
                    print("przykład:", {k: v for k, v in data[0].items() if k != "link"})
                    found = sorted(str(d.get("found_at", ""))[:13] for d in data if d.get("found_at"))
                    if found:
                        print("found_at od", found[0], "do", found[-1], "| wg dnia:", dict(Counter(f[:10] for f in found)))
            return 0
        if cmd == "discover-probe":  # na sucho: co „gdziekolwiek z Polski” wysłałoby teraz na kanał
            from . import discover
            from .travelpayouts import TravelpayoutsClient
            c = TravelpayoutsClient(env["TRAVELPAYOUTS_TOKEN"])
            items = [i for o in cfg["origins"]["main"] + cfg["origins"].get("secondary", []) for i in c.latest_anywhere(o)]
            finds = discover.find(cfg, db, items, now)
            print(f"Odkrycia: {len(items)} ofert, {len(finds)} okazji")
            for f in finds:
                print("----\n" + discover.post(cfg, f, now))
            return 0
        if cmd == "social-pending":  # kod 0 = są karty do narysowania (workflow instaluje wtedy przeglądarkę)
            from . import carousel, reels, social
            n, r, c = social.pending(db), reels.pending(db), carousel.pending(db)
            print(f"Karty do narysowania: {n}, reelsy: {r}, karuzele: {c}")
            return 0 if n or r or c else 1
        if cmd == "reels-pending":  # kod 0 = jest reels do zrobienia (workflow doinstalowuje wtedy ffmpeg)
            from . import reels
            return 0 if reels.pending(db) else 1
        if cmd == "reel-sample":  # ręcznie (tryb reel-probka): losowy reels na prywatny Telegram, bez publikacji
            from . import reels
            print("Próbka reelsa:", reels.sample(cfg, db, env, now, data_dir))
            return 0
        if cmd == "social-render":
            from . import carousel, reels, social
            n = social.render_pending(cfg, db, data_dir / "ig")
            c = carousel.render_pending(cfg, db, data_dir / "ig")
            r = reels.render_pending(cfg, db, data_dir / "ig", env.get("PEXELS_API_KEY", ""), env.get("PIXABAY_API_KEY", ""))
            social.write_index(cfg, db, data_dir / "ig", now)
            print(f"Narysowano kart: {n}, karuzel: {c}, reelsów: {r}")
            return 0
        if cmd == "ig-seed":  # ręcznie: karta z najświeższej okazji z kanału (opublikuje ją kolejny przebieg)
            from . import social
            print("Karta w kolejce:", social.seed(cfg, db, now) or "brak okazji z ostatnich 24 h")
            db.set("ig_first_seed", now.isoformat(timespec="seconds"))
            return 0
        if cmd == "ig-publish":  # ręcznie: opublikuj gotową kartę teraz (bez skanu cen)
            from . import social
            n = social.publish(cfg, db, env.get("INSTAGRAM_TOKEN", ""), now)
            social.write_index(cfg, db, data_dir / "ig", now)
            for pid, status, info in db.conn.execute("SELECT id, status, info FROM social ORDER BY ts DESC LIMIT 5"):
                print(pid, status, info or "")
            print(f"Opublikowano: {n}" + ("" if n else " (nic nie czekało albo poza godzinami/limitem)"))
            return 0
        if cmd == "threads-auth":  # raz: kod z okna autoryzacji (wejście "code") → token Threads w bazie
            from . import social, threads
            secret, code = env.get("THREADS_APP_SECRET", ""), env.get("THREADS_CODE", "")
            if not secret:
                print("::error::Brak sekretu THREADS_APP_SECRET")
                return 1
            if not code:
                print("Otwórz ten link, zatwierdź i skopiuj kod z paska adresu (po code=):")
                print(threads.auth_url(cfg))
                return 1
            try:
                user = threads.exchange_code(cfg, db, secret, code, now)
            except threads.ThreadsError as exc:
                print(f"::error::Threads: {exc}")
                return 1
            print(f"Połączono z Threads: @{user}. Token zapisany (zaszyfrowany), ważny ~60 dni, odnawiany automatycznie.")
            print("Uzupełnione linki w kartach:", social.backfill_urls(cfg, db, now))
            return 0
        if cmd == "threads-publish":  # ręcznie: opublikuj gotową kartę na Threads teraz (bez skanu cen)
            from . import social, threads
            from . import links
            links.set_affiliate(cfg.get("affiliate", {}).get("aviasales", ""))
            if env.get("TRAVELPAYOUTS_TOKEN"):
                from . import extras
                links.set_partner(extras.Partners(db, env["TRAVELPAYOUTS_TOKEN"], now))
            social.backfill_urls(cfg, db, now)
            try:
                n = threads.publish(cfg, db, env, now)
            except threads.ThreadsError as exc:
                print(f"::error::Threads: {exc}")
                return 1
            for pid, st, info in db.conn.execute("SELECT id, th_status, th_info FROM social ORDER BY ts DESC LIMIT 5"):
                print(pid, st or "-", info or "")
            print(f"Opublikowano na Threads: {n}" + ("" if n else " (nic nie czekało albo poza godzinami/limitem)"))
            return 0
        if cmd == "ig-check":  # czy token działa i ile postów zostało na dobę (nic nie publikuje)
            from . import social
            token = env.get("INSTAGRAM_TOKEN", "")
            if not token:
                print("::error::Brak sekretu INSTAGRAM_TOKEN")
                return 1
            try:
                accs = social._call("GET", "me/assigned_instagram_accounts", token, fields="id,username").get("data")
                print("Konta przypisane do tokenu:", accs)
                acc = social.account_id(cfg, db, token)
                info = social._call("GET", f"{acc}", token, fields="username,followers_count,media_count")
                print("Konto:", info)
                lim = social._call("GET", f"{acc}/content_publishing_limit", token, fields="quota_usage,config")
                print("Limit publikacji:", lim.get("data"))
            except social.InstagramError as exc:
                print(f"::error::Instagram: {exc}")
                return 1
            return 0
        if cmd == "price-probe":  # jednorazowo: typowe ceny nowych kierunków (do progów) i zapytanie „gdziekolwiek”
            from .probe import price_probe
            price_probe(env, cfg, now)
            return 0
        if cmd not in ("run", "scan"):
            print(__doc__)
            return 2
        run(cfg, db, env, now, data_dir / "STATUS.md", force_scan=(cmd == "scan"), abroad_db=adb)
        return 0
    finally:
        db.close()
        if adb is not None:
            adb.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
