// Bot Kapitana Okazji: „okazje z Twojego lotniska w Twoim budżecie”.
// Rozmowa (webhook /kapitan): /start → lotniska → kierunki → budżet. Przyciski są bezstanowe: wybór jest zapisany
// w samych przyciskach, więc do zapisu w KV dochodzi tylko raz, na końcu (darmowy KV ma 1000 zapisów dziennie).
// Subskrypcja = klucz "sub:<chat_id>" z ustawieniami w metadanych - tracker pobiera wszystkie jednym listowaniem
// (/api/subs, PIN), dopasowuje okazje i sam wysyła wiadomości (GitHub Actions, co skan).
// Zapisujemy tylko numer czatu i ustawienia; /stop usuwa wszystko.

export const AIRPORTS = [
  ["WAW", "Warszawa"], ["KRK", "Kraków"], ["KTW", "Katowice"],
  ["GDN", "Gdańsk"], ["WRO", "Wrocław"], ["POZ", "Poznań"],
];
export const GROUPS = [
  ["e", "europe", "🇪🇺 Europa"], ["a", "asia", "🌏 Azja"], ["w", "world", "🌴 Daleko (Bali, Malediwy, Dubaj, NY, Meksyk)"],
];
export const BUDGETS = [300, 500, 1000, 2000, 3000, 0];  // 0 = bez limitu

const esc = s => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const zl = n => n ? `do ${n.toLocaleString("pl-PL").replace(/\s/g, " ")} zł` : "bez limitu";
const AIR = new Set(AIRPORTS.map(a => a[0]));
const GRP = new Map(GROUPS.map(g => [g[0], g]));

export function cleanAirports(s) {
  return [...new Set(String(s || "").split(",").filter(c => AIR.has(c)))];
}
export function cleanGroups(s) {
  return [...new Set(String(s || "").split("").filter(c => GRP.has(c)))].join("");
}

export async function kapitanSecret(token) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("kapitan-okazja-bot:" + token));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

