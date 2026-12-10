// Wyszukiwarka lotów - mały serwer na Cloudflare Workers.
// Trzyma klucze (Travelpayouts, SerpApi) i odpowiada stronie "🔎 Szukaj":
//   GET  /api/places?term=tokio   podpowiedzi miast i lotnisk (za darmo)
//   POST /api/status              ile zapytań Google zostało w miesiącu (za darmo)
//   POST /api/search              Aviasales (za darmo) + opcjonalnie Google Flights na żywo (1 zapytanie)
//   POST /api/return              szczegóły lotu powrotnego z Google (1 zapytanie)
//   POST /telegram                wiadomości z Telegrama (/szukaj …) - webhook, tylko czat TELEGRAM_CHAT_ID
//   POST /api/telegram-setup      podłącza webhook bota (PIN)
//   POST /api/telegram-test       odpowiedź na tekst jak w Telegramie, bez wysyłania (PIN; do testów)
//   POST /kapitan                 bot Kapitana Okazji (lotniska, kierunki, budżet) - webhook, kapitan.js
//   POST /api/kapitan-setup       podłącza webhook bota Kapitana (PIN)
//   POST /api/subs                subskrypcje bota dla trackera (PIN); /api/subs-remove usuwa (zablokowany bot)
// Sekrety: TRAVELPAYOUTS_TOKEN, SERPAPI_KEY, SEARCH_PIN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, KAPITAN_BOT_TOKEN.
// KV: CACHE (pamięć wyników i blokada zgadywania PIN-u).
import { answer, buildQuery, handleTelegram, setupWebhook } from "./telegram.js";
import { handleKapitan, listSubs, removeSubs, setupKapitan } from "./kapitan.js";

const TP = "https://api.travelpayouts.com";
const SERP = "https://serpapi.com/search.json";
const SERP_ACCOUNT = "https://serpapi.com/account.json";
const PLACES = "https://autocomplete.travelpayouts.com/places2";

// Google Flights nie zna części kodów miast - wtedy pytamy o lotniska (jak w trackerze)
export const CITY_AIRPORTS = {
  TYO: "NRT,HND", OSA: "KIX,ITM", SEL: "ICN,GMP", BJS: "PEK,PKX", SHA: "PVG,SHA", MIL: "MXP,LIN,BGY",
  ROM: "FCO,CIA", TCI: "TFS,TFN", LON: "LHR,LGW,STN,LTN,LCY", PAR: "CDG,ORY", NYC: "JFK,EWR,LGA",
  WAS: "IAD,DCA,BWI", CHI: "ORD,MDW", MOW: "SVO,DME,VKO", STO: "ARN,BMA", OSL: "OSL", BUH: "OTP",
  IST: "IST,SAW", BKK: "BKK,DMK", JKT: "CGK,HLP", TPE: "TPE,TSA", NAG: "NGO", SPK: "CTS", WAW: "WAW,WMI",
  BER: "BER", MIA: "MIA,FLL", YTO: "YYZ,YTZ", SAO: "GRU,CGH,VCP", BUE: "EZE,AEP", RIO: "GIG,SDU",
};

// lotnisko → miasto (Aviasales trzyma ceny głównie dla kodów miast: HND/NRT → TYO)
export const AIRPORT_CITY = Object.fromEntries(
  Object.entries(CITY_AIRPORTS).flatMap(([city, aps]) => aps.split(",").filter(a => a !== city).map(a => [a, city])));
const cityOf = (code, given) => (typeof given === "string" && /^[A-Z]{3}$/.test(given) ? given : AIRPORT_CITY[code] || code);

const CLASS = { economy: 1, premium: 2, business: 3, first: 4 };
const GOOGLE_TTL = 6 * 3600;     // ten sam lot w Google nie jest odpytywany ponownie przez 6 h
const AVIA_TTL = 30 * 60;
const PIN_MAX_FAILS = 10;        // błędnych PIN-ów na godzinę z jednego adresu

