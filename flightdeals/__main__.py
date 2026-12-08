"""Uruchomienie:  python -m flightdeals [run|scan|test]

  run   — zwykłe uruchomienie (RSS zawsze, skan cen co `scan_every_hours`, podsumowanie wieczorem)
  scan  — jak run, ale z wymuszonym skanem cen
  test  — wysyła testową wiadomość na Telegram (i SMS, jeśli skonfigurowany)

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
from .notify import SmsApi, Telegram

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
            print("Wysłano wiadomości testowe." if ok else "Telegram nie przyjął wiadomości — szczegóły w logu wyżej.")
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
