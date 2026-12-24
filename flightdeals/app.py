"""Główna logika jednego uruchomienia (odpalane przez GitHub Actions według harmonogramu z tracker.yml)."""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
import html
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from . import dashboard, carousel, discover, kapitan, extras, links, personal, posts, public, reels, report, rss, social, threads
from .db import Database
from .deals import (LEVEL_ORDER, classify, effective_price, find_deal, is_error_fare, is_valid, no_checked_bag,
                    abroad_saving_ok, steal_blocker, too_long_for_steal, typical_price)
from .models import Deal, Offer, age_hours, age_text
from .notify import (CABIN_PL, FRESHNESS_NOTE, GOOGLE_GAP, STALE_HOURS, SmsApi, google_gap, is_stale, Telegram, ascii_text,
                     format_deal, format_sms, name, name_from)
from .travelpayouts import TravelpayoutsClient, TravelpayoutsError
from .verify import Verifier

log = logging.getLogger(__name__)

KEEP_PER_ROUTE = 20          # ile najtańszych ofert na kierunek+klasę zapisujemy w historii
REALERT_AFTER_DAYS = 7       # po tylu dniach ta sama okazja może przyjść znowu
WARNING_COOLDOWN_HOURS = 12


class AuthError(RuntimeError):
    pass


MAX_FAILS_IN_ROW = 8  # awaria API: każde zapytanie to ~30 s ponowień, a przebieg ma limit 20 min


# --- skan cen ----------------------------------------------------------------

def scan(cfg: dict, db: Database, client: TravelpayoutsClient, now: datetime) -> tuple[list[Deal], list[str], int]:
    origins = list(cfg["origins"]["main"]) + list(cfg["origins"].get("secondary", []))
    deals: list[Deal] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=cfg.get("scan_workers", 6)) as pool:
        _scan_groups(cfg, db, client, now, pool, origins, deals, errors, counter := {"found": 0, "failed": 0})
    if counter["failed"] >= MAX_FAILS_IN_ROW:
        errors.append(f"Przerwano skan po {counter['failed']} błędach z rzędu - API Travelpayouts chyba nie działa")
    return deals, errors, counter["found"]


def _scan_groups(cfg, db, client, now, pool, origins, deals, errors, counter) -> None:
    today = now.date()
    hist = cfg["history"]
    found = 0
    failed_in_row = 0
    for gkey, group in cfg["groups"].items():
        if failed_in_row >= MAX_FAILS_IN_ROW:
            break
        for dest in group["destinations"]:
            if failed_in_row >= MAX_FAILS_IN_ROW:
                break
            for cabin in group["cabins"]:
                fetch = client.economy_round_trips if cabin == "economy" else client.business_round_trips
                offers = []
                route_errors = 0
                if failed_in_row >= MAX_FAILS_IN_ROW:
                    route_errors += 1
                    break
                route_origins = group.get("origins", origins)  # grupa może mieć własne lotniska (np. dalekie: WAW, KRK)

                def one(origin, fetch=fetch, dest=dest, gkey=gkey):
                    try:
                        return fetch(origin, dest, gkey), None
                    except Exception as exc:  # noqa: BLE001 - błąd obsługujemy niżej, po kolei
                        return [], exc

                # lotniska jednej trasy naraz: odpowiedź API trwa ~2 s, po kolei skan nie mieścił się w 20 min
                for origin, (got, exc) in zip(route_origins, pool.map(one, route_origins)):
                    if exc is None:
                        offers += got
                        failed_in_row = 0
                    elif isinstance(exc, TravelpayoutsError):
                        failed_in_row += 1
                        if "token" in str(exc):
                            raise AuthError(str(exc)) from exc
                        errors.append(f"{origin}-{dest} {cabin}: {exc}")
                        route_errors += 1
                    else:  # jedna zła odpowiedź nie może zatrzymać skanu
                        failed_in_row += 1
                        log.error("Nieoczekiwany błąd %s-%s %s: %r", origin, dest, cabin, exc)
                        errors.append(f"{origin}-{dest} {cabin}: {type(exc).__name__}: {exc}")
                        route_errors += 1
                valid = [o for o in offers if is_valid(cfg, o, today)]
                found += len(valid)
                baseline = db.baseline(dest, cabin, today, hist["window_days"], hist["min_days"])
                typical = typical_price(cfg, db, dest, cabin, today)
                if valid:
                    ranked = sorted(valid, key=lambda o: effective_price(cfg, o))
                    keep = ranked[:KEEP_PER_ROUTE]
                    # plus najtańsza z walizką w cenie i najtańsza z Warszawy - do porównań na dashboardzie
                    for pick in (lambda o: not no_checked_bag(cfg, o), lambda o: o.origin in cfg["origins"]["main"]):
                        extra = next((o for o in ranked if pick(o)), None)
                        if extra is not None and extra not in keep:
                            keep.append(extra)
                    # plus najtańsza z każdego lotniska - do osobistych alertów („z Gdańska do 500 zł”)
                    for org in dict.fromkeys(o.origin for o in ranked):
                        extra = next(o for o in ranked if o.origin == org)
                        if extra not in keep:
                            keep.append(extra)
                    db.add_observations(now, [(o, effective_price(cfg, o)) for o in keep])
                    db.update_daily_min(today, dest, cabin, effective_price(cfg, ranked[0]))
                by_month: dict[str, Offer] = {}
                for o in sorted(valid, key=lambda o: effective_price(cfg, o)):  # pierwsza w miesiącu = najtańsza
                    by_month.setdefault(o.depart.strftime("%Y-%m"), o)
                if not route_errors:  # przy błędach (dane niepełne) zostawiamy poprzedni obraz miesięcy
                    db.set_month_min(dest, cabin, now, [  # pusty skan czyści stare dane
                        (m, effective_price(cfg, o), o.price, o.depart.isoformat(), o.ret.isoformat(),
                         o.origin_airport, int(no_checked_bag(cfg, o)), int(too_long_for_steal(cfg, o)))
                        for m, o in sorted(by_month.items())])
                if valid:
                    log.info("%s %-8s ofert: %4d (z %4d), najtaniej %.0f zł (efekt. %.0f)%s", dest, cabin,
                             len(valid), len(offers), ranked[0].price, effective_price(cfg, ranked[0]),
                             f", typowo {baseline:.0f}" if baseline else "")
                else:
                    log.info("%s %-8s brak ofert (surowych: %d)", dest, cabin, len(offers))
                deal = find_deal(cfg, gkey, dest, cabin, valid, baseline, typical)
                if deal:
                    deals.append(deal)
    counter["found"], counter["failed"] = found, failed_in_row