// ---------------------------------------------------------------------------------------------
export default {
  async fetch(request, env, ctx) {
    const cors = corsHeaders(request, env);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    const url = new URL(request.url);
    const deps = { places, search };
    try {
      if (url.pathname === "/telegram" && request.method === "POST") return await handleTelegram(request, env, ctx, deps);
      if (url.pathname === "/kapitan" && request.method === "POST") return await handleKapitan(request, env, ctx);
      if (url.pathname === "/api/places") return json(await places(url.searchParams.get("term") || ""), 200, cors);
      if (request.method !== "POST") return json({ error: "Nieznany adres" }, 404, cors);
      const body = await request.json().catch(() => ({}));
      const denied = await checkPin(request, env, body.pin);
      if (denied) return json({ error: denied }, 401, cors);
      if (url.pathname === "/api/status") return json({ budget: await budget(env) }, 200, cors);
      if (url.pathname === "/api/search") return json(await search(env, body), 200, cors);
      if (url.pathname === "/api/return") return json(await returnLeg(env, body), 200, cors);
      if (url.pathname === "/api/telegram-setup") return json(await setupWebhook(env, url.origin), 200, cors);
      if (url.pathname === "/api/kapitan-setup") return json(await setupKapitan(env, url.origin), 200, cors);
      if (url.pathname === "/api/subs") return json({ subs: await listSubs(env) }, 200, cors);
      if (url.pathname === "/api/subs-remove") return json({ removed: await removeSubs(env, body.chat_ids) }, 200, cors);
      if (url.pathname === "/api/telegram-test") {
        const built = await buildQuery(String(body.text || ""), deps);
        return json({ query: built.query || null, error: built.error || null,
                      reply: await answer(String(body.text || ""), env, deps, true) }, 200, cors);  // bez zapisu „ostatniego szukania”
      }
      return json({ error: "Nieznany adres" }, 404, cors);
    } catch (e) {
      return json({ error: String(e && e.message || e) }, 500, cors);
    }
  },
};

function json(data, status, headers) {
  return new Response(JSON.stringify(data), {
    status, headers: { ...headers, "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

function corsHeaders(request, env) {
  const origin = request.headers.get("origin") || "";
  const allowed = (env.ALLOWED_ORIGINS || "").split(",").map(s => s.trim()).filter(Boolean);
  const ok = allowed.includes(origin) || /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin);
  return ok ? { "access-control-allow-origin": origin, "access-control-allow-methods": "GET, POST, OPTIONS",
                "access-control-allow-headers": "content-type", "vary": "origin" } : { "vary": "origin" };
}

async function checkPin(request, env, pin) {
  if (!env.SEARCH_PIN) return "Serwer nie ma ustawionego PIN-u (sekret SEARCH_PIN)";
  const ip = request.headers.get("cf-connecting-ip") || "?";
  const key = "fail:" + ip;
  const fails = Number(env.CACHE ? await env.CACHE.get(key) : 0) || 0;
  if (fails >= PIN_MAX_FAILS) return "Za dużo błędnych PIN-ów - spróbuj za godzinę";
  if (typeof pin === "string" && timingSafeEqual(pin, String(env.SEARCH_PIN))) return null;
  if (env.CACHE) await env.CACHE.put(key, String(fails + 1), { expirationTtl: 3600 });
  return "Zły PIN";
}

function timingSafeEqual(a, b) {
  if (a.length !== b.length) return false;
  let r = 0;
  for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}

// klucz pamięci: skrót SHA-256 (KV przyjmuje klucze do 512 bajtów, a token lotu powrotnego jest długi)
export async function kvKey(prefix, obj) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(obj)));
  return prefix + ":" + [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

async function cached(env, key, ttl, produce) {
  if (env.CACHE) {
    const hit = await env.CACHE.get(key, "json");
    if (hit) return { ...hit, cached: true };
  }
  const value = await produce();
  if (env.CACHE && value && !value.error) await env.CACHE.put(key, JSON.stringify(value), { expirationTtl: ttl });
  return value;
}

// --- podpowiedzi ---------------------------------------------------------------------------------
export async function places(term) {
  term = term.trim();
  if (term.length < 2) return { places: [] };
  const u = new URL(PLACES);
  u.searchParams.set("term", term);
  u.searchParams.set("locale", "pl");
  u.searchParams.append("types[]", "city");
  u.searchParams.append("types[]", "airport");
  u.searchParams.set("max", "12");
  const r = await fetch(u);
  if (!r.ok) return { places: [], error: "Podpowiedzi niedostępne" };
  const data = await r.json();
  return { places: simplifyPlaces(Array.isArray(data) ? data : []) };
}

export function simplifyPlaces(items) {
  const out = items.map(p => ({
    code: p.code, type: p.type, name: p.name, city_code: p.city_code || (p.type === "city" ? p.code : ""),
    city_name: p.city_name || "", country: p.country_name || "",
  })).filter(p => p.code && /^[A-Z]{3}$/.test(p.code));
  for (const city of out.filter(p => p.type === "city")) {  // lotniska miasta - do zapytania w Google
    const ap = out.filter(p => p.type === "airport" && p.city_code === city.code).map(p => p.code);
    city.airports = ap.length ? ap.join(",") : (CITY_AIRPORTS[city.code] || city.code);
  }
  return out;
}

// --- limit Google (SerpApi) ------------------------------------------------------------------------
export function reserveFor(now, perDay) {
  const end = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1));
  const daysLeft = Math.ceil((end - now) / 864e5);
  return perDay * daysLeft + 4;  // zapas dla trackera do końca miesiąca (potwierdzanie okazji)
}

