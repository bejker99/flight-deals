// /szukaj w Telegramie: Telegram przekazuje wiadomości do serwera (webhook), serwer szuka i odpowiada.
// Odpowiada wyłącznie w czacie TELEGRAM_CHAT_ID; nagłówek z sekretem (pochodnym tokenu bota) chroni adres.
//   /szukaj Tokio marzec biznes
//   /szukaj Seul 8.03-22.03
//   /szukaj z Krakowa do Bangkoku luty 10-14 dni QR

const MONTHS = [
  ["styczeń", "styczen", "stycznia", "styczniu", "sty"],
  ["luty", "lutego", "lutym", "lut"],
  ["marzec", "marca", "marcu", "mar"],
  ["kwiecień", "kwiecien", "kwietnia", "kwietniu", "kwi"],
  ["maj", "maja", "maju"],
  ["czerwiec", "czerwca", "czerwcu", "cze"],
  ["lipiec", "lipca", "lipcu", "lip"],
  ["sierpień", "sierpien", "sierpnia", "sierpniu", "sie"],
  ["wrzesień", "wrzesien", "września", "wrzesnia", "wrześniu", "wrzesniu", "wrz"],
  ["październik", "pazdziernik", "października", "pazdziernika", "październiku", "pazdzierniku", "paź", "paz"],
  ["listopad", "listopada", "listopadzie", "lis"],
  ["grudzień", "grudzien", "grudnia", "grudniu", "gru"],
];
const MONTH_OF = new Map(MONTHS.flatMap((forms, i) => forms.map(f => [f, i + 1])));
const MONTH_NAME = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec", "lipiec", "sierpień", "wrzesień",
                    "październik", "listopad", "grudzień"];
const FILLER = new Set(["w", "we", "na", "lot", "loty", "lotu", "lotów", "lotow", "bilet", "bilety", "biletu", "tam", "i",
  "oraz", "klasa", "klasą", "klasa", "klasie", "klasy", "pobyt", "dni", "powrót", "powrot", "obie", "strony", "od", "szukaj",
  "poszukaj", "znajdź", "znajdz", "pokaż", "pokaz", "sprawdź", "sprawdz", "chcę", "chce", "chciałbym", "chcialbym",
  "lecieć", "leciec", "polecieć", "polecieć", "polecieć", "mi", "proszę", "prosze", "jakiś", "jakis", "jakieś", "jakies",
  "coś", "cos", "tani", "tanie", "tanio", "taniej", "najtańszy", "najtansze", "najtańsze", "najtaniej", "to", "a", "ten",
  "te", "ta", "jest", "są", "sa", "czy", "może", "moze", "jak", "dla", "mnie", "nas", "może", "około", "okolo", "ok",
  "ile", "kosztuje", "cena", "ceny", "termin", "terminy", "przelot", "przeloty", "samolot", "samolotem", "lotem",
  "ale", "jednak", "lepiej", "raczej", "albo", "lub", "no", "ok", "okej", "dobra", "dobrze", "zamiast", "tylko", "też", "tez",
  "jeszcze", "wolę", "wole", "wtedy", "potem", "później", "pozniej", "inaczej", "hmm", "hej", "cześć", "czesc", "teraz",
  "spróbuj", "sprobuj", "daj", "podaj", "wyszukaj", "szukam", "szukamy", "lecimy", "lecę", "lece", "chcemy", "może",
  "jaki", "jakie", "jakiej", "którym", "kiedy", "najlepiej", "opcje", "opcja", "wersja", "wersji"]);
const ALLIANCES = { "star alliance": "STAR_ALLIANCE", "staralliance": "STAR_ALLIANCE", "skyteam": "SKYTEAM", "oneworld": "ONEWORLD" };
const PL_DAYS = ["nd", "pon", "wt", "śr", "czw", "pt", "sob"];

