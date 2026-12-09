"""Diagnostyka: typowe ceny kandydatów na nowe kierunki i format odpowiedzi „gdziekolwiek” (bez celu)."""
from __future__ import annotations

import statistics
from datetime import datetime

from .travelpayouts import TravelpayoutsClient

EUROPE = ["LIS", "OPO", "FAO", "ATH", "HER", "RHO", "LCA", "PFO", "MLA", "TBS", "KUT", "RAK", "AGA"]
FAR = ["DPS", "CMB", "MLE", "DXB", "NYC", "CUN", "MEX"]
ORIGINS_EU = ["WAW", "KRK", "KTW", "GDN", "WRO", "POZ"]
ORIGINS_FAR = ["WAW", "KRK", "KTW"]


def price_probe(env: dict, cfg: dict, now: datetime) -> None:
    c = TravelpayoutsClient(env["TRAVELPAYOUTS_TOKEN"], economy_found_at=False)
    for dests, origins in ((EUROPE, ORIGINS_EU), (FAR, ORIGINS_FAR)):
        for dest in dests:
            by_origin, months = {}, {}
            for o in origins:
                try:
                    offers = [x for x in c.economy_round_trips(o, dest, "probe") if 5 <= x.stay_days <= 14]
                except Exception as exc:  # noqa: BLE001
                    print(f"{o}-{dest}: błąd {exc}")
                    continue
                if offers:
                    by_origin[o] = min(x.price for x in offers)
                for x in offers:
                    m = x.depart.strftime("%Y-%m")
                    months[m] = min(months.get(m, 1e9), x.price)
            mins = sorted(months.values())
            med = statistics.median(mins) if mins else None
            print(f"PROBE {dest}: najtaniej {min(by_origin.values()) if by_origin else '-'} | mediana minimów "
                  f"miesięcznych {med and round(med)} ({len(mins)} mies.) | z lotnisk: "
                  + ", ".join(f"{k} {v:.0f}" for k, v in sorted(by_origin.items(), key=lambda kv: kv[1])))
    # „gdziekolwiek”: prices_for_dates bez celu
    for params in ({"origin": "WAW", "unique": "true", "sorting": "price", "one_way": "false", "limit": 30},
                   {"origin": "KTW", "unique": "true", "sorting": "price", "one_way": "false", "limit": 30,
                    "departure_at": f"{now.year + (now.month == 12)}-{now.month % 12 + 1:02d}"}):
        data = c._get("/aviasales/v3/prices_for_dates", {**params, "currency": "pln"}).get("data") or []
        print(f"ANY {params}: {len(data)} wyników")
        if data:
            print("ANY pola:", sorted(data[0]))
        for d in data[:30]:
            print("ANY", d.get("destination"), d.get("destination_airport"), d.get("price"), d.get("departure_at", "")[:10],
                  d.get("return_at", "")[:10], d.get("airline"), d.get("transfers"), d.get("return_transfers"))
    data = c._get("/aviasales/v3/get_latest_prices", {"origin": "WAW", "one_way": "false", "period_type": "year",
                                                       "trip_class": 0, "sorting": "price", "limit": 30,
                                                       "currency": "pln"}).get("data") or []
    print(f"LATEST bez celu: {len(data)} wyników", sorted(data[0]) if data else "")
    for d in data[:15]:
        print("LATEST", d.get("destination"), d.get("value"), d.get("depart_date"), d.get("return_date"),
              d.get("found_at"), d.get("number_of_changes"))
    print("zapytań:", c.requests_made)