async function budget(env, now = new Date()) {
  const reserve = reserveFor(now, Number(env.TRACKER_PER_DAY || 5));
  if (!env.SERPAPI_KEY) return { left: 0, reserve, available: 0, error: "Brak klucza SerpApi" };
  const r = await fetch(SERP_ACCOUNT + "?api_key=" + encodeURIComponent(env.SERPAPI_KEY));  // darmowe
  if (!r.ok) return { left: null, reserve, available: 0, error: "Nie udało się sprawdzić limitu" };
  const a = await r.json();
  const left = Number(a.total_searches_left ?? a.plan_searches_left ?? 0);
  return { left, reserve, available: Math.max(0, left - reserve), per_month: a.searches_per_month ?? null };
}

// --- wyszukiwanie ----------------------------------------------------------------------------------
export function validate(b) {
  const code = s => typeof s === "string" && /^[A-Z]{3}$/.test(s);
  const day = s => typeof s === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s);
  if (!code(b.from) || !code(b.to)) return "Wybierz skąd i dokąd (kod lotniska lub miasta)";
  if (!(b.cabin in CLASS)) return "Nieznana klasa";
  if (b.mode === "dates") {
    if (!day(b.out) || !day(b.ret) || b.ret <= b.out) return "Podaj poprawne daty wylotu i powrotu";
  } else if (b.mode === "flex") {
    if (typeof b.month !== "string" || !/^\d{4}-\d{2}$/.test(b.month)) return "Podaj miesiąc";
    const lo = Number(b.stay_min), hi = Number(b.stay_max);
    if (!(lo >= 1 && hi >= lo && hi <= 60)) return "Podaj długość pobytu (od-do dni)";
  } else return "Nieznany tryb dat";
  if (b.airline && !/^([A-Z0-9]{2}|STAR_ALLIANCE|SKYTEAM|ONEWORLD)$/.test(b.airline)) return "Nieznany przewoźnik";
  return null;
}