export const HELP = [
  "🔎 <b>Wyszukiwarka w Telegramie</b>",
  "Napisz np.:",
  "• <code>/szukaj Tokio marzec</code> — najtańsze terminy w miesiącu (pobyt 7–14 dni)",
  "• <code>/szukaj Tokio marzec biznes 10-14 dni</code>",
  "• <code>/szukaj Seul 8.03-22.03</code> — konkretne daty: Aviasales + Google na żywo (1 z limitu)",
  "• <code>/szukaj z Krakowa do Bangkoku luty QR</code> — inne lotnisko wylotu, tylko Qatar",
  "",
  "Bez „z …” szukam z Warszawy. Wystarczy też sama wiadomość bez /szukaj.",
].join("\n");

const esc = s => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const iso = d => d.toISOString().slice(0, 10);
const zl = n => Math.round(n).toLocaleString("pl-PL").replace(/ /g, " ") + " zł";
const dm = s => `${s.slice(8, 10)}.${s.slice(5, 7)}`;
const daysBetween = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);

// --- rozbiór wiadomości ------------------------------------------------------------------------------
function resolveYear(month, day, today, explicit) {
  if (explicit) return explicit < 100 ? 2000 + explicit : explicit;
  const y = today.getUTCFullYear();
  const cand = new Date(Date.UTC(y, month - 1, day || 28));
  return cand < new Date(Date.UTC(y, today.getUTCMonth(), today.getUTCDate())) ? y + 1 : y;
}

export function parseCommand(text, today = new Date()) {
  let t = String(text || "").trim().replace(/^\/(szukaj|search|s)(@\w+)?(?=\s|$)/i, "").trim();
  if (!t || /^\/(start|pomoc|help)\b/i.test(t)) return { help: true };
  if (t.startsWith("/")) return { help: true };
  const q = { cabin: "economy", stay_min: 7, stay_max: 14, google: true };
  let touched = false;  // czy wiadomość coś ustawia (do „a w kwietniu?” — dopowiedzenia do poprzedniego szukania)
  const take = (re, fn) => { t = t.replace(re, (...m) => { touched = true; fn(m); return " "; }); };

  // konkretne daty: 8.03-22.03, 8.03.2027 – 22.03.2027
  take(/(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?\s*[-–—]\s*(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?/, m => {
    const [d1, m1, y1, d2, m2, y2] = m.slice(1, 7).map(x => (x ? Number(x) : 0));
    const yo = resolveYear(m1, d1, today, y1);
    let yr = y2 ? resolveYear(m2, d2, today, y2) : yo;
    if (!y2 && (m2 < m1 || (m2 === m1 && d2 < d1))) yr = yo + 1;
    q.mode = "dates";
    q.out = iso(new Date(Date.UTC(yo, m1 - 1, d1)));
    q.ret = iso(new Date(Date.UTC(yr, m2 - 1, d2)));
  });
  // długość pobytu: 10-14 dni / 10 dni
  take(/(\d{1,2})\s*[-–]\s*(\d{1,2})\s*(dni|dnia|d)\b/i, m => { q.stay_min = Number(m[1]); q.stay_max = Number(m[2]); q.stay_set = true; });
  take(/(\d{1,2})\s*(dni|dnia)\b/i, m => { q.stay_min = q.stay_max = Number(m[1]); q.stay_set = true; });
  // miesiąc liczbowo: 2027-03, 03.2027, 3/2027
  take(/\b(20\d\d)-(\d{1,2})\b/, m => { q.month = `${m[1]}-${String(m[2]).padStart(2, "0")}`; });
  take(/\b(\d{1,2})[./](20\d\d)\b/, m => { q.month = `${m[2]}-${String(m[1]).padStart(2, "0")}`; });
  // klasa
  take(/\b(biznes\w*|business|biz)\b/i, () => { q.cabin = "business"; q.cabin_set = true; });
  take(/\b(ekonom\w*|eko|economy)\b/i, () => { q.cabin = "economy"; q.cabin_set = true; });
  take(/\bbez\s+google\b/i, () => { q.google = false; q.calendar = false; });
  take(/\b(kalendarz\w*|google)\b/i, () => { q.calendar = true; });
  // przewoźnik / sojusz
  for (const [k, v] of Object.entries(ALLIANCES)) take(new RegExp("\\b" + k + "\\b", "i"), () => { q.airline = v; });
  take(/\b(?:linia|linie|linią|przewoźnik)\s+([A-Za-z0-9]{2})\b/i, m => { q.airline = m[1].toUpperCase(); });
  take(/(?<![\p{L}\d])([A-Z][A-Z0-9]|[0-9][A-Z])(?![\p{L}\d])/u, m => { q.airline = q.airline || m[1]; });

  // poprawka „Chin nie Chicago”, „do Chin, nie do Chicago” — wszystko po „nie” pomijamy
  t = t.replace(/[,;]?\s+nie\s+.*$/i, " ");
  // miesiąc słownie (+ ewentualny rok)
  const words = t.split(/\s+/).filter(Boolean);
  const rest = [];
  for (let i = 0; i < words.length; i++) {
    const w = words[i].toLowerCase().replace(/[.,;:!?]+$/, "");
    if (!q.month && MONTH_OF.has(w)) {
      const m = MONTH_OF.get(w);
      const yTok = (words[i + 1] || "").match(/^(20\d\d)$/);
      const y = resolveYear(m, 0, today, yTok ? Number(yTok[1]) : 0);
      if (yTok) i++;
      q.month = `${y}-${String(m).padStart(2, "0")}`;
      touched = true;
      continue;
    }
    rest.push(words[i].replace(/[.,;:!?]+$/, ""));
  }
  // skąd / dokąd
  const lower = rest.map(w => w.toLowerCase());
  let fromWords = [], toWords = [], cur = toWords;
  const hasDo = lower.includes("do");
  for (let i = 0; i < rest.length; i++) {
    if (lower[i] === "z" || lower[i] === "ze") { cur = fromWords; continue; }
    if (lower[i] === "do") { toWords = []; cur = toWords; continue; }  // „Znajdź lot do Seulu” → tylko „Seulu”
    if (FILLER.has(lower[i]) || /^\d+$/.test(lower[i])) continue;
    cur.push(rest[i]);
  }
  if (hasDo && cur !== toWords && !toWords.length) toWords = [];
  q.to_term = toWords.join(" ").trim();
  q.from_term = fromWords.join(" ").trim();
  if (!q.to_term) {
    return { error: "Nie wiem, dokąd — napisz np. „/szukaj Tokio marzec”.", partial: touched ? q : null };
  }
  if (!q.mode) {
    q.mode = "flex";
    if (!q.month) {  // bez miesiąca: następny pełny miesiąc
      const d = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() + 1, 1));
      q.month = iso(d).slice(0, 7);
      q.month_guessed = true;
    }
    if (q.stay_min > q.stay_max) [q.stay_min, q.stay_max] = [q.stay_max, q.stay_min];
  }
  q.touched = touched;
  return { query: q };
}

