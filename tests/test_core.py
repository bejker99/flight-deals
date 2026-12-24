import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from flightdeals import app, rss
from flightdeals.db import Database
from flightdeals.deals import abroad_saving_ok, baggage_text, classify, effective_price, find_deal, is_valid
from flightdeals.models import Offer
from flightdeals.notify import format_deal, format_sms
from flightdeals.travelpayouts import parse_v2_latest, parse_v3

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("Europe/Warsaw")
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=TZ)


@pytest.fixture
def cfg():
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


@pytest.fixture(autouse=True)
def plain_links():
    """Link partnerski to stan modułu (ustawia go app.run) - każdy test zaczyna od zwykłych linków."""
    from flightdeals import links
    links.set_affiliate("")
    yield
    links.set_affiliate("")


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    yield d
    d.close()


def offer(price, dest="TYO", origin="WAW", cabin="economy", group="asia", d0=date(2027, 2, 1), stay=10):
    return Offer("travelpayouts", cabin, group, origin, origin, dest, dest, d0,
                 d0 + timedelta(days=stay), price, "LO", 1)


def test_parse_v3():
    payload = {"success": True, "data": [
        {"origin": "WAW", "destination": "TYO", "origin_airport": "WMI", "destination_airport": "HND",
         "price": 2100, "airline": "LO", "departure_at": "2027-02-01T10:25:00+01:00",
         "return_at": "2027-02-11T12:00:00+09:00", "transfers": 1, "return_transfers": 2,
         "link": "/search/WAW0102TYO1102?t=x"},
        {"price": 999, "departure_at": "2027-02-01T10:25:00+01:00"},  # bez powrotu -> pomijamy
    ]}
    out = parse_v3(payload, "WAW", "TYO", "asia")
    assert len(out) == 1
    o = out[0]
    assert (o.origin_airport, o.destination_airport, o.stay_days, o.transfers) == ("WMI", "HND", 10, 2)
    assert o.link.startswith("https://www.aviasales.com/search/")


def test_parse_v2_business():
    payload = {"success": True, "data": [
        {"value": 7000, "trip_class": 1, "origin": "WAW", "destination": "BKK",
         "depart_date": "2027-03-01", "return_date": "2027-03-12", "number_of_changes": 1, "gate": "X"},
        {"value": 2000, "trip_class": 0, "origin": "WAW", "destination": "BKK",
         "depart_date": "2027-03-01", "return_date": "2027-03-12"},
    ]}
    out = parse_v2_latest(payload, "WAW", "BKK", "asia", "business")
    assert [o.price for o in out] == [7000]


def test_validity(cfg):
    today = NOW.date()
    assert is_valid(cfg, offer(2000), today)
    assert not is_valid(cfg, offer(2000, stay=3), today)
    assert not is_valid(cfg, offer(2000, stay=20), today)
    assert not is_valid(cfg, offer(2000, d0=today + timedelta(days=1)), today)


def test_classify_thresholds_and_baseline(cfg):
    assert classify(cfg, "asia", "TYO", "economy", 1700, None)[0] == "steal"
    assert classify(cfg, "asia", "TYO", "economy", 2650, None)[0] == "good"     # Tokio: 👀 ≤ 2800
    assert classify(cfg, "asia", "TYO", "economy", 3000, None)[0] is None
    assert classify(cfg, "asia", "SEL", "economy", 2650, None)[0] is None        # Seul: 👀 ≤ 2400
    assert classify(cfg, "asia", "BKK", "economy", 2550, None)[0] == "good"      # Tajlandia: 👀 ≤ 2600
    # względnie: typowo 4000, 2550 = -36% -> steal
    assert classify(cfg, "asia", "TYO", "economy", 2550, 4000)[0] == "steal"
    assert classify(cfg, "asia", "TYO", "economy", 3100, 4000)[0] == "good"


def test_secondary_origin_is_info_only(cfg):
    # 2000 z KRK: nic nie doliczamy (steal), ale wiadomość mówi, że wylot nie z Warszawy
    d = find_deal(cfg, "asia", "TYO", "economy", [offer(2000, origin="KRK")], None)
    assert d.level == "steal" and d.effective_price == 2000
    assert "Wylot z Krakowa</b> (nie z Warszawy)" in format_deal(cfg, d)


def test_baggage_is_info_only(cfg):
    from dataclasses import replace
    from flightdeals.deals import no_checked_bag
    legacy = offer(2000)                                  # LO do Azji: bagaż w cenie
    lowcost = replace(offer(2000), airline="VJ")          # VietJet: bez walizki
    eu_fr = replace(offer(300, dest="BCN", group="europe"), airline="FR")
    biz = offer(7000, cabin="business")
    for o in (legacy, lowcost, eu_fr, biz):
        assert effective_price(cfg, o) == o.price         # zawsze sam bilet
    assert not no_checked_bag(cfg, legacy) and no_checked_bag(cfg, lowcost)
    assert not no_checked_bag(cfg, eu_fr) and not no_checked_bag(cfg, biz)  # Europa = plecak; biznes = z bagażem
    assert "plecak pod siedzenie" in baggage_text(cfg, eu_fr)
    d = find_deal(cfg, "asia", "TYO", "economy", [lowcost], None)
    msg = format_deal(cfg, d)
    assert d.level == "steal" and "Bez walizki rejestrowanej" in msg and "z walizką ok." not in msg  # nic nie doliczamy
    assert msg.splitlines()[0].endswith("· ⚠️ bez walizki")                  # haczyk widać już na ekranie blokady


def test_find_deal_alternatives(cfg):
    offers = [offer(1700), offer(1750, d0=date(2027, 2, 2)), offer(1760, d0=date(2027, 3, 5)),
              offer(2300, d0=date(2027, 4, 5)), offer(5000, d0=date(2027, 5, 5))]
    d = find_deal(cfg, "asia", "TYO", "economy", offers, None)
    assert d.offer.price == 1700
    assert [a.price for a in d.alternatives] == [1760, 2300]  # 1750 zbyt blisko daty
    msg = format_deal(cfg, d)
    assert "STEAL" in msg and "kiwi.com" in msg and "skyscanner.pl" in msg
    assert len(format_sms(cfg, d)) <= 160


def test_baseline_and_dedupe(cfg, db):
    for i in range(1, 11):
        db.update_daily_min(NOW.date() - timedelta(days=i), "TYO", "economy", 3000 + i)
    assert db.baseline("TYO", "economy", NOW.date(), 60, 7) == pytest.approx(3005.5)
    d = find_deal(cfg, "asia", "TYO", "economy", [offer(2780)], 3005.5)
    assert d.level == "good"
    assert app.should_alert(cfg, db, d, NOW)
    db.record_alert("economy|TYO", d.level, 2780, NOW)
    assert not app.should_alert(cfg, db, d, NOW + timedelta(hours=3))  # ta sama cena
    cheaper = find_deal(cfg, "asia", "TYO", "economy", [offer(2600)], 3005.5)
    assert app.should_alert(cfg, db, cheaper, NOW)                    # -6%
    steal = find_deal(cfg, "asia", "TYO", "economy", [offer(1790)], 3005.5)
    assert app.should_alert(cfg, db, steal, NOW)                      # awans na steal
    assert app.should_alert(cfg, db, d, NOW + timedelta(days=8))      # po tygodniu