async function search(env, b) {
  b = { ...b, stay_min: Number(b.stay_min), stay_max: Number(b.stay_max), stops: Number(b.stops) || 0 };
  const err = validate(b);
  if (err) return { error: err };
  const [avia, google] = await Promise.all([
    aviasales(env, b).catch(e => ({ offers: [], error: "Aviasales: " + e.message })),
    b.google && b.mode === "dates" ? googleSearch(env, b) : Promise.resolve(null),
  ]);
  // elastyczne daty: kalendarz cen Google (1 zapytanie) na życzenie albo gdy Aviasales nie ma żadnych cen
  let calendar = null;
  if (b.mode === "flex" && (b.calendar === true || (b.calendar !== false && !(avia.offers || []).length))) {
    calendar = await googleCalendar(env, b);
  }
  return { aviasales: avia, google, calendar, budget: (google && google.budget) || (calendar && calendar.budget),
           affiliate: env.AFFILIATE_AVIASALES || "" };
}

// Kalendarz cen Google Flights: najtańsza cena dla każdego dnia wylotu w miesiącu (1 zapytanie SerpApi).
// Google liczy go zawsze dla pobytu 7 dni - innej długości SerpApi nie przyjmuje.
export const CALENDAR_STAY = 7;

export function calendarRange(month, now = new Date()) {
  const [y, m] = month.split("-").map(Number);
  const first = new Date(Date.UTC(y, m - 1, 1)), last = new Date(Date.UTC(y, m, 0));
  const tomorrow = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1));
  const start = first < tomorrow ? tomorrow : first;
  return start > last ? null : [start.toISOString().slice(0, 10), last.toISOString().slice(0, 10)];
}

// kalendarz przyjmuje tylko jedno lotnisko (lista „ICN,GMP” daje pusty wynik) - bierzemy główne lotnisko miasta
export function mainAirport(code, airports) {
  return (CITY_AIRPORTS[code] || airports || code).split(",")[0].trim() || code;
}

export function parseCalendar(data) {
  const days = (data.prices || []).filter(d => d.outbound_date && d.price > 0 && !d.has_no_flights)
    .map(d => ({ out: d.outbound_date, ret: d.return_date, price: d.price, low: !!d.low_price }))
    .sort((a, b) => a.out.localeCompare(b.out));
  return { days, cheapest: [...days].sort((a, b) => a.price - b.price || a.out.localeCompare(b.out)).slice(0, 5),
           stay: CALENDAR_STAY, url: (data.search_metadata || {}).google_flights_calendar_url || "" };
}

async function googleCalendar(env, b) {
  const range = calendarRange(b.month);
  if (!range) return { days: [], cheapest: [], error: "Ten miesiąc już minął" };
  const params = {
    engine: "google_flights_calendar", departure_id: mainAirport(b.from, b.from_airports),
    arrival_id: mainAirport(b.to, b.to_airports), date_range_start: range[0], date_range_end: range[1],
    travel_class: CLASS[b.cabin], currency: "PLN", hl: "pl", gl: "pl",
  };
  const key = await kvKey("cal2", params);
  if (env.CACHE) {
    const hit = await env.CACHE.get(key, "json");
    if (hit) return { ...hit, cached: true, budget: await budget(env).catch(() => null) };
  }
  const bud = await budget(env);
  if (bud.available < 1) {
    return { days: [], cheapest: [], skipped: true, budget: bud,
             error: bud.error || "Limit zapytań Google na ten miesiąc wykorzystany (reszta to zapas dla trackera)" };
  }
  try {
    const data = await serp(env, params);
    const result = parseCalendar(data);
    result.from = params.departure_id; result.to = params.arrival_id;
    if (env.CACHE && result.days.length) await env.CACHE.put(key, JSON.stringify(result), { expirationTtl: GOOGLE_TTL });
    return { ...result, budget: { ...bud, left: bud.left - 1, available: bud.available - 1 } };
  } catch (e) {
    return { days: [], cheapest: [], error: "Kalendarz Google: " + e.message, budget: bud };
  }
}