// odmiana: „Bangkoku” → „Bangkok”, „Krakowa” → „Krakow” — autouzupełnianie szuka po początku nazwy
const plain = s => String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ł/g, "l").replace(/Ł/g, "L").toLowerCase();

// kraje → główne miasta (Aviasales i Google znają miasta, nie kraje); dopasowanie po początku słowa: „Chin”, „Chinach”
const C = (code, name, airports) => ({ code, name, type: "city", city_code: code, airports: airports || code });
export const COUNTRIES = [
  [/^chin/, "Chiny", [C("BJS", "Pekin", "PEK,PKX"), C("SHA", "Szanghaj", "PVG,SHA"), C("CAN", "Kanton"), C("CTU", "Chengdu", "TFU,CTU")]],
  [/^japon/, "Japonia", [C("TYO", "Tokio", "NRT,HND"), C("OSA", "Osaka", "KIX,ITM")]],
  [/^kore/, "Korea Płd.", [C("SEL", "Seul", "ICN,GMP")]],
  [/^tajland/, "Tajlandia", [C("BKK", "Bangkok", "BKK,DMK"), C("HKT", "Phuket")]],
  [/^wietnam/, "Wietnam", [C("SGN", "Ho Chi Minh"), C("HAN", "Hanoi")]],
  [/^indonez|^bali$/, "Indonezja", [C("DPS", "Bali"), C("JKT", "Dżakarta", "CGK")]],
  [/^filipin/, "Filipiny", [C("MNL", "Manila")]],
  [/^malezj/, "Malezja", [C("KUL", "Kuala Lumpur")]],
  [/^singapur/, "Singapur", [C("SIN", "Singapur")]],
  [/^indi[ea]|^indii/, "Indie", [C("DEL", "Delhi"), C("BOM", "Mumbaj")]],
  [/^tajwan/, "Tajwan", [C("TPE", "Tajpej", "TPE")]],
  [/^hiszpan/, "Hiszpania", [C("BCN", "Barcelona"), C("MAD", "Madryt"), C("AGP", "Malaga"), C("PMI", "Palma")]],
  [/^wloch|^italia/, "Włochy", [C("ROM", "Rzym", "FCO,CIA"), C("MIL", "Mediolan", "MXP,LIN,BGY"), C("NAP", "Neapol"), C("CTA", "Katania")]],
  [/^portugal/, "Portugalia", [C("LIS", "Lizbona"), C("OPO", "Porto"), C("FAO", "Faro")]],
  [/^grecj/, "Grecja", [C("ATH", "Ateny"), C("HER", "Heraklion"), C("RHO", "Rodos")]],
  [/^usa$|^stan(y|ach|ow|ów)|^ameryk/, "USA", [C("NYC", "Nowy Jork", "JFK,EWR,LGA"), C("CHI", "Chicago", "ORD,MDW"), C("LAX", "Los Angeles"), C("MIA", "Miami", "MIA,FLL")]],
  [/^turcj/, "Turcja", [C("IST", "Stambuł", "IST,SAW"), C("AYT", "Antalya")]],
  [/^egipt/, "Egipt", [C("HRG", "Hurghada"), C("SSH", "Szarm el-Szejk"), C("CAI", "Kair")]],
  [/^emirat|^zea$/, "Emiraty", [C("DXB", "Dubaj", "DXB,DWC")]],
  [/^angli|^wielk.*bryt|^uk$/, "Wielka Brytania", [C("LON", "Londyn", "LHR,LGW,STN,LTN,LCY")]],
  [/^francj/, "Francja", [C("PAR", "Paryż", "CDG,ORY"), C("NCE", "Nicea")]],
  [/^kanad/, "Kanada", [C("YTO", "Toronto", "YYZ,YTZ"), C("YVR", "Vancouver")]],
  [/^meksyk/, "Meksyk", [C("MEX", "Meksyk"), C("CUN", "Cancún")]],
  [/^australi/, "Australia", [C("SYD", "Sydney"), C("MEL", "Melbourne")]],
];