def should_alert(cfg: dict, db: Database, deal: Deal, now: datetime) -> bool:
    key = f"{deal.offer.cabin}|{deal.offer.destination}"
    row = db.conn.execute("SELECT level, price, ts FROM alerts WHERE key = ?", (key,)).fetchone()
    if row is None:
        return True
    prev_level, prev_price, prev_ts = row
    if now - datetime.fromisoformat(prev_ts) > timedelta(days=REALERT_AFTER_DAYS):
        return True
    if LEVEL_ORDER[deal.level] > LEVEL_ORDER.get(prev_level, 0):
        return True
    if LEVEL_ORDER[deal.level] < LEVEL_ORDER.get(prev_level, 0):
        # np. STEAL (krótka podróż) zniknął i została tańsza, ale długa 👀 - była już w "innych terminach";
        # bez tego STEAL i 👀 mogłyby przychodzić na zmianę co skan
        return False
    # ponownie tylko przy wyraźnym spadku: ≥ 5% i co najmniej 20 zł (5% od 125 zł to tylko 6 zł)
    drop = max(prev_price * cfg["notify"]["realert_drop"], cfg["notify"].get("realert_min_pln", 20))
    return deal.offer.price <= prev_price - drop


def confirmed_steal(cfg: dict, deal: Deal) -> bool:
    """Czy STEAL nadal jest STEAL po aktualnej cenie z Google Flights."""
    v = deal.verification
    if v is None:
        return True  # nie sprawdzono (brak SerpApi albo wyczerpany limit) - nie blokujemy SMS-a
    if v.price is None or v.airline_seen is False:  # Google nie widzi tej linii - nie potwierdza ani nie podważa
        return not cfg.get("verify", {}).get("sms_requires_verification")
    eff = deal.effective_price - deal.offer.price + v.price
    level, _ = classify(cfg, deal.offer.group, deal.offer.destination, deal.offer.cabin, eff, deal.baseline,
                        deal.typical, too_long_for_steal(cfg, deal.offer), steal_blocker(cfg, deal.offer))
    return level == "steal"


def apply_verification(cfg: dict, deal: Deal) -> None:
    """STEAL, którego Google Flights nie potwierdza (tam wyraźnie drożej) → tylko 👀 z wyjaśnieniem."""
    v = deal.verification
    if deal.level != "steal" or v is None or v.price is None or v.airline_seen is False:
        return
    gap = google_gap(deal.offer, v)
    if gap is not None and gap >= GOOGLE_GAP and not confirmed_steal(cfg, deal):
        deal.level = "good"
        deal.reason += (f" - ale Google Flights pokazuje najtaniej {v.price:.0f} zł (cena mogła zniknąć albo Google "
                        "jej nie widzi), więc STEAL niepotwierdzony")


def apply_freshness(cfg: dict, deal: Deal, now: datetime) -> None:
    """Stara cena (sprzed > stale_hours) może być STEAL tylko, gdy Google Flights ją potwierdza.
    Aviasales trzyma ceny do ~7 dni - bez tego alarm (i SMS) mógłby przyjść o bilet, którego już nie ma."""
    limit = cfg.get("freshness", {}).get("stale_hours")
    h = age_hours(deal.offer, now)
    if deal.level != "steal" or not limit or h is None or h <= limit:
        return
    v = deal.verification
    if v is not None and v.price is not None and v.airline_seen is not False and confirmed_steal(cfg, deal):
        return
    deal.level = "good"
    deal.reason += f" - ale to cena {age_text(h)}, a Google Flights jej nie potwierdził, więc STEAL niepotwierdzony"


def channel_wants(cfg: dict, deal: Deal, now: datetime) -> bool:
    """Czy okazja idzie też na publiczny kanał. [channel] levels mówi, które poziomy z której grupy
    (np. Azja: 🔥 i 👀, Europa: tylko 🔥). 🔥 - potwierdzony jak do SMS-a; 👀 - tylko świeża cena."""
    ch = cfg.get("channel", {})
    if not ch.get("chat") or cfg.get("_abroad") or deal.offer.cabin not in ch.get("cabins", ["economy", "business"]):
        return False
    if deal.level not in ch.get("levels", {}).get(deal.offer.group, []):
        return False
    if deal.level == "steal":
        return confirmed_steal(cfg, deal)
    return not is_stale(deal.offer, now, cfg.get("freshness", {}).get("stale_hours", STALE_HOURS))


def channel_post(cfg: dict, deal: Deal, now: datetime) -> str:
    """Wpis 🔥 na publiczny kanał - krótki format (public.py), nie Twój szczegółowy alert."""
    return public.deal_post(cfg, deal, now, dashboard.page_for_group(deal.offer.group))