// Aviasales: ceny z pamięci wyszukiwań (do ~7 dni), za darmo
async function tpGet(env, path, params) {
  const u = new URL(TP + path);
  for (const [k, v] of Object.entries(params)) u.searchParams.set(k, String(v));
  const r = await fetch(u, { headers: { "X-Access-Token": env.TRAVELPAYOUTS_TOKEN || "" } });
  if (!r.ok) throw new Error("HTTP " + r.status);
  const data = await r.json();
  return data.data || [];
}

const days = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);

async function aviasales(env, b) {
  if (b.cabin === "premium" || b.cabin === "first") {
    return { offers: [], note: "Aviasales nie ma danych dla tej klasy - wyniki tylko z Google" };
  }
  const month = b.mode === "dates" ? b.out.slice(0, 7) : b.month;
  const from = cityOf(b.from, b.from_city), to = cityOf(b.to, b.to_city);
  const key = "a:" + [from, to, b.cabin, month].join("|");
  const raw = await cached(env, key, AVIA_TTL, async () => {
    if (b.cabin === "business") {
      const items = await tpGet(env, "/aviasales/v3/get_latest_prices", {
        origin: from, destination: to, one_way: "false", period_type: "month",
        beginning_of_period: month + "-01", trip_class: 1, sorting: "price", limit: 1000, currency: "pln" });
      return { items: items.filter(i => i.trip_class === 1).map(i => ({
        depart: (i.depart_date || "").slice(0, 10), ret: (i.return_date || "").slice(0, 10), price: i.value,
        seller: i.gate || "", transfers: i.number_of_changes, found_at: i.found_at || "",
        origin_airport: i.origin, destination_airport: i.destination })) };
    }
    const [items, latest] = await Promise.all([
      tpGet(env, "/aviasales/v3/prices_for_dates", {
        origin: from, destination: to, departure_at: month, one_way: "false", sorting: "price",
        unique: "false", limit: 1000, currency: "pln" }),
      tpGet(env, "/aviasales/v3/get_latest_prices", {
        origin: from, destination: to, one_way: "false", period_type: "month", beginning_of_period: month + "-01",
        trip_class: 0, sorting: "price", limit: 1000, currency: "pln" }).catch(() => []),
    ]);
    const found = new Map(latest.map(i => [`${i.depart_date}|${i.return_date}|${i.value}`, i.found_at]));
    return { items: items.map(i => ({
      depart: (i.departure_at || "").slice(0, 10), ret: (i.return_at || "").slice(0, 10), price: i.price,
      airline: i.airline || "", seller: i.gate || "", transfers: i.transfers, transfers_back: i.return_transfers,
      duration_to: i.duration_to, duration_back: i.duration_back, link: i.link ? "https://www.aviasales.com" + i.link : "",
      found_at: found.get(`${i.departure_at}|${i.return_at}|${i.price}`) || "",
      origin_airport: i.origin_airport, destination_airport: i.destination_airport })) };
  });
  return pickAviasales(raw.items || [], b, raw.cached);
}

