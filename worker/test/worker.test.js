import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { kvKey, parseGoogle, pickAviasales, reserveFor, simplifyPlaces, validate } from "../src/index.js";

function kv() {
  const m = new Map();
  return { m, get: async (k, t) => (m.has(k) ? (t === "json" ? JSON.parse(m.get(k)) : m.get(k)) : null),
           put: async (k, v) => { m.set(k, v); } };
}

const ENV = () => ({ SEARCH_PIN: "123456", SERPAPI_KEY: "s", TRAVELPAYOUTS_TOKEN: "t", TRACKER_PER_DAY: "5",
                     ALLOWED_ORIGINS: "https://bejkerlata.pl", CACHE: kv() });

const SERP_RESULT = {
  search_metadata: { google_flights_url: "https://www.google.com/travel/flights?x" },
  price_insights: { price_level: "low", typical_price_range: [14000, 19000], lowest_price: 12500 },
  best_flights: [{ price: 15289, total_duration: 1300, departure_token: "tok1", airline_logo: "l.png",
    flights: [{ departure_airport: { id: "WAW", name: "Chopin", time: "2027-03-08 15:00" },
                arrival_airport: { id: "DOH", name: "Hamad", time: "2027-03-08 22:30" }, duration: 330,
                airline: "Qatar Airways", flight_number: "QR 262", extensions: ["Checked baggage for a fee"] },
              { departure_airport: { id: "DOH", time: "2027-03-09 02:00" },
                arrival_airport: { id: "HND", time: "2027-03-09 18:00" }, duration: 600, airline: "Qatar Airways",
                overnight: true }],
    layovers: [{ id: "DOH", name: "Hamad", duration: 210, overnight: true }] }],
  other_flights: [12500, 20100, 13000, 30000, 18000, 16000].map((p, i) => ({ price: p, flights: [], departure_token: "t" + i })),
};

function mockFetch(handlers) {
  const calls = [];
  globalThis.fetch = async (u) => {
    const url = String(u);
    calls.push(url);
    for (const [re, body] of handlers) {
      if (re.test(url)) return new Response(JSON.stringify(typeof body === "function" ? body(url) : body), { status: 200 });
    }
    return new Response("{}", { status: 404 });
  };
  return calls;
}

const req = (path, body, origin = "https://bejkerlata.pl") => new Request("https://x.workers.dev" + path, {
  method: "POST", headers: { origin, "content-type": "application/json", "cf-connecting-ip": "1.2.3.4" },
  body: JSON.stringify(body) });

test("podpowiedzi: miasto dostaje swoje lotniska", () => {
  const out = simplifyPlaces([
    { code: "TYO", type: "city", name: "Tokio", country_name: "Japonia" },
    { code: "NRT", type: "airport", name: "Narita", city_code: "TYO", city_name: "Tokio" },
    { code: "HND", type: "airport", name: "Haneda", city_code: "TYO" },
    { code: "SEL", type: "city", name: "Seul" },
  ]);
  assert.equal(out[0].airports, "NRT,HND");
  assert.equal(out[3].airports, "ICN,GMP");   // brak lotnisk w odpowiedzi → znana lista
});