RSS_XML = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Tanie loty do Tokio z Warszawy za 1899 PLN</title><link>https://x/1</link><guid>g1</guid>
<description>&lt;p&gt;Japonia w super cenie&lt;/p&gt;</description></item>
<item><title>Lisbon from London</title><link>https://x/2</link><guid>g2</guid><description>cheap</description></item>
<item><title>Error fare: Business class to Bangkok from Warsaw</title><link>https://x/3</link><guid>g3</guid></item>
<item><title>Business class to Seoul from Paris</title><link>https://x/4</link><guid>g4</guid></item>
</channel></rss>"""


def test_rss_classify(cfg):
    items = rss.parse_feed("F", RSS_XML)
    pl_feed = {"require_origin_keyword": False}
    intl_feed = {"require_origin_keyword": True}
    r = cfg["rss"]
    assert rss.classify_item(r, pl_feed, items[0]) == {"business": False, "error_fare": False}
    assert rss.classify_item(r, pl_feed, items[1]) is None
    assert rss.classify_item(r, intl_feed, items[2]) == {"business": True, "error_fare": True}
    assert rss.classify_item(r, intl_feed, items[3]) is None  # nie z Polski


class FakeClient:
    requests_made = 0

    def __init__(self, prices):
        self.prices = prices

    def economy_round_trips(self, origin, dest, group):
        self.requests_made += 1
        p = self.prices.get((origin, dest, "economy"))
        return [offer(p, dest=dest, origin=origin, group=group)] if p else []

    def latest_anywhere(self, origin):
        return []

    def business_round_trips(self, origin, dest, group):
        self.requests_made += 1
        p = self.prices.get((origin, dest, "business"))
        return [offer(p, dest=dest, origin=origin, cabin="business", group=group)] if p else []


def test_run_end_to_end(cfg, db, tmp_path, monkeypatch):
    sent, sms_sent, public = [], [], []
    monkeypatch.setattr(app.Telegram, "send",
                        lambda self, t, silent=False: (public if self.chat_id == cfg["channel"]["chat"] else sent).append(t) or True)
    monkeypatch.setattr(app.Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(app.SmsApi, "enabled", property(lambda self: True))
    monkeypatch.setattr(app.SmsApi, "send", lambda self, t, silent=False: sms_sent.append(t))
    monkeypatch.setattr(app, "check_rss", lambda *a, **k: (0, []))
    fake = FakeClient({("WAW", "TYO", "economy"): 1700, ("WAW", "BKK", "business"): 6800,
                       ("WAW", "BCN", "economy"): 600})
    monkeypatch.setattr(app, "TravelpayoutsClient", lambda *a, **k: fake)
    env = {"TRAVELPAYOUTS_TOKEN": "x", "TELEGRAM_BOT_TOKEN": ""}
    status = tmp_path / "STATUS.md"

    app.run(cfg, db, env, NOW, status)
    text = "\n".join(sent)
    assert "Tokio" in text and "STEAL" in text
    assert "Bangkok" in text and "biznes" in text      # 6800 < 7000 -> warte uwagi
    assert "Barcelona" not in text                      # 600 zł to nie okazja
    assert len(sms_sent) == 1
    assert "Tokio" in status.read_text()
    # kanał publiczny: 🔥 Tokio i 👀 Bangkok biznes (Azja), Barcelona nie
    assert public[0].startswith("🔥🇯🇵 <b>Tokio za 1700 zł</b>") and "Kup w Aviasales" in public[0]
    assert public[1].startswith("👀🇹🇭 <b>Bangkok biznes za 6800 zł</b>") and len(public) == 2

    # 15 minut później: skan jeszcze niewymagany (co pół godziny), nic nowego
    sent.clear()
    before = fake.requests_made
    app.run(cfg, db, env, NOW + timedelta(minutes=5), status)
    assert fake.requests_made == before and sent == []
    # godzinę później: skan jest, ale te same okazje nie wracają
    app.run(cfg, db, env, NOW + timedelta(hours=1), status)
    assert fake.requests_made > before and sent == []

    # wieczorem: podsumowanie dnia
    app.run(cfg, db, env, NOW.replace(hour=20, minute=30), status)
    assert any("Podsumowanie" in s for s in sent)
    assert "Najtańsze loty" in public[-1] and "Tokio" in public[-1] and "Barcelona" in public[-1]
    n = len(public)
    app.run(cfg, db, env, NOW.replace(hour=21, minute=30), status)   # zestawienie na kanale raz dziennie
    assert len(public) == n


def test_no_alerts_recorded_without_telegram(cfg, db, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "check_rss", lambda *a, **k: (0, []))
    fake = FakeClient({("WAW", "TYO", "economy"): 1700})
    monkeypatch.setattr(app, "TravelpayoutsClient", lambda *a, **k: fake)
    app.run(cfg, db, {"TRAVELPAYOUTS_TOKEN": "x"}, NOW, tmp_path / "S.md")
    assert db.conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_dashboard_renders(cfg, db, tmp_path, monkeypatch):
    from flightdeals import dashboard
    monkeypatch.setattr(app, "check_rss", lambda *a, **k: (0, []))
    fake = FakeClient({("WAW", "TYO", "economy"): 1700, ("WAW", "BCN", "economy"): 600})
    monkeypatch.setattr(app, "TravelpayoutsClient", lambda *a, **k: fake)
    app.run(cfg, db, {"TRAVELPAYOUTS_TOKEN": "x"}, NOW, tmp_path / "STATUS.md")
    page = (tmp_path / "index.html").read_text()
    assert "Tokio" in page and "1700 zł" in page and "kiwi.com" in page and "id=\"c-TYO-economy\"" in page
    # układ: ⭐ priorytet → okazje teraz → tabela "jak daleko" → pozostałe → pomoc
    assert page.index("Priorytet") < page.index("Okazje teraz") < page.index("Jak daleko do okazji") < page.index("Jak czytać")
    assert "💰 Aviasales" in page and "Kiwi i Skyscanner tylko wyszukują" in page
    assert page.count('class="card"') >= len(cfg["groups"]["asia"]["destinations"])


SERP = {
    "best_flights": [{
        "flights": [{"airline": "Air China", "extensions": ["Average legroom"]},
                    {"airline": "Air China", "extensions": []}],
        "layovers": [{"duration": 135, "name": "Beijing Capital International Airport", "id": "PEK", "overnight": True}],
        "total_duration": 845, "price": 3150, "extensions": ["Checked baggage for a fee"],
    }],
    "other_flights": [{"flights": [{"airline": "LOT"}], "layovers": [], "total_duration": 700, "price": 4100}],
    "price_insights": {"lowest_price": 3150, "price_level": "low", "typical_price_range": [3300, 4800]},
}


def test_verify_parse_and_text():
    from flightdeals.verify import parse, summary_lines
    v = parse(SERP)
    assert v.price == 3150 and v.airlines == ["Air China"] and v.layovers[0].code == "PEK"
    text = "\n".join(summary_lines(v, 3133))
    assert "potwierdzona" in text and "NISKA" in text and "2h 15m w PEK 🌙" in text and "14h 05m" in text
    assert "Checked baggage for a fee" in text


class FakeResp:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, payload):
        self.payload, self.calls = payload, 0

    def get(self, *a, **k):
        self.calls += 1
        return FakeResp(self.payload)


def test_verification_gates_sms_and_caches(cfg, db, monkeypatch):
    from flightdeals.notify import SmsApi, Telegram
    from flightdeals.verify import Verifier
    sent, sms_sent = [], []
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: sent.append(t) or True)
    monkeypatch.setattr(Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(SmsApi, "enabled", property(lambda self: True))
    monkeypatch.setattr(SmsApi, "send", lambda self, t, silent=False: sms_sent.append(t))
    session = FakeSession(SERP)  # Google: 3150 zł -> to już nie STEAL (próg 2200)
    verifier = Verifier("key", cfg, db, session)
    cfg["_verifier_enabled"] = True
    deal = find_deal(cfg, "asia", "TYO", "economy", [offer(1700)], None)
    app.dispatch(cfg, db, [deal], Telegram("t", "1", db), SmsApi("x", "y"), NOW, verifier)
    assert "Google Flights: 3150 zł na żywo (drożej o 1450 zł" in sent[0] and "o 85% więcej" in sent[0]
    assert "STEAL niepotwierdzony" in sent[0] and "Nowe okazje" in sent[0]   # spada do 👀
    assert sms_sent == []                       # nie potwierdzone -> bez SMS
    # kolejny skan: ta sama oferta znowu wygląda na STEAL, ale Google (z pamięci) mówi swoje - bez nowego alertu
    sent.clear()
    again = find_deal(cfg, "asia", "TYO", "economy", [offer(1700)], None)
    app.dispatch(cfg, db, [again], Telegram("t", "1", db), SmsApi("x", "y"), NOW + timedelta(minutes=30), verifier)
    assert sent == [] and session.calls == 1
    # ponowne sprawdzenie tego samego lotu w ciągu cache_hours nie zużywa zapytania
    verifier.verify(deal.offer, NOW + timedelta(hours=2))
    assert session.calls == 1


def test_confirmed_steal_sends_sms_and_priority_daily(cfg, db, tmp_path, monkeypatch):
    import copy
    from flightdeals import dashboard
    from flightdeals.notify import SmsApi, Telegram
    from flightdeals.verify import Verifier
    sms_sent = []
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: True)
    monkeypatch.setattr(Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(SmsApi, "enabled", property(lambda self: True))
    monkeypatch.setattr(SmsApi, "send", lambda self, t, silent=False: sms_sent.append(t))
    cheap = copy.deepcopy(SERP)
    cheap["best_flights"][0]["price"] = 1750
    session = FakeSession(cheap)
    verifier = Verifier("key", cfg, db, session)
    cfg["_verifier_enabled"] = True
    deal = find_deal(cfg, "asia", "TYO", "economy", [offer(1700)], None)
    app.dispatch(cfg, db, [deal], Telegram("t", "1", db), SmsApi("x", "y"), NOW, verifier)
    assert len(sms_sent) == 1

    # priorytet: raz dziennie
    db.add_observations(NOW, [(offer(3133, d0=date(2027, 4, 15)), 3133)])
    app.verify_priority(cfg, db, verifier, NOW)
    app.verify_priority(cfg, db, verifier, NOW + timedelta(hours=3))
    assert session.calls == 2
    cfg["verify"]["priority_every_days"] = 2  # Tokio co 2 dni: jutro nic, pojutrze znowu
    app.verify_priority(cfg, db, verifier, NOW + timedelta(days=1))
    assert session.calls == 2
    app.verify_priority(cfg, db, verifier, NOW + timedelta(days=2))
    assert session.calls > 2
    page = dashboard.render(cfg, db, NOW)
    assert "Google Flights" in page and "w PEK" in page
    assert "noindex" in page and "Dołącz" not in page  # prywatny widok: bez indeksowania i bez reklamy kanału

    # publiczna strona Kapitana Okazji: te same dane, bez prywatnych rzeczy
    from flightdeals import kapitan
    cfg["channel"] = {"username": "kapitanokazja"}
    v = {**cfg, "groups": {"asia": cfg["groups"]["asia"]}, "_all_groups": cfg["groups"], "_page": "index.html", "site": {}}
    pub = kapitan.render(v, db, NOW)
    assert "Kapitan Okazja" in pub and "t.me/kapitanokazja" in pub and 'class="cta"' in pub
    assert "Priorytet" not in pub and "Progi:" not in pub and "szukaj.html" not in pub and "zagranica" not in pub
    assert "Wysłane okazje" not in pub and "serviceWorker" not in pub
    assert 'name="robots" content="noindex' in pub  # bez public_url to tylko podgląd
    pub = kapitan.render({**v, "site": {"public_url": "https://kapitanokazja.pl/"}}, db, NOW)
    assert "noindex" not in pub and 'rel="canonical" href="https://kapitanokazja.pl/"' in pub


def test_verify_round_trip_details(cfg, db):
    import copy
    from flightdeals.verify import Verifier, summary_lines
    out = copy.deepcopy(SERP)
    out["best_flights"][0]["departure_token"] = "tok"
    ret = {"best_flights": [{"flights": [{"airline": "Air China"}],
                             "layovers": [{"duration": 1260, "name": "Beijing", "id": "PEK"}],
                             "total_duration": 1980, "price": 3290}]}

    class TwoStep:
        calls = 0

        def get(self, url, params=None, timeout=None):
            self.calls += 1
            return FakeResp(ret if params.get("departure_token") else out)

    s = TwoStep()
    v = Verifier("key", cfg, db, s).verify(offer(3133), NOW)
    assert s.calls == 2 and v.has_return and v.price == 3290
    text = "\n".join(summary_lines(v, 3133))
    assert "🛫 Tam: Air China · 14h 05m" in text
    assert "🛬 Powrót: Air China · 33h w podróży · przesiadka 21h w PEK ⚠️" in text
    calls = db.conn.execute("SELECT calls FROM verifications").fetchone()[0]
    assert calls == 2


def test_month_calendar_and_stale_banner(cfg, db, tmp_path, monkeypatch):
    from flightdeals import dashboard

    class MonthClient(FakeClient):
        def economy_round_trips(self, origin, dest, group):
            if origin != "WAW" or dest != "TYO":
                return []
            return [offer(3500, d0=date(2027, 1, 10)), offer(3100, d0=date(2027, 1, 20)),
                    offer(2700, d0=date(2027, 3, 5)), offer(4000, d0=date(2027, 5, 1))]

    monkeypatch.setattr(app, "check_rss", lambda *a, **k: (0, []))
    monkeypatch.setattr(app, "TravelpayoutsClient", lambda *a, **k: MonthClient({}))
    app.run(cfg, db, {"TRAVELPAYOUTS_TOKEN": "x"}, NOW, tmp_path / "STATUS.md")
    rows = db.month_min("TYO", "economy")
    assert [r[0] for r in rows] == ["2027-01", "2027-03", "2027-05"]
    assert rows[0][2] == 3100  # najtańsza w styczniu, nie pierwsza znaleziona
    page = (tmp_path / "index.html").read_text()
    assert "Najtaniej wg miesiąca" in page and 'class="mo good best"' in page  # marzec: 2700 → 👀 (Tokio ≤ 2800)
    assert f'data-generated="{NOW.isoformat()}"' in page and 'class="stale"' in page


def test_overview_and_summary(cfg, db):
    from flightdeals import dashboard
    db.set_month_min("SEL", "economy", NOW, [("2027-05", 2700.0, 2700.0, "2027-05-02", "2027-05-12", "WAW", 0, 0)])
    db.set_month_min("BKK", "economy", NOW, [("2027-02", 3000.0, 3000.0, "2027-02-02", "2027-02-12", "WAW", 1, 0)])
    db.set_month_min("TYO", "economy", NOW, [("2027-04", 3118.0, 3118.0, "2027-04-14", "2027-04-22", "WAW", 0, 0),
                                             ("2027-06", 3195.0, 3195.0, "2027-06-01", "2027-06-09", "WAW", 0, 0)])
    db.set_month_min("BCN", "economy", NOW, [("2027-03", 130.0, 130.0, "2027-03-02", "2027-03-07", "WAW", 0, 0)])
    ov = dashboard.overview(cfg, db)
    assert [r["dest"] for r in ov] == ["TYO", "BCN", "SEL", "BKK"]  # priorytet, potem najbliżej progu
    assert dashboard.gap_text(ov[0]) == "brakuje 318 zł (11%)" and "steal" in dashboard.gap_text(ov[1])
    text = app.daily_summary(cfg, db, NOW)
    assert "⭐ Priorytet" in text and "Tokio: <b>3118 zł</b>" in text and "najtaniej w kwietniu" in text
    assert "Bangkok: <b>3000 zł</b> · 🧳 bez walizki" in text and "najbliżej okazji" in text


def test_abroad_separate_tab_and_alerts(cfg, db, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(app.Telegram, "send", lambda self, t, silent=False: sent.append(t) or True)
    monkeypatch.setattr(app.Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(app, "check_rss", lambda *a, **k: (0, []))
    # Tokio: z Polski 3100 (brak okazji), z Berlina 2000 → okazja, taniej o 1100.
    # Seul: z Polski 2000 (okazja), z Wilna 2100 → poniżej progu, ale drożej niż z Polski → cisza.
    fake = FakeClient({("WAW", "TYO", "economy"): 3100, ("BER", "TYO", "economy"): 2000,
                       ("WAW", "SEL", "economy"): 2000, ("VNO", "SEL", "economy"): 2100})
    monkeypatch.setattr(app, "TravelpayoutsClient", lambda *a, **k: fake)
    adb = Database(tmp_path / "abroad.db")
    app.run(cfg, db, {"TRAVELPAYOUTS_TOKEN": "x", "TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}, NOW, tmp_path / "STATUS.md",
            abroad_db=adb)
    abroad_msgs = [m for m in sent if "🌍" in m and "opisu kanału" not in m]
    assert len(abroad_msgs) == 1
    m = abroad_msgs[0]
    assert "Tokio" in m and "Seul" not in m and "z Berlina" in m
    assert "Wylot z Berlina</b> (za granicą" in m and "taniej o 1100 zł" in m
    pl_msgs = [x for x in sent if "🌍" not in x and "Seul" in x and "opisu kanału" not in x]
    assert pl_msgs and "Tokio" not in pl_msgs[0]  # z Polski: tylko Seul; Tokio z Berlina nie miesza się
    assert db.conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1
    page = (tmp_path / "zagranica.html").read_text()
    assert "Wylot z zagranicy" in page and "vs 🇵🇱" in page and "−1100" in page and 'class="on"' in page
    asia, europe = (tmp_path / "index.html").read_text(), (tmp_path / "europa.html").read_text()
    for pg in (asia, europe, page):
        assert all(t in pg for t in ('href="index.html"', 'href="europa.html"', 'href="zagranica.html"'))
    assert "Seul" in asia and "Barcelona" not in asia and "Barcelona" in europe and "Seul" not in europe
    assert asia.count('class="on"') == 1 and '<a href="index.html" class="on">' in asia
    assert '<a href="europa.html" class="on">' in europe
    text = app.daily_summary(cfg, db, NOW, (app.abroad_config(cfg), adb))
    assert "🌍 Z zagranicy" in text and "Tokio z Berlina: <b>2000 zł</b> - taniej o 1100 zł" in text
    adb.close()


def test_business_carrier_from_google(cfg):
    from dataclasses import replace
    from flightdeals.notify import carrier_text
    from flightdeals.verify import parse
    biz = replace(offer(7000, cabin="business"), airline="", seller="Gotogate")
    assert "Gotogate" in carrier_text(cfg, biz) and "Google Flights" in carrier_text(cfg, biz)
    assert carrier_text(cfg, biz, parse(SERP)) == "Air China (wg Google Flights)"


# --- trasa z linku, odporność --------------------------------------------------------

TYO_COMBO = ("https://www.aviasales.com/search/WAW1001TYO20011?t=FR18034163001803592500002755WMIMXPBGYCRLBRUPEKNRT"
             "18042837001804450200002910HNDCANBUDWAW_abc_3070&search_date=06122026")
SEL_LINK = ("https://www.aviasales.com/search/WAW2001SEL28011?t=SK18010962001801422000001200WAWCPHICN"
            "18016446001801644600001070ICNCPHWAW_x_2503")


def test_route_from_link(cfg):
    from dataclasses import replace
    from flightdeals.notify import route_lines
    from flightdeals.route import parse_route
    o = replace(offer(3070, d0=date(2027, 1, 10)), link=TYO_COMBO, transfers_to=4, transfers_back=2,
                duration_to=985, duration_back=1100)
    r = parse_route(o)
    assert r.out.total_minutes == 2755 and r.out.airports == ["WMI", "MXP", "BGY", "CRL", "BRU", "PEK", "NRT"]
    assert r.out.airport_changes == [("MXP", "BGY"), ("CRL", "BRU")] and r.return_from_other_airport == "HND"
    text = "\n".join(route_lines(o))
    assert "45h 55m w podróży (lot 16h 25m, czekanie 29h 30m)" in text
    assert "zmiana lotniska po drodze (MXP→BGY, CRL→BRU)" in text and "powrót z innego lotniska: HND" in text
    assert not is_valid(cfg, o, NOW.date())          # 46 h w jedną stronę > 36 h - odpada
    ok = replace(offer(2503, dest="SEL", d0=date(2027, 1, 20), stay=8), link=SEL_LINK, transfers_to=1,
                 transfers_back=1, duration_to=785, duration_back=900)
    assert is_valid(cfg, ok, NOW.date())
    assert "20h 00m w podróży (lot 13h 05m, czekanie 6h 55m)" in "\n".join(route_lines(ok))
    assert parse_route(offer(100)) is None           # bez linku - bez trasy, bez błędu


def test_failed_telegram_send_does_not_lose_deals_or_rss(cfg, db, monkeypatch):
    from flightdeals.notify import SmsApi, Telegram
    monkeypatch.setattr(Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: False)       # Telegram nie odpowiada
    good = find_deal(cfg, "asia", "SEL", "economy", [offer(2350, dest="SEL")], None)
    assert good.level == "good"
    app.dispatch(cfg, db, [good], Telegram("t", "1", db), SmsApi(None, None), NOW)
    assert db.conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0   # spróbujemy znowu
    item = rss.FeedItem("Fly4free", "g1", "Tanie loty do Tokio z Warszawy", "https://x", "")
    monkeypatch.setattr(rss, "fetch", lambda feed, session=None: [item] if feed["name"] == "Fly4free" else [])
    db.set("rss_init:Fly4free", "x")
    db.set("rss_init:Travel Dealz", "x")
    app.check_rss(cfg, db, Telegram("t", "1", db), SmsApi(None, None), NOW)
    assert not db.rss_is_seen("g1")


def test_telegram_send_errors_are_caught(db):
    from flightdeals.notify import Telegram

    class Boom:
        def post(self, *a, **k):
            raise ConnectionError("down")
    assert Telegram("t", "1", db, session=Boom()).send("x") is False


def test_chunks_split_between_deals():
    from flightdeals.notify import _chunks
    deal = "\n".join(["linia"] * 40)
    parts = _chunks("\n\n".join([deal] * 20), 1000)
    assert all(len(p) <= 1000 for p in parts) and all(p.startswith("linia") for p in parts)


def test_bad_api_response_does_not_stop_scan(cfg, db):
    class Flaky(FakeClient):
        def economy_round_trips(self, origin, dest, group):
            if dest == "BJS":
                raise ValueError("zepsuta odpowiedź")
            return super().economy_round_trips(origin, dest, group)
    deals, errors, found = app.scan(cfg, db, Flaky({("WAW", "TYO", "economy"): 1700}), NOW)
    assert any("BJS" in e for e in errors) and any(d.offer.destination == "TYO" for d in deals)


def test_travelpayouts_non_json(monkeypatch):
    from flightdeals.travelpayouts import TravelpayoutsClient, TravelpayoutsError

    class R:
        status_code, text = 200, "<html>oops</html>"

        def json(self):
            raise ValueError("no json")

    class S:
        headers: dict = {}

        def get(self, *a, **k):
            return R()
    c = TravelpayoutsClient("t", "pln", session=S(), pause=0)
    with pytest.raises(TravelpayoutsError):
        c.economy_round_trips("WAW", "TYO", "asia")


# --- progi: steal tylko do 24 h podróży, bezpiecznik "zwykła cena" ----------------------

LONG_TOKEN = "CA" + "1801096200" + "1801186200" + "001500" + "WAWPEKNRT" + "1801960000" + "1802010000" + "001300" + "NRTPEKWAW"


def long_offer(price, d0=date(2027, 2, 1)):
    from dataclasses import replace
    return replace(offer(price, d0=d0), link=f"https://www.aviasales.com/search/X?t={LONG_TOKEN}_x", transfers_to=1,
                   transfers_back=1, duration_to=800, duration_back=750)


def test_steal_only_for_trips_up_to_24h(cfg):
    from flightdeals.deals import too_long_for_steal
    slow = long_offer(2300)                                   # 25 h tam - w limicie 36 h, ale nie na steal
    assert is_valid(cfg, slow, NOW.date()) and too_long_for_steal(cfg, slow)
    d = find_deal(cfg, "asia", "TYO", "economy", [slow], None)
    assert d.level == "good" and "ponad 24 h" in d.reason
    fast = offer(2480, d0=date(2027, 2, 10))                  # trochę drożej, ale krótko → to jest STEAL
    d = find_deal(cfg, "asia", "TYO", "economy", [slow, fast], None)
    assert d.level == "steal" and d.offer is fast and slow in d.alternatives


def test_threshold_needs_price_below_typical(cfg, db):
    from flightdeals.deals import typical_price
    assert classify(cfg, "asia", "TYO", "economy", 2700, None, typical=2900)[0] is None   # tylko -7%: zwykła cena
    assert classify(cfg, "asia", "TYO", "economy", 2700, None, typical=3200)[0] == "good"
    for i in range(1, 14):
        db.update_daily_min(NOW.date() - timedelta(days=i), "TYO", "economy", 2900)
    assert typical_price(cfg, db, "TYO", "economy", NOW.date()) is None                   # 13 dni - za mało
    db.update_daily_min(NOW.date() - timedelta(days=14), "TYO", "economy", 2900)
    assert typical_price(cfg, db, "TYO", "economy", NOW.date()) == 2900
    assert find_deal(cfg, "asia", "TYO", "economy", [offer(2700)], 2900, 2900) is None


def test_overview_labels_match_alerts(cfg, db):
    from flightdeals import dashboard
    db.set_month_min("TYO", "economy", NOW, [("2027-02", 2300.0, 2300.0, "2027-02-01", "2027-02-11", "WAW", 0, 1)])
    for i in range(1, 15):
        db.update_daily_min(NOW.date() - timedelta(days=i), "HKG", "economy", 2420)
    db.set_month_min("HKG", "economy", NOW, [("2027-02", 2390.0, 2390.0, "2027-02-01", "2027-02-11", "WAW", 0, 0)])
    ov = {r["dest"]: r for r in dashboard.overview(cfg, db, NOW.date())}
    assert ov["TYO"]["level"] == "good" and "ale podróż ponad 24 h" in dashboard.gap_text(ov["TYO"])
    assert ov["HKG"]["level"] is None and "zwykła cena" in dashboard.gap_text(ov["HKG"])


# --- przegląd: powiadomienia i odporność ----------------------------------------------

def test_downgrade_does_not_realert(cfg, db):
    """STEAL (krótka podróż) znika, zostaje tańsza, ale długa 👀 - bez nowego alertu (inaczej huśtawka co skan)."""
    steal = find_deal(cfg, "asia", "TYO", "economy", [long_offer(2300), offer(2480, d0=date(2027, 2, 10))], None)
    assert steal.level == "steal"
    db.record_alert("economy|TYO", "steal", steal.offer.price, NOW)
    good = find_deal(cfg, "asia", "TYO", "economy", [long_offer(2300)], None)
    assert good.level == "good" and not app.should_alert(cfg, db, good, NOW + timedelta(hours=1))
    assert not app.should_alert(cfg, db, steal, NOW + timedelta(hours=2))   # ten sam STEAL wraca - też nie
    assert app.should_alert(cfg, db, good, NOW + timedelta(days=8))         # po tygodniu tak


def test_sms_always_ascii(cfg, db):
    from flightdeals.notify import SmsApi
    sent = []
    sms = SmsApi("t", "48500100200")
    sms.send = lambda t: sent.append(t)
    app.send_sms(cfg, db, sms, "BŁĄD TARYFOWY: Łódź-Tokio za 1899 zł " + "x" * 200, NOW)
    assert sent[0].startswith("BLAD TARYFOWY: Lodz") and len(sent[0]) == 160 and sent[0].isascii()


def test_messages_grouped_and_signed_diffs(cfg, db, monkeypatch):
    from dataclasses import replace
    from flightdeals.notify import SmsApi, Telegram, visible_len, _chunks
    sent = []
    monkeypatch.setattr(Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: sent.append(t) or True)
    bcn = find_deal(cfg, "europe", "BCN", "economy", [offer(170, dest="BCN", group="europe")], None)
    bkk = find_deal(cfg, "asia", "BKK", "business", [offer(6800, dest="BKK", cabin="business")], None)
    sel = find_deal(cfg, "asia", "SEL", "economy", [offer(2390, dest="SEL")], None)
    app.dispatch(cfg, db, [bcn, bkk, sel], Telegram("t", "1", db), SmsApi(None, None), NOW)
    assert len(sent) == 2 and "Azja" in sent[0] and "Bangkok biznes 6800" in sent[0] and "Barcelona" in sent[1]
    # alternatywa tańsza od głównej oferty: "taniej o", nie "+-"
    d = find_deal(cfg, "asia", "TYO", "economy", [long_offer(2300), replace(offer(2480, d0=date(2027, 2, 10)), airline="FR")], None)
    d.bag_alt = long_offer(2300)
    msg = format_deal(cfg, d)
    assert "+-" not in msg and "(taniej o 180)" in msg and "ponad dobę" in msg
    # długie linki nie liczą się do limitu Telegrama
    text = "\n\n".join([f'<a href="https://x/{"a" * 2000}">link</a> opis'] * 5)
    assert len(_chunks(text, 3900, visible_len)) == 1 and visible_len("<b>a&amp;b</b> 🔥") == 6


def test_scan_stops_when_api_is_down(cfg, db):
    from flightdeals.travelpayouts import TravelpayoutsError

    class Down(FakeClient):
        def economy_round_trips(self, origin, dest, group):
            self.requests_made += 1
            raise TravelpayoutsError("HTTP 503")
        business_round_trips = economy_round_trips
    c = Down({})
    deals, errors, _ = app.scan(cfg, db, c, NOW)
    # lotniska jednej trasy idą naraz (6), więc przerywamy po pełnej trasie, która przekroczy limit
    assert app.MAX_FAILS_IN_ROW <= c.requests_made < app.MAX_FAILS_IN_ROW + 6 and "Przerwano skan" in errors[-1]


def test_steal_sms_not_blocked_by_serpapi_budget(cfg, db):
    from flightdeals.verify import Verifier
    d = find_deal(cfg, "asia", "TYO", "economy", [offer(2000)], None)
    assert app.confirmed_steal(cfg, d)                     # nie sprawdzono (limit) → SMS idzie

    class Boom:
        def get(self, *a, **k):
            raise ConnectionError("serpapi down")
    v = Verifier("k", cfg, db, session=Boom())
    assert v.verify(d.offer, NOW) is None
    used = db.conn.execute("SELECT SUM(calls) FROM verifications").fetchone()[0]
    assert used == 1                                        # nieudane zapytanie też liczy się do limitu


def test_telegram_partial_send_and_retry_after(db, monkeypatch):
    from flightdeals import notify
    from flightdeals.notify import Telegram
    monkeypatch.setattr(notify.time, "sleep", lambda s: None)
    calls = []

    class S:
        def post(self, url, json, timeout):
            calls.append(json["text"][:5])

            class R:
                def json(self_inner):
                    if len(calls) == 2:   # 429 - spróbuj za 3 s
                        return {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 3}}
                    if len(calls) >= 4:   # trzecia część nie przechodzi wcale
                        return {"ok": False, "description": "Bad Request"}
                    return {"ok": True}
            return R()
    tg = Telegram("t", "1", db, session=S())
    text = "\n\n".join(["x" * 3000] * 3)
    assert tg.send(text) is True          # pierwsza część doszła → nie wysyłamy całości ponownie
    assert len(calls) == 4                # 1, 2 (429), 2 ponownie, 3 (błąd)


def test_google_gets_airports_not_city_codes(cfg, db):
    from flightdeals.verify import Verifier
    seen = []

    class S:
        def get(self, url, params, timeout):
            seen.append(params)

            class R:
                def json(self_inner):
                    return {"error": "Google Flights hasn't returned any results for this query."}
            return R()
    v = Verifier("k", cfg, db, session=S())
    biz = offer(7580, cabin="business")              # w biznesie źródło podaje tylko miasto: TYO
    assert v.verify(biz, NOW) is None and not v.over_budget
    assert seen[0]["arrival_id"] == "NRT,HND" and seen[0]["departure_id"] == "WAW"



def test_business_link_and_google_gap(cfg):
    from flightdeals import links
    from flightdeals.notify import price_lines
    from flightdeals.verify import Verification
    biz = offer(7615, dest="HKT", cabin="business", d0=date(2027, 2, 27), stay=12)
    assert links.aviasales(biz) == "https://www.aviasales.com/search/WAW2702HKT1103c1?currency=pln"
    v = Verification(price=15289.0)
    text = "\n".join(price_lines(biz, v))
    assert "Google Flights: 15289 zł na żywo (drożej o 7674 zł" in text and "o 101% więcej" in text
    assert "⚠️" not in "\n".join(price_lines(biz, Verification(price=7800.0)))   # +2% - w porządku


def test_sms_only_for_asia(cfg, db, monkeypatch):
    from flightdeals.notify import SmsApi, Telegram
    sms_sent = []
    monkeypatch.setattr(Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: True)
    monkeypatch.setattr(SmsApi, "enabled", property(lambda self: True))
    monkeypatch.setattr(SmsApi, "send", lambda self, t, silent=False: sms_sent.append(t))
    bcn = find_deal(cfg, "europe", "BCN", "economy", [offer(120, dest="BCN", group="europe")], None)
    tyo = find_deal(cfg, "asia", "TYO", "economy", [offer(2000)], None)
    assert bcn.level == tyo.level == "steal"
    app.dispatch(cfg, db, [bcn, tyo], Telegram("t", "1", db), SmsApi("x", "y"), NOW)
    assert len(sms_sent) == 1 and "Tokio" in sms_sent[0]
    # RSS: błąd taryfowy do Europy - tylko Telegram; do Azji - także SMS
    items = [rss.FeedItem("Fly4free", "e1", "Błąd taryfowy! Barcelona za 49 zł", "https://x", ""),
             rss.FeedItem("Fly4free", "e2", "Błąd taryfowy! Tokio z Warszawy za 1500 zł", "https://y", "")]
    monkeypatch.setattr(rss, "fetch", lambda feed, session=None: items if feed["name"] == "Fly4free" else [])
    db.set("rss_init:Fly4free", "x")
    db.set("rss_init:Travel Dealz", "x")
    sms_sent.clear()
    app.check_rss(cfg, db, Telegram("t", "1", db), SmsApi("x", "y"), NOW)
    assert len(sms_sent) == 1 and "Tokio" in sms_sent[0]


def test_external_links_open_in_new_tab():
    from flightdeals.dashboard import _external_new_tab
    out = _external_new_tab('<a class="primary" href="https://www.aviasales.com/x">A</a> <a href="europa.html">E</a>')
    assert '<a target="_blank" rel="noopener" class="primary" href="https://www.aviasales.com/x">' in out
    assert '<a href="europa.html">' in out


def test_found_at_parsed_and_stored(db):
    from flightdeals.models import age_hours, age_text
    v3 = {"data": [{"price": 2920, "departure_at": "2027-02-01T09:40:00+01:00",
                    "return_at": "2027-02-11T17:35:00+09:00", "airline": "EY"}]}
    found = {("2027-02-01T09:40:00+01:00", "2027-02-11T17:35:00+09:00", 2920): "2026-12-06T12:00:00Z"}
    o = parse_v3(v3, "WAW", "TYO", "asia", found)[0]
    assert o.found_at == "2026-12-06T12:00:00Z"
    assert parse_v3(v3, "WAW", "TYO", "asia")[0].found_at == ""          # bez drugiego zapytania: nie wiadomo
    biz = parse_v2_latest({"data": [{"value": 7601, "trip_class": 1, "depart_date": "2027-03-08T19:30:00+01:00",
                                     "return_date": "2027-03-22T14:20:00+09:00", "found_at": "2026-12-08T11:00:00Z"}]},
                          "WAW", "TYO", "asia", "business")[0]
    assert biz.found_at == "2026-12-08T11:00:00Z"
    db.add_observations(NOW, [(o, o.price)])
    assert db.latest_offers("TYO", "economy")[0].found_at == "2026-12-06T12:00:00Z"
    h = age_hours(o, NOW)  # NOW = 8.12 12:00 czasu PL = 11:00 UTC
    assert round(h) == 47 and age_text(h) == "sprzed 47 h" and age_text(72) == "sprzed 3 dni"
    assert age_text(None) == "wiek ceny nieznany"


def test_old_unconfirmed_steal_is_not_steal(cfg, db, monkeypatch):
    from dataclasses import replace
    from flightdeals.notify import SmsApi, Telegram
    sent, sms_sent = [], []
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: sent.append(t) or True)
    monkeypatch.setattr(Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(SmsApi, "enabled", property(lambda self: True))
    monkeypatch.setattr(SmsApi, "send", lambda self, t, silent=False: sms_sent.append(t))
    old = replace(offer(1700), found_at="2026-12-03T10:00:00Z")      # 5 dni temu, Google niedostępny
    deal = find_deal(cfg, "asia", "TYO", "economy", [old], None)
    assert deal.level == "steal"
    app.dispatch(cfg, db, [deal], Telegram("t", "1", db), SmsApi("x", "y"), NOW, None)
    assert deal.level == "good" and "STEAL niepotwierdzony" in sent[0] and "sprzed 5 dni" in sent[0]
    assert "stara cena" in sent[0] and sms_sent == []
    # świeża cena (sprzed 3 h) zostaje STEAL i idzie SMS
    sent.clear()
    fresh = replace(offer(1650, dest="OSA"), found_at="2026-12-08T08:00:00Z")
    d2 = find_deal(cfg, "asia", "OSA", "economy", [fresh], None)
    app.dispatch(cfg, db, [d2], Telegram("t", "1", db), SmsApi("x", "y"), NOW, None)
    assert d2.level == "steal" and "sprzed 3 h" in sent[0] and len(sms_sent) == 1


def test_old_steal_confirmed_by_google_stays(cfg, db):
    from dataclasses import replace
    from flightdeals.verify import Verification
    old = replace(offer(1700), found_at="2026-12-03T10:00:00Z")
    deal = find_deal(cfg, "asia", "TYO", "economy", [old], None)
    deal.verification = Verification(price=1750.0)
    app.apply_freshness(cfg, deal, NOW)
    assert deal.level == "steal"


def test_google_blind_to_airline_does_not_downgrade(cfg, db, monkeypatch):
    """Google przez API nie widzi części taryf (np. Air China) - wtedy nie podważa ceny ze źródła."""
    import copy
    from dataclasses import replace
    from flightdeals.notify import SmsApi, Telegram, carrier_text
    from flightdeals.verify import Verifier, parse, summary_lines
    sent = []
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: sent.append(t) or True)
    monkeypatch.setattr(Telegram, "enabled", property(lambda self: True))
    monkeypatch.setattr(SmsApi, "enabled", property(lambda self: False))
    others = copy.deepcopy(SERP)                       # w wynikach Google tylko Air China i LOT, a oferta to Qatar
    v = parse(others, "QR")
    assert v.airline_seen is False and parse(others, "LO").airline_seen is True
    assert parse({"other_flights": [{"flights": [{"airline": "X", "flight_number": "CA 910"}], "price": 1}]},
                 "CA").airline_seen is True
    assert "nie pokazuje lotów Qatar Airways" in summary_lines(v, 1700)[0]
    sent_params = []

    class Recording:
        def get(self, url, params=None, timeout=None):
            sent_params.append(params)
            return FakeResp(others)

    session = Recording()
    cfg["_verifier_enabled"] = True
    deal = find_deal(cfg, "asia", "TYO", "economy", [replace(offer(1700), airline="QR")], None)
    app.dispatch(cfg, db, [deal], Telegram("t", "1", db), SmsApi("x", "y"), NOW, Verifier("key", cfg, db, session))
    assert deal.level == "steal" and "niepotwierdzony" not in sent[0]
    assert "nie pokazuje lotów Qatar Airways" in sent[0]
    assert sent_params[0]["sort_by"] == 2 and sent_params[0]["deep_search"] == "true"
    # biznes bez linii: Google dużo drożej → to inny lot, nie podpisujemy oferty jego liniami
    biz = replace(offer(7600, cabin="business"), airline="", seller="Gotogate")
    far = parse({"best_flights": [{"flights": [{"airline": "Etihad"}], "price": 14218}]})
    assert "Etihad" not in carrier_text(cfg, biz, far)
    assert summary_lines(far, 7600) == ["🔎 Google Flights: najtaniej 14218 zł (drożej o 6618 zł) - to inny lot niż w ofercie; szczegóły w linku"]


def test_abroad_needs_clear_saving(cfg):
    # z Polski 3100: z zagranicy musi być taniej o max(400 zł, 12% = 372 zł) = 400 zł
    assert abroad_saving_ok(cfg, 2700, 3100) and not abroad_saving_ok(cfg, 2750, 3100)
    # biznes 10 000: 12% = 1200 zł
    assert not app.abroad_saving_ok(cfg, 9000, 10000) and abroad_saving_ok(cfg, 8800, 10000)
    assert abroad_saving_ok(cfg, 5000, None)       # brak ceny z Polski - nie blokujemy


def test_combo_with_airport_change_is_not_steal(cfg):
    from dataclasses import replace
    from flightdeals.notify import combo_text, format_deal, headline
    # TYO_COMBO: Ryanair na 1. odcinku i zmiany lotnisk MXP→BGY, CRL→BRU; podróż 46 h → limity czasu wyłączamy
    cfg["groups"]["asia"]["max_travel_hours"] = 60
    cfg["groups"]["asia"]["steal_max_travel_hours"] = 60
    combo = replace(offer(1500, d0=date(2027, 1, 10)), link=TYO_COMBO, airline="FR", transfers_to=4, transfers_back=2)
    plain = replace(offer(2150, d0=date(2027, 1, 20)), airline="CA")
    deal = find_deal(cfg, "asia", "TYO", "economy", [combo, plain], None)
    # najtańsza ze zmianą lotniska spada do 👀; na jednym bilecie 2150 zł (≤ progu STEAL) wygrywa jako STEAL
    assert deal.level == "steal" and deal.offer is plain
    only_combo = find_deal(cfg, "asia", "TYO", "economy", [combo], None)
    assert only_combo.level == "good" and "bilety łączone ze zmianą lotniska (MXP→BGY, CRL→BRU)" in only_combo.reason
    text = combo_text(cfg, combo)
    assert text.startswith("🧩 Bilety łączone") and "MXP→BGY" in text and combo_text(cfg, plain) == ""
    assert "bilety łączone ze zmianą lotniska" in headline(cfg, only_combo)
    with_alt = find_deal(cfg, "asia", "TYO", "economy", [combo, replace(plain, price=4000)], None)
    assert with_alt.offer is combo and with_alt.combo_alt is not None
    assert "z walizką w cenie i na jednym bilecie najtaniej: <b>4000 zł</b>" in format_deal(cfg, with_alt, NOW)
    cfg["combo"]["steal_with_airport_change"] = True
    assert find_deal(cfg, "asia", "TYO", "economy", [combo], None).level == "steal"


def test_affiliate_wraps_only_aviasales(cfg):
    from flightdeals import links
    o = offer(1700)
    try:
        links.set_affiliate("")
        assert links.aviasales(o).startswith("https://www.aviasales.com/search/")
        links.set_affiliate("https://tp.media/r?marker=123&p=4114&u={url}")
        a = links.aviasales(o)
        assert a.startswith("https://tp.media/r?marker=123.alert&p=4114&u=https%3A%2F%2Fwww.aviasales.com%2Fsearch%2F")
        assert "%3Fcurrency%3Dpln" in a
        with links.subid("kanal"):
            assert "marker=123.kanal&" in links.aviasales(o)
        assert "marker=123.alert&" in links.aviasales(o)
        assert links.kiwi(o).startswith("https://www.kiwi.com/")   # inne serwisy bez zmian
    finally:
        links.set_affiliate("")


def test_public_channel_levels_and_summary(cfg, db, monkeypatch):
    from dataclasses import replace
    from flightdeals import links
    from flightdeals.notify import SmsApi, Telegram
    sent = []
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: sent.append((self.chat_id, t, silent)) or True)
    monkeypatch.setattr(SmsApi, "send", lambda self, t, silent=False: None)
    assert cfg["channel"]["levels"] == {"asia": ["steal", "good"], "europe": ["steal"], "world": ["steal", "good"]}
    cfg["channel"]["chat"] = "@kanal"
    chan = Telegram("t", "@kanal", db)
    fresh = "2026-12-08T08:00:00Z"
    steal = find_deal(cfg, "asia", "OSA", "economy", [replace(offer(1650, dest="OSA"), found_at=fresh)], None)
    stale = find_deal(cfg, "asia", "TYO", "economy", [replace(offer(1700), found_at="2026-12-03T10:00:00Z")], None)
    good = find_deal(cfg, "asia", "SEL", "economy", [replace(offer(2300, dest="SEL"), found_at=fresh)], None)
    old_good = find_deal(cfg, "asia", "HKG", "economy", [replace(offer(2300, dest="HKG"), found_at="2026-12-03T10:00:00Z")], None)
    eu_good = find_deal(cfg, "europe", "BCN", "economy", [replace(offer(170, dest="BCN", group="europe"), found_at=fresh)], None)
    assert [d.level for d in (steal, good, old_good, eu_good)] == ["steal", "good", "good", "good"]
    links.set_affiliate("https://tp.media/r?marker=123&u={url}")
    app.dispatch(cfg, db, [steal, stale, good, old_good, eu_good], Telegram("t", "1", db), SmsApi(None, None), NOW, None, chan)
    public = [t for c, t, _ in sent if c == "@kanal"]
    assert len(public) == 2
    assert "Osaka" in public[0] and "Wszystkie ceny i historia" in public[0] and "marker=123.kanal" in public[0]
    # 👀 z Azji tylko świeże: Seul tak; Hongkong (stara cena), Tokio (STEAL spadł do 👀 przez starą cenę) i Barcelona nie
    assert public[1].startswith("👀🇰🇷 <b>Seul za 2300 zł</b> w obie strony")
    assert "Hongkong" not in public[1] and "Tokio" not in public[1] and "Barcelona" not in public[1]
    assert len([1 for c, _, _ in sent if c == "1"]) == 3   # Twoje alerty bez zmian: 🔥 Osaka + 👀 Azja + 👀 Europa
    # codzienne zestawienie: obie grupy, z linkami partnerskimi „kanal”
    for o in (replace(offer(1650, dest="OSA"), found_at=fresh), replace(offer(170, dest="BCN", group="europe"), found_at=fresh)):
        db.add_observations(NOW, [(o, o.price)])
        db.set_month_min(o.destination, "economy", NOW, [("2027-02", o.price, o.price, o.depart.isoformat(),
                                                          o.ret.isoformat(), o.origin_airport, 0, 0)])
    text = app.channel_summary(cfg, db, NOW)
    assert "Najtańsze loty · 08.12" in text and "<b>Azja</b>" in text and "<b>Europa</b>" in text
    assert "Osaka: <b>1650 zł</b> · 01.02-11.02" in text and "Barcelona: <b>170 zł</b>" in text
    assert "marker=123.kanal" in text and "Wszystkie ceny i historia" in text
    # bez kanału nic publicznie
    sent.clear()
    cfg["channel"]["chat"] = ""
    d = find_deal(cfg, "asia", "HKG", "economy", [replace(offer(1500, dest="HKG"), found_at=fresh)], None)
    app.dispatch(cfg, db, [d], Telegram("t", "1", db), SmsApi(None, None), NOW, None, chan)
    assert all(c == "1" for c, _, _ in sent)


def test_public_post_format(cfg):
    from dataclasses import replace
    from flightdeals import public
    o = replace(offer(138, dest="BCN", group="europe", origin="KRK"), airline="W6", transfers=0)
    d = find_deal(cfg, "europe", "BCN", "economy", [o], None)
    text = public.deal_post(cfg, d, NOW, "europa.html")
    assert text.startswith("🔥🇪🇸 <b>Barcelona za 138 zł</b> w obie strony")
    assert "📅 01.02-11.02.2027 (10 dni) · z Krakowa" in text
    assert "Wizz Air · bez przesiadek" in text and "mały plecak" in text and "walizka w cenie" not in text
    assert "Kup w Aviasales" in text and "europa.html" in text
    assert public.flag("JP") == "🇯🇵" and public.flag(None) == "✈️"


def test_world_group_scans_only_its_origins(cfg, db):
    calls = []

    class Rec(FakeClient):
        def economy_round_trips(self, origin, dest, group):
            calls.append((origin, dest))
            return super().economy_round_trips(origin, dest, group)

    deals, errors, _ = app.scan(cfg, db, Rec({("WAW", "DXB", "economy"): 1000, ("KTW", "ATH", "economy"): 210}), NOW)
    assert {o for o, d in calls if d == "DXB"} == {"WAW", "KRK"}
    assert {o for o, d in calls if d == "ATH"} == {"WAW", "KRK", "KTW", "GDN", "WRO", "POZ"}
    levels = {(d.offer.destination, d.level) for d in deals}
    assert ("DXB", "steal") in levels and ("ATH", "steal") in levels


def _any(dest, price, km, found="2026-12-08T08:00:00Z", dep="2027-01-15", ret="2027-01-20", origin="WAW"):
    return {"origin": origin, "destination": dest, "value": price, "depart_date": dep + "T08:00:00+01:00",
            "return_date": ret + "T10:00:00+01:00", "found_at": found, "distance": km, "number_of_changes": 0,
            "gate": "x"}


def test_discover_finds_only_surprising_fresh_prices(cfg, db, monkeypatch):
    from flightdeals import discover
    from flightdeals.notify import Telegram
    names = {"BTS": ("Bratysława", "SK"), "TIA": ("Tirana", "AL"), "JFK": ("Nowy Jork", "US"),
             "GOI": ("Goa", "IN"), "GDN": ("Gdańsk", "PL"), "OSL": ("Oslo", "NO")}
    monkeypatch.setattr(discover, "place", lambda db, code, session=None: names[code])
    items = [
        _any("BTS", 125, 530),                      # zwykła cena tanich linii (limit 100)
        _any("TIA", 99, 1300),                      # okazja: 99 zł na 1300 km (limit 120)
        _any("TIA", 119, 1300, origin="KTW"),       # droższa z Katowic - liczy się najtańsza
        _any("GOI", 1900, 6200),                    # okazja: Goa 1900 (limit 1400)? nie - za drogo
        _any("OSL", 60, 1050, found="2026-12-01T08:00:00Z"),  # stara cena (7 dni) - pomijamy
        _any("ROM", 50, 1300),                      # stały kierunek - obsługuje zwykły skan
        _any("GDN", 30, 280),                       # krajowy
        _any("BTS", 80, 530, dep="2027-01-15", ret="2027-01-16"),  # 1 dzień pobytu - za krótko
    ]
    finds = discover.find(cfg, db, items, NOW)
    assert [(f.offer.destination, f.offer.price, f.name) for f in finds] == [("TIA", 99.0, "Tirana")]
    text = discover.post(cfg, finds[0], NOW)
    assert text.startswith("🎯🇦🇱 <b>Tirana za 99 zł</b> w obie strony")
    assert "z Warszawy" in text and "ok. 1 300 km" in text and "Kup w Aviasales" in text

    sent = []
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: sent.append(t) or True)

    class C:
        def latest_anywhere(self, origin):
            return items if origin == "WAW" else []

    chan = Telegram("t", "@kanal", db)
    assert discover.run_discover(cfg, db, C(), chan, NOW.replace(hour=12)) == 1
    assert discover.run_discover(cfg, db, C(), chan, NOW.replace(hour=12, minute=30)) == 0   # już było
    assert discover.run_discover(cfg, db, C(), chan, NOW.replace(hour=23)) == 0             # w nocy nie
    items.append(_any("JFK", 900, 6850))           # nowe: Nowy Jork za 900 (limit 1400)
    assert discover.run_discover(cfg, db, C(), chan, NOW.replace(hour=13)) == 1
    assert len(sent) == 2 and "Nowy Jork za 900 zł" in sent[1]
    cfg["discover"]["max_per_day"] = 2
    items.append(_any("GOI", 1200, 6200))
    assert discover.run_discover(cfg, db, C(), chan, NOW.replace(hour=14)) == 0             # limit dzienny


def test_discover_skips_routes_that_are_always_cheap(cfg, db, monkeypatch):
    from datetime import date as d
    from flightdeals import discover
    monkeypatch.setattr(discover, "place", lambda db, code, session=None: ("Tirana", "AL"))
    for i in range(1, 20):   # od 3 tygodni Tirana zawsze za ~100 zł
        db.update_daily_min(d(2026, 12, 8) - timedelta(days=i), "TIA", discover.CABIN, 100)
    assert discover.find(cfg, db, [_any("TIA", 99, 1300)], NOW) == []
    found = discover.find(cfg, db, [_any("TIA", 55, 1300)], NOW)      # o 45% taniej niż zwykle
    assert found and found[0].usual == 100


def test_social_card_and_caption(cfg):
    from dataclasses import replace
    from flightdeals import social
    o = replace(offer(138, dest="BCN", group="europe", origin="KRK"), airline="W6", transfers=0)
    d = find_deal(cfg, "europe", "BCN", "economy", [o], None)
    d.typical = 300
    p = social.deal_payload(cfg, d)
    assert p["city"] == "Barcelona" and p["country"] == "ES" and p["from"] == "z Krakowa" and p["usual"] == 300
    assert ["🎒", "mały plecak w cenie"] in p["pills"] and p["pills"][0] == ["🗓️", "1-11 lutego · 10 dni"]
    text = social.caption(cfg, p)
    assert text.startswith("🔥 OKAZJA: Barcelona 🇪🇸 za 138 zł w obie strony!")
    assert "taniej o 54%" in text and "#barcelona" in text and "link w bio" in text
    page = social.card_html(cfg, p)
    assert "Barcelona" in page and "138" in page and "-54%" in page and "data:image/svg+xml" in page
    for t in (text, page):  # bez długich myślników w tekstach dla ludzi
        assert "—" not in t and "–" not in t
    assert social.pl_dates(date(2027, 2, 28), date(2027, 3, 7)) == "28 lutego - 7 marca"


def test_social_queue_and_publish_limits(cfg, db):
    from flightdeals import social
    cfg["instagram"].update(enabled=True, publish=True, max_per_day=2, max_per_run=1, max_age_hours=12)
    base = {"city": "X", "country": "ES", "price": 100, "from": "z Krakowa", "stops": "", "pills": [], "usual": None,
            "warn": "", "depart": "2027-02-01", "ret": "2027-02-08", "stay": 7, "hashtag": "x"}
    social.enqueue(cfg, db, {**base, "kind": "good", "city": "Ateny"}, NOW - timedelta(hours=1))
    social.enqueue(cfg, db, {**base, "kind": "steal", "city": "Malta"}, NOW - timedelta(hours=2))
    social.enqueue(cfg, db, {**base, "kind": "steal", "city": "Rodos"}, NOW - timedelta(hours=20))  # za stara
    assert social.pending(db) == 3
    social.enqueue(cfg, db, {**base, "kind": "steal", "city": "Malta"}, NOW)  # duplikat w ciągu doby
    assert social.pending(db) == 3
    db.conn.execute("UPDATE social SET status = 'rendered', image = id || '.jpg'")
    posted = []

    def post(cfg, token, acc, url, text):
        posted.append((acc, url, text.splitlines()[0]))
        return "m1"

    assert social.publish(cfg, db, "", NOW, ready=lambda u: True, post=post) == 0  # bez tokenu nic
    assert social.publish(cfg, db, "T", NOW, ready=lambda u: False, post=post) == 0  # obrazka jeszcze nie ma
    assert social.publish(cfg, db, "T", NOW, ready=lambda u: True, post=post) == 1
    assert posted[0][0] == "17841461155261980" and posted[0][1].startswith("https://bejkerlata.pl/ig/")
    assert "Malta" in posted[0][2]  # 🔥 przed 👀
    assert social.publish(cfg, db, "T", NOW, ready=lambda u: True, post=post) == 1
    assert "Ateny" in posted[1][2]
    status = dict(db.conn.execute("SELECT payload, status FROM social").fetchall())
    assert sorted(status.values()) == ["expired", "posted", "posted"]
    night = NOW.replace(hour=23)
    social.enqueue(cfg, db, {**base, "kind": "steal", "city": "Faro"}, night)
    db.conn.execute("UPDATE social SET status = 'rendered', image = 'f.jpg' WHERE status = 'new'")
    assert social.publish(cfg, db, "T", night, ready=lambda u: True, post=post) == 0  # noc
    cfg["instagram"]["publish"] = False
    assert social.publish(cfg, db, "T", NOW + timedelta(days=1), ready=lambda u: True, post=post) == 0


def test_channel_posts_go_to_instagram_queue(cfg, db):
    from dataclasses import replace
    from flightdeals import social
    from flightdeals.notify import SmsApi, Telegram
    sent = []
    tg = Telegram("t", "me", db)
    tg.send = lambda text, silent=False: True
    ch = Telegram("t", cfg["channel"]["chat"], db)
    ch.send = lambda text, silent=False: sent.append(text) or True
    o = replace(offer(138, dest="BCN", group="europe", origin="KRK"), airline="W6", transfers=0,
                found_at="2026-12-08T09:00:00Z")
    d = find_deal(cfg, "europe", "BCN", "economy", [o], None)
    app.dispatch(cfg, db, [d], tg, SmsApi(None, None), NOW, None, ch)
    assert sent and social.pending(db) == 1


def test_threads_token_text_and_publish(cfg, db):
    from flightdeals import social, threads
    threads.save_token(db, "sekret", "TOKEN123", 5184000, NOW)
    assert "TOKEN123" not in (db.get("threads_token") or "")  # w bazie tylko zaszyfrowany
    assert threads.load_token(db, "sekret") == "TOKEN123" and threads.load_token(db, "inny") == ""
    assert 59 < threads.days_left(db, NOW) <= 60
    base = {"kind": "steal", "city": "Malta", "country": "MT", "price": 150, "from": "z Katowic",
            "stops": "bez przesiadek", "pills": [["🗓️", "x"], ["✈️", "Wizz Air · ok. 3 h"], ["🎒", "mały plecak w cenie"]],
            "usual": 320, "warn": "", "depart": "2027-01-10", "ret": "2027-01-16", "stay": 6, "hashtag": "malta",
            "url": "https://www.aviasales.com/search/KTW1001MLA16011"}
    t = threads.text(cfg, base, "https://aviasales.tpx.lt/abc")
    assert t.startswith("🔥 Malta 🇲🇹 za 150 zł w obie strony!") and "(link afiliacyjny, reklama)" in t
    assert "t.me/kapitanokazja" in t and "—" not in t and threads.length(t) <= threads.LIMIT
    long = threads.text(cfg, base, "https://tp.media/r?" + "x" * 420)  # bardzo długi link: tniemy szczegóły
    assert threads.length(long) <= threads.LIMIT and "tp.media" not in long and "Link do biletów: t.me/kapitanokazja" in long
    cfg["instagram"]["enabled"] = True
    social.enqueue(cfg, db, base, NOW - timedelta(hours=1))
    db.conn.execute("UPDATE social SET status = 'posted', image = 'm.jpg'")
    db.set("threads_user_id", "42")
    sent = []
    post = lambda token, uid, url, body: sent.append((token, uid, url, body)) or "T1"  # noqa: E731
    env = {"THREADS_APP_SECRET": "sekret", "TRAVELPAYOUTS_TOKEN": "tp"}
    assert threads.publish(cfg, db, {}, NOW, ready=lambda u: True, post=post) == 0  # bez sekretu nic
    n = threads.publish(cfg, db, env, NOW, ready=lambda u: True, post=post,
                        shorten=lambda url, tok, sub: "https://aviasales.tpx.lt/abc" if sub == "threads" else None)
    assert n == 1 and sent[0][:3] == ("TOKEN123", "42", "https://bejkerlata.pl/ig/m.jpg")
    assert "https://aviasales.tpx.lt/abc" in sent[0][3]
    assert threads.publish(cfg, db, env, NOW, ready=lambda u: True, post=post) == 0  # już opublikowana
    assert db.conn.execute("SELECT th_status FROM social").fetchone()[0] == "posted"


def test_short_affiliate_parses_partner_url(monkeypatch):
    from flightdeals import links
    links.set_affiliate("https://tp.media/r?campaign_id=100&marker=818828&p=4114&trs=614474&u={url}")

    class Resp:
        def json(self):
            return {"code": "success", "result": {"links": [{"code": "success", "partner_url": "https://aviasales.tpx.lt/Ab1"}]}}

    class S:
        def post(self, url, **kw):
            assert kw["json"]["trs"] == 614474 and kw["json"]["marker"] == 818828
            assert kw["json"]["links"][0]["sub_id"] == "threads"
            return Resp()
    assert links.short_affiliate("https://www.aviasales.com/search/X", "tok", "threads", S()) == "https://aviasales.tpx.lt/Ab1"
    assert links.short_affiliate("https://www.google.com/", "tok", "threads", S()) is None


def test_extras_esim_and_klook_links(cfg, db):
    from dataclasses import replace
    from flightdeals import extras, links, public, threads
    assert extras.esim_url("ES") is None and extras.esim_url("PL") is None and extras.esim_url("") is None
    assert extras.esim_url("JP") == "https://yesim.app/country/japan/"
    assert extras.esim_url("KR") == extras.YESIM_HOME  # kraj bez potwierdzonej strony → strona główna
    assert extras.klook_url("TYO") == "https://www.klook.com/search/result/?query=Tokyo"
    assert extras.klook_url("BCN") is None
    calls = []

    def create(url, token, sub, session=None):
        calls.append((url, sub))
        if "klook" in url:
            return None, "program nieaktywny"
        return f"https://yesim.tpx.lt/{len(calls)}", ""
    links.set_partner(extras.Partners(db, "tok", NOW, create=create))
    try:
        line = extras.channel_line("JP", "TYO")
        assert "📶" in line and "yesim.tpx.lt/1" in line and "atrakcje" not in line  # Klook odmówił - bez niego
        assert extras.channel_line("JP", "TYO") == line and len(calls) == 2  # z bazy; błąd Klook - dopiero jutro
        assert db.get("partner_err:kanal:https://www.klook.com/search/result/?query=Tokyo").endswith("nieaktywny")
        assert extras.channel_line("ES", "BCN") == ""  # UE - bez dodatków
        o = replace(offer(2100, dest="TYO"), transfers=1, found_at="2026-12-08T09:00:00Z")
        d = find_deal(cfg, "asia", "TYO", "economy", [o], None)
        post = public.deal_post(cfg, d, NOW, "azja.html")
        assert "🧳 Na miejscu: 📶" in post and post.index("Kup w Aviasales") < post.index("eSIM")
        assert extras.warm(cfg, db, NOW) > 0 and extras.warm(cfg, db, NOW) == 0  # raz dziennie
        p = {"kind": "steal", "city": "Tokio", "country": "JP", "price": 2100, "from": "z Warszawy",
             "stops": "1 przesiadka", "pills": [["🗓️", "x"]], "usual": None, "warn": "",
             "depart": "2027-02-01", "ret": "2027-02-11", "stay": 10, "url": "u", "dest": "TYO"}
        ex = extras.links_for("JP", "TYO", "threads")
        t = threads.text(cfg, p, "https://aviasales.tpx.lt/abc", ex)
        assert "📶 Internet (eSIM): https://yesim.tpx.lt/" in t and threads.length(t) <= threads.LIMIT
        t2 = threads.text(cfg, p, "https://tp.media/r?" + "x" * 270, ex)  # za mało miejsca: dodatek wypada pierwszy
        assert "eSIM" not in t2 and "tp.media" in t2 and "✈️" in t2
    finally:
        links.set_partner(None)


def test_reel_html_and_soundtrack(cfg):
    from flightdeals import reel
    p = {"kind": "good", "city": "Tokio", "country": "JP", "price": 2390, "from": "z Warszawy", "stops": "1 przesiadka",
         "pills": [["🗓️", "3-17 marca · 14 dni"], ["✈️", "Air China · ok. 15 h"]], "usual": 3500, "warn": ""}
    h = reel.reel_html(cfg, p)
    assert "Tokio" in h and "-32%" in h and "t.me/kapitanokazja" in h and "Lecisz?" in h
    assert "—" not in h and "–" not in h
    assert "width:215px" in h  # przy cenie czterocyfrowej mniejsza naklejka, żeby nie wchodziła na „zł”
    assert reel.duration() == 10.0 and reel.duration(12) == 13.6
    s = reel.soundtrack(2.0)
    assert len(s) == 2 * reel.RATE and max(abs(x) for x in s) <= 0.91


def test_reels_pick_publish_and_extras(cfg, db):
    import json as _json
    from flightdeals import reels, social, threads
    reels.SLEEP = lambda s: None
    ev = NOW.replace(hour=19)

    def pay(city, price, kind="good", usual=None):
        return {"kind": kind, "city": city, "country": "MT", "price": price, "from": "z Katowic", "stops": "bez przesiadek",
                "pills": [["🗓️", "10-16 stycznia · 6 dni"]], "usual": usual, "warn": "", "depart": "2027-01-10",
                "ret": "2027-01-16", "stay": 6, "hashtag": _json.dumps(city)[1:-1].lower(), "url": "", "dest": "MLA"}
    cands = [pay("Rzym", 120, usual=200), pay("Malta", 150, "steal", 320), pay("Ateny", 180, "steal", 250),
             {**pay("Lizbona", 90), "warn": "bilety łączone"}]
    assert reels.pick(cfg, db, NOW.replace(hour=9), cands) is None  # za wcześnie
    assert reels.pick(cfg, db, NOW.replace(hour=14), cands) is None  # po południu, przed wieczorem
    assert reels.pick(cfg, db, ev, cands)["city"] == "Malta"  # 🔥 przed 👀, potem największy rabat
    assert reels.enqueue(cfg, db, ev, cands) == "Malta" and reels.enqueue(cfg, db, ev, cands) is None  # raz dziennie
    jutro = ev + timedelta(days=1)
    assert reels.pick(cfg, db, jutro, cands)["city"] == "Ateny"  # bez powtórki miasta
    assert reels.pending(db) == 1
    rid = db.conn.execute("SELECT id FROM reels").fetchone()[0]
    db.conn.execute("UPDATE reels SET status = 'rendered', video = ? WHERE id = ?", (rid + ".mp4", rid))
    # Instagram przetwarza: pierwszy przebieg tylko kontener, drugi publikuje
    states = iter(["IN_PROGRESS"] * 8 + ["FINISHED"])
    calls = []
    ig = {"create": lambda t, a, u, c: calls.append(("create", u, c)) or "C1",
          "status": lambda t, c: next(states), "publish": lambda t, a, c: calls.append(("pub", c)) or "M1"}
    sent = []

    class TG:
        enabled, chat_id = True, "me"

        def _api(self, method, **kw):
            sent.append((method, kw))
    env = {"INSTAGRAM_TOKEN": "x"}
    r1 = reels.publish(cfg, db, env, ev, TG(), ready=lambda u: True, ig=ig)
    assert r1 == {"ig": 0, "threads": 0, "telegram": 1}
    assert db.conn.execute("SELECT status, container FROM reels").fetchone() == ("container", "C1")
    assert calls[0][1].endswith(rid + ".mp4") and "#tanieloty" in calls[0][2]
    assert calls[0][2].count("#") <= 5  # limit hashtagów Instagrama
    assert sent[0][0] == "sendVideo" and "TikToka" in sent[0][1]["caption"] and "t.me/kapitanokazja" in sent[0][1]["caption"]
    r2 = reels.publish(cfg, db, env, ev, TG(), ready=lambda u: True, ig=ig)
    assert r2["ig"] == 1 and r2["telegram"] == 0 and ("pub", "C1") in calls
    assert db.conn.execute("SELECT status, media_id FROM reels").fetchone() == ("posted", "M1")
    # Threads: ta sama okazja była dziś kartą → bez duplikatu
    social._table(db)
    db.conn.execute("INSERT INTO social (id, ts, kind, payload, status, th_status) VALUES ('x', ?, 'steal', ?, 'posted', 'posted')",
                    (ev.isoformat(), _json.dumps(pay("Malta", 150, "steal", 320))))
    threads.save_token(db, "s", "TOK", 5184000, ev)
    p = _json.loads(db.conn.execute("SELECT payload FROM reels").fetchone()[0])
    assert reels._threads(cfg, db, {"THREADS_APP_SECRET": "s"}, ev, rid, p, "u", post=lambda *a: 1 / 0) == 0
    assert db.conn.execute("SELECT th_status FROM reels").fetchone()[0] == "skipped"
    h = reels.index_html(db)
    assert "<video" in h and "opublikowany" in h


def test_weekly_report(cfg, db):
    from flightdeals import report
    assert report.DATE_FIELDS[0] == "date"  # API wymaga filtra właśnie po "date"
    assert report._names({"fields": [{"name": "booked_at", "type": "date", "available_filters": ["eq"]},
                                     {"name": "sub_id"}]}) == ["booked_at", "sub_id"]
    assert report._names({"booked_at": "date", "profit": "float"}) == ["booked_at", "profit"]
    assert report._names(["booked_at", "paid_profit"]) == ["booked_at", "paid_profit"]

    class R:
        def __init__(self, data, code=200):
            self.data, self.status_code, self.text = data, code, str(data)

        def json(self):
            return self.data
    bodies = []

    class S:
        def get(self, url, **kw):
            return R({"fields": [{"name": "created_at_day", "type": "date", "available_filters": ["ge"]},
                                 {"name": "paid_profit_eur"}, {"name": "processing_profit_eur"}, {"name": "price_eur"},
                                 {"name": "campaign_name_en"}, {"name": "state"}, {"name": "sub_id"}, {"name": "type"}]})

        def post(self, url, **kw):
            bodies.append(kw["json"])
            return R({"results": [{"created_at_day": "2026-12-09", "paid_profit_eur": 0, "processing_profit_eur": 12.5,
                                   "price_eur": 900, "campaign_name_en": "Aviasales", "sub_id": "818828.kanal",
                                   "state": "processing"}]})
    mon = datetime(2026, 12, 14, 9, 30, tzinfo=TZ)
    s = report.sales(db, "tok", date(2026, 12, 7), date(2026, 12, 14), S())
    assert s == [{"profit": 12.5, "price": 900.0, "name": "Aviasales", "sub": "818828.kanal", "state": "processing"}]
    assert bodies[0]["filters"][0] == {"field": "created_at_day", "op": "ge", "value": "2026-12-07"}
    assert {"field": "type", "op": "eq", "value": "action"} in bodies[0]["filters"]
    sent = []

    class TG:
        enabled = True

        def send(self, text, silent=False):
            sent.append(text)
            return True
    db.set("ig_posts:2026-12-09", "3")

    class Ch:
        enabled, chat_id = True, "-100"

        def _api(self, method, **params):
            assert method == "getChatMemberCount" and params["chat_id"] == "-100"
            return {"result": 57}
    db.set("members:2026-12-07", "40")
    assert not report.weekly(cfg, db, {}, mon.replace(hour=8), TG())  # przed 9:00
    assert report.weekly(cfg, db, {"TRAVELPAYOUTS_TOKEN": "tok"}, mon, TG(), S(), channel=Ch())
    assert "👥 Kanał: 57 obserwujących (+17 w tydzień)" in sent[0]
    assert db.get("report_sales:2026-51") == "rezerwacje: 1, prowizja: 12.50 EUR" and db.get("members:2026-12-14") == "57"
    assert report.members(db, date(2026, 12, 14), date(2026, 12, 21)) == (57, None, None)
    assert not report.weekly(cfg, db, {"TRAVELPAYOUTS_TOKEN": "tok"}, mon.replace(hour=12), TG(), S())  # raz
    t = sent[0]
    assert "Tydzień 07.12-13.12" in t and "Instagram: 3 kart" in t and "Aviasales · kanał: 12.50 €" in t and "czeka na potwierdzenie: 1" in t
    assert "—" not in t
    assert report.text(report.ours(db, date(2026, 12, 7), date(2026, 12, 14)), None, date(2026, 12, 7),
                       date(2026, 12, 14)).count("brak danych") == 1


def test_threads_intro_once(cfg, db, monkeypatch):
    from flightdeals import threads
    threads.save_token(db, "sekret", "TOKEN123", 5184000, NOW)
    db.set("threads_user_id", "42")
    cfg["threads"].update(enabled=True, intro="Hej, tu Kapitan Okazja", intro_link="https://t.me/kapitanokazja")
    monkeypatch.setattr(threads, "_req", lambda *a, **k: {"permalink": "https://www.threads.com/@kapitanokazja/post/X"})
    sent, msgs = [], []

    class TG:
        def send(self, text, silent=False):
            msgs.append(text)
    env = {"THREADS_APP_SECRET": "sekret"}
    noon = NOW.replace(hour=12)
    post = lambda token, uid, body, link: sent.append((token, uid, body, link)) or "P1"  # noqa: E731
    assert threads.intro(cfg, db, env, noon.replace(hour=3), TG(), post) is None  # w nocy nie
    assert threads.intro(cfg, db, env, noon, TG(), post) == "P1"
    assert sent == [("TOKEN123", "42", "Hej, tu Kapitan Okazja", "https://t.me/kapitanokazja")]
    assert "threads.com/@kapitanokazja/post/X" in msgs[0] and "Przypnij" in msgs[0]
    assert threads.intro(cfg, db, env, noon, TG(), post) is None and len(sent) == 1  # tylko raz

    def bad(*a):
        raise threads.ThreadsError("HTTP 500")
    db.set("threads_intro", "")
    for _ in range(4):
        threads.intro(cfg, db, env, noon, TG(), bad)
    assert db.get("threads_intro_tries") == "3"  # po 3 próbach przestaje


def test_sitemap_and_channel_description(cfg, db, tmp_path):
    from flightdeals import kapitan
    cfg["channel"] = {"username": "kapitanokazja", "description": "Tanie loty z Polski. kapitanokazja.pl"}
    cfg["site"] = {"public_url": "https://kapitanokazja.pl/"}
    kapitan.write_all(cfg, db, tmp_path, NOW)
    sm = (tmp_path / "sitemap.xml").read_text()
    assert "<loc>https://kapitanokazja.pl/</loc>" in sm and "europa.html" in sm
    assert "Sitemap: https://kapitanokazja.pl/sitemap.xml" in (tmp_path / "robots.txt").read_text()

    calls, msgs = [], []

    class Chan:
        chat_id = "-100"
        fail = False

        def _api(self, method, **kw):
            calls.append((method, kw))
            if self.fail:
                raise RuntimeError("Telegram setChatDescription: Bad Request: not enough rights")

    class TG:
        def send(self, text, silent=False):
            msgs.append(text)
    assert app.channel_description(cfg, db, Chan(), TG()) and calls[0][0] == "setChatDescription"
    assert not app.channel_description(cfg, db, Chan(), TG()) and len(calls) == 1  # ten sam tekst - nic
    cfg["channel"]["description"] = "Nowy opis"
    bad = Chan()
    bad.fail = True
    assert not app.channel_description(cfg, db, bad, TG()) and "uprawnienie" in msgs[0]
    assert not app.channel_description(cfg, db, bad, TG()) and len(msgs) == 1  # nie powtarza ostrzeżenia


def test_stock_video_background(db, tmp_path):
    from flightdeals import stock
    vids = [{"id": 1, "duration": 3, "video_files": [{"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "a"}]},
            {"id": 2, "duration": 12, "video_files": [
                {"file_type": "video/mp4", "width": 1920, "height": 1080, "link": "poziome"},
                {"file_type": "video/mp4", "width": 720, "height": 1280, "link": "b720"},
                {"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "b1080"}]},
            {"id": 3, "duration": 20, "video_files": [{"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "c"}]}]
    assert stock.choose(vids, set()) == (2, "b1080")  # za krótkie pomija, bierze pion najbliżej 1920
    assert stock.choose(vids, {2}) == (3, "c")  # bez powtórek
    assert stock.queries({"dest": "MLA", "city": "Malta"}) == ["Malta", "Malta aerial"]
    assert stock.queries({"dest": "XXX", "city": "Poprad"}) == ["Poprad", "Poprad aerial"]

    class R:
        def __init__(self, status=200, data=None, body=b""):
            self.status_code, self.data, self.body = status, data, body

        def json(self):
            return self.data

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            yield self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class S:
        def __init__(self):
            self.calls = []

        def get(self, url, **kw):
            self.calls.append((url, kw))
            if url == stock.API:
                return R(data={"videos": vids})
            return R(body=b"MP4DATA")
    s = S()
    p = {"dest": "MLA", "city": "Malta"}
    assert stock.fetch(db, p, tmp_path / "bg.mp4", "", s) is None and not s.calls  # bez klucza nic
    out = stock.fetch(db, p, tmp_path / "bg.mp4", "KEY", s)
    assert out.read_bytes() == b"MP4DATA" and s.calls[0][1]["headers"] == {"Authorization": "KEY"}
    assert s.calls[1][0] == "b1080"
    stock.fetch(db, p, tmp_path / "bg2.mp4", "KEY", s)
    assert s.calls[-1][0] == "c"  # następnym razem inne nagranie

    class Bad(S):
        def get(self, url, **kw):
            return R(status=401)
    assert stock.fetch(db, p, tmp_path / "bg3.mp4", "KEY", Bad()) is None  # błąd = zwykłe tło


def test_stock_pixabay(db, tmp_path):
    from flightdeals import stock
    hits = [{"id": 5, "duration": 4, "videos": {"medium": {"url": "krotkie", "width": 1920, "height": 1080, "size": 1}}},
            {"id": 6, "duration": 15, "videos": {"large": {"url": "4k", "width": 3840, "height": 2160, "size": 9},
                                                 "medium": {"url": "hd", "width": 1920, "height": 1080, "size": 5},
                                                 "small": {"url": "sd", "width": 1280, "height": 720, "size": 2}}},
            {"id": 7, "duration": 12, "videos": {"medium": {"url": "pion", "width": 1080, "height": 1920, "size": 5}}}]
    assert stock.choose_pixabay(hits, set()) == ("px7", "pion")  # pion ma pierwszeństwo
    assert stock.choose_pixabay(hits, {"px7"}) == ("px6", "hd")  # poziom: najmniejszy plik >= 1080 px

    class R:
        status_code = 200

        def __init__(self, data=None):
            self.data = data

        def json(self):
            return self.data

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            yield b"MP4"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls = []

    class S:
        def get(self, url, **kw):
            calls.append(url)
            return R({"hits": hits}) if url == stock.PIXABAY else R()
    p = {"dest": "MLA", "city": "Malta"}
    assert stock.fetch(db, p, tmp_path / "a.mp4", "", S(), pixabay_key="K").read_bytes() == b"MP4"
    assert calls == [stock.PIXABAY, "pion"]
    stock.fetch(db, p, tmp_path / "b.mp4", "", S(), pixabay_key="K")
    assert calls[2:] == ["hd"]  # wyniki z pamięci (24 h), inne nagranie


def test_reel_sample_sends_to_private_telegram(cfg, db, tmp_path, monkeypatch):
    from flightdeals import reel, reels, stock
    p = {"kind": "steal", "city": "Malta", "price": 150, "country": "MT", "pills": [], "warn": ""}
    monkeypatch.setattr(reels, "_candidates", lambda c, d, n: [p])
    got = {}
    monkeypatch.setattr(stock, "fetch", lambda db, p, dest, key, s, pixabay_key="": got.update(p=p) or None)

    def fake_render(cfg, p, out, background=None):
        out.write_bytes(b"MP4")
        return out
    monkeypatch.setattr(reel, "render", fake_render)

    class S:
        def post(self, url, **kw):
            got.update(url=url, data=kw["data"])

            class R:
                status_code = 200

                def json(self):
                    return {"ok": True}
            return R()
    env = {"TELEGRAM_BOT_TOKEN": "T", "TELEGRAM_CHAT_ID": "1", "PIXABAY_API_KEY": "K"}
    res = reels.sample(cfg, db, env, NOW, tmp_path, S())
    assert res.startswith("Malta: wysłano") and got["url"].endswith("/sendVideo")
    assert got["p"]["dest"] == "MLA"  # kod miasta odczytany z nazwy
    assert "nic nie opublikowano" in got["data"]["caption"] and not (tmp_path / "probka-reels").exists()


def test_one_call_verify_and_return_only_when_published(cfg, db, monkeypatch):
    import copy
    from flightdeals import public
    from flightdeals.notify import SmsApi, Telegram
    from flightdeals.verify import Verifier
    out = copy.deepcopy(SERP)
    out["best_flights"][0]["price"] = 1750
    out["best_flights"][0]["departure_token"] = "tok"
    ret = {"best_flights": [{"flights": [{"airline": "Air China"}], "layovers": [], "total_duration": 700, "price": 1760}]}

    class TwoStep:
        calls = 0

        def get(self, url, params=None, timeout=None):
            self.calls += 1
            return FakeResp(ret if params.get("departure_token") else out)

    # odrzucona okazja (Google drożej) = 1 zapytanie, bez powrotu
    s = TwoStep()
    v = Verifier("key", cfg, db, s).verify(offer(1000, d0=date(2027, 3, 1)), NOW, with_return=False)
    assert s.calls == 1 and not v.has_return and v.ret_token == "tok"
    from flightdeals.verify import summary_lines
    assert "Powrót: szczegóły w linku" in "\n".join(summary_lines(v, 1700))

    # potwierdzona okazja, która idzie na kanał: 1 + 1 zapytanie, a we wpisie godzina sprawdzenia i oznaczenie reklamy
    sent = []
    monkeypatch.setattr(Telegram, "send", lambda self, t, silent=False: sent.append((self.chat_id, t)) or True)
    monkeypatch.setattr(SmsApi, "send", lambda self, t, silent=False: None)
    cfg["channel"]["chat"] = "@kanal"
    s2 = TwoStep()
    verifier = Verifier("key", cfg, db, s2)
    deal = find_deal(cfg, "asia", "TYO", "economy", [offer(1700)], None)
    app.dispatch(cfg, db, [deal], Telegram("t", "1", db), SmsApi(None, None), NOW, verifier, Telegram("t", "@kanal", db))
    assert s2.calls == 2 and deal.verification.has_return
    assert db.conn.execute("SELECT calls FROM verifications WHERE key = ?", (deal.offer.key,)).fetchone()[0] == 2
    post = [t for c, t in sent if c == "@kanal"][0]
    assert "✅ sprawdzone w Google Flights o 12:00: 1760 zł" in post and public.AD_NOTE in post
    assert "—" not in post and "–" not in post


def test_channel_post_marked_gone(cfg, db):
    from dataclasses import replace
    from flightdeals import kapitan, posts, public

    class Chan:
        enabled = True

        def __init__(self):
            self.edits = []

        def edit(self, mid, text):
            self.edits.append((mid, text))
            return True

    fresh = "2026-12-08T08:00:00Z"
    o = replace(offer(1650, dest="OSA"), found_at=fresh)
    deal = find_deal(cfg, "asia", "OSA", "economy", [o], None)
    text = public.deal_post(cfg, deal, NOW)
    posts.track(db, 77, text, [(deal, public.title(cfg, deal))], NOW)
    ch = Chan()
    # skan godzinę później: ta sama cena jest → nic
    db.add_observations(NOW + timedelta(hours=1), [(o, o.price)])
    assert posts.check(cfg, db, ch, NOW + timedelta(hours=1)) == 0 and ch.edits == []
    # cena skoczyła: pierwszy skan to może być dziura w danych, dopiero drugi oznacza wpis
    up = replace(o, price=2600)
    db.add_observations(NOW + timedelta(hours=2), [(up, up.price)])
    assert posts.check(cfg, db, ch, NOW + timedelta(hours=2)) == 0
    db.add_observations(NOW + timedelta(hours=3), [(up, up.price)])
    assert posts.check(cfg, db, ch, NOW + timedelta(hours=3)) == 1
    mid, new = ch.edits[0]
    assert mid == 77 and "<s>" + public.title(cfg, deal) + "</s>" in new
    assert "❌ <b>Nieaktualne</b> od 08.12, 15:00 - w tym terminie już 2600 zł" in new
    assert posts.check(cfg, db, ch, NOW + timedelta(hours=4)) == 0  # raz oznaczony zostaje
    # statystyki na stronę: pokazujemy dopiero przy kilkunastu okazjach
    st = posts.stats(db)
    assert st["count"] == 1 and st["gone"] == 1
    cfg["site"]["trust_min_posts"] = 1
    db.record_run(NOW, "scan", True, "zapytań: 10, ofert: 2794, okazji: 1, błędów: 0")
    line = kapitan.trust_line(cfg, db, NOW + timedelta(hours=1))
    assert "W ostatniej dobie przejrzałem 2 794 cen lotów" in line and "od 8 grudnia 1 okazja na kanale" in line


def test_personal_alerts_by_airport_and_budget(cfg, db):
    from dataclasses import replace
    from flightdeals import kapitan, personal

    class Resp:
        def __init__(self, data, status=200):
            self.data, self.status_code = data, status

        def json(self):
            return self.data

    class Sess:
        def __init__(self, subs, blocked=()):
            self.subs, self.blocked, self.sent, self.removed = subs, set(blocked), [], []

        def post(self, url, json=None, timeout=None):
            if url.endswith("/api/subs"):
                return Resp({"subs": self.subs} if json["pin"] == "pin" else {"error": "Zły PIN"}, 200 if json["pin"] == "pin" else 401)
            if url.endswith("/api/subs-remove"):
                self.removed += json["chat_ids"]
                return Resp({"removed": len(json["chat_ids"])})
            if json["chat_id"] in self.blocked:
                return Resp({"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"})
            self.sent.append((json["chat_id"], json["text"]))
            return Resp({"ok": True})

    fresh = "2026-12-08T08:00:00Z"
    now = NOW
    obs = [replace(offer(95, dest="ROM", group="europe", origin="GDN"), found_at=fresh),    # okazja z Gdańska
           replace(offer(400, dest="ROM", group="europe", origin="WAW"), found_at=fresh),
           replace(offer(1650, dest="OSA", origin="WAW"), found_at=fresh),                  # 🔥 Azja z Warszawy
           replace(offer(90, dest="NAP", group="europe", origin="KRK"), found_at="2026-11-20T08:00:00Z")]  # stara cena
    db.add_observations(now, [(o, o.price) for o in obs])
    subs = [{"chat_id": "1", "a": ["GDN"], "g": "e", "b": 300},      # Rzym z Gdańska
            {"chat_id": "2", "a": ["WAW"], "g": "ea", "b": 1000},    # Azja poza budżetem, Rzym z WAW to nie okazja
            {"chat_id": "3", "a": ["WAW"], "g": "a", "b": 0},        # Osaka
            {"chat_id": "4", "a": ["KRK"], "g": "e", "b": 0},        # tylko stara cena → nic
            {"chat_id": "5", "a": ["GDN"], "g": "e", "b": 0}]        # zablokował bota
    s = Sess(subs, blocked={"5"})
    env = {"KAPITAN_BOT_TOKEN": "t", "SEARCH_PIN": "pin"}
    from flightdeals import links
    links.set_affiliate("https://tp.media/r?marker=123&u={url}")
    out = personal.run(cfg, db, env, now, s)
    assert out == {"subs": 5, "sent": 2, "removed": 1} and s.removed == ["5"]
    by = dict(s.sent)
    assert set(by) == {"1", "3"}
    assert "Rzym za 95 zł" in by["1"] and "z Gdańska" in by["1"] and "marker=123.osobisty" in by["1"] and "Reklama" in by["1"]
    assert "Osaka za 1650 zł" in by["3"] and "/stop" in by["3"]
    assert all("—" not in t and "–" not in t for t in by.values())
    # następny skan: bez powtórek
    s2 = Sess(subs[:3])
    assert personal.run(cfg, db, env, now + timedelta(minutes=30), s2)["sent"] == 0
    # w nocy nic nie wysyłamy, bez tokenu też nie
    assert personal.run(cfg, db, env, now.replace(hour=2), Sess(subs))["subs"] == 0
    assert personal.run(cfg, db, {}, now, Sess(subs))["subs"] == 0
    # przycisk na stronie tylko z nazwą bota
    assert kapitan.bot_banner(cfg) == ""
    assert "t.me/KapitanOkazjaBot?start=www" in kapitan.bot_banner({**cfg, "personal": {"bot": "KapitanOkazjaBot"}})


def test_error_fare_loud_budget_share_and_poll(cfg, db):
    from dataclasses import replace
    from flightdeals import extras, links, posts, public, social
    from flightdeals.deals import is_error_fare
    fresh = "2026-12-08T08:00:00Z"
    # Bangkok zwykle ~3000 zł, teraz 1200 → błąd cenowy; Rzym 60 zamiast 150 → zwykła promocja (za mała kwota)
    err = find_deal(cfg, "asia", "BKK", "economy", [replace(offer(1200, dest="BKK"), found_at=fresh)], 3000, 3000)
    cheap_eu = find_deal(cfg, "europe", "ROM", "economy",
                         [replace(offer(60, dest="ROM", group="europe"), found_at=fresh)], 150, 150)
    nohist = find_deal(cfg, "asia", "BKK", "economy", [replace(offer(1200, dest="BKK"), found_at=fresh)], None)
    assert is_error_fare(cfg, err) and not is_error_fare(cfg, cheap_eu) and not is_error_fare(cfg, nohist)
    post = public.deal_post(cfg, err, NOW)
    assert post.startswith("⚡ BŁĄD CENOWY? 🇹🇭 <b>Bangkok za 1200 zł</b>") and "hotel i urlop rezerwuj dopiero" in post
    assert social.caption(cfg, social.deal_payload(cfg, err)).startswith("⚡ BŁĄD CENOWY?: Bangkok")
    assert "—" not in post and "–" not in post

    # dźwięk: 2 wpisy dziennie, błąd cenowy zawsze, w nocy nigdy
    assert posts.loud(cfg, db, NOW) and posts.loud(cfg, db, NOW) and not posts.loud(cfg, db, NOW)
    assert posts.loud(cfg, db, NOW, error_fare=True)
    assert not posts.loud(cfg, db, NOW.replace(hour=23), error_fare=True)

    class Chan:
        enabled, chat_id = True, "@k"

        def __init__(self):
            self.calls = []

        def _api(self, method, **p):
            self.calls.append((method, p))
            if method == "stopPoll":
                return {"result": {"total_voter_count": 3, "options": [{"text": "🌏 Azja", "voter_count": 2},
                                                                       {"text": "🗽 USA", "voter_count": 1}]}}
            return {"result": {"message_id": 555}}

    ch = Chan()
    assert posts.share_button(cfg, ch, 77, "Bangkok za 1200 zł ✈️")
    url = ch.calls[0][1]["reply_markup"]["inline_keyboard"][0][0]["url"]
    assert url.startswith("https://t.me/share/url?url=https%3A%2F%2Ft.me%2Fkapitanokazja%2F77&text=Bangkok")
    assert not posts.share_button(cfg, ch, None, "x")

    # ankieta: tylko w niedzielę po 12, raz w tygodniu; poprzednia zamknięta, wyniki do Ciebie
    sunday = datetime(2026, 12, 13, 12, 30, tzinfo=TZ)

    class Priv:
        enabled = True
        got = []

        def send(self, t, silent=False):
            self.got.append(t)
            return True

    assert not posts.weekly_poll(cfg, db, ch, Priv(), NOW)                    # wtorek
    assert posts.weekly_poll(cfg, db, ch, Priv(), sunday)
    poll = [p for m, p in ch.calls if m == "sendPoll"][0]
    assert "wiosną" not in poll["question"] and "zimą" in poll["question"] and poll["is_anonymous"]
    assert not posts.weekly_poll(cfg, db, ch, Priv(), sunday.replace(hour=13))  # już w tym tygodniu
    assert posts.weekly_poll(cfg, db, ch, Priv(), sunday + timedelta(days=7))
    assert any(m == "stopPoll" for m, _ in ch.calls) and "🌏 Azja: 2" in Priv.got[0]

    # auto na miejscu tylko tam, gdzie ma sens
    links.set_partner(lambda url, sub: url + "#p")
    try:
        assert "auto na miejscu" in extras.channel_line("ES", "TCI") and "auto" not in extras.channel_line("JP", "TYO")
        assert extras.airhelp() == "https://www.airhelp.com/pl/#p"
    finally:
        links.set_partner(None)


def test_carousel_pick_render_html_and_publish(cfg, db):
    import json
    from dataclasses import replace
    from flightdeals import carousel

    fresh = "2026-12-08T08:00:00Z"
    obs = [replace(offer(p, dest=d, group="europe", origin=o), found_at=fresh) for p, d, o in [
        (92, "CTA", "KTW"), (110, "VCE", "KRK"), (122, "MIL", "POZ"), (141, "PMO", "GDN"), (150, "MLA", "KTW"),
        (167, "VLC", "POZ"), (450, "BCN", "WAW")]]
    obs.append(replace(offer(60, dest="ROM", group="europe", origin="WAW"), found_at="2026-11-01T08:00:00Z"))  # stara
    db.add_observations(NOW, [(o, o.price) for o in obs])
    # wtorek = „tanio”: 5 pozycji, najwyżej 2 z Włoch, bez starej ceny i bez Barcelony za 450 zł
    c = carousel.pick(cfg, db, "cheap", NOW)
    dests = [p["dest"] for p in c["items"]]
    assert dests == ["CTA", "VCE", "MLA", "VLC"]
    assert "ROM" not in dests and "BCN" not in dests and sum(d in ("CTA", "VCE", "MIL", "PMO") for d in dests) <= 2
    assert c["title"] == "Gdzie polecisz za mniej niż 200 zł?"
    assert c["items"][0]["badge"].startswith("🏆 #1")
    # za mało dalekich lotów → tego dnia nic
    assert carousel.pick(cfg, db, "far", NOW) is None
    # kolejka: przed prepare_hour nic, potem raz dziennie
    assert carousel.enqueue(cfg, db, NOW.replace(hour=10)) is None
    cid = carousel.enqueue(cfg, db, NOW.replace(hour=16))
    assert cid == "20261208-car-cheap" and carousel.enqueue(cfg, db, NOW.replace(hour=17)) is None
    assert carousel.pending(db) == 1
    slides = carousel.slides_html(cfg, c)
    assert len(slides) == len(c["items"]) + 2 and "Przesuń" in slides[0] and "Lecicie razem?" in slides[-1]
    assert "<i>🏆</i> #1 z 4" in slides[1] and "Gdzie polecisz za mniej niż 200&nbsp;zł?" not in slides[0]
    text = carousel.caption(cfg, c)
    assert "1. 🇮🇹 Katania 92 zł (z Katowic, 01.02-11.02)" in text
    assert "📤 Wyślij" in text and "t.me/kapitanokazja" in text
    assert len(carousel.threads_text(cfg, c).encode()) <= 480
    assert all("—" not in t and "–" not in t for t in [text, *slides])
    # krok workflow narysował slajdy
    names = [f"{cid}-{i}.jpg" for i in range(1, len(slides) + 1)]
    db.conn.execute("UPDATE carousels SET status = 'rendered', images = ? WHERE id = ?", (json.dumps(names), cid))
    calls = {"ig": [], "th": []}
    ig = lambda tok, acc, urls, cap: calls["ig"].append((urls, cap)) or "m1"  # noqa: E731
    th = lambda tok, uid, urls, body: calls["th"].append((urls, body)) or "t1"  # noqa: E731
    env = {"INSTAGRAM_TOKEN": "x"}
    db.set("ig_account_id", "acc")
    cfg["instagram"]["account_id"] = "acc"
    # za wcześnie na publikację
    assert carousel.publish(cfg, db, env, NOW.replace(hour=16), lambda u: True, ig, th, "tok") == {"ig": 0, "threads": 0, "tiktok": 0}
    # slajdów jeszcze nie ma na stronie
    assert carousel.publish(cfg, db, env, NOW.replace(hour=19), lambda u: False, ig, th, "tok") == {"ig": 0, "threads": 0, "tiktok": 0}
    assert carousel.publish(cfg, db, env, NOW.replace(hour=19), lambda u: True, ig, th, "tok") == {"ig": 1, "threads": 1, "tiktok": 0}
    assert calls["ig"][0][0][0] == "https://bejkerlata.pl/ig/20261208-car-cheap-1.jpg" and len(calls["ig"][0][0]) == len(slides)
    # bez powtórek
    assert carousel.publish(cfg, db, env, NOW.replace(hour=20), lambda u: True, ig, th, "tok") == {"ig": 0, "threads": 0, "tiktok": 0}
    assert "🎠 Karuzele" in carousel.index_html(db)
    # niewyrenderowana karuzela z wczoraj przepada
    db.conn.execute("INSERT INTO carousels (id, ts, kind, payload, status) VALUES ('old', '2026-12-07T16:00:00+01:00', "
                    "'cheap', '{}', 'new')")
    carousel.publish(cfg, db, env, NOW.replace(hour=9), lambda u: True, ig, th, "tok")
    assert db.conn.execute("SELECT status FROM carousels WHERE id = 'old'").fetchone()[0] == "expired"


def test_seo_slug_and_genitive(cfg):
    from flightdeals import seo
    assert seo.slug("Gdańsk") == "gdansk" and seo.slug("Wrocławia") == "wroclawia"
    assert seo.slug("Ho Chi Minh") == "ho-chi-minh" and seo.slug("Cancún") == "cancun"
    assert seo.slug("Łódź Żółć ĄĘŚ") == "lodz-zolc-aes" and seo.slug("  Nowy  Jork! ") == "nowy-jork"
    assert seo.slug(seo.slug("Gran Canaria")) == "gran-canaria"  # stała postać
    dests = {d for g in cfg["groups"].values() for d in g["destinations"]}
    missing = [cfg["names"].get(d, d) for d in dests if cfg["names"].get(d, d) not in seo.DEST_GEN]
    assert missing == []  # każdy kierunek z configu ma dopełniacz
    slugs = [seo.slug(cfg["names"][d]) for d in dests]
    assert len(set(slugs)) == len(slugs) and all(s.isascii() for s in slugs)
    assert seo.to_dest(cfg, "BKK") == "do Bangkoku" and seo.to_dest(cfg, "TYO") == "do Tokio"
    assert seo.to_dest(cfg, "ATH") == "do Aten" and seo.to_dest(cfg, "NYC") == "do Nowego Jorku"
    assert seo.to_dest(cfg, "PMI") == "na Majorkę" and seo.to_dest(cfg, "MLE") == "na Malediwy"
    assert seo.dest_gen(cfg, "XXX") == "XXX"  # brak nazwy: bez zmian
    assert seo.origin_file(cfg, "KRK") == "z-krakowa.html" and seo.origin_file(cfg, "KTW") == "z-katowic.html"


def _seo_data(db, days=10):
    """Bangkok z 3 lotnisk + tydzień historii; Tokio tylko z Warszawy, bez historii."""
    items = [(offer(3100, dest="BKK", origin="KRK"), 3100), (offer(2900, dest="BKK", origin="WAW"), 2900),
             (offer(3300, dest="BKK", origin="GDN"), 3300), (offer(3050, dest="BKK", origin="WAW", d0=date(2027, 3, 1)), 3050),
             (offer(3800, dest="TYO"), 3800), (offer(7900, dest="BKK", cabin="business"), 7900),
             (offer(150, dest="ROM", origin="KRK", group="europe"), 150), (offer(180, dest="ROM", group="europe"), 180)]
    db.add_observations(NOW, items)
    for i in range(days):
        db.update_daily_min((NOW - timedelta(days=i + 1)).date(), "BKK", "economy", 3600 + i * 10)
    db.set_month_min("BKK", "economy", NOW, [
        ("2027-02", 2900, 2900, "2027-02-01", "2027-02-11", "WAW", 0, 0),
        ("2027-03", 3050, 3050, "2027-03-01", "2027-03-11", "WAW", 0, 0),
        ("2027-04", 3900, 3900, "2027-04-01", "2027-04-11", "WAW", 0, 0)])
    db.set("last_scan", NOW.isoformat(timespec="seconds"))


def test_seo_pages(cfg, db, tmp_path):
    from flightdeals import kapitan, links
    links.set_affiliate(cfg["affiliate"]["aviasales"], "strona")
    cfg["site"] = {"public_url": "https://kapitanokazja.pl/"}
    _seo_data(db)
    kapitan.write_all(cfg, db, tmp_path, NOW)
    loty = tmp_path / "loty"
    pages = {p.name: p.read_text() for p in loty.glob("*.html")}
    n_dest = len({d for g in cfg["groups"].values() for d in g["destinations"]})
    assert len(pages) == n_dest + 6 + 1  # kierunki + lotniska + spis
    for f, t in pages.items():  # tylko krótkie myślniki
        assert "—" not in t and "–" not in t, f
    bkk = pages["bangkok.html"]
    assert "<title>Tanie loty do Bangkoku z Polski - aktualne ceny i historia | Kapitan Okazja</title>" in bkk
    assert "<h1" in bkk and "2900 zł</b> z Warszawy" in bkk and "z Krakowa" in bkk and "Gdańsk" in bkk
    assert "Poznań" in bkk and "brak biletu" in bkk                # lotnisko bez oferty też widać
    assert "marker=818828.www" in bkk                              # link partnerski z SubID strony
    assert '"@type": "FAQPage"' in bkk and "Ile kosztuje lot do Bangkoku?" in bkk and "Kiedy najtaniej" in bkk
    assert "Z jakiego lotniska najtaniej?" in bkk and "w lutym (od 2900 zł)" in bkk
    assert "<svg" in bkk and "Typowo" in bkk and "Klasa biznes" in bkk and "7900 zł" in bkk
    assert 'href="../"' in bkk and "t.me/kapitanokazja" in bkk and "Reklama: linki" in bkk
    assert "Ostatnia aktualizacja" in bkk or "ostatnia aktualizacja" in bkk
    assert 'href="tokio.html"' in bkk                             # podobne kierunki
    assert 'rel="canonical" href="https://kapitanokazja.pl/loty/bangkok.html"' in bkk and "noindex" not in bkk
    tyo = pages["tokio.html"]  # bez historii i miesięcy: za mało danych dla Google
    assert 'content="noindex"' in tyo and "Klasa biznes" not in tyo
    krk = pages["z-krakowa.html"]
    assert "Tanie loty z Krakowa" in krk and 'href="bangkok.html"' in krk and 'href="rzym.html"' in krk
    assert "3100 zł" in krk and "150 zł" in krk and "2900 zł" not in krk  # tylko ceny z Krakowa
    assert "noindex" in krk  # tylko 2 kierunki z cenami
    assert "Daleko" not in pages["z-katowic.html"].split("<h1")[1]  # dalekie tylko z WAW i KRK
    idx = pages["index.html"]
    assert "Loty do Bangkoku" in idx and "Loty na Majorkę" in idx and 'href="z-gdanska.html"' in idx
    assert 'rel="canonical" href="https://kapitanokazja.pl/loty/"' in idx
    sm = (tmp_path / "sitemap.xml").read_text()
    assert "https://kapitanokazja.pl/loty/bangkok.html" in sm and "https://kapitanokazja.pl/loty/</loc>" in sm
    assert "loty/tokio.html" not in sm and "z-krakowa" not in sm
    main = (tmp_path / "index.html").read_text()
    assert 'href="loty/"' in main and 'href="loty/bangkok.html"' in main  # Google dojdzie z zakładek
    # kierunek zniknął z configu: jego strona też
    (loty / "stary.html").write_text("x")
    kapitan.write_all(cfg, db, tmp_path, NOW)
    assert not (loty / "stary.html").exists()


def test_seo_preview_noindex_and_failure_safe(cfg, db, tmp_path, monkeypatch):
    from flightdeals import kapitan, seo
    cfg["site"] = {}
    _seo_data(db)
    kapitan.write_all(cfg, db, tmp_path, NOW)
    assert "noindex" in (tmp_path / "loty" / "bangkok.html").read_text()  # podgląd: nic do Google
    assert not (tmp_path / "sitemap.xml").exists()

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(seo, "write_all", boom)
    out = tmp_path / "b"
    assert kapitan.write_all(cfg, db, out, NOW) == ["index.html", "europa.html", "daleko.html"]
    assert 'href="loty/"' not in (out / "index.html").read_text()  # bez stron kierunków bez linku do nich


def test_noon_tiktok_reel_and_carousel_slides_to_telegram(cfg, db):
    import json as _json
    from flightdeals import carousel, reels
    reels.SLEEP = lambda s: None

    def pay(city, price, kind="good", usual=None):
        return {"kind": kind, "city": city, "country": "MT", "price": price, "from": "z Katowic", "stops": "",
                "pills": [["🗓️", "10-16 stycznia · 6 dni"]], "usual": usual, "warn": "", "depart": "2027-01-10",
                "ret": "2027-01-16", "stay": 6, "hashtag": city.lower(), "url": "", "dest": "MLA"}
    sent = []

    class TG:
        enabled, chat_id = True, "me"

        def _api(self, method, **kw):
            sent.append((method, kw))
    noon = NOW.replace(hour=11)
    # w południe tylko naprawdę dobra okazja: zwykłe 👀 bez rabatu nie wystarczy
    assert reels.pick(cfg, db, noon, [pay("Rzym", 120, usual=130)]) is None
    cands = [pay("Rzym", 120, usual=200), pay("Malta", 150, "steal", 320)]
    assert reels.enqueue(cfg, db, noon, cands) == "Malta" and reels.enqueue(cfg, db, noon, cands) is None
    # wieczorem drugi film, z innym miastem
    assert reels.enqueue(cfg, db, NOW.replace(hour=19), cands) == "Rzym"
    rows = dict(db.conn.execute("SELECT slot, id FROM reels").fetchall())
    assert set(rows) == {"noon", "evening"} and rows["noon"].endswith("-poludnie")
    db.conn.execute("UPDATE reels SET status = 'rendered', video = id || '.mp4' WHERE slot = 'noon'")
    ig = {"create": lambda *a: 1 / 0, "status": lambda *a: 1 / 0, "publish": lambda *a: 1 / 0}
    r = reels.publish(cfg, db, {"INSTAGRAM_TOKEN": "x", "THREADS_APP_SECRET": "s"}, noon.replace(minute=30), TG(),
                      ready=lambda u: True, ig=ig)
    assert r == {"ig": 0, "threads": 0, "telegram": 1}  # tylko TikTok (Telegram), bez Instagrama i Threads
    assert "TikTok na południe" in sent[0][1]["caption"] and "12:00-13:00" in sent[0][1]["caption"]
    assert db.conn.execute("SELECT status FROM reels WHERE slot = 'noon'").fetchone()[0] == "tiktok"
    assert reels.publish(cfg, db, {}, noon.replace(hour=19), TG(), ready=lambda u: True, ig=ig)["telegram"] == 0
    # karuzela: slajdy od razu na Telegram jako album + opis, Instagram dopiero wieczorem
    sent.clear()
    c = {"kind": "cheap", "title": "Gdzie polecisz za mniej niż 200 zł?", "sub": "", "city": "",
         "items": [{**pay("Malta", 150), "badge": "🏆 #1 z 4"}] * 4}
    carousel._table(db)
    names = [f"c-{i}.jpg" for i in range(1, 7)]
    db.conn.execute("INSERT INTO carousels (id, ts, kind, payload, status, images) VALUES ('c', ?, 'cheap', ?, "
                    "'rendered', ?)", (NOW.replace(hour=15).isoformat(), _json.dumps(c), _json.dumps(names)))
    calls = []
    ig2 = lambda *a: calls.append(a) or "m"  # noqa: E731
    out = carousel.publish(cfg, db, {"INSTAGRAM_TOKEN": "x"}, NOW.replace(hour=15, minute=30), lambda u: True, ig2,
                           lambda *a: "t", "tok", tg=TG())
    assert out == {"ig": 0, "threads": 0, "tiktok": 1} and not calls
    assert sent[0][0] == "sendMediaGroup" and len(sent[0][1]["media"]) == 6 and "TikToka" in sent[0][1]["media"][0]["caption"]
    assert sent[1][1]["text"] == "Gdzie polecisz za mniej niż 200 zł? 👇"
    assert sent[2][0] == "sendMessage" and "#fyp" in sent[2][1]["text"] and "Malta 150 zł" in sent[2][1]["text"]
    assert carousel.tiktok_title(cfg, {**c, "kind": "city", "city": "KTW"}) == "Z Katowic na Maltę za 150 zł? Top 4 lotów 👇"
    assert all("\u2014" not in m[1].get("text", "") for m in sent)
    out = carousel.publish(cfg, db, {"INSTAGRAM_TOKEN": "x"}, NOW.replace(hour=19), lambda u: True, ig2,
                           lambda *a: "t", "tok", tg=TG())
    assert out == {"ig": 1, "threads": 1, "tiktok": 0} and len(sent) == 3


def test_reels_far_flight_every_few_days(cfg, db):
    import json as _json
    from dataclasses import replace
    from flightdeals import reels, social

    def pay(city, price, dest, kind="good", usual=None):
        return {"kind": kind, "city": city, "country": "TH", "price": price, "from": "z Warszawy", "stops": "",
                "pills": [["🗓️", "10-16 stycznia · 6 dni"]], "usual": usual, "warn": "", "depart": "2027-01-10",
                "ret": "2027-01-16", "stay": 6, "hashtag": city.lower(), "url": "", "dest": dest}
    ev = NOW.replace(hour=19)
    europe = [pay("Malta", 150, "MLA", "steal", 320), pay("Rzym", 120, "ROM", usual=200), pay("Ateny", 140, "ATH", usual=180)]
    # pierwszy dzień: daleki lot z kanału wygrywa z 🔥 Maltą
    assert reels.far_due(cfg, db, ev)
    assert reels.enqueue(cfg, db, ev, europe + [pay("Bangkok", 2500, "BKK")]) == "Bangkok"
    # przez 2 kolejne dni zwykły wybór (🔥 przed 👀), potem znowu pora na daleki
    d2, d3 = ev + timedelta(days=1), ev + timedelta(days=2)
    assert not reels.far_due(cfg, db, d2) and reels.enqueue(cfg, db, d2, europe) == "Malta"
    assert not reels.far_due(cfg, db, d3) and reels.enqueue(cfg, db, d3, europe) == "Rzym"
    d4 = ev + timedelta(days=3)
    assert reels.far_due(cfg, db, d4)
    # na kanale nic dalekiego: aktualna cena z bazy blisko progu 👀 (Phuket 3000 przy progu 2600)
    fresh = "2026-12-11T08:00:00Z"
    db.add_observations(d4, [(o, o.price) for o in [replace(offer(3000, dest="HKT"), found_at=fresh),
                                                    replace(offer(5000, dest="HAN"), found_at=fresh)]])
    p = reels.pick(cfg, db, d4, europe)
    assert p["city"] == "Phuket" and p["price"] == 3000 and p["site"] == "kapitanokazja.pl/loty/phuket.html"
    assert "Bilet i aktualna cena: kapitanokazja.pl/loty/phuket.html" in reels.tiktok_text(cfg, p)
    assert "Bilet i aktualna cena: kapitanokazja.pl/loty/phuket.html" in social.caption(cfg, p)
    # odkrycia: daleki lot tylko z miejsc, które każdy kojarzy
    assert reels.is_far(cfg, pay("Los Angeles", 2371, "LAX", "discover"))
    assert not reels.is_far(cfg, pay("Wyspa Sal", 1391, "SID", "discover"))
    assert reels.obscure(cfg, pay("Wyspa Sal", 1391, "SID", "discover"))
    assert not reels.obscure(cfg, pay("Poprad", 96, "TAT", "discover"))
    assert reels.pick(cfg, db, d4.replace(day=20), [pay("Wyspa Sal", 1391, "SID", "discover"), pay("Rzym", 120, "ROM")],
                      "noon") is None  # w południe bez rabatu Rzym nie wchodzi, a Wyspa Sal w ogóle
    # ręcznie pominięty wieczór
    assert reels.pick({**cfg, "reels": {**cfg["reels"], "skip_evening": [d4.date().isoformat()]}}, db, d4, europe) is None
    # far_every_days = 0 wyłącza
    assert not reels.far_due({**cfg, "reels": {**cfg["reels"], "far_every_days": 0}}, db, d4)
    # nazwy plików bez polskich i obcych liter (Instagram nie pobierał „losángeles”)
    assert social._slug("Los Ángeles") == "losangeles" and social._slug("Łódź") == "lodz"
    social.enqueue(cfg, db, {**pay("Los Ángeles", 2371, "LAX", "discover")}, ev)
    assert db.conn.execute("SELECT id FROM social").fetchone()[0].endswith("-losangeles-2371")
    _json.dumps(p)


def test_reels_far_prefers_dream_destination_only_within_price_limit(cfg, db):
    from dataclasses import replace
    from flightdeals import reels
    ev = NOW.replace(hour=19)
    fresh = "2026-12-08T08:00:00Z"
    # Bangkok 2700 (4% nad progiem 2600) vs Tokio 3150 (12,5% nad progiem 2800, ale to kierunek „marzeń”)
    db.add_observations(ev, [(replace(offer(2700, dest="BKK"), found_at=fresh), 2700),
                             (replace(offer(3150, dest="TYO"), found_at=fresh), 3150)])
    cfg["reels"]["far_dream"] = ["TYO"]  # tu Bangkok bez forów, żeby sprawdzić samą przewagę Tokio
    assert [p["city"] for p in reels.far_from_db(cfg, db, ev)][:2] == ["Tokio", "Bangkok"]
    # Tokio za drogie (25% nad progiem): nie wchodzi wcale, mimo forów
    db.add_observations(ev + timedelta(minutes=30), [(replace(offer(3500, dest="TYO"), found_at=fresh), 3500),
                                                    (replace(offer(2700, dest="BKK"), found_at=fresh), 2700)])
    assert [p["city"] for p in reels.far_from_db(cfg, db, ev + timedelta(minutes=30))] == ["Bangkok"]


def test_discover_name_fixes(cfg, db):
    import json as _json
    from flightdeals import discover, stock
    db.set("place:SID", _json.dumps({"name": "Ilha Do Sal", "country": "CV"}))
    assert discover.place(db, "SID") == ("Wyspa Sal", "CV")
    assert discover.fix_name("WAW", "Warszawa") == "Warszawa"
    assert stock.queries({"dest": "SID", "city": "Wyspa Sal"})[0] == "Cape Verde beach"


def test_noon_reel_from_current_prices_alternates_far_and_europe(cfg, db):
    from dataclasses import replace
    from flightdeals import reels
    fresh = "2026-12-08T08:00:00Z"
    noon = NOW.replace(hour=11)
    db.add_observations(noon, [(replace(offer(2796, dest="SEL"), found_at=fresh), 2796),
                               (replace(offer(3293, dest="TYO"), found_at=fresh), 3293),
                               (replace(offer(80, dest="ROM", group="europe"), found_at=fresh), 80)])
    # na kanale nic: pierwszy film z aktualnych cen - daleki (Tokio/Seul), ze stroną kierunku w opisie
    p = reels.pick(cfg, db, noon, [], "noon")
    assert p["city"] in ("Seul", "Tokio") and p["site"].startswith("kapitanokazja.pl/loty/")
    assert reels.enqueue(cfg, db, noon, []) == p["city"]
    # następnego dnia Europa (🔥 Rzym za 80 zł z aktualnych cen), potem znowu daleki
    d2 = noon + timedelta(days=1)
    assert reels.enqueue(cfg, db, d2, []) == "Rzym"
    d3 = noon + timedelta(days=2)
    assert reels.pick(cfg, db, d3, [], "noon")["city"] in ("Seul", "Tokio")


def test_still_valid_post_when_channel_quiet(cfg, db):
    from dataclasses import replace
    from flightdeals import posts

    class Ch:
        enabled, last_id = True, 77

        def __init__(self):
            self.sent = []

        def send(self, text, silent=False):
            self.sent.append((text, silent))
            return True

        def _api(self, method, **params):
            return {}

    cfg["channel"]["still"] = {"enabled": True, "hours": [12, 15], "items": 5, "min_items": 3, "far": 2}
    fresh = "2026-12-08T08:00:00Z"
    noon = NOW.replace(hour=12, minute=30)
    db.add_observations(noon, [(replace(offer(80, dest="ROM", group="europe"), found_at=fresh), 80),
                               (replace(offer(90, dest="BCN", group="europe"), found_at=fresh), 90),
                               (replace(offer(85, dest="AGP", group="europe"), found_at=fresh), 85),
                               (replace(offer(1500, dest="TYO"), found_at=fresh), 1500)])
    ch = Ch()
    # nowa okazja na kanale w ostatniej dobie - nic nie wysyłamy
    posts.track(db, 5, "x", [(find_deal(cfg, "europe", "ROM", "economy", [offer(80, dest="ROM", group="europe")], None), "t")],
                noon - timedelta(hours=3))
    assert posts.still_valid(cfg, db, ch, noon) == 0 and not ch.sent
    # dzień później cisza: jeden cichy wpis, max 1 kierunek z kraju (Hiszpania), od najtańszego
    d2 = noon + timedelta(days=1)
    assert posts.still_valid(cfg, db, ch, d2 - timedelta(hours=2)) == 0  # przed 12
    n = posts.still_valid(cfg, db, ch, d2)
    text, silent = ch.sent[0]
    assert n == 3 and silent and "Nadal aktualne" in text and "Tokio" in text
    assert text.index("Rzym") < text.index("Malaga") < text.index("Tokio") and "Barcelona" not in text
    assert "\u2014" not in text and "\u2013" not in text
    # raz dziennie, a sam wpis nie blokuje kolejnego dnia
    assert posts.still_valid(cfg, db, ch, d2 + timedelta(hours=1)) == 0
    assert posts.still_valid(cfg, db, ch, d2 + timedelta(days=1)) == 3