export function pickAviasales(items, b, fromCache = false) {
  let list = items.filter(o => o.depart && o.ret && o.price);
  const notes = [];
  if (b.stops === 1) list = list.filter(o => (o.transfers ?? 9) === 0 && (o.transfers_back ?? o.transfers ?? 9) === 0);
  if (b.stops === 2) list = list.filter(o => (o.transfers ?? 9) <= 1 && (o.transfers_back ?? o.transfers ?? 9) <= 1);
  if (b.stops === 3) list = list.filter(o => (o.transfers ?? 9) <= 2 && (o.transfers_back ?? o.transfers ?? 9) <= 2);
  let exact = false;
  if (b.mode === "dates") {
    const same = list.filter(o => o.depart === b.out && o.ret === b.ret);
    exact = same.length > 0;
    list = exact ? same : list.filter(o => Math.abs(days(b.out, o.depart)) <= 3 && Math.abs(days(b.ret, o.ret)) <= 3);
    if (!exact && list.length) notes.push("Brak cen dokładnie na te dni - pokazuję najbliższe terminy (±3 dni)");
  } else {
    list = list.filter(o => { const s = days(o.depart, o.ret); return s >= b.stay_min && s <= b.stay_max; });
  }
  let airlineMissing = false;
  if (b.airline && b.cabin !== "business") {
    if (/^[A-Z0-9]{2}$/.test(b.airline)) {
      const only = list.filter(o => o.airline === b.airline);
      if (only.length) list = only;
      else if (list.length) {
        airlineMissing = true;  // lepiej pokazać terminy z innymi liniami niż pustą listę
        notes.push(`Aviasales nie ma zapamiętanych cen tego przewoźnika (${b.airline}) - poniżej najtańsze terminy ` +
                   `z innymi liniami. „Sprawdź w Google” sprawdzi wybrany termin już tylko z ${b.airline}, na żywo.`);
      }
    } else notes.push("Filtr sojuszu działa tylko w Google - Aviasales pokazuje wszystkie linie");
  } else if (b.airline) notes.push("Aviasales nie podaje linii w klasie biznes - filtr przewoźnika tylko w Google");
  const best = new Map();  // jedna (najtańsza) oferta na parę dat
  for (const o of list.sort((x, y) => x.price - y.price)) {
    const k = o.depart + "|" + o.ret;
    if (!best.has(k)) best.set(k, o);
  }
  return { offers: [...best.values()].slice(0, 5), exact, notes, airline_missing: airlineMissing, cached: fromCache };
}

const IATA = /^[A-Z0-9]{2}$/;

// Google Flights przez SerpApi: na żywo, 1 zapytanie z limitu (powtórka w ciągu 6 h - z pamięci, za darmo)
function googleParams(env, b) {
  const p = {
    engine: "google_flights", departure_id: b.from_airports || CITY_AIRPORTS[b.from] || b.from,
    arrival_id: b.to_airports || CITY_AIRPORTS[b.to] || b.to, outbound_date: b.out, return_date: b.ret,
    type: 1, travel_class: CLASS[b.cabin], adults: 1, currency: "PLN", hl: "pl", gl: "pl",
    sort_by: 2,  // jak zakładka „Najtaniej”; domyślne „Najlepsze” potrafi pominąć najtańsze loty (np. Air China)
    deep_search: true,  // pełne wyniki jak w przeglądarce (szybki tryb SerpApi gubi część taryf); ten sam koszt, wolniej
  };
  // linię (kod IATA) filtrujemy sami po numerach lotów: include_airlines w SerpApi potrafi zwrócić „brak wyników”
  // mimo że Google te loty ma (np. Air China WAW-TYO). Sojusze zostają po stronie Google.
  if (b.airline && !IATA.test(b.airline)) p.include_airlines = b.airline;
  if (b.stops) p.stops = b.stops;
  return p;
}