test("Aviasales: dokładne daty, a gdy ich brak - najbliższe ±3 dni; jedna oferta na parę dat", () => {
  const items = [
    { depart: "2027-03-08", ret: "2027-03-22", price: 3300, airline: "QR", transfers: 1 },
    { depart: "2027-03-08", ret: "2027-03-22", price: 3100, airline: "LO", transfers: 1 },
    { depart: "2027-03-10", ret: "2027-03-21", price: 2900, airline: "QR", transfers: 1 },
    { depart: "2027-03-20", ret: "2027-03-30", price: 2500, airline: "QR", transfers: 0 },
  ];
  let r = pickAviasales(items, { mode: "dates", out: "2027-03-08", ret: "2027-03-22", cabin: "economy" });
  assert.equal(r.exact, true);
  assert.deepEqual(r.offers.map(o => o.price), [3100]);
  r = pickAviasales(items, { mode: "dates", out: "2027-03-09", ret: "2027-03-22", cabin: "economy" });
  assert.equal(r.exact, false);
  assert.deepEqual(r.offers.map(o => o.price), [2900, 3100]);
  r = pickAviasales(items, { mode: "flex", stay_min: 7, stay_max: 14, cabin: "economy", airline: "QR" });
  assert.deepEqual(r.offers.map(o => o.price), [2500, 2900, 3300]);
  r = pickAviasales(items, { mode: "flex", stay_min: 7, stay_max: 14, cabin: "economy", airline: "EK" });
  assert.equal(r.airline_missing, true);                       // brak EK → terminy z innymi liniami + wyjaśnienie
  assert.deepEqual(r.offers.map(o => o.price), [2500, 2900, 3100]);
  assert.match(r.notes[0], /EK/);
  r = pickAviasales(items, { mode: "flex", stay_min: 7, stay_max: 14, cabin: "economy", stops: 1 });
  assert.deepEqual(r.offers.map(o => o.price), [2500]);
});

test("Google: top 5 od najtańszego, szczegóły lotu, ocena ceny i link", () => {
  const g = parseGoogle(SERP_RESULT);
  assert.deepEqual(g.flights.map(f => f.price), [12500, 13000, 15289, 16000, 18000]);
  assert.equal(g.more, 2);
  const qr = g.flights[2];
  assert.deepEqual(qr.airlines, ["Qatar Airways"]);
  assert.equal(qr.layovers[0].overnight, true);
  assert.deepEqual(qr.notes, ["Checked baggage for a fee"]);
  assert.deepEqual(g.insights, { level: "low", typical: [14000, 19000], lowest: 12500 });
  assert.ok(g.url.startsWith("https://www.google.com/"));
  const onlyQr = parseGoogle(SERP_RESULT, "QR");            // linia filtrowana po numerach lotów
  assert.deepEqual(onlyQr.flights.map(f => f.price), [15289]);
  assert.equal(onlyQr.airline_missing, false);
  const none = parseGoogle(SERP_RESULT, "CA");              // brak linii → najtańsze z innymi + flaga
  assert.equal(none.airline_missing, true);
  assert.equal(none.flights.length, 5);
});

test("zapas dla trackera: 5 dziennie do końca miesiąca", () => {
  assert.equal(reserveFor(new Date(Date.UTC(2026, 11, 9, 12)), 5), 5 * 23 + 4);
  assert.equal(reserveFor(new Date(Date.UTC(2026, 11, 31, 12)), 5), 9);
});

test("walidacja formularza", () => {
  assert.equal(validate({ from: "WAW", to: "TYO", cabin: "business", mode: "dates", out: "2027-03-08", ret: "2027-03-22" }), null);
  assert.match(validate({ from: "WAW", to: "TYO", cabin: "business", mode: "dates", out: "2027-03-22", ret: "2027-03-08" }), /daty/);
  assert.match(validate({ from: "WAW", to: "tokio", cabin: "economy", mode: "flex", month: "2027-03", stay_min: 7, stay_max: 14 }), /dokąd/);
  assert.equal(validate({ from: "WAW", to: "TYO", cabin: "economy", mode: "flex", month: "2027-03", stay_min: 7, stay_max: 14, airline: "ONEWORLD" }), null);
});

test("PIN: zły odrzucony, po 10 próbach blokada na godzinę", async () => {
  const env = ENV();
  mockFetch([]);
  let r = await worker.fetch(req("/api/status", { pin: "000000" }), env);
  assert.equal(r.status, 401);
  for (let i = 0; i < 10; i++) await worker.fetch(req("/api/status", { pin: "x" }), env);
  r = await worker.fetch(req("/api/status", { pin: "123456" }), env);
  assert.equal(r.status, 401);
  assert.match((await r.json()).error, /za godzinę/);
});