def channel_batch(cfg: dict, deals: list[Deal], now: datetime) -> str:
    """Kilka 👀 z jednej grupy w jednym wpisie."""
    return public.batch_post(cfg, deals, now, dashboard.page_for_group(deals[0].offer.group))


def _track(db: Database, channel, text: str, deals: list[Deal], cfg: dict, now: datetime) -> None:
    """Zapamiętaj wpis na kanale (do oznaczania „nieaktualne” i statystyk) - dodatek, nie może zatrzymać wysyłki."""
    msg_id = getattr(channel, "last_id", None)
    try:
        posts.track(db, msg_id, text, [(d, public.title(cfg, d)) for d in deals], now)
    except Exception as exc:  # noqa: BLE001
        log.warning("Zapis wpisu z kanału: %s", exc)
    d = deals[0]
    hint = (f"{name(cfg, d.offer.destination)} za {d.offer.price:.0f} zł w obie strony ✈️" if len(deals) == 1
            else "Tanie loty z Polski ✈️ " + ", ".join(f"{name(cfg, x.offer.destination)} {x.offer.price:.0f} zł" for x in deals[:3]))
    posts.share_button(cfg, channel, msg_id, hint)


def dispatch(cfg: dict, db: Database, deals: list[Deal], tg: Telegram, sms: SmsApi, now: datetime,
             verifier: Verifier | None = None, channel: Telegram | None = None) -> list[Deal]:
    """Wysyła nowe okazje. Okazję zapisujemy jako wysłaną dopiero, gdy wiadomość faktycznie doszła."""
    sent = []
    prio = cfg.get("priority", [])
    group_order = list(cfg.get("_all_groups", cfg["groups"]))
    # ⚡ błąd cenowy pierwszy - dostaje limit Google Flights i kanał, zanim zjedzą je zwykłe okazje
    deals = sorted(deals, key=lambda d: (not is_error_fare(cfg, d), d.offer.destination not in prio, -LEVEL_ORDER[d.level],
                                         group_order.index(d.offer.group) if d.offer.group in group_order else 9,
                                         d.effective_price))
    if not tg.enabled:
        # bez Telegrama nic nie wysyłamy - i nie zapamiętujemy, żeby okazje przyszły, gdy go podłączysz
        for deal in deals:
            log.info("Okazja (niewysłana): %s %s %.0f zł - %s", deal.level, deal.offer.destination,
                     deal.offer.price, deal.reason)
        return []
    use_google = verifier is not None and verifier.enabled
    if use_google:  # STEAL już sprawdzony w Google (ostatnie ~20 h): ocena jak po sprawdzeniu - bez nowych zapytań
        for deal in deals:
            if deal.level == "steal":
                cached = verifier.cached(deal.offer, verifier.cfg.get("cache_hours", 20), now)
                if cached is not None:
                    deal.verification = cached
                    apply_verification(cfg, deal)
    new = [d for d in deals if should_alert(cfg, db, d, now)]
    for deal in new:  # limit Google Flights tylko na STEAL (od SMS-a zależy, czy cena się potwierdza)
        if deal.level == "steal" and use_google and deal.verification is None:
            # 1 zapytanie (cena + lot tam); szczegóły powrotu tylko, gdy okazja się potwierdzi i idzie na kanał
            deal.verification = verifier.verify(deal.offer, now, with_return=False)
            apply_verification(cfg, deal)
            if deal.level == "steal" and channel is not None and channel_wants(cfg, deal, now):
                if verifier.add_return(deal.offer, deal.verification, now):
                    apply_verification(cfg, deal)  # cena za dokładnie te loty mogła się minimalnie zmienić
    downgraded = False
    for deal in deals:
        was = deal.level
        apply_freshness(cfg, deal, now)
        downgraded |= deal.level != was
    if downgraded:  # po obniżeniu do 👀 może się okazać, że to już było wysłane
        new = [d for d in new if should_alert(cfg, db, d, now)]

    def record(deal: Deal) -> None:
        db.record_alert(f"{deal.offer.cabin}|{deal.offer.destination}", deal.level, deal.offer.price, now)
        sent.append(deal)

    goods = []
    for deal in new:
        if deal.level != "steal":
            goods.append(deal)
            continue
        if tg.send(format_deal(cfg, deal, now) + "\n\n" + FRESHNESS_NOTE):
            record(deal)
            if channel is not None and channel.enabled and channel_wants(cfg, deal, now):
                text = channel_post(cfg, deal, now)
                quiet = not posts.loud(cfg, db, now, is_error_fare(cfg, deal))
                if channel.send(text, silent=quiet):  # błąd kanału nie blokuje Twoich alertów
                    _track(db, channel, text, [deal], cfg, now)
                    social.enqueue(cfg, db, social.deal_payload(cfg, deal), now)
            if deal.offer.group in cfg["notify"].get("sms_groups", [deal.offer.group]) and confirmed_steal(cfg, deal):
                send_sms(cfg, db, sms, format_sms(cfg, deal), now)
    # 👀 zbiorczo - osobna wiadomość dla każdej grupy (Azja, potem Europa), żeby się nie mieszały
    for gkey in dict.fromkeys(d.offer.group for d in goods):
        batch = [d for d in goods if d.offer.group == gkey]
        url = cfg["notify"].get("dashboard_url")
        if url and not cfg.get("_abroad"):  # link prosto do właściwej zakładki
            url = url.rstrip("/") + "/" + dashboard.page_for_group(gkey)
        footer = f'\n\n{FRESHNESS_NOTE}' + (f'\n<a href="{html.escape(url)}">📈 Dashboard</a>' if url else "")
        gname = html.escape(cfg["groups"][gkey]["name"])
        title = ("🌍 <b>Z zagranicy - nowe okazje</b>" if cfg.get("_abroad")
                 else f"✈️ <b>Nowe okazje · {gname}</b>")
        summary = " · ".join(f"{html.escape(name(cfg, d.offer.destination))}"
                             f"{' biznes' if d.offer.cabin == 'business' else ''} {d.offer.price:.0f}" for d in batch)
        body = "\n\n".join(format_deal(cfg, d, now) for d in batch)
        if tg.send(f"{title}: {summary}\n\n{body}{footer}"):
            for deal in batch:
                record(deal)
            public = [d for d in batch if channel is not None and channel.enabled and channel_wants(cfg, d, now)]
            text = channel_batch(cfg, public, now) if public else ""
            if public and channel.send(text, silent=True):  # 👀 zawsze bez dźwięku
                _track(db, channel, text, public, cfg, now)
                for deal in public:
                    social.enqueue(cfg, db, social.deal_payload(cfg, deal), now)
    return sent


