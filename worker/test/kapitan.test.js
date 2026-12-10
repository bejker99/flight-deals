import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { airportsScreen, budgetScreen, groupsScreen, kapitanSecret, onUpdate } from "../src/kapitan.js";

function kv() {
  const m = new Map();
  return {
    m,
    get: async k => (m.has(k) ? m.get(k).v : null),
    getWithMetadata: async k => (m.has(k) ? { value: m.get(k).v, metadata: m.get(k).meta } : { value: null, metadata: null }),
    put: async (k, v, o = {}) => { m.set(k, { v, meta: o.metadata }); },
    delete: async k => { m.delete(k); },
    list: async ({ prefix }) => ({ keys: [...m].filter(([k]) => k.startsWith(prefix)).map(([name, x]) => ({ name, metadata: x.meta })),
                                   list_complete: true }),
  };
}

const flat = scr => scr.reply_markup.inline_keyboard.flat();

test("Kapitan: przyciski niosą wybór, a dane mieszczą się w 64 bajtach", () => {
  let s = airportsScreen([]);
  assert.ok(!flat(s).some(b => b.text.startsWith("Dalej")));          // bez lotniska nie ma „Dalej”
  s = airportsScreen(["WAW", "KRK", "KTW", "GDN", "WRO", "POZ"]);
  assert.ok(flat(s).every(b => new TextEncoder().encode(b.callback_data).length <= 64));
  assert.equal(flat(s).find(b => b.text === "✅ Kraków").callback_data, "a|WAW,KTW,GDN,WRO,POZ");  // odznacz
  s = groupsScreen(["WAW", "GDN"], "e");
  assert.equal(flat(s).find(b => b.text.startsWith("🌏")).callback_data, "g|WAW,GDN|ea");
  s = budgetScreen(["WAW", "KRK", "KTW", "GDN", "WRO", "POZ"], "eaw");
  assert.ok(flat(s).every(b => new TextEncoder().encode(b.callback_data).length <= 64));
  assert.ok(flat(s).some(b => b.callback_data === "b|0|WAW,KRK,KTW,GDN,WRO,POZ|eaw"));
  assert.ok(flat(s).every(b => !/[—–]/.test(b.text)));
});

test("Kapitan: /start → zapis po wyborze budżetu, /moje, /stop; tracker widzi subskrypcje", async () => {
  const env = { CACHE: kv(), KAPITAN_BOT_TOKEN: "tok", SEARCH_PIN: "123456" };
  const sent = [];
  const send = async (m, p) => { sent.push([m, p]); return { ok: true }; };
  const chat = { id: 42, type: "private" };
  await onUpdate({ message: { chat, text: "/start" } }, env, send);
  assert.equal(sent[0][0], "sendMessage");
  assert.match(sent[0][1].text, /Cześć/);
  assert.match(sent[0][1].text, /Krok 1\/3/);
  const cb = data => ({ callback_query: { id: "c", data, message: { chat, message_id: 7 } } });
  await onUpdate(cb("a|GDN"), env, send);
  await onUpdate(cb("A|GDN"), env, send);
  await onUpdate(cb("G|GDN|ew"), env, send);
  assert.equal(env.CACHE.m.size, 0);                                   // do końca nic nie zapisujemy
  await onUpdate(cb("b|500|GDN,XXX|ewz"), env, send);                  // śmieci w danych są odfiltrowane
  const saved = env.CACHE.m.get("sub:42").meta;
  assert.deepEqual([saved.a, saved.g, saved.b], [["GDN"], "ew", 500]);
  const done = sent.filter(([m]) => m === "editMessageText").at(-1)[1].text;
  assert.match(done, /Gotowe/);
  assert.match(done, /do 500 zł/);
  assert.match(done, /tylko z Warszawy i Krakowa/);                    // Daleko bez WAW/KRK → ostrzeżenie
  assert.ok(!/[—–]/.test(done));

  // tracker: lista (PIN) i usuwanie zablokowanych
  const req = (path, body) => new Request("https://x.workers.dev" + path, { method: "POST",
    headers: { "content-type": "application/json", "cf-connecting-ip": "1.1.1.1" }, body: JSON.stringify(body) });
  let r = await (await worker.fetch(req("/api/subs", { pin: "123456" }), env)).json();
  assert.deepEqual(r.subs.map(s => [s.chat_id, s.a, s.b]), [["42", ["GDN"], 500]]);
  r = await worker.fetch(req("/api/subs", { pin: "zly" }), env);
  assert.equal(r.status, 401);

  sent.length = 0;
  await onUpdate({ message: { chat, text: "/moje" } }, env, send);
  assert.match(sent[0][1].text, /Twoje ustawienia/);
  await onUpdate({ message: { chat, text: "/stop" } }, env, send);
  assert.equal(env.CACHE.m.has("sub:42"), false);
  await onUpdate({ message: { chat: { id: -5, type: "group" }, text: "/start" } }, env, send);  // grupy ignorujemy
  assert.equal(sent.length, 2);
  r = await (await worker.fetch(req("/api/subs-remove", { pin: "123456", chat_ids: ["42", "x"] }), env)).json();
  assert.equal(r.removed, 1);
});

test("Kapitan: webhook tylko z sekretem pochodnym tokenu", async () => {
  const env = { CACHE: kv(), KAPITAN_BOT_TOKEN: "tok" };
  const mk = h => new Request("https://x.workers.dev/kapitan", { method: "POST", headers: h, body: "{}" });
  assert.equal((await worker.fetch(mk({}), env)).status, 403);
  assert.equal((await worker.fetch(mk({ "x-telegram-bot-api-secret-token": await kapitanSecret("tok") }), env)).status, 200);
});