test("szukanie: Aviasales + Google; powtórka z pamięci nie zużywa limitu", async () => {
  const env = ENV();
  const calls = mockFetch([
    [/account\.json/, { total_searches_left: 200, searches_per_month: 250 }],
    [/serpapi\.com\/search/, SERP_RESULT],
    [/get_latest_prices/, { data: [{ trip_class: 1, depart_date: "2027-03-08T19:30:00+01:00",
                                     return_date: "2027-03-22T14:20:00+09:00", value: 7601, gate: "Gotogate",
                                     found_at: "2026-12-06T16:14:34Z", origin: "WAW", destination: "TYO" }] }],
  ]);
  const body = { pin: "123456", from: "WAW", to: "TYO", to_airports: "NRT,HND", cabin: "business", mode: "dates",
                 out: "2027-03-08", ret: "2027-03-22", airline: "QR", google: true };
  let r = await worker.fetch(req("/api/search", body), env);
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("access-control-allow-origin"), "https://bejkerlata.pl");
  let d = await r.json();
  assert.equal(d.aviasales.offers[0].price, 7601);
  assert.equal(d.aviasales.offers[0].seller, "Gotogate");
  assert.deepEqual(d.google.flights.map(f => f.airlines), [["Qatar Airways"]]);  // QR wybrane z wyników Google
  assert.equal(d.budget.left, 199);
  const serp = calls.find(u => u.includes("serpapi.com/search"));
  assert.match(serp, /arrival_id=NRT%2CHND/);
  assert.doesNotMatch(serp, /include_airlines/);
  assert.match(serp, /travel_class=3/);
  assert.match(serp, /sort_by=2/);
  const before = calls.filter(u => u.includes("serpapi.com/search")).length;
  r = await worker.fetch(req("/api/search", body), env);
  d = await r.json();
  assert.equal(d.google.cached, true);
  assert.equal(calls.filter(u => u.includes("serpapi.com/search")).length, before);
});

test("szukanie: gdy zostaje tylko zapas trackera - bez Google, Aviasales dalej działa", async () => {
  const env = ENV();
  const calls = mockFetch([
    [/account\.json/, { total_searches_left: 20 }],
    [/prices_for_dates/, { data: [{ departure_at: "2027-03-10T10:00:00+01:00", return_at: "2027-03-20T10:00:00+09:00",
                                    price: 2900, airline: "QR", transfers: 1, return_transfers: 1, link: "/search/X" }] }],
    [/get_latest_prices/, { data: [{ depart_date: "2027-03-10T10:00:00+01:00", return_date: "2027-03-20T10:00:00+09:00",
                                     value: 2900, found_at: "2026-12-08T10:00:00Z" }] }],
  ]);
  const r = await worker.fetch(req("/api/search", { pin: "123456", from: "WAW", to: "TYO", cabin: "economy",
    mode: "dates", out: "2027-03-10", ret: "2027-03-20", google: true }), env);
  const d = await r.json();
  assert.equal(d.google.skipped, true);
  assert.match(d.google.error, /zapas dla trackera/);
  assert.equal(calls.filter(u => u.includes("serpapi.com/search")).length, 0);
  assert.equal(d.aviasales.offers[0].found_at, "2026-12-08T10:00:00Z");
  assert.ok(d.aviasales.offers[0].link.startsWith("https://www.aviasales.com/search/"));
});

test("obca strona nie dostaje zgody CORS", async () => {
  mockFetch([]);
  const r = await worker.fetch(req("/api/status", { pin: "x" }, "https://evil.example"), ENV());
  assert.equal(r.headers.get("access-control-allow-origin"), null);
});

test("klucz pamięci ma stałą długość nawet przy długim tokenie", async () => {
  const k = await kvKey("r", { departure_token: "x".repeat(2000) });
  assert.equal(k.length, 2 + 64);
  assert.notEqual(k, await kvKey("r", { departure_token: "y".repeat(2000) }));
});