def verify_priority(cfg: dict, db: Database, verifier: Verifier, now: datetime) -> None:
    """Raz na priority_every_days dni: sprawdź w Google Flights najlepszą ofertę dla kierunków priorytetowych (np. Tokio).
    Uruchamiane PRZED okazjami, żeby limit zapytań nie zjadły zwykłe "warte uwagi"."""
    if not verifier.enabled or not cfg.get("verify", {}).get("priority_daily", True):
        return
    every = int(cfg.get("verify", {}).get("priority_every_days", 1))
    last = db.get("priority_verify_day")
    if last and (now.date() - date.fromisoformat(last)).days < every:
        return  # sprawdzone dziś (albo, przy co 2 dni, wczoraj)
    done = True
    for dest in cfg.get("priority", []):
        for cabin in cfg.get("verify", {}).get("priority_daily_cabins", ["economy"]):
            offers = db.latest_offers(dest, cabin)
            if not offers:
                continue
            gkey = next((g for g, grp in cfg["groups"].items() if dest in grp["destinations"]), None)
            hist = cfg["history"]
            deal = gkey and find_deal(cfg, gkey, dest, cabin, offers,
                                      db.baseline(dest, cabin, now.date(), hist["window_days"], hist["min_days"]),
                                      typical_price(cfg, db, dest, cabin, now.date()))
            target = deal.offer if deal else offers[0]  # ta sama oferta, którą pokazuje karta i alert
            if verifier.verify(target, now) is None and verifier.over_budget:
                done = False  # limit - spróbujemy w następnym przebiegu (brak wyników w Google to też odpowiedź)
    if done:
        db.set("priority_verify_day", now.date().isoformat())


def send_sms(cfg: dict, db: Database, sms: SmsApi, text: str, now: datetime) -> None:
    if not sms.enabled:
        return
    if db.sms_count(now.date()) >= cfg["notify"]["max_sms_per_day"]:
        log.info("Limit SMS na dziś wyczerpany: %s", text)
        return
    text = ascii_text(text)[:160]  # bez polskich znaków: 1 SMS = 160 znaków (z nimi tylko 70)
    try:
        sms.send(text)
        db.record_sms(now, text)
    except Exception as exc:  # noqa: BLE001
        log.error("SMS nie wysłany: %s", exc)


# --- RSS -----------------------------------------------------------------------

def check_rss(cfg: dict, db: Database, tg: Telegram, sms: SmsApi, now: datetime,
              session=None) -> tuple[int, list[str]]:
    rss_cfg = cfg.get("rss", {})
    errors, sent = [], 0
    for feed in rss_cfg.get("feeds", []):
        try:
            items = rss.fetch(feed, session)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"RSS {feed['name']}: {exc}")
            continue
        init_key = f"rss_init:{feed['name']}"
        first_time = db.get(init_key) is None  # przy pierwszym odczycie nie zalewamy starymi wpisami
        for item in items:
            if db.rss_is_seen(item.guid):
                continue
            info = None if first_time else rss.classify_item(rss_cfg, feed, item)
            if not info:
                db.rss_mark_seen(item.guid, now)
                continue
            tags = []
            if info["error_fare"]:
                tags.append("🚨 BŁĄD TARYFOWY")
            if info["business"]:
                tags.append("💺 biznes")
            head = " · ".join(tags + [f"📰 {html.escape(item.feed)}"])
            if not tg.send(f"{head}\n<b>{html.escape(item.title)}</b>\n{html.escape(item.link)}"):
                continue  # nie doszło - spróbujemy przy następnym przebiegu
            db.rss_mark_seen(item.guid, now)
            sent += 1
            if info["error_fare"] and rss.matches(f"{item.title} {item.summary}", rss_cfg.get("sms_keywords")):
                send_sms(cfg, db, sms, f"BLAD TARYFOWY ({item.feed}): {item.title}"[:160], now)
        db.set(init_key, now.isoformat(timespec="seconds"))
    return sent, errors


# --- podsumowania ------------------------------------------------------------------

def abroad_config(cfg: dict) -> dict | None:
    """Konfiguracja "wylot z zagranicy": tylko wybrane grupy i lotniska z [abroad],
    bez SerpApi (oszczędzamy limit) i bez SMS."""
    ab = cfg.get("abroad", {})
    if not ab.get("enabled") or not ab.get("airports"):
        return None
    c = copy.deepcopy({k: v for k, v in cfg.items() if not k.startswith("_")})
    c["groups"] = {k: {kk: vv for kk, vv in v.items() if kk != "origins"}  # tu wylot tylko z lotnisk za granicą
                   for k, v in cfg["groups"].items() if k in ab.get("groups", list(cfg["groups"]))}
    c["origins"] = {"main": [], "secondary": list(ab["airports"])}
    c["verify"] = {**cfg.get("verify", {}), "enabled": False}
    url = cfg["notify"].get("dashboard_url")
    if url:
        c["notify"]["dashboard_url"] = url.rstrip("/") + "/" + dashboard.ABROAD_PAGE
    c["_abroad"] = True
    c["_all_groups"] = cfg["groups"]  # do zakładek na górze strony
    return c