export function countryOf(term) {
  const t = plain(term).trim();
  const hit = COUNTRIES.find(([re]) => re.test(t));
  return hit ? { name: hit[1], cities: hit[2] } : null;
}

export function termCandidates(term) {
  const base = term.trim();
  const flat = base.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/ł/g, "l").replace(/Ł/g, "L");
  const out = [base];
  // „Seulu”→„Seul”, „Wiednia”→„Wied(eń)”; „Chin” nie skracamy do „Chi” (wyszłoby Chicago)
  for (const s of [base, flat]) for (let cut = 1; cut <= 2 && s.length - cut >= 4; cut++) out.push(s.slice(0, -cut));
  if (flat !== base) out.splice(1, 0, flat);
  return [...new Set(out)];
}


export async function resolvePlace(term, placesFn) {
  if (/^[A-Z]{3}$/.test(term)) return { code: term, name: term, type: "airport", city_code: "" };
  if (plain(term).replace(/[^a-z]/g, "").length < 3) return null;
  for (const cand of termCandidates(term)) {
    const c = plain(cand);
    const { places = [] } = await placesFn(cand);
    // tylko nazwy zaczynające się od wpisanego tekstu — „To” nie może dać Poznania
    const ok = places.filter(p => [p.name, p.city_name].some(n => plain(n).startsWith(c)) || p.code === cand.toUpperCase());
    const pick = ok.find(p => p.type === "city") || ok[0];
    if (pick) {
      // „Ale” → „Aleksandria”: krótki początek długiej nazwy = zgadywanie; takie dopasowanie oznaczamy jako niepewne
      const full = Math.max(...[pick.name, pick.city_name].filter(n => plain(n).startsWith(c)).map(n => plain(n).length), c.length);
      return { ...pick, weak: pick.code !== cand.toUpperCase() && c.length / full < 0.6 };
    }
  }
  return null;
}

