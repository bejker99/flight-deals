// Wyszukiwarka lotów - strona 🔎 Szukaj. Rozmawia z serwerem (Cloudflare Worker) pod adresem z data-api.
(function () {
  "use strict";
  const API = (document.body.dataset.api || "").replace(/\/$/, "");
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const zl = n => Math.round(n).toLocaleString("pl-PL") + " zł";
  const DOW = ["nd", "pon", "wt", "śr", "czw", "pt", "sob"];
  const dd = iso => { const d = new Date(iso + "T12:00:00"); return `${DOW[d.getDay()]} ${iso.slice(8, 10)}.${iso.slice(5, 7)}`; };
  const short = iso => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;
  const stay = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);
  const hm = m => m == null ? "" : `${Math.floor(m / 60)} h${m % 60 ? " " + (m % 60) + " min" : ""}`;
  const AIRLINES = JSON.parse($("#airlines").textContent);  // [[nazwa, kod], ...]
  const airlineName = code => (AIRLINES.find(a => a[1] === code) || [code])[0];

  // --- linki do wyszukiwarek (jak w trackerze) ---------------------------------------------------
  let AFF = "";   // link partnerski Aviasales - przychodzi z serwera (AFFILIATE_AVIASALES)
  const aff = url => AFF && /aviasales\./.test(url)
    ? AFF.replace(/(marker=\d+)/, "$1.szukaj").replace("{url}", encodeURIComponent(url)) : url;
  const links = (o, cabin) => {
    const d = o.depart.replaceAll("-", ""), r = o.ret.replaceAll("-", "");
    const biz = cabin === "business" || cabin === "first";
    const q = `Flights from ${o.from} to ${o.to} on ${o.depart} through ${o.ret}` +
      ({ business: " business class", first: " first class", premium: " premium economy" }[cabin] || "");
    return {
      aviasales: aff(o.link || `https://www.aviasales.com/search/${o.from}${d.slice(6, 8)}${d.slice(4, 6)}${o.to}${r.slice(6, 8)}${r.slice(4, 6)}${biz ? "c" : ""}1?currency=pln`),
      google: "https://www.google.com/travel/flights?hl=pl&curr=PLN&q=" + encodeURIComponent(q),
      kiwi: `https://www.kiwi.com/deep?from=${o.from}&to=${o.to}&departure=${o.depart.split("-").reverse().join("-")}&return=${o.ret.split("-").reverse().join("-")}&lang=pl&currency=PLN${biz ? "&cabinClass=BUSINESS-false" : ""}`,
      skyscanner: `https://www.skyscanner.pl/transport/loty/${o.from.toLowerCase()}/${o.to.toLowerCase()}/${d.slice(2)}/${r.slice(2)}/?adultsv2=1&cabinclass=${biz ? "business" : cabin === "premium" ? "premiumeconomy" : "economy"}&rtn=1`,
    };
  };
  const btn = (href, label, primary) => `<a${primary ? ' class="primary"' : ""} href="${esc(href)}" target="_blank" rel="noopener">${label}</a>`;

  // --- PIN ---------------------------------------------------------------------------------------
  const pin = () => { try { return localStorage.getItem("searchPin") || ""; } catch (e) { return ""; } };
  function askPin(msg) {
    $("#pinbox").style.display = "block";
    $("#pinmsg").textContent = msg || "";
    $("#pin").focus();
  }
  $("#pinsave").addEventListener("click", () => {
    const v = $("#pin").value.trim();
    if (!v) return;
    try { localStorage.setItem("searchPin", v); } catch (e) { /* tryb prywatny */ }
    $("#pinbox").style.display = "none";
    status();
  });

  async function post(path, body) {
    const r = await fetch(API + path, { method: "POST", headers: { "content-type": "application/json" },
                                        body: JSON.stringify({ ...body, pin: pin() }) });
    const data = await r.json().catch(() => ({ error: "Serwer nie odpowiedział poprawnie" }));
    if (r.status === 401) {
      if (!/za godzinę/.test(data.error || "")) { try { localStorage.removeItem("searchPin"); } catch (e) { /* */ } }
      askPin(data.error);
      throw new Error(data.error);
    }
    return data;
  }

  function showBudget(b) {
    const el = $("#budget");
    if (!b) return;
    if (b.left == null) { el.textContent = "Limit Google: " + (b.error || "nie wiadomo"); return; }
    el.innerHTML = `Google na żywo: <b>${b.available}</b> wyszukiwań do wykorzystania w tym miesiącu ` +
      `<span class="muted">(zostało ${b.left}, z czego ${b.reserve} to zapas dla trackera)</span>`;
  }
  async function status() {
    if (!API || !pin()) return;
    try { showBudget((await post("/api/status", {})).budget); } catch (e) { /* PIN */ }
  }

  // --- podpowiedzi miejsc ------------------------------------------------------------------------
  function placeInput(prefix) {
    const input = $(`#${prefix}`), code = $(`#${prefix}_code`), list = $(`#${prefix}_list`);
    let timer, items = [];
    const set = p => {
      input.value = p.type === "city" ? `${p.name} (${p.code})` : `${p.name} (${p.code})${p.city_name ? ", " + p.city_name : ""}`;
      code.value = p.code;
      code.dataset.airports = p.airports || "";
      code.dataset.city = p.city_code || p.code;
      list.innerHTML = "";
    };
    input.addEventListener("input", () => {
      code.value = ""; code.dataset.airports = ""; code.dataset.city = "";
      const t = input.value.trim();
      if (/^[A-Za-z]{3}$/.test(t)) code.value = t.toUpperCase();
      clearTimeout(timer);
      if (!API || t.length < 2) { list.innerHTML = ""; return; }
      timer = setTimeout(async () => {
        try {
          const r = await fetch(API + "/api/places?term=" + encodeURIComponent(t));
          items = (await r.json()).places || [];
          list.innerHTML = items.map((p, i) => `<button type="button" data-i="${i}">${p.type === "city" ? "🏙️" : "🛫"} ` +
            `<b>${esc(p.name)}</b> ${esc(p.code)}<span class="muted"> · ${esc(p.type === "city" ? p.country : (p.city_name || p.country))}</span></button>`).join("");
        } catch (e) { list.innerHTML = ""; }
      }, 250);
    });
    list.addEventListener("click", e => { const b = e.target.closest("button"); if (b) set(items[+b.dataset.i]); });
    input.addEventListener("blur", () => setTimeout(() => { list.innerHTML = ""; }, 200));
    return { set };
  }
  const placeFrom = placeInput("from"), placeTo = placeInput("to");

  // --- formularz ---------------------------------------------------------------------------------
  const form = $("#sform");
  const modeSync = () => {
    const flex = form.mode.value === "flex";
    $("#f_dates").style.display = flex ? "none" : "";
    $("#f_flex").style.display = flex ? "" : "none";
    $("#f_flex_hint").style.display = flex ? "" : "none";
    $("#f_google").style.display = flex ? "none" : "";
  };
  form.querySelectorAll('input[name="mode"]').forEach(r => r.addEventListener("change", modeSync));

  function airlineCode() {
    const v = form.airline.value.trim();
    if (!v) return "";
    const m = v.match(/\(([A-Z0-9_]{2,})\)\s*$/);
    if (m) return m[1];
    const byName = AIRLINES.find(a => a[0].toLowerCase() === v.toLowerCase());
    if (byName) return byName[1];
    return /^[A-Za-z0-9]{2}$/.test(v) ? v.toUpperCase() : null;
  }

  function query() {
    const q = {
      from: $("#from_code").value, from_airports: $("#from_code").dataset.airports || "",
      to: $("#to_code").value, to_airports: $("#to_code").dataset.airports || "",
      from_city: $("#from_code").dataset.city || "", to_city: $("#to_code").dataset.city || "",
      cabin: form.cabin.value, mode: form.mode.value, stops: Number(form.stops.value), airline: airlineCode(),
      out: form.out.value, ret: form.ret.value, month: form.month.value,
      stay_min: Number(form.stay_min.value) || 7, stay_max: Number(form.stay_max.value) || 14,
      google: form.mode.value === "dates" && form.google.checked,
    };
    return q;
  }

  function save() {
    try {
      localStorage.setItem("searchForm", JSON.stringify({
        from: $("#from").value, from_code: $("#from_code").value, from_air: $("#from_code").dataset.airports,
        to: $("#to").value, to_code: $("#to_code").value, to_air: $("#to_code").dataset.airports,
        from_city: $("#from_code").dataset.city, to_city: $("#to_code").dataset.city,
        cabin: form.cabin.value, mode: form.mode.value, stops: form.stops.value, airline: form.airline.value,
        out: form.out.value, ret: form.ret.value, month: form.month.value, stay_min: form.stay_min.value,
        stay_max: form.stay_max.value, google: form.google.checked }));
    } catch (e) { /* */ }
  }
  function restore() {
    let s = {};
    try { s = JSON.parse(localStorage.getItem("searchForm") || "{}"); } catch (e) { /* */ }
    const p = new URLSearchParams(location.search);
    const val = (k, d) => p.get(k) ?? s[k] ?? d;
    $("#from").value = p.get("from") ? (p.get("from_name") || p.get("from")) : (s.from || "Warszawa (WAW)");
    $("#from_code").value = p.get("from") || s.from_code || "WAW";
    $("#from_code").dataset.airports = p.get("from") ? (p.get("from_airports") || "") : (s.from_air ?? "WAW,WMI");
    $("#to").value = p.get("to") ? (p.get("to_name") || p.get("to")) : (s.to || "");
    $("#to_code").value = p.get("to") || s.to_code || "";
    $("#to_code").dataset.airports = p.get("to") ? (p.get("to_airports") || "") : (s.to_air || "");
    $("#from_code").dataset.city = p.get("from") ? (p.get("from_city") || "") : (s.from_city || "");
    $("#to_code").dataset.city = p.get("to") ? (p.get("to_city") || "") : (s.to_city || "");
    $("#from").value = $("#from").value.replace(/^Warszawy \(/, "Warszawa (");
    form.cabin.value = val("cabin", "economy");
    form.querySelector(`input[name="mode"][value="${val("mode", p.get("out") ? "dates" : "flex")}"]`).checked = true;
    form.stops.value = val("stops", "0");
    form.airline.value = val("airline", "");
    form.out.value = val("out", "");
    form.ret.value = val("ret", "");
    const next = new Date(); next.setMonth(next.getMonth() + 2);
    form.month.value = val("month", next.toISOString().slice(0, 7));
    form.stay_min.value = val("stay_min", "") || "7";
    form.stay_max.value = val("stay_max", "") || "14";
    form.google.checked = p.has("go") ? true : (s.google ?? true);
    modeSync();
    return p.has("go");
  }

  // --- wyniki ------------------------------------------------------------------------------------
  const out = $("#results");
  let last = null;

  function legLine(f) {
    const t = s => (s || "").slice(11, 16), d = s => (s || "").slice(8, 10) + "." + (s || "").slice(5, 7);
    return `${esc(f.from)} ${t(f.dep)} → ${esc(f.to)} ${t(f.arr)}${d(f.arr) !== d(f.dep) ? ` <span class="muted">(${d(f.arr)})</span>` : ""}` +
      ` <span class="muted">· ${esc(f.airline || "")} ${esc(f.number || "")}${f.overnight ? " · 🌙 nocny" : ""}</span>`;
  }

  function googleCard(f, q, i, isReturn, gurl) {
    // zakup: Google Flights z tymi datami (tam wybierasz ten lot i widzisz, gdzie kupić) albo Skyscanner/Kiwi
    const L = links({ from: isReturn ? q.from : (f.legs[0] || {}).from || q.from,
                      to: isReturn ? q.to : (f.legs[f.legs.length - 1] || {}).to || q.to, depart: q.out, ret: q.ret }, q.cabin);
    const buy = isReturn ? "" : `<div class="links">${btn(gurl || L.google, "Kup - Google Flights ↗", true)}${btn(L.skyscanner, "Skyscanner")}${btn(L.kiwi, "Kiwi")}</div>
      <div class="muted" style="font-size:12px">W Google wybierz ten lot (${esc(f.airlines.join(" + "))}, ${zl(f.price)}) - pokaże, gdzie go kupić.</div>`;
    const warn = [];
    if (f.total >= 24 * 60) warn.push("⚠️ ponad dobę w podróży");
    if (f.layovers.some(l => l.overnight)) warn.push("🌙 nocna przesiadka");
    if (f.layovers.some(l => l.duration >= 8 * 60)) warn.push("⏳ długa przesiadka");
    const lay = f.layovers.length ? f.layovers.map(l => `${esc(l.id)} ${hm(l.duration)}`).join(", ") : "bez przesiadek";
    return `<div class="card gcard">
      <div class="row"><span class="price">${zl(f.price)}</span>${f.best && !isReturn ? '<span class="chip good">⭐ polecany przez Google</span>' : ""}</div>
      <div class="kv">${f.logo ? `<img class="logo" src="${esc(f.logo)}" alt="">` : "✈️ "}<b>${esc(f.airlines.join(" + "))}</b></div>
      <div class="kv">${isReturn ? "🛬 Powrót" : "🛫 Tam"}: ${hm(f.total)} · przesiadki: ${lay}</div>
      <div class="route">${f.legs.map(l => `<div>${legLine(l)}</div>`).join("")}</div>
      ${warn.length ? `<div class="kv warn">${warn.join(" · ")}</div>` : ""}
      ${f.notes.length ? `<div class="kv muted">🧳 ${esc(f.notes.join(" · "))}</div>` : ""}
      ${buy}
      ${!isReturn && f.token ? `<div class="links"><button type="button" class="ret" data-i="${i}">↩️ Pokaż lot powrotny <span class="muted">(1 z limitu)</span></button></div><div class="retbox" id="ret${i}"></div>` : ""}
    </div>`;
  }

  function renderGoogle(g, q, a) {
    if (!g) return "";
    // Google przez API widzi czasem mniej taryf niż w przeglądarce (np. Air China) - wtedy Aviasales bywa dużo tańszy
    const aMin = a && a.exact && a.offers.length ? Math.min(...a.offers.map(o => o.price)) : null;
    const gMin = (g.flights || []).length ? Math.min(...g.flights.map(f => f.price)) : null;
    const hint = aMin && (gMin === null || aMin < gMin * 0.9)
      ? `<div class="warn">Aviasales ma ten termin za ${zl(aMin)}${gMin ? ` - taniej niż tu z Google (${zl(gMin)})` : ""}. Google przez nasze API nie widzi wszystkich taryf: otwórz Google Flights i wybierz zakładkę „Najtaniej” albo kup przez Aviasales niżej.</div>` : "";
    const fb = links({ from: q.from, to: q.to, depart: q.out, ret: q.ret }, q.cabin);
    const open = `<div class="links">${btn(g.url || fb.google, "Otwórz w Google Flights ↗", true)}</div>`;
    if (g.error && !(g.flights || []).length) {
      return `<h2>🔎 Google Flights - na żywo</h2><div class="card"><div class="warn">${esc(g.error)}</div>${open}</div>`;
    }
    if (!g.flights.length) return `<h2>🔎 Google Flights - na żywo</h2><div class="card muted">Google nie znalazł lotów dla tych dat${q.airline ? " i tego przewoźnika" : ""}.${hint}${open}</div>`;
    const lvl = { low: "niska", typical: "typowa", high: "wysoka" }[g.insights.level] || "";
    const typ = g.insights.typical ? ` · typowo ${zl(g.insights.typical[0])}-${zl(g.insights.typical[1])}` : "";
    return `<h2>🔎 Google Flights - na żywo${g.cached ? ' <span class="muted" style="font-size:12px">(z pamięci, ostatnie 6 h)</span>' : ""}</h2>
      ${hint}${g.airline_missing ? `<div class="warn">Google nie ma w te daty lotów ${esc(airlineName(q.airline))} - poniżej najtańsze z innymi liniami.</div>` : ""}
      <div class="muted">${dd(q.out)} - ${dd(q.ret)} (${stay(q.out, q.ret)} dni) · cena za bilet w obie strony${lvl ? ` · <b>Google: cena ${lvl}</b>` : ""}${typ}${g.more ? ` · i ${g.more} droższych` : ""}</div>
      <div class="grid">${g.flights.map((f, i) => googleCard(f, q, i, false, g.url)).join("")}</div>${open}`;
  }

  function renderAvia(a, q) {
    if (!a) return "";
    const head = `<h2>💰 Aviasales - ceny z pamięci <span class="muted" style="font-size:12px">(za darmo, do ~7 dni)</span></h2>`;
    const notes = [a.note, a.error, ...(a.notes || [])].filter(Boolean).map(n => `<div class="muted">ℹ️ ${esc(n)}</div>`).join("");
    if (!a.offers.length) return head + notes + `<div class="card muted">Brak zapamiętanych cen dla tych warunków${q.mode === "flex" ? " - ceny na żywo w kalendarzu Google wyżej" : " - sprawdź na żywo w linkach powyżej/niżej"}.</div>`;
    const now = Date.now();
    return head + notes + `<div class="grid">${a.offers.map((o, i) => {
      const age = o.found_at ? (now - Date.parse(o.found_at)) / 36e5 : null;
      const ageTxt = age == null ? "" : age < 48 ? `sprzed ${Math.max(1, Math.round(age))} h` : `sprzed ${Math.round(age / 24)} dni`;
      const L = links({ ...o, from: o.origin_airport || q.from, to: o.destination_airport || q.to }, q.cabin);
      const who = o.airline ? airlineName(o.airline) + ` (${o.airline})` : o.seller ? `sprzedawca: ${o.seller}` : "";
      const tr = t => t == null ? "" : t === 0 ? "bez przesiadek" : t === 1 ? "1 przesiadka" : `${t} przesiadki`;
      const route = [o.transfers != null ? "tam " + tr(o.transfers) + (o.duration_to ? `, ${hm(o.duration_to)}` : "") : "",
                     o.transfers_back != null ? "powrót " + tr(o.transfers_back) + (o.duration_back ? `, ${hm(o.duration_back)}` : "") : ""].filter(Boolean).join(" · ");
      return `<div class="card${age != null && age > 72 ? " oldc" : ""}">
        <div class="row"><span class="price">${zl(o.price)}</span><span class="muted">${esc(o.origin_airport || q.from)} → ${esc(o.destination_airport || q.to)}</span></div>
        <div class="kv">📅 ${dd(o.depart)} - ${dd(o.ret)} (${stay(o.depart, o.ret)} dni)</div>
        ${who ? `<div class="kv">✈️ ${esc(who)}</div>` : ""}
        ${route ? `<div class="kv muted">${esc(route)}</div>` : ""}
        ${ageTxt ? `<div class="kv ${age > 72 ? "warn" : "muted"}">🕒 cena ${ageTxt}${age > 72 ? " - stara, mogła zniknąć" : ""}</div>` : ""}
        <div class="links">${btn(L.aviasales, "▶ Aviasales", true)}${btn(L.google, "Google")}${btn(L.kiwi, "Kiwi")}${btn(L.skyscanner, "Skyscanner")}
          <button type="button" class="check" data-i="${i}">🔎 Sprawdź w Google <span class="muted">(1)</span></button></div>
      </div>`;
    }).join("")}</div>`;
  }

  // kalendarz cen Google: każdy dzień wylotu w miesiącu (Google liczy go dla pobytu 7 dni)
  function stayFor(q) { return Math.min(Math.max(7, q.stay_min || 7), q.stay_max || 14); }
  function addDays(iso, n) { const d = new Date(iso + "T12:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }

  function renderCalendar(c, q) {
    if (q.mode !== "flex") return "";
    if (!c) return `<div class="links" style="margin-top:10px"><button type="button" class="calbtn">📅 Kalendarz cen Google - każdy dzień miesiąca <span class="muted">(1 z limitu)</span></button></div>`;
    const head = `<h2>📅 Google - ceny na żywo dla każdego dnia wylotu${c.cached ? ' <span class="muted" style="font-size:12px">(z pamięci, ostatnie 6 h)</span>' : ""}</h2>`;
    if (c.error && !(c.days || []).length) return head + `<div class="card"><div class="warn">${esc(c.error)}</div></div>`;
    if (!(c.days || []).length) return head + `<div class="card muted">Google nie ma lotów w tym miesiącu dla tej trasy i klasy.</div>`;
    const min = c.cheapest[0].price, s = stayFor(q);
    const note = s !== c.stay ? ` Kliknięty dzień sprawdzę w Google dla Twojego pobytu: ${s} dni (1 z limitu).` : " Kliknij dzień, żeby zobaczyć loty (1 z limitu).";
    const by = new Map(c.days.map(d => [d.out, d]));
    const [y, m] = q.month.split("-").map(Number);
    const first = new Date(Date.UTC(y, m - 1, 1)), days = new Date(Date.UTC(y, m, 0)).getUTCDate();
    const cells = [];
    for (let i = 0; i < (first.getUTCDay() + 6) % 7; i++) cells.push('<span class="cd e"></span>');
    for (let d = 1; d <= days; d++) {
      const iso = `${q.month}-${String(d).padStart(2, "0")}`, x = by.get(iso);
      if (!x) { cells.push(`<span class="cd e"><i>${d}</i></span>`); continue; }
      const cls = x.price <= min * 1.03 ? " best" : x.low ? " low" : "";
      cells.push(`<button type="button" class="cd${cls}" data-out="${iso}" title="${esc(dd(iso))}: ${esc(zl(x.price))} (pobyt ${c.stay} dni)"><i>${d}</i><b>${(x.price / 1000).toLocaleString("pl-PL", { maximumFractionDigits: 1 })}k</b></button>`);
    }
    const top = c.cheapest.map(d => `${dd(d.out)}-${dd(d.ret).slice(-5)} <b>${zl(d.price)}</b>`).join(" · ");
    return head + `<div class="muted">${c.from ? `${esc(c.from)} → ${esc(c.to)} · ` : ""}Najtaniej ${zl(min)} · ceny w tys. zł za bilet w obie strony, pobyt ${c.stay} dni (tak liczy Google).${note}
      Zielone = najtańsze dni${c.days.some(d => d.low) ? ", jasnozielone = Google: cena niska" : ""}.</div>
      <div class="cal">${["pn", "wt", "śr", "cz", "pt", "sb", "nd"].map(x => `<span class="cw">${x}</span>`).join("")}${cells.join("")}</div>
      <div class="kv" style="margin-top:6px">Najtańsze: ${top}</div>
      ${c.url ? `<div class="links">${btn(c.url, "Kalendarz w Google Flights ↗", true)}</div>` : ""}`;
  }

  function fallbackLinks(q) {
    if (q.mode !== "dates" || !q.out || !q.ret) return "";
    const L = links({ from: q.from, to: q.to, depart: q.out, ret: q.ret }, q.cabin);
    return `<div class="links" style="margin-top:6px"><span class="muted" style="align-self:center">Szukaj też w:</span>
      ${btn(L.google, "Google Flights")}${btn(L.aviasales, "Aviasales")}${btn(L.kiwi, "Kiwi")}${btn(L.skyscanner, "Skyscanner")}</div>`;
  }

  async function run(q) {
    const err = q.from.length !== 3 ? "Wybierz, skąd lecisz (z listy albo wpisz kod lotniska, np. WAW)"
      : q.to.length !== 3 ? "Wybierz, dokąd lecisz (z listy albo wpisz kod, np. TYO)"
      : q.airline === null ? "Nie znam tego przewoźnika - wybierz z listy albo wpisz 2-znakowy kod (np. QR)"
      : q.mode === "dates" && (!q.out || !q.ret || q.ret <= q.out) ? "Podaj daty wylotu i powrotu"
      : q.mode === "flex" && !q.month ? "Wybierz miesiąc"
      : q.mode === "flex" && q.stay_min > q.stay_max ? "Pobyt „od” nie może być dłuższy niż „do”" : "";
    if (err) { out.innerHTML = `<div class="card warn">${esc(err)}</div>`; return; }
    save();
    last = { ...q, airline: q.airline || "" };  // calendar: true = kalendarz Google na życzenie
    if (!API) { out.innerHTML = `<div class="card">Serwer wyszukiwarki nie jest jeszcze podłączony - na razie linki:</div>` + fallbackLinks(q); return; }
    if (!pin()) { askPin("Podaj PIN, żeby szukać"); return; }
    out.innerHTML = `<div class="card muted">⏳ Szukam${q.google || q.calendar ? " (Google odpowiada zwykle w 3-10 s)" : ""}…</div>`;
    try {
      const d = await post("/api/search", last);
      if (d.error) { out.innerHTML = `<div class="card warn">${esc(d.error)}</div>` + fallbackLinks(q); return; }
      if (d.budget) showBudget(d.budget);
      AFF = d.affiliate || "";
      out.innerHTML = renderGoogle(d.google, last, d.aviasales) + fallbackLinks(q) + renderCalendar(d.calendar, last) + renderAvia(d.aviasales, last);
      const pickDay = out => {
        form.querySelector('input[name="mode"][value="dates"]').checked = true;
        form.out.value = out; form.ret.value = addDays(out, stayFor(last)); form.google.checked = true; modeSync();
        run(query());
        window.scrollTo({ top: $("#results").offsetTop - 10, behavior: "smooth" });
      };
      out.querySelectorAll("button.cd").forEach(b => b.addEventListener("click", () => pickDay(b.dataset.out)));
      out.querySelectorAll("button.calbtn").forEach(b => b.addEventListener("click", () => run({ ...q, calendar: true })));
      out.querySelectorAll("button.check").forEach(b => b.addEventListener("click", () => {
        const o = d.aviasales.offers[+b.dataset.i];
        form.querySelector('input[name="mode"][value="dates"]').checked = true;
        form.out.value = o.depart; form.ret.value = o.ret; form.google.checked = true; modeSync();
        run(query());
        window.scrollTo({ top: $("#results").offsetTop - 10, behavior: "smooth" });
      }));
      out.querySelectorAll("button.ret").forEach(b => b.addEventListener("click", async () => {
        const f = d.google.flights[+b.dataset.i], box = $("#ret" + b.dataset.i);
        b.disabled = true; box.innerHTML = '<div class="muted">⏳ Sprawdzam powrót…</div>';
        try {
          const r = await post("/api/return", { ...last, token: f.token });
          if (r.budget) showBudget(r.budget);
          box.innerHTML = r.error ? `<div class="warn">${esc(r.error)}</div>`
            : (r.airline_missing ? `<div class="muted">Powrót tą linią niedostępny - najtańsze inne:</div>` : "") +
              (r.flights || []).slice(0, 3).map((x, i) => googleCard(x, last, i, true)).join("") +
              `<div class="muted" style="font-size:12px">Cena przy powrocie = cały bilet (tam + ten powrót).</div>`;
        } catch (e) { box.innerHTML = `<div class="warn">${esc(e.message)}</div>`; b.disabled = false; }
      }));
    } catch (e) {
      out.innerHTML = `<div class="card warn">${esc(e.message || "Błąd połączenia")}</div>` + fallbackLinks(q);
    }
  }

  form.addEventListener("submit", e => { e.preventDefault(); run(query()); });
  const auto = restore();
  if (!API) $("#apiwarn").style.display = "block";
  else if (!pin()) askPin("Podaj PIN (ten z sekretu SEARCH_PIN) - zapamiętam go na tym urządzeniu.");
  status();
  if (auto) run(query());
})();