def poland_prices(cfg: dict, db: Database) -> dict:
    """{(kierunek, klasa): najtańszy bilet z Polski} - do porównań z wylotem z zagranicy."""
    return {(r["dest"], r["cabin"]): r["eff"] for r in dashboard.overview(cfg, db)}


def scan_abroad(cfg: dict, acfg: dict, db: Database, adb: Database, client: TravelpayoutsClient,
                tg: Telegram, now: datetime) -> None:
    before = client.requests_made
    try:
        deals, errors, found = scan(acfg, adb, client, now)
    except AuthError as exc:
        adb.record_run(now, "scan", False, str(exc))
        return
    info = (f"zapytań: {client.requests_made - before}, ofert: {found}, okazji: {len(deals)}, "
            f"błędów: {len(errors)}")
    log.info("Skan z zagranicy: %s", info)
    adb.record_run(now, "scan", found > 0, info)
    adb.set("last_scan", now.isoformat(timespec="seconds"))
    adb.set("last_scan_info", info)
    acfg["_compare"] = poland_prices(cfg, db)
    # z zagranicy alarmujemy tylko, gdy bilet jest WYRAŹNIE tańszy niż najtańszy z Polski
    deals = [d for d in deals
             if abroad_saving_ok(cfg, d.effective_price, acfg["_compare"].get((d.offer.destination, d.offer.cabin)))]
    dispatch(acfg, adb, deals, tg, SmsApi(None, None), now, None)
    adb.prune(now.date())


def daily_summary(cfg: dict, db: Database, now: datetime, abroad: tuple | None = None) -> str:
    """Krótko: priorytet + 5 kierunków najbliżej okazji. Reszta na dashboardzie."""
    today = now.date()
    hist = cfg["history"]
    ov = dashboard.overview(cfg, db, today)
    # pierwsza linia (ekran blokady): Tokio i liczba okazji
    head = [f"{html.escape(name(cfg, r['dest']))} {r['eff']:.0f} zł" for r in ov if r["prio"] and r["cabin"] == "economy"]
    n_steal = sum(r["level"] == "steal" for r in ov)
    n_good = sum(r["level"] == "good" for r in ov)
    head.append(f"okazje: {n_steal}🔥 {n_good}👀" if n_steal or n_good else "bez okazji")
    lines = [f"📊 <b>Podsumowanie {today:%d.%m}</b> · " + " · ".join(head),
             "Najtańsze bilety w obie strony:"]

    def line(r):
        biz = " biznes" if r["cabin"] == "business" else ""
        base = db.baseline(r["dest"], r["cabin"], today, hist["window_days"], hist["min_days"])
        ticket = " · 🧳 bez walizki" if r["nobag"] else ""
        m = dashboard.MONTHS_IN[int(r["month"][5:7]) - 1]
        frm = "" if r["origin"] in ("WAW", "WMI") else f" z {html.escape(name_from(cfg, r['origin']))}"
        return (f"{html.escape(name(cfg, r['dest']))}{biz}: <b>{r['eff']:.0f} zł</b>{ticket} · "
                f"{dashboard.gap_text(r)}" + (f" · zwykle ~{base:.0f}" if base else "") +
                f"\n   najtaniej {m}: {r['depart'][8:10]}.{r['depart'][5:7]}-"
                f"{r['ret'][8:10]}.{r['ret'][5:7]}{frm}")

    top = [r for r in ov if r["prio"]]
    if top:
        lines.append("\n<b>⭐ Priorytet</b>")
        lines += [line(r) for r in top]
    for gkey, group in cfg["groups"].items():  # osobno Azja i Europa - inaczej tanie Włochy zasłaniają Azję
        rest = [r for r in ov if not r["prio"] and r["group"] == gkey][:3]
        if rest:
            lines.append(f"\n<b>🎯 {html.escape(group['name'])} - najbliżej okazji</b>")
            lines += [line(r) for r in rest]
    if not ov:
        lines.append("Brak danych z ostatniego skanu.")
    if abroad is not None:
        acfg, adb = abroad
        pl = poland_prices(cfg, db)
        better = sorted(((r, pl[(r["dest"], r["cabin"])] - r["eff"]) for r in dashboard.overview(acfg, adb, today)
                         if (r["dest"], r["cabin"]) in pl and abroad_saving_ok(cfg, r["eff"], pl[(r["dest"], r["cabin"])])),
                        key=lambda x: -x[1])[:3]
        lines.append("\n<b>🌍 Z zagranicy</b> (dojazd na lotnisko we własnym zakresie)")
        if better:
            for r, saving in better:
                biz = " biznes" if r["cabin"] == "business" else ""
                lines.append(f"{html.escape(name(acfg, r['dest']))}{biz} z {html.escape(name_from(acfg, r['origin']))}: "
                             f"<b>{r['eff']:.0f} zł</b> - taniej o {saving:.0f} zł niż z Polski")
        else:
            lines.append(f"nic wyraźnie tańszego niż z Polski (próg: {cfg.get('abroad', {}).get('min_saving_pln', 0):.0f} zł "
                         f"i {cfg.get('abroad', {}).get('min_saving_pct', 0):.0%})")
    runs = db.conn.execute(
        "SELECT COUNT(*), SUM(ok) FROM runs WHERE kind = 'scan' AND ts >= ?", (today.isoformat(),)
    ).fetchone()
    if runs[0] and (runs[1] or 0) < runs[0]:
        lines.append(f"\n⚠️ Skany dziś: {runs[1] or 0}/{runs[0]} udane.")
    if cfg["notify"].get("dashboard_url"):
        lines.append(f'<a href="{html.escape(cfg["notify"]["dashboard_url"])}">📈 Dashboard</a>')
    return "\n".join(lines)