// dopowiedzenie („a w kwietniu?”, „biznes”) zmienia poprzednie szukanie
export function mergeFollowUp(last, part) {
  const q = { ...last };
  if (part.mode === "dates") { q.mode = "dates"; q.out = part.out; q.ret = part.ret; }
  else if (part.month && !part.month_guessed) { q.mode = "flex"; q.month = part.month; delete q.out; delete q.ret; delete q.month_guessed; }
  if (part.cabin_set) q.cabin = part.cabin;
  if (part.stay_set) { q.stay_min = part.stay_min; q.stay_max = part.stay_max; }
  if (part.airline) q.airline = part.airline;
  if (part.calendar !== undefined) q.calendar = part.calendar;
  if (part.google === false) q.google = false;
  if (q.mode === "flex" && !q.month) {
    q.month = (q.out || "").slice(0, 7);
  }
  return q;
}

// --- odpowiedź --------------------------------------------------------------------------------------
function ageText(found, now) {
  if (!found) return "";
  const h = (now - Date.parse(found)) / 36e5;
  if (!(h >= 0)) return "";
  return h < 48 ? `sprzed ${Math.max(1, Math.round(h))} h` : `sprzed ${Math.round(h / 24)} dni`;
}

function dur(min) {
  if (!min) return "";
  const h = Math.floor(min / 60), m = min % 60;
  return m ? `${h}h ${String(m).padStart(2, "0")}m` : `${h}h`;
}

// link partnerski Travelpayouts (zmienna AFFILIATE_AVIASALES w wrangler.toml): {url} = zakodowany adres Aviasales
export function affiliate(url, template, sub = "bot") {
  if (!template || !/aviasales\./.test(url)) return url;
  return template.replace(/(marker=\d+)/, sub ? `$1.${sub}` : "$1").replace("{url}", encodeURIComponent(url));
}

function aviaLink(q, o, aff) {
  if (o.link) return affiliate(o.link, aff);
  const from = o.origin_airport || q.from, to = o.destination_airport || q.to;
  const cls = q.cabin === "business" ? "c" : "";
  return affiliate(`https://www.aviasales.com/search/${from}${dm(o.depart).replace(".", "")}${to}${dm(o.ret).replace(".", "")}${cls}1?currency=pln`, aff);
}

export function pageLink(site, q) {
  const p = new URLSearchParams({
    from: q.from, from_name: `${q.from_name} (${q.from})`, from_airports: q.from_airports || "", from_city: q.from_city || "",
    to: q.to, to_name: `${q.to_name} (${q.to})`, to_airports: q.to_airports || "", to_city: q.to_city || "",
    cabin: q.cabin, mode: q.mode, go: "1",
  });
  if (q.mode === "dates") { p.set("out", q.out); p.set("ret", q.ret); }
  else { p.set("month", q.month); p.set("stay_min", q.stay_min); p.set("stay_max", q.stay_max); }
  if (q.airline) p.set("airline", q.airline);
  return site.replace(/\/?$/, "/") + "szukaj.html?" + p.toString();
}

