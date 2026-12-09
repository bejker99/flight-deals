import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { buildQuery, formatReply, parseCommand, resolvePlace, termCandidates, webhookSecret } from "../src/telegram.js";

const TODAY = new Date(Date.UTC(2026, 11, 9));  // 9.12.2026

test("Telegram: rozbiór /szukaj", () => {
  let q = parseCommand("/szukaj Tokio marzec biznes", TODAY).query;
  assert.equal(q.to_term, "Tokio");
  assert.equal(q.month, "2027-03");
  assert.equal(q.cabin, "business");
  assert.equal(q.mode, "flex");
  assert.deepEqual([q.stay_min, q.stay_max], [7, 14]);

  q = parseCommand("/szukaj Seul 8.03-22.03", TODAY).query;
  assert.equal(q.mode, "dates");
  assert.deepEqual([q.out, q.ret], ["2027-03-08", "2027-03-22"]);

  q = parseCommand("/szukaj@MojBot z Krakowa do Bangkoku w lutym 10-14 dni QR", TODAY).query;
  assert.equal(q.from_term, "Krakowa");
  assert.equal(q.to_term, "Bangkoku");
  assert.equal(q.month, "2027-02");
  assert.equal(q.airline, "QR");
  assert.deepEqual([q.stay_min, q.stay_max], [10, 14]);

  q = parseCommand("Tokio grudzień", TODAY).query;            // bez /szukaj; grudzień = ten rok (jeszcze trwa)
  assert.equal(q.month, "2026-12");
  q = parseCommand("Osaka 28.12-5.01", TODAY).query;          // powrót w następnym roku
  assert.deepEqual([q.out, q.ret], ["2026-12-28", "2027-01-05"]);
  q = parseCommand("Bangkok star alliance styczeń 2028", TODAY).query;
  assert.equal(q.airline, "STAR_ALLIANCE");
  assert.equal(q.month, "2028-01");
  q = parseCommand("Tokio", TODAY).query;
  assert.equal(q.month, "2027-01");
  assert.equal(q.month_guessed, true);

  assert.equal(parseCommand("/start", TODAY).help, true);
  assert.equal(parseCommand("/szukaj", TODAY).help, true);
  assert.equal(parseCommand("/pomoc", TODAY).help, true);
  assert.match(parseCommand("/szukaj marzec", TODAY).error, /dokąd/);
});

test("Telegram: odmiana nazw → kandydaci do podpowiedzi", () => {
  assert.deepEqual(termCandidates("Bangkoku").slice(0, 2), ["Bangkoku", "Bangkok"]);
  assert.ok(termCandidates("Krakowa").includes("Krakow"));
  assert.ok(termCandidates("Łodzi").includes("Lodz"));
});

test("Telegram: nazwy miast rozwiązane przez podpowiedzi", async () => {
  const places = async term => ({ places: term === "Bangkok" ? [{ code: "BKK", type: "city", name: "Bangkok", city_code: "BKK", airports: "BKK,DMK" }]
                                        : term === "Krakow" ? [{ code: "KRK", type: "airport", name: "Balice", city_code: "KRK", city_name: "Kraków" }]
                                        : [] });
  const b = await buildQuery("z Krakowa do Bangkoku luty", { places }, TODAY);
  assert.equal(b.query.to, "BKK");
  assert.equal(b.query.to_airports, "BKK,DMK");
  assert.equal(b.query.from, "KRK");
  assert.equal(b.query.from_name, "Kraków Balice");
  const def = await buildQuery("Bangkoku luty", { places }, TODAY);
  assert.equal(def.query.from, "WAW");
  assert.match((await buildQuery("Atlantyda luty", { places }, TODAY)).error, /Nie znam/);
});