async function tg(env, method, params) {
  const r = await fetch(`https://api.telegram.org/bot${env.KAPITAN_BOT_TOKEN}/${method}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(params) });
  return r.json().catch(() => ({ ok: false }));
}

// --- ekrany --------------------------------------------------------------------------------------
export function airportsScreen(sel) {
  const order = AIRPORTS.map(a => a[0]).filter(c => sel.includes(c));
  const rows = [];
  for (let i = 0; i < AIRPORTS.length; i += 2) {
    rows.push(AIRPORTS.slice(i, i + 2).map(([code, name]) => {
      const on = sel.includes(code);
      const next = on ? order.filter(c => c !== code) : [...order, code];
      return { text: (on ? "✅ " : "") + name, callback_data: `a|${next.join(",")}` };
    }));
  }
  if (order.length) rows.push([{ text: "Dalej ➡️", callback_data: `A|${order.join(",")}` }]);
  return {
    text: "🛫 <b>Krok 1/3: skąd latasz?</b>\nZaznacz jedno albo kilka lotnisk (Warszawa = Chopin i Modlin), potem „Dalej”.",
    reply_markup: { inline_keyboard: rows },
  };
}

export function groupsScreen(air, gsel) {
  const rows = GROUPS.map(([k, , label]) => {
    const on = gsel.includes(k);
    const next = on ? gsel.replace(k, "") : gsel + k;
    return [{ text: (on ? "✅ " : "") + label, callback_data: `g|${air.join(",")}|${next}` }];
  });
  const nav = [{ text: "⬅️ Wstecz", callback_data: `a|${air.join(",")}` }];
  if (gsel) nav.push({ text: "Dalej ➡️", callback_data: `G|${air.join(",")}|${gsel}` });
  rows.push(nav);
  return { text: "🌍 <b>Krok 2/3: dokąd?</b>\nZaznacz, co Cię interesuje, potem „Dalej”.", reply_markup: { inline_keyboard: rows } };
}

export function budgetScreen(air, gsel) {
  const btn = b => ({ text: b ? zl(b) : "bez limitu", callback_data: `b|${b}|${air.join(",")}|${gsel}` });
  const rows = [BUDGETS.slice(0, 3).map(btn), BUDGETS.slice(3).map(btn),
                [{ text: "⬅️ Wstecz", callback_data: `g|${air.join(",")}|${gsel}` }]];
  const hint = gsel.includes("a") || gsel.includes("w")
    ? "\nDla orientacji: Europa w okazji to zwykle 100-400 zł, Azja i dalekie kierunki 1500-3000 zł." : "";
  return { text: `💰 <b>Krok 3/3: ile maksymalnie za bilet w obie strony?</b>${hint}`, reply_markup: { inline_keyboard: rows } };
}

export function summary(meta) {
  const names = AIRPORTS.filter(a => meta.a.includes(a[0])).map(a => a[1]).join(", ");
  const groups = GROUPS.filter(g => meta.g.includes(g[0])).map(g => g[2].split(" (")[0]).join(", ");
  const far = meta.g.includes("w") && !meta.a.some(c => c === "WAW" || c === "KRK")
    ? "\n⚠️ Dalekie kierunki sprawdzam tylko z Warszawy i Krakowa - dodaj jedno z nich, żeby je dostawać." : "";
  return [
    "✅ <b>Gotowe!</b> Napiszę, gdy trafi się okazja, która pasuje:",
    `🛫 z: ${esc(names)}`, `🌍 dokąd: ${esc(groups)}`, `💰 budżet: ${zl(meta.b)} (bilet w obie strony, 1 osoba)` + far,
    "",
    "Wysyłam tylko ceny wyraźnie niższe niż zwykle, najwyżej kilka wiadomości dziennie i nie w nocy.",
    "Zmiana: /ustawienia · wyłączenie: /stop · wszystkie okazje: @kapitanokazja",
  ].join("\n");
}

const HELP = [
  "🧑‍✈️ <b>Kapitan Okazja</b> - tanie loty z Twojego lotniska.",
  "",
  "/start - ustaw lotniska, kierunki i budżet",
  "/moje - pokaż ustawienia",
  "/stop - wyłącz i usuń moje dane",
  "",
  "Zapisuję tylko numer czatu i Twoje ustawienia. Wszystkie okazje są też na kanale @kapitanokazja.",
].join("\n");

const WELCOME = "👋 Cześć! Jestem Kapitan Okazja. Co pół godziny przeglądam ceny lotów z Polski i wyślę Ci tylko "
  + "te okazje, które pasują do Ciebie: z Twojego lotniska i w Twoim budżecie.\n\n";

// --- obsługa ------------------------------------------------------------------------------------------
async function getSub(env, chat) {
  const r = await env.CACHE.getWithMetadata("sub:" + chat);
  return r && r.value !== null ? r.metadata : null;
}

export async function onUpdate(update, env, send = (m, p) => tg(env, m, p)) {
  const cq = update.callback_query;
  if (cq) {
    const chat = cq.message?.chat;
    if (!chat || chat.type !== "private") return;
    const [kind, ...parts] = String(cq.data || "").split("|");
    const edit = scr => send("editMessageText", { chat_id: chat.id, message_id: cq.message.message_id,
                                                 parse_mode: "HTML", ...scr });
    let toast;
    if (kind === "a") await edit(airportsScreen(cleanAirports(parts[0])));
    else if (kind === "A") {
      const air = cleanAirports(parts[0]);
      await edit(air.length ? groupsScreen(air, (await getSub(env, chat.id))?.g || "") : airportsScreen([]));
    } else if (kind === "g") await edit(groupsScreen(cleanAirports(parts[0]), cleanGroups(parts[1])));
    else if (kind === "G") await edit(budgetScreen(cleanAirports(parts[0]), cleanGroups(parts[1])));
    else if (kind === "b") {
      const b = Number(parts[0]);
      const meta = { a: cleanAirports(parts[1]), g: cleanGroups(parts[2]), b: BUDGETS.includes(b) ? b : 0,
                     t: new Date().toISOString().slice(0, 10) };
      if (!meta.a.length || !meta.g) await edit(airportsScreen(meta.a));
      else {
        await env.CACHE.put("sub:" + chat.id, "1", { metadata: meta });
        await edit({ text: summary(meta), disable_web_page_preview: true });
        toast = "Zapisane ✅";
      }
    }
    await send("answerCallbackQuery", { callback_query_id: cq.id, ...(toast ? { text: toast } : {}) });
    return;
  }
  const msg = update.message;
  if (!msg || !msg.chat || msg.chat.type !== "private") return;
  const chat_id = msg.chat.id;
  const cmd = String(msg.text || "").trim().split(/\s+/)[0].split("@")[0].toLowerCase();
  const reply = (text, extra = {}) => send("sendMessage", { chat_id, text, parse_mode: "HTML",
                                                            disable_web_page_preview: true, ...extra });
  if (cmd === "/start" || cmd === "/ustawienia") {
    const cur = await getSub(env, chat_id);
    const scr = airportsScreen(cur ? cur.a : []);
    return reply((cmd === "/start" && !cur ? WELCOME : "") + scr.text, { reply_markup: scr.reply_markup });
  }
  if (cmd === "/stop") {
    await env.CACHE.delete("sub:" + chat_id);
    return reply("🛑 Wyłączone - usunąłem Twoje ustawienia. Wrócić możesz w każdej chwili: /start");
  }
  if (cmd === "/moje") {
    const cur = await getSub(env, chat_id);
    return reply(cur ? summary(cur).replace("✅ <b>Gotowe!</b> Napiszę, gdy trafi się okazja, która pasuje:",
                                            "📋 <b>Twoje ustawienia</b>") : "Nie masz jeszcze ustawień - zacznij od /start");
  }
  return reply(HELP);
}

export async function handleKapitan(request, env, ctx) {
  if (!env.KAPITAN_BOT_TOKEN || !env.CACHE) return new Response("off", { status: 404 });
  const secret = request.headers.get("x-telegram-bot-api-secret-token") || "";
  if (secret !== await kapitanSecret(env.KAPITAN_BOT_TOKEN)) return new Response("forbidden", { status: 403 });
  const update = await request.json().catch(() => ({}));
  const work = onUpdate(update, env).catch(e => console.log("kapitan:", e && e.message || e));
  if (ctx && ctx.waitUntil) ctx.waitUntil(work); else await work;
  return new Response("ok");
}

// --- dla trackera (PIN) --------------------------------------------------------------------------------
export async function listSubs(env) {
  const out = [];
  let cursor;
  do {
    const page = await env.CACHE.list({ prefix: "sub:", cursor });
    for (const k of page.keys) {
      if (k.metadata && k.metadata.a) out.push({ chat_id: k.name.slice(4), ...k.metadata });
    }
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return out;
}

export async function removeSubs(env, ids) {
  let n = 0;
  for (const id of (Array.isArray(ids) ? ids : []).slice(0, 500)) {
    if (/^-?\d+$/.test(String(id))) { await env.CACHE.delete("sub:" + id); n++; }
  }
  return n;
}

export async function setupKapitan(env, origin) {
  if (!env.KAPITAN_BOT_TOKEN) return { ok: false, error: "Brak sekretu KAPITAN_BOT_TOKEN na serwerze" };
  const hook = await tg(env, "setWebhook", { url: origin + "/kapitan", secret_token: await kapitanSecret(env.KAPITAN_BOT_TOKEN),
                                             allowed_updates: ["message", "callback_query"], drop_pending_updates: true });
  const cmds = await tg(env, "setMyCommands", { commands: [
    { command: "start", description: "ustaw lotniska, kierunki i budżet" },
    { command: "moje", description: "pokaż moje ustawienia" },
    { command: "stop", description: "wyłącz i usuń moje dane" } ] });
  const desc = await tg(env, "setMyDescription", { description:
    "Tanie loty z Twojego lotniska. Wybierz lotniska, kierunki i budżet, a ja napiszę, gdy cena spadnie wyraźnie "
    + "poniżej zwykłej. Za darmo, bez spamu, /stop wyłącza. Wszystkie okazje: @kapitanokazja" });
  const short = await tg(env, "setMyShortDescription", { short_description:
    "Okazje lotnicze z Twojego lotniska, w Twoim budżecie. Za darmo." });
  const me = await tg(env, "getMe", {});
  return { ok: !!hook.ok, webhook: hook.description || hook.ok, commands: !!cmds.ok, description: !!desc.ok,
           short: !!short.ok, username: me.result?.username || null };
}