test("powrót: długi token działa i trafia do pamięci", async () => {
  const env = ENV();
  const calls = mockFetch([[/account\.json/, { total_searches_left: 200 }], [/serpapi\.com\/search/, SERP_RESULT]]);
  const body = { pin: "123456", from: "WAW", to: "TYO", cabin: "business", out: "2027-03-08", ret: "2027-03-22",
                 token: "W".repeat(900) };
  let d = await (await worker.fetch(req("/api/return", body), env)).json();
  assert.equal(d.error, undefined);
  assert.equal(d.flights.length, 5);
  d = await (await worker.fetch(req("/api/return", body), env)).json();
  assert.equal(d.cached, true);
  assert.equal(calls.filter(u => u.includes("serpapi.com/search")).length, 1);
});

test("lotnisko w Aviasales zamieniane na miasto (HND → TYO)", async () => {
  const env = ENV();
  const calls = mockFetch([[/prices_for_dates|get_latest_prices/, { data: [] }]]);
  await worker.fetch(req("/api/search", { pin: "123456", from: "WAW", to: "HND", cabin: "economy", mode: "flex",
                                          month: "2027-02", stay_min: 5, stay_max: 15 }), env);
  const tp = calls.filter(u => u.includes("prices_for_dates"));
  assert.match(tp[0], /origin=WAW/);
  assert.match(tp[0], /destination=TYO/);
});

test("kalendarz Google: zakres miesiąca, rozbiór i zapas, gdy Aviasales nie ma cen", async () => {
  const { calendarRange, parseCalendar } = await import("../src/index.js");
  const now = new Date(Date.UTC(2026, 11, 9));
  assert.deepEqual(calendarRange("2027-03", now), ["2027-03-01", "2027-03-31"]);
  assert.deepEqual(calendarRange("2026-12", now), ["2026-12-10", "2026-12-31"]);   // od jutra
  assert.equal(calendarRange("2026-11", now), null);
  const c = parseCalendar({ prices: [
    { outbound_date: "2027-03-02", return_date: "2027-03-09", price: 9122, low_price: true },
    { outbound_date: "2027-03-01", return_date: "2027-03-08", price: 9500 },
    { outbound_date: "2027-03-03", return_date: "2027-03-10", has_no_flights: true }],
    search_metadata: { google_flights_calendar_url: "https://www.google.com/travel/flights?c" } });
  assert.deepEqual(c.days.map(d => d.out), ["2027-03-01", "2027-03-02"]);
  assert.equal(c.cheapest[0].price, 9122);
  assert.equal(c.stay, 7);

  const env = ENV();
  const calls = mockFetch([
    [/account\.json/, { total_searches_left: 200 }],
    [/engine=google_flights_calendar/, { prices: [{ outbound_date: "2027-03-02", return_date: "2027-03-09", price: 9122 }] }],
    [/get_latest_prices/, { data: [] }],
  ]);
  const body = { pin: "123456", from: "WAW", to: "SEL", to_airports: "ICN,GMP", cabin: "business", mode: "flex",
                 month: "2027-03", stay_min: 7, stay_max: 14 };
  const d = await (await worker.fetch(req("/api/search", body), env)).json();
  assert.equal(d.calendar.cheapest[0].price, 9122);           // Aviasales pusty → kalendarz sam
  const cal = calls.find(u => u.includes("google_flights_calendar"));
  assert.match(cal, /date_range_start=2027-03-01/);
  assert.match(cal, /date_range_end=2027-03-31/);
  assert.match(cal, /travel_class=3/);
  assert.match(cal, /arrival_id=ICN&/);                       // jedno lotnisko - lista daje pusty kalendarz
  assert.match(cal, /departure_id=WAW&/);
  const off = await (await worker.fetch(req("/api/search", { ...body, calendar: false }), env)).json();
  assert.equal(off.calendar, null);
});