test("Telegram: odpowiedź - Google, Aviasales, link do wyszukiwarki", () => {
  const q = { from: "WAW", from_name: "Warszawa", from_airports: "WAW,WMI", to: "TYO", to_name: "Tokio", to_airports: "NRT,HND",
              cabin: "business", mode: "dates", out: "2027-03-08", ret: "2027-03-22", stay_min: 7, stay_max: 14 };
  const r = {
    google: { flights: [{ price: 14218, airlines: ["Etihad"], total: 1030, layovers: [{ id: "AUH", duration: 115 }] }],
              insights: { level: "typical", typical: [13500, 20000] }, url: "https://www.google.com/travel/flights?x" },
    aviasales: { offers: [{ depart: "2027-03-08", ret: "2027-03-22", price: 7601, seller: "Gotogate", transfers: 1,
                            found_at: "2026-12-06T10:00:00Z" }], notes: [] },
    budget: { available: 115 },
  };
  const text = formatReply(q, r, "https://bejkerlata.pl/", Date.parse("2026-12-09T10:00:00Z"));
  assert.match(text, /Warszawa → Tokio<\/b> · biznes · 08\.03-22\.03\.2027 \(14 dni\)/);
  assert.match(text, /<b>14 218 zł<\/b> - Etihad · 17h 10m tam · przez AUH/);
  assert.match(text, /<b>7601 zł<\/b> - pon 08\.03-22\.03 \(14 dni\) · Gotogate · 1 przes\. · sprzed 3 dni/);
  assert.match(text, /aviasales\.com\/search\/WAW0803TYO2203c1/);
  assert.match(text, /bejkerlata\.pl\/szukaj\.html\?from=WAW.*mode=dates.*out=2027-03-08/);
  assert.match(text, /115 wyszukiwań/);
  // link partnerski: adres Aviasales zakodowany w szablonie, reszta bez zmian
  const withAff = formatReply(q, { ...r, affiliate: "https://tp.media/r?marker=123&u={url}" }, "https://bejkerlata.pl/",
                              Date.parse("2026-12-09T10:00:00Z"));
  assert.match(withAff, /tp\.media\/r\?marker=123\.bot&amp;u=https%3A%2F%2Fwww\.aviasales\.com%2Fsearch%2FWAW0803TYO2203c1/);
  assert.match(withAff, /google\.com\/travel\/flights\?x/);
});

test("Telegram: webhook tylko z sekretem i tylko z mojego czatu", async () => {
  const sent = [];
  globalThis.fetch = async (u, init) => {
    const url = String(u);
    if (url.includes("api.telegram.org")) { sent.push([url.split("/").pop(), JSON.parse(init.body)]); return new Response('{"ok":true}'); }
    if (url.includes("places2")) return new Response(JSON.stringify([{ code: "TYO", type: "city", name: "Tokio" }]));
    return new Response(JSON.stringify({ data: [] }));
  };
  const env = { TELEGRAM_BOT_TOKEN: "123:abc", TELEGRAM_CHAT_ID: "42", TRAVELPAYOUTS_TOKEN: "t" };
  const hook = (secret, chat, text = "/szukaj Tokio marzec") => new Request("https://x.workers.dev/telegram", {
    method: "POST", headers: { "x-telegram-bot-api-secret-token": secret, "content-type": "application/json" },
    body: JSON.stringify({ message: { chat: { id: chat }, text } }) });
  const good = await webhookSecret(env.TELEGRAM_BOT_TOKEN);
  assert.equal((await worker.fetch(hook("zly", 42), env, null)).status, 403);
  await worker.fetch(hook(good, 999), env, null);                 // obcy czat - cisza
  assert.equal(sent.length, 0);
  const r = await worker.fetch(hook(good, 42), env, null);
  assert.equal(r.status, 200);
  const msg = sent.find(([m]) => m === "sendMessage");
  assert.equal(msg[1].chat_id, 42);
  assert.match(msg[1].text, /Warszawa → Tokio/);
  assert.match(msg[1].text, /marzec 2027/);
});

test("Telegram: prawdziwe zdania z czatu", async () => {
  let q = parseCommand("Znajdź lot do Seulu biznes klasa w marcu", TODAY).query;
  assert.equal(q.to_term, "Seulu");
  assert.equal(q.cabin, "business");
  assert.equal(q.month, "2027-03");
  q = parseCommand("Seul biznes klasa w marcu", TODAY).query;
  assert.equal(q.to_term, "Seul");
  // „To znajdź” - bez celu; z poprzednim szukaniem: podpowiedź zamiast przypadkowego miasta
  const places = async term => ({ places: [{ code: "POZ", type: "city", name: "Poznań" }, { code: "SEL", type: "city", name: "Seul" }]
    .filter(p => p.name.toLowerCase().startsWith(term.toLowerCase().slice(0, 2))) });
  const last = { from: "WAW", from_name: "Warszawa", to: "SEL", to_name: "Seul", cabin: "business", mode: "flex",
                 month: "2027-03", stay_min: 7, stay_max: 14, google: true };
  const r = await buildQuery("To znajdź", { places }, TODAY, last);
  assert.match(r.error, /Ostatnio: Warszawa → Seul/);
  // dopowiedzenie zmienia poprzednie szukanie
  const f = await buildQuery("a w kwietniu?", { places }, TODAY, last);
  assert.equal(f.query.to, "SEL");
  assert.equal(f.query.month, "2027-04");
  assert.equal(f.query.cabin, "business");
  const e = await buildQuery("ekonomiczna 10-12 dni", { places }, TODAY, last);
  assert.equal(e.query.cabin, "economy");
  assert.deepEqual([e.query.stay_min, e.query.stay_max], [10, 12]);
  // dopasowanie tylko po początku nazwy: „Po” nie da Poznania z przypadku, „Pozn” już tak
  assert.equal(await resolvePlace("To", places), null);
  assert.equal((await resolvePlace("Poznania", places)).code, "POZ");
});