async function serp(env, params) {
  const u = new URL(SERP);
  for (const [k, v] of Object.entries(params)) u.searchParams.set(k, String(v));
  u.searchParams.set("api_key", env.SERPAPI_KEY);
  const r = await fetch(u);
  const data = await r.json().catch(() => ({}));
  if (data.error) {
    if (/hasn't returned any results/i.test(data.error)) return { flights: [], empty: data.error };
    throw new Error(data.error);
  }
  return data;
}

async function googleSearch(env, b) {
  const params = googleParams(env, b);
  const key = await kvKey("g4", { ...params, _airline: b.airline || "" });  // g2: stare wpisy (także puste) pomijane
  if (env.CACHE) {
    const hit = await env.CACHE.get(key, "json");
    if (hit) return { ...hit, cached: true, budget: await budget(env).catch(() => null) };
  }
  const bud = await budget(env);
  if (bud.available < 1) {
    return { flights: [], skipped: true, budget: bud,
             error: bud.error || "Limit zapytań Google na ten miesiąc wykorzystany (reszta to zapas dla trackera)" };
  }
  try {
    const data = await serp(env, params);
    const result = parseGoogle(data, b.airline);
    if (data.empty) result.empty = data.empty;
    // pusty wynik nie trafia do pamięci: Google bywa chwilowo pusty, a 6 h „nic nie ma” myli
    if (env.CACHE && result.flights.length) await env.CACHE.put(key, JSON.stringify(result), { expirationTtl: GOOGLE_TTL });
    return { ...result, budget: { ...bud, left: bud.left - 1, available: bud.available - 1 } };
  } catch (e) {
    return { flights: [], error: "Google Flights: " + e.message, budget: bud };
  }
}

const flies = (o, code) => (o.flights || []).some(f => String(f.flight_number || "").replace(/\s/g, "").toUpperCase().slice(0, 2) === code);

export function parseGoogle(data, airline = "") {
  let options = [...(data.best_flights || []).map(o => ({ ...o, _best: true })), ...(data.other_flights || [])]
    .filter(o => o.price);
  let airlineMissing = false;
  if (airline && IATA.test(airline) && options.length) {
    const only = options.filter(o => flies(o, airline));
    if (only.length) options = only;
    else airlineMissing = true;  // pokaż najtańsze z innymi liniami zamiast pustej listy
  }
  options.sort((a, b) => a.price - b.price);
  const ins = data.price_insights || {};
  return {
    flights: options.slice(0, 5).map(simplifyOption),
    more: Math.max(0, options.length - 5),
    insights: { level: ins.price_level || "", typical: ins.typical_price_range || null, lowest: ins.lowest_price ?? null },
    url: (data.search_metadata || {}).google_flights_url || "",
    airline_missing: airlineMissing,
  };
}

function simplifyOption(o) {
  const legs = (o.flights || []).map(f => ({
    from: (f.departure_airport || {}).id, from_name: (f.departure_airport || {}).name, dep: (f.departure_airport || {}).time,
    to: (f.arrival_airport || {}).id, to_name: (f.arrival_airport || {}).name, arr: (f.arrival_airport || {}).time,
    duration: f.duration, airline: f.airline, logo: f.airline_logo, number: f.flight_number, plane: f.airplane,
    overnight: !!f.overnight,
  }));
  const notes = [...(o.extensions || []), ...(o.flights || []).flatMap(f => f.extensions || [])]
    .filter(x => /bag|self transfer|separate ticket|bagaż|osobn|samodzieln/i.test(String(x)));
  return {
    price: o.price, best: !!o._best, total: o.total_duration, legs,
    layovers: (o.layovers || []).map(l => ({ id: l.id, name: l.name, duration: l.duration, overnight: !!l.overnight })),
    airlines: [...new Set(legs.map(l => l.airline).filter(Boolean))], logo: o.airline_logo || (legs[0] || {}).logo || "",
    token: o.departure_token || "", notes: [...new Set(notes)],
  };
}

async function returnLeg(env, b) {
  b = { ...b, stops: Number(b.stops) || 0 };
  const err = validate({ ...b, mode: "dates" });
  if (err) return { error: err };
  if (typeof b.token !== "string" || !b.token) return { error: "Brak lotu do sprawdzenia powrotu" };
  const params = { ...googleParams(env, b), departure_token: b.token };
  const key = await kvKey("r4", { ...params, _airline: b.airline || "" });
  if (env.CACHE) {
    const hit = await env.CACHE.get(key, "json");
    if (hit) return { ...hit, cached: true };
  }
  const bud = await budget(env);
  if (bud.available < 1) return { flights: [], error: "Limit zapytań Google wykorzystany", budget: bud };
  try {
    const result = parseGoogle(await serp(env, params), b.airline);
    if (env.CACHE) await env.CACHE.put(key, JSON.stringify(result), { expirationTtl: GOOGLE_TTL });
    return { ...result, budget: { ...bud, left: bud.left - 1, available: bud.available - 1 } };
  } catch (e) {
    return { flights: [], error: "Google Flights: " + e.message, budget: bud };
  }
}
