import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { buildQuery, formatReply, parseCommand, termCandidates, webhookSecret } from "../src/telegram.js";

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

test("Telegram: odpowiedź — Google, Aviasales, link do wyszukiwarki", () => {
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
  assert.match(text, /Warszawa → Tokio<\/b> · biznes · 08\.03–22\.03\.2027 \(14 dni\)/);
  assert.match(text, /<b>14 218 zł<\/b> — Etihad · 17h 10m tam · przez AUH/);
  assert.match(text, /<b>7601 zł<\/b> — pon 08\.03–22\.03 \(14 dni\) · Gotogate · 1 przes\. · sprzed 3 dni/);
  assert.match(text, /aviasales\.com\/search\/WAW0803TYO2203c1/);
  assert.match(text, /bejkerlata\.pl\/szukaj\.html\?from=WAW.*mode=dates.*out=2027-03-08/);
  assert.match(text, /115 wyszukiwań/);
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
  await worker.fetch(hook(good, 999), env, null);                 // obcy czat — cisza
  assert.equal(sent.length, 0);
  const r = await worker.fetch(hook(good, 42), env, null);
  assert.equal(r.status, 200);
  const msg = sent.find(([m]) => m === "sendMessage");
  assert.equal(msg[1].chat_id, 42);
  assert.match(msg[1].text, /Warszawa → Tokio/);
  assert.match(msg[1].text, /marzec 2027/);
});