export function formatReply(q, r, site, now = Date.now()) {
  const biz = q.cabin === "business" ? " · biznes" : "";
  const when = q.mode === "dates"
    ? `${dm(q.out)}–${dm(q.ret)}.${q.ret.slice(0, 4)} (${daysBetween(q.out, q.ret)} dni)`
    : `${MONTH_NAME[Number(q.month.slice(5)) - 1]} ${q.month.slice(0, 4)} · pobyt ${q.stay_min === q.stay_max ? q.stay_min : `${q.stay_min}–${q.stay_max}`} dni`;
  const dest = q.country ? `${q.country}` : q.to_name;
  const lines = [`🔎 <b>${esc(q.from_name)} → ${esc(dest)}</b>${biz} · ${esc(when)}${q.airline ? ` · linia ${esc(q.airline)}` : ""}`];
  if (q.country) lines.push(`<i>${esc(q.country)}: sprawdzam ${esc(q.cities.map(c => c.name).join(", "))}</i>`);
  if (q.month_guessed) lines.push("<i>(bez miesiąca — biorę następny; dopisz np. „marzec”)</i>");
  if (q.inherited) lines.push("<i>(termin i klasa jak w poprzednim szukaniu — dopisz miesiąc, żeby zmienić)</i>");
  if (r.fallback_city) lines.push(`<i>Aviasales nie ma cen do żadnego z tych miast — Google dla: ${esc(r.fallback_city)}</i>`);
  if (r.error) { lines.push("⚠️ " + esc(r.error)); return lines.join("\n"); }

  const g = r.google;
  if (g) {
    lines.push("");
    if (g.error && !(g.flights || []).length) lines.push(`🔎 Google Flights: ${esc(g.error)}`);
    else if (!(g.flights || []).length) lines.push("🔎 Google Flights: brak lotów dla tych dat");
    else {
      const lvl = { low: "cena NISKA ✅", typical: "cena typowa", high: "cena wysoka" }[g.insights?.level] || "";
      const typ = g.insights?.typical ? `typowo ${zl(g.insights.typical[0])}–${zl(g.insights.typical[1])}` : "";
      lines.push(`🔎 <b>Google Flights na żywo</b>${[lvl, typ].filter(Boolean).length ? " · " + esc([lvl, typ].filter(Boolean).join(" · ")) : ""}`);
      if (g.airline_missing) lines.push(`⚠️ Google nie ma w te daty lotów ${esc(q.airline)} — najtańsze z innymi liniami:`);
      for (const f of g.flights.slice(0, 3)) {
        const lay = (f.layovers || []).map(l => l.id).join(", ");
        const long = (f.layovers || []).some(l => l.duration >= 8 * 60) ? " ⚠️ długa przesiadka" : "";
        lines.push(`• <b>${zl(f.price)}</b> — ${esc((f.airlines || []).join(", "))} · ${dur(f.total)} tam` +
                   `${lay ? ` · przez ${esc(lay)}` : " · bez przesiadek"}${long}`);
      }
      if (g.url) lines.push(`<a href="${esc(g.url)}">Otwórz w Google Flights</a> (zakładka „Najtaniej” pokazuje czasem więcej)`);
    }
  }

  const c = r.calendar;
  if (c) {
    lines.push("");
    if (c.error && !(c.days || []).length) lines.push(`📅 Kalendarz Google: ${esc(c.error)}`);
    else if (!(c.days || []).length) lines.push("📅 Kalendarz Google: brak lotów w tym miesiącu");
    else {
      const min = c.cheapest[0].price;
      lines.push(`📅 <b>Google — najtańsze dni wylotu</b>${c.from ? ` ${esc(c.from)} → ${esc(c.to)}` : ""} (ceny na żywo dla pobytu ${c.stay} dni; najtaniej ${zl(min)})`);
      for (const d of c.cheapest.slice(0, 5)) {
        const day = new Date(d.out + "T12:00:00Z");
        lines.push(`• <b>${zl(d.price)}</b> — ${PL_DAYS[day.getUTCDay()]} ${dm(d.out)}–${dm(d.ret)}${d.low ? " ✅ niska" : ""}`);
      }
      if (c.url) lines.push(`<a href="${esc(c.url)}">Kalendarz w Google Flights</a> · szczegóły lotu: napisz np. „${esc(q.to_name)} ${dm(c.cheapest[0].out)}-${dm(c.cheapest[0].ret)}”`);
    }
  }

  const a = r.aviasales || { offers: [] };
  lines.push("", `💰 <b>Aviasales</b> — ceny z wyszukiwań z ostatnich dni`);
  for (const n of [a.note, a.error, ...(a.notes || [])].filter(Boolean)) lines.push("ℹ️ " + esc(n));
  if (!a.offers || !a.offers.length) lines.push("brak zapamiętanych cen dla tych warunków");
  for (const o of (a.offers || []).slice(0, 5)) {
    const stops = o.transfers == null ? "" : o.transfers === 0 ? " · bez przesiadek" : ` · ${o.transfers} przes.`;
    const who = (o.city ? ` · <b>${esc(o.city)}</b>` : "") + (o.airline ? ` · ${esc(o.airline)}` : o.seller ? ` · ${esc(o.seller)}` : "");
    const age = ageText(o.found_at, now);
    const old = o.found_at && (now - Date.parse(o.found_at)) / 36e5 > 72 ? " ⚠️" : "";
    const d = new Date(o.depart + "T12:00:00Z");
    lines.push(`• <b>${zl(o.price)}</b> — ${PL_DAYS[d.getUTCDay()]} ${dm(o.depart)}–${dm(o.ret)} (${daysBetween(o.depart, o.ret)} dni)` +
               `${who}${stops}${age ? ` · ${age}${old}` : ""} — <a href="${esc(aviaLink(o.city_code ? { ...q, to: o.city_code } : q, o, r.affiliate))}">kup</a>`);
  }
  lines.push("", `<a href="${esc(pageLink(site, q))}">Otwórz w wyszukiwarce</a> — tam sprawdzisz termin w Google jednym kliknięciem`);
  if (r.budget && r.budget.available != null) lines.push(`<i>Google: ${r.budget.available} wyszukiwań do wykorzystania w tym miesiącu</i>`);
  return lines.join("\n");
}