def channel_description(cfg: dict, db: Database, channel: Telegram, tg: Telegram | None = None) -> bool:
    """Opis kanału z [channel] description - ustawiany raz (i po każdej zmianie tekstu). Bot musi być adminem
    z prawem zmiany informacji o kanale; jeśli nie jest, jedna wiadomość na prywatny Telegram."""
    desc = (cfg.get("channel", {}).get("description") or "").strip()
    if not desc or db.get("channel_desc") == desc or db.get("channel_desc_failed") == desc:
        return False
    try:
        channel._api("setChatDescription", chat_id=channel.chat_id, description=desc[:255])
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc):
            log.warning("Opis kanału: %s", exc)
            db.set("channel_desc_failed", desc)
            if tg is not None:
                tg.send(f"Nie udało się ustawić opisu kanału ({exc}). Daj botowi w kanale uprawnienie „Zmiana "
                        f"informacji o kanale” albo wklej opis ręcznie:\n\n{html.escape(desc)}", silent=True)
            return False
    db.set("channel_desc", desc)
    log.info("Opis kanału ustawiony")
    return True


def channel_summary(cfg: dict, db: Database, now: datetime) -> str:
    """Codzienny wpis na kanał: najtańsze aktualne ceny w każdej grupie (od najbliższych okazji), z linkami."""
    today = now.date()
    ch = cfg.get("channel", {})
    ov = dashboard.overview(cfg, db, today)
    lines = [f"📊 <b>Najtańsze loty · {today:%d.%m}</b> (w obie strony, za osobę)"]
    for gkey, group in cfg["groups"].items():
        rows = [r for r in ov if r["group"] == gkey and r["cabin"] in ch.get("cabins", ["economy", "business"])]
        rows = rows[:ch.get("summary_top", 6)]
        if not rows:
            continue
        lines.append(f"\n<b>{html.escape(group['name'])}</b>")
        for r in rows:
            mark = {"steal": "🔥 ", "good": "👀 "}.get(r["level"], "")
            biz = " biznes" if r["cabin"] == "business" else ""
            frm = "" if r["origin"] in ("WAW", "WMI") else f" · z {html.escape(name_from(cfg, r['origin']))}"
            usual = f" · zwykle ~{r['typical']:.0f}" if r.get("typical") and r["typical"] > r["eff"] else ""
            bag = " · 🧳 bez walizki" if r["nobag"] and r["cabin"] == "economy" else ""
            offer = next((o for o in db.latest_offers(r["dest"], r["cabin"])
                          if o.depart.isoformat() == r["depart"] and o.ret.isoformat() == r["ret"]
                          and o.origin_airport == r["origin"]), None)
            with links.subid("kanal"):
                buy = f' · <a href="{html.escape(links.aviasales(offer))}">kup</a>' if offer else ""
            lines.append(f"{mark}{html.escape(name(cfg, r['dest']))}{biz}: <b>{r['eff']:.0f} zł</b> · "
                         f"{r['depart'][8:10]}.{r['depart'][5:7]}-{r['ret'][8:10]}.{r['ret'][5:7]}{frm}{bag}{usual}{buy}")
    if len(lines) == 1:
        return ""
    lines.append("\n🔥 okazja · 👀 warte uwagi · ceny z ostatnich dni - przed zakupem sprawdź w linku")
    url = cfg.get("site", {}).get("public_url") or cfg["notify"].get("dashboard_url")  # publiczny kanał → publiczna strona
    if url:
        lines.append(f'<a href="{html.escape(url)}">📈 Wszystkie ceny i historia</a>')
    if today.weekday() == 0:  # raz w tygodniu: odszkodowania za opóźnione loty (przydatne + partner)
        ah = extras.airhelp("kanal")
        if ah:
            lines.append(f'\n✈️ Lot opóźniony o 3+ h albo odwołany? Należy Ci się do 600 € odszkodowania: '
                         f'<a href="{html.escape(ah)}">sprawdź w AirHelp</a>')
    lines.append(public.AD_NOTE)
    return "\n".join(lines)