test("Telegram: kraje, poprawki i termin z poprzedniego szukania", async () => {
  const { answer } = await import("../src/telegram.js");
  const places = async term => ({ places: [{ code: "CHI", type: "city", name: "Chicago" }]
    .filter(p => p.name.toLowerCase().startsWith(term.toLowerCase())) });
  assert.ok(!termCandidates("Chin").includes("Chi"));
  const last = { from: "WAW", from_name: "Warszawa", to: "SEL", to_name: "Seul", cabin: "business", mode: "flex",
                 month: "2027-03", stay_min: 7, stay_max: 14, google: true };
  let b = await buildQuery("A lot do Chin klasa economy", { places }, TODAY, last);
  assert.equal(b.query.country, "Chiny");
  assert.equal(b.query.cabin, "economy");
  assert.equal(b.query.month, "2027-03");          // miesiąc z poprzedniego szukania
  assert.equal(b.query.inherited, true);
  b = await buildQuery("Chin nie Chicago", { places }, TODAY, last);
  assert.equal(b.query.country, "Chiny");
  assert.equal(b.query.cabin, "business");          // klasa też z poprzedniego
  b = await buildQuery("Chicago kwiecień", { places }, TODAY, last);
  assert.equal(b.query.to, "CHI");
  assert.equal(b.query.month, "2027-04");

  // kraj: Aviasales dla każdego miasta, wspólna lista z nazwą miasta
  const seen = [];
  const search = async (env, x) => {
    seen.push(x.to);
    return { aviasales: { offers: x.to === "SHA" ? [{ depart: "2027-03-03", ret: "2027-03-13", price: 2500, airline: "CA" }]
                              : x.to === "BJS" ? [{ depart: "2027-03-05", ret: "2027-03-15", price: 2300, airline: "CA" }] : [] } };
  };
  const kv = new Map();
  const env = { CACHE: { get: async (k) => (kv.has(k) ? JSON.parse(kv.get(k)) : null), put: async (k, v) => kv.set(k, v) } };
  kv.set("tg:last", JSON.stringify(last));
  const text = await answer("A lot do Chin klasa economy", env, { places, search });
  assert.deepEqual(seen, ["BJS", "SHA", "CAN", "CTU"]);
  assert.match(text, /Warszawa → Chiny<\/b> · marzec 2027/);
  assert.match(text, /<b>2300 zł<\/b>.*<b>Pekin<\/b>/);
  assert.match(text, /<b>2500 zł<\/b>.*<b>Szanghaj<\/b>/);
});

test("Telegram: „Ale w lutym” zmienia poprzednie szukanie, a niepewne miejsce - dopytanie", async () => {
  const places = async term => ({ places: [{ code: "ALY", type: "city", name: "Aleksandria", country: "Egipt" },
                                           { code: "SEL", type: "city", name: "Seul" }]
    .filter(p => p.name.toLowerCase().startsWith(term.toLowerCase())) });
  const last = { from: "WAW", from_name: "Warszawa", to: "BJS", to_name: "Pekin", country: "Chiny",
                 cities: [{ code: "BJS", name: "Pekin" }], cabin: "economy", mode: "flex", month: "2027-03",
                 stay_min: 7, stay_max: 14, google: true };
  let b = await buildQuery("Ale w lutym", { places }, TODAY, last);
  assert.equal(b.query.country, "Chiny");
  assert.equal(b.query.month, "2027-02");
  b = await buildQuery("Ale może jednak w kwietniu?", { places }, TODAY, last);
  assert.equal(b.query.month, "2027-04");
  b = await buildQuery("Ale", { places }, TODAY, null);
  assert.match(b.error, /Nie wiem, dokąd/);
  b = await buildQuery("Alek", { places }, TODAY, null);                // krótki początek długiej nazwy - dopytaj
  assert.match(b.error, /Nie jestem pewien.*Aleksandria \(Egipt\)/);
  b = await buildQuery("Aleksandria luty", { places }, TODAY, last);
  assert.equal(b.query.to, "ALY");
  b = await buildQuery("Seulu marzec", { places }, TODAY, null);
  assert.equal(b.query.to, "SEL");
});