// --- webhook ----------------------------------------------------------------------------------------
export async function webhookSecret(token) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("flight-search-telegram:" + token));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

async function tg(env, method, params) {
  const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(params) });
  return r.json().catch(() => ({ ok: false }));
}

// tekst → zapytanie wyszukiwarki (z rozwiązaniem nazw miast); deps: { places, search }
export async function buildQuery(text, deps, today = new Date(), last = null) {
  const parsed = parseCommand(text, today);
  if (parsed.error && parsed.partial && last) return { query: mergeFollowUp(last, parsed.partial), followup: true };
  if (parsed.error && last) {
    return { error: `${parsed.error} Ostatnio: ${last.from_name} → ${last.to_name} — dopisz np. „${last.to_name} kwiecień” albo „a w kwietniu”.` };
  }
  if (parsed.help || parsed.error) return parsed;
  const q = parsed.query;
  if (last && q.mode === "flex" && q.month_guessed) {  // „a do Chin?” — miesiąc/daty jak w poprzednim szukaniu
    if (last.mode === "dates") { q.mode = "dates"; q.out = last.out; q.ret = last.ret; delete q.month; }
    else q.month = last.month;
    delete q.month_guessed;
    if (!q.stay_set) { q.stay_min = last.stay_min; q.stay_max = last.stay_max; }
    q.inherited = true;
  }
  if (last && !q.cabin_set && q.inherited) q.cabin = last.cabin;
  const country = countryOf(q.to_term);
  let to = null;
  if (country) {
    to = country.cities[0];
    q.country = country.name;
    q.cities = country.cities;
  } else to = await resolvePlace(q.to_term, deps.places);
  if (to && to.weak) {
    if (last && q.touched) {  // „Ale w lutym” — to zmiana poprzedniego szukania, nie nowe miejsce
      return { query: mergeFollowUp(last, q), followup: true };
    }
    const where = to.country ? ` (${to.country})` : "";
    return { error: `Nie jestem pewien, o co chodzi w „${q.to_term}” — o ${to.name}${where}? Napisz pełną nazwę miasta albo kraju.` };
  }
  if (!to) return { error: `Nie znam miejsca „${q.to_term}” — spróbuj nazwy miasta, kraju albo kodu lotniska (np. TYO, HND).` };
  const from = q.from_term ? await resolvePlace(q.from_term, deps.places)
    : { code: "WAW", name: "Warszawa", type: "city", city_code: "WAW", airports: "WAW,WMI" };
  if (!from) return { error: `Nie znam miejsca wylotu „${q.from_term}”.` };
  const side = (p, k) => ({
    [k]: p.code, [k + "_name"]: p.type === "airport" && p.city_name ? `${p.city_name} ${p.name}` : p.name,
    [k + "_airports"]: p.type === "city" ? (p.airports || p.code) : p.code,
    [k + "_city"]: p.city_code || p.code,
  });
  return { query: { ...q, ...side(to, "to"), ...side(from, "from") } };
}