def write_status(cfg: dict, db: Database, path: Path, now: datetime, last_deals: list[Deal]) -> None:
    today = now.date()
    out = [
        "# Status trackera lotów",
        "",
        f"- Ostatnie uruchomienie: {now:%Y-%m-%d %H:%M} (czas polski)",
        f"- Ostatni skan cen: {db.get('last_scan', '-')}",
        f"- Ostatni wynik skanu: {db.get('last_scan_info', '-')}",
        "",
        "## Najtańsze dziś",
        "",
        "| Kierunek | Klasa | Bilet | Typowo* | Skąd | Termin |",
        "|---|---|---|---|---|---|",
    ]
    hist = cfg["history"]
    for dest, cabin, price, eff, origin_ap, depart, ret, grp in db.best_today(today):
        base = db.baseline(dest, cabin, today, hist["window_days"], hist["min_days"])
        out.append(
            f"| {name(cfg, dest)} | {CABIN_PL[cabin]} | {price:.0f} zł | "
            f"{f'{base:.0f} zł' if base else '-'} | {origin_ap} | {depart} → {ret} |"
        )
    out += ["", "\\* „Typowo” = mediana najniższych cen z ostatnich 60 dni (pojawi się po tygodniu)."]
    if last_deals:
        out += ["", "## Okazje z ostatniego skanu", ""]
        for d in last_deals:
            o = d.offer
            out.append(f"- **{d.level.upper()}** {name(cfg, o.destination)} ({CABIN_PL[o.cabin]}) "
                       f"{o.price:.0f} zł, {o.origin_airport} {o.depart} → {o.ret} - {d.reason}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def warn(db: Database, tg: Telegram, text: str, now: datetime, kind: str) -> None:
    """Ostrzeżenie o awarii - ten sam rodzaj nie częściej niż co kilka godzin."""
    key = f"last_warning:{kind}"
    last = db.get(key)
    if last and now - datetime.fromisoformat(last) < timedelta(hours=WARNING_COOLDOWN_HOURS):
        log.warning("(wyciszone) %s", text)
        return
    if tg.send(f"⚠️ {html.escape(text)}"):
        db.set(key, now.isoformat(timespec="seconds"))


# --- jedno uruchomienie ---------------------------------------------------------------

def run(cfg: dict, db: Database, env: dict, now: datetime, status_path: Path,
        force_scan: bool = False, abroad_db: Database | None = None) -> None:
    acfg = abroad_config(cfg) if abroad_db is not None else None
    tg = Telegram(env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID"), db)
    links.set_affiliate(cfg.get("affiliate", {}).get("aviasales", ""))
    if cfg.get("extras", {}).get("enabled", True) and env.get("TRAVELPAYOUTS_TOKEN"):
        links.set_partner(extras.Partners(db, env["TRAVELPAYOUTS_TOKEN"], now))
        try:  # raz dziennie: gotowe linki dla wszystkich naszych kierunków (potem są w bazie)
            extras.warm(cfg, db, now)
        except Exception as exc:  # noqa: BLE001
            log.warning("Dodatki (eSIM/atrakcje): %s", exc)
    chan = cfg.get("channel", {}).get("chat")
    channel = Telegram(env.get("TELEGRAM_BOT_TOKEN", ""), chan, db) if chan else None
    if channel is not None and channel.enabled:
        try:  # opis kanału - dodatek, nie może zatrzymać przebiegu
            channel_description(cfg, db, channel, tg)
        except Exception as exc:  # noqa: BLE001
            log.warning("Opis kanału: %s", exc)
    sms = SmsApi(env.get("SMSAPI_TOKEN"), env.get("SMS_TO"))
    verifier = Verifier(env.get("SERPAPI_KEY"), cfg, db)
    cfg["_verifier_enabled"] = verifier.enabled

    if db.get("reset_alerts_v1") is None:
        # jednorazowo: alerty zapisane, zanim Telegram działał, nigdy nie zostały wysłane
        db.conn.execute("DELETE FROM alerts")
        db.set("reset_alerts_v1", now.isoformat(timespec="seconds"))

    first_run = db.get("hello_sent") is None
    if first_run and tg.enabled and tg.send("👋 Tracker lotów działa! Będę pisał, gdy trafi się okazja. "
                                            "Codziennie wieczorem dostaniesz krótkie podsumowanie."):
        db.set("hello_sent", now.isoformat(timespec="seconds"))

    # 1) RSS - co uruchomienie
    rss_sent, rss_errors = check_rss(cfg, db, tg, sms, now)
    db.record_run(now, "rss", not rss_errors, f"wysłane: {rss_sent}; błędy: {len(rss_errors)}")
    for e in rss_errors:
        log.warning(e)
    feeds = cfg.get("rss", {}).get("feeds", [])
    if feeds and len(rss_errors) == len(feeds):
        warn(db, tg, "Żaden kanał RSS nie odpowiada: " + "; ".join(rss_errors), now, "rss")

    # 2) Skan cen - co `scan_every_hours`
    last_scan = db.get("last_scan")
    due = force_scan or not last_scan or (
        now - datetime.fromisoformat(last_scan) >= timedelta(hours=cfg["scan_every_hours"]) - timedelta(minutes=20)
    )
    deals: list[Deal] = []
    if due:
        token = env.get("TRAVELPAYOUTS_TOKEN")
        if not token:
            warn(db, tg, "Brak sekretu TRAVELPAYOUTS_TOKEN - skan cen pominięty.", now, "token")
        else:
            client = TravelpayoutsClient(token, cfg.get("currency", "pln"),
                                         economy_found_at=cfg.get("freshness", {}).get("economy_found_at", True))
            try:
                deals, errors, found = scan(cfg, db, client, now)
            except AuthError as exc:
                db.record_run(now, "scan", False, str(exc))
                warn(db, tg, f"Travelpayouts odrzuca token: {exc}", now, "auth")
            else:
                info = f"zapytań: {client.requests_made}, ofert: {found}, okazji: {len(deals)}, błędów: {len(errors)}"
                log.info("Skan: %s", info)
                for e in errors[:20]:
                    log.warning(e)
                ok = found > 0
                db.record_run(now, "scan", ok, info)
                db.set("last_scan", now.isoformat(timespec="seconds"))
                db.set("last_scan_info", info)
                if not ok:
                    warn(db, tg, f"Skan nie znalazł żadnych ofert ({info}). "
                                 + ("Przykładowy błąd: " + errors[0] if errors else ""), now, "empty_scan")
                verify_priority(cfg, db, verifier, now)
                dispatch(cfg, db, deals, tg, sms, now, verifier, channel)
                try:  # okazje z kanału, których już nie ma → „❌ Nieaktualne” we wpisie
                    posts.check(cfg, db, channel, now)
                except Exception:  # noqa: BLE001
                    log.exception("Kanał: oznaczanie nieaktualnych")
                try:  # osobiste alerty z bota Kapitana (lotniska + budżet każdej osoby)
                    log.info("Bot Kapitana: %s", personal.run(cfg, db, env, now))
                except Exception:  # noqa: BLE001
                    log.exception("Bot Kapitana: błąd")
                try:
                    discover.run_discover(cfg, db, client, channel, now)
                except Exception:  # noqa: BLE001 - odkrycia to dodatek, nie mogą zatrzymać przebiegu
                    log.exception("Odkrycia: błąd")
                db.prune(now.date())
                if acfg is not None:
                    scan_abroad(cfg, acfg, db, abroad_db, client, tg, now)

    # 3) Codzienne podsumowanie
    today = now.date().isoformat()
    if now.hour >= cfg["notify"]["daily_summary_hour"] and db.get("summary_day") != today:
        if tg.send(daily_summary(cfg, db, now, (acfg, abroad_db) if acfg is not None else None)):
            db.set("summary_day", today)
    hour = cfg.get("channel", {}).get("summary_hour")
    if (channel is not None and channel.enabled and hour is not None and now.hour >= hour
            and db.get("channel_summary_day") != today):
        text = channel_summary(cfg, db, now)
        if text and channel.send(text, silent=True):  # bez dźwięku - to nie jest pilna okazja
            db.set("channel_summary_day", today)
    try:  # „Nadal aktualne”: gdy przez dobę nic nowego nie weszło na kanał
        posts.still_valid(cfg, db, channel, now)
    except Exception:  # noqa: BLE001
        log.exception("Nadal aktualne")
    try:  # niedzielna ankieta na kanale (zaangażowanie + wiemy, czego ludzie szukają)
        posts.weekly_poll(cfg, db, channel, tg, now)
    except Exception:  # noqa: BLE001
        log.exception("Ankieta na kanale")

    # 4) Instagram: publikacja kart narysowanych w poprzednim przebiegu (już są na stronie)
    if cfg.get("instagram", {}).get("enabled"):
        ig_dir = status_path.parent / "ig"
        try:
            if cfg["instagram"].get("publish") and db.get("ig_first_seed") is None:  # pierwszy post od razu
                log.info("Instagram: pierwsza karta - %s", social.seed(cfg, db, now))
                db.set("ig_first_seed", now.isoformat(timespec="seconds"))
            social.publish(cfg, db, env.get("INSTAGRAM_TOKEN", ""), now)
        except Exception:  # noqa: BLE001 - Instagram to dodatek, nie może zatrzymać przebiegu
            log.exception("Instagram: błąd")
        try:
            threads.intro(cfg, db, env, now, tg)  # raz: post powitalny do przypięcia
            threads.publish(cfg, db, env, now)
        except Exception as exc:  # noqa: BLE001
            log.exception("Threads: błąd")
            if isinstance(exc, threads.ThreadsError):
                warn(db, tg, f"Threads: {exc}", now, "threads")
        try:  # reels: wybór okazji dnia (wideo narysuje krok workflow) i publikacja gotowych
            reels.enqueue(cfg, db, now)
            log.info("Reels: %s", reels.publish(cfg, db, env, now, tg))
        except Exception:  # noqa: BLE001
            log.exception("Reels: błąd")
        try:  # karuzele: rano zestawienie (slajdy narysuje krok workflow), wieczorem publikacja
            log.info("Karuzela: %s / %s", carousel.enqueue(cfg, db, now), carousel.publish(cfg, db, env, now, tg=tg))
        except Exception:  # noqa: BLE001
            log.exception("Karuzela: błąd")
        left = threads.days_left(db, now)
        if cfg.get("threads", {}).get("enabled") and left is not None and left < 10:
            warn(db, tg, f"Token Threads wygasa za {left:.0f} dni i nie udało się go odnowić - "
                         "trzeba go zdobyć na nowo (tryb threads-auth).", now, "threads_token")
        try:
            social.prune(db, ig_dir, now)
            reels.prune(db, ig_dir, now)
            carousel.prune(db, ig_dir, now)
            social.write_index(cfg, db, ig_dir, now)
        except Exception:  # noqa: BLE001 - Instagram to dodatek, nie może zatrzymać przebiegu
            log.exception("Instagram: błąd")

    try:  # raport tygodniowy (poniedziałek rano) + jednorazowe sprawdzenie API statystyk Travelpayouts
        report.probe(db, env)
        report.snapshot(db, channel, now)
        report.weekly(cfg, db, env, now, tg, channel=channel)
    except Exception:  # noqa: BLE001
        log.exception("Raport: błąd")

    write_status(cfg, db, status_path, now, deals)
    links.set_affiliate(cfg.get("affiliate", {}).get("aviasales", ""), "strona")
    for gkey in cfg["groups"]:
        v = dashboard.view(cfg, gkey)
        dashboard.write(v, db, status_path.parent / v["_page"], now)
    if acfg is not None:
        dashboard.write(acfg, abroad_db, status_path.parent / dashboard.ABROAD_PAGE, now, poland_prices(cfg, db))
    dashboard.write_search(cfg, status_path.parent / dashboard.SEARCH_PAGE, now)
    try:  # publiczna strona Kapitana Okazji (osobny katalog, potem na kapitanokazja.pl)
        kapitan.write_all(cfg, db, status_path.parent / kapitan.DIR, now)
    except Exception:  # noqa: BLE001
        log.exception("Strona Kapitana Okazji: błąd")