export async function handleTelegram(request, env, ctx, deps) {
  if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_CHAT_ID) return new Response("off", { status: 404 });
  const secret = request.headers.get("x-telegram-bot-api-secret-token") || "";
  if (secret !== await webhookSecret(env.TELEGRAM_BOT_TOKEN)) return new Response("forbidden", { status: 403 });
  const update = await request.json().catch(() => ({}));
  const msg = update.message || update.edited_message;
  if (!msg || !msg.text || String(msg.chat?.id) !== String(env.TELEGRAM_CHAT_ID)) return new Response("ok");
  const work = (async () => {
    const chat_id = msg.chat.id;
    try {
      await tg(env, "sendChatAction", { chat_id, action: "typing" });
      const reply = await answer(msg.text, env, deps);
      await tg(env, "sendMessage", { chat_id, text: reply, parse_mode: "HTML", disable_web_page_preview: true });
    } catch (e) {
      await tg(env, "sendMessage", { chat_id, text: "⚠️ Wyszukiwanie nie wyszło: " + esc(e.message || e), parse_mode: "HTML" });
    }
  })();
  if (ctx && ctx.waitUntil) ctx.waitUntil(work); else await work;
  return new Response("ok");  // Telegram dostaje odpowiedź od razu; wynik idzie osobną wiadomością
}

const LAST_KEY = "tg:last";

export async function answer(text, env, deps, dryRun = false) {
  const last = env.CACHE ? await env.CACHE.get(LAST_KEY, "json").catch(() => null) : null;
  const built = await buildQuery(text, deps, new Date(), last);
  if (built.help) return HELP;
  if (built.error) return "⚠️ " + esc(built.error) + (last ? "" : "\n\n" + HELP);
  const q = built.query;
  if (env.CACHE && !dryRun) await env.CACHE.put(LAST_KEY, JSON.stringify(q), { expirationTtl: 2 * 86400 });
  const r = q.cities ? await searchCountry(env, deps, q) : await deps.search(env, { ...q, google: q.google && q.mode === "dates" });
  return formatReply(q, { ...r, affiliate: env.AFFILIATE_AVIASALES || "" }, env.SITE_URL || "https://bejkerlata.pl/");
}

// kraj: Aviasales (za darmo) dla każdego miasta, razem najtańsze; Google tylko, gdy nigdzie nic nie ma (1 zapytanie)
async function searchCountry(env, deps, q) {
  const base = { ...q, google: false, calendar: false };
  const per = await Promise.all(q.cities.map(c => deps.search(env, {
    ...base, to: c.code, to_airports: c.airports, to_city: c.code }).then(r => ({ c, r })).catch(() => ({ c, r: null }))));
  const offers = per.flatMap(({ c, r }) => ((r && r.aviasales && r.aviasales.offers) || []).map(o => ({ ...o, city: c.name, city_code: c.code })))
    .sort((a, b) => a.price - b.price).slice(0, 6);
  const notes = [...new Set(per.flatMap(({ r }) => (r && r.aviasales && r.aviasales.notes) || []))];
  const out = { aviasales: { offers, notes }, google: null, calendar: null };
  if (!offers.length) {
    const first = q.cities[0];
    const g = await deps.search(env, { ...q, to: first.code, to_airports: first.airports, to_city: first.code,
                                       google: q.google && q.mode === "dates", calendar: q.mode === "flex" ? true : false });
    return { ...g, aviasales: out.aviasales, fallback_city: first.name };
  }
  return out;
}

export async function setupWebhook(env, origin) {
  if (!env.TELEGRAM_BOT_TOKEN) return { ok: false, error: "Brak sekretu TELEGRAM_BOT_TOKEN na serwerze" };
  if (!env.TELEGRAM_CHAT_ID) return { ok: false, error: "Brak sekretu TELEGRAM_CHAT_ID na serwerze" };
  const hook = await tg(env, "setWebhook", {
    url: origin + "/telegram", secret_token: await webhookSecret(env.TELEGRAM_BOT_TOKEN),
    allowed_updates: ["message", "edited_message"], drop_pending_updates: true });
  const cmds = await tg(env, "setMyCommands", { commands: [
    { command: "szukaj", description: "np. /szukaj Tokio marzec biznes" },
    { command: "pomoc", description: "jak szukać" } ] });
  return { ok: !!hook.ok, webhook: hook.description || hook.ok, commands: !!cmds.ok };
}
