# Plan i ustalenia (stan na 9.12.2026)

## Infrastruktura — jak to działa teraz
- **Strona:** https://bejkerlata.pl/ (GitHub Pages; domena kupiona w OVH, odnowienie 12.2027 ok. 72,56 zł brutto — sprawdzić auto-odnawianie).
  DNS w OVH: 4× A `@` → 185.199.108–111.153, CNAME `www` → `bejker99.github.io.`. Stary adres bejker99.github.io/flight-deals przekierowuje.
  Do zrobienia przez właściciela: zaznaczyć **Enforce HTTPS** w Settings → Pages, gdy certyfikat będzie gotowy.
- **Aplikacja na telefon (PWA):** pliki w `web/` (ikony, manifest, sw.js) kopiowane na stronę przy deployu. Instalować z adresu bejkerlata.pl.
- **Uruchamianie co 30 min:** cron-job.org → POST na GitHub API `workflow_dispatch` (mode=run). Harmonogram GitHuba (`17,47 * * * *`) zostaje jako zapas — sam odpala bardzo nieregularnie.
  Token GitHub (fine-grained, tylko Actions: read/write na flight-deals) **wygasa 2027-03-09** → przed tą datą wygenerować nowy i podmienić w cron-job.org (nagłówek `Authorization: Bearer ...`).

## Wyszukiwarka — DECYZJA: wariant C, darmowy limit SerpApi
Źródła cen (innych realnych nie ma: Amadeus Self-Service zamknięty 07.2026, Kiwi Tequila tylko na zaproszenie):
- **Aviasales/Travelpayouts** — darmowe, dowolne daty/kierunki, często najtańsze oferty pośredników; ceny z pamięci (do ~7 dni, `found_at` przy każdej), w biznesie mało danych i bez linii.
- **Google Flights przez SerpApi** — na żywo, prawdziwe linie, filtr przewoźnika, `price_insights` (typowy zakres ceny); kosztuje limit.
- Oba źródła się uzupełniają (przykład: Tokio biznes Aviasales 7 580 zł przez pośrednika vs Google 15 289 zł).

Architektura: **Cloudflare Worker** (darmowy) trzyma klucze (Travelpayouts, SerpApi) i odpowiada stronie; deploy z GitHub Actions.
Strona: zakładka **🔎 Szukaj** w PWA.

Formularz: skąd (domyślnie WAW), dokąd (podpowiedzi po polsku), klasa, daty konkretne / elastyczne (miesiąc + długość pobytu), przewoźnik (opcjonalnie), przesiadki.
- **Konkretne daty:** Google top 5 (1 zapytanie, filtr przewoźnika), obok najtańsza cena z Aviasales (darmowo, z wiekiem ceny). Szczegóły powrotu na kliknięcie (+1 zapytanie).
- **Elastyczne daty:** Aviasales → 5 najtańszych par dat (darmowo), przy każdej „Sprawdź w Google” (1 zapytanie).
  Do sprawdzenia przy budowie: tryb kalendarza Google Flights w SerpApi (wiele dat w 1 zapytaniu, czy działa dla biznesu).
- Wyniki: cena, linie, godziny, przesiadki, czas podróży, ostrzeżenia (ponad dobę, nocna przesiadka), ocena Google („typowo X–Y zł”),
  przyciski: Google Flights (to samo wyszukiwanie), Aviasales, Kiwi, Skyscanner.

Zabezpieczenia: cache wyników kilka godzin; licznik „zostało X zapytań” (darmowe SerpApi Account API);
rezerwa dla trackera (tracker max 150/mies., wyszukiwarka ~100/mies.); PIN (sekret `SEARCH_PIN`, wpisywany raz na telefonie);
bez Google (limit/awaria) → wyniki z Aviasales + linki.

Kolejność:
1. ✅ (9.12) Wiek ceny przy każdej ofercie (found_at z Aviasales; ceny mają do ~7 dni, nie 48 h).
   Cena > 72 h przygaszona; stary STEAL bez potwierdzenia w Google → 👀 i bez SMS.
2. ✅ (9.12) Worker (`worker/`) + strona `szukaj.html` (`web/szukaj.js`, generowana w dashboard.render_search):
   Aviasales (daty konkretne ±3 dni / elastyczne), Google top 5 + powrót na kliknięcie, PIN z blokadą, cache KV,
   limit z SerpApi Account API, zapas trackera 5/dzień. Tracker: max_calls_per_month = 150.
3. ✅ Warstwa Google — działa na żywo (9.12: Tokio biznes Qatar 19 280 zł, Google „niska”, typowo 23–41 tys.).
   Serwer: https://flight-search.bejker.workers.dev. Kalendarz Google — jeszcze nie.
4. ✅ „🔄 Sprawdź teraz” na kartach (link do wyszukiwarki z datami, pojawia się po ustawieniu `[search] api_url`).
   Wdrożenie: .github/workflows/search.yml (automatycznie po zmianie w worker/; ręcznie z opcją google_test).
5. ✅ `/szukaj` w Telegramie przez ten sam Worker (9.12; webhook ustawiany przy wdrożeniu, czat z bazy trackera).

✅ Zrobione przez właściciela (9.12): konto Cloudflare (subdomena bejker) + sekrety w GitHubie:
`CLOUDFLARE_API_TOKEN` (szablon „Edit Cloudflare Workers”), `CLOUDFLARE_ACCOUNT_ID`, `SEARCH_PIN`. `SERPAPI_KEY` już jest.
Większy limit w razie potrzeby: SerpApi Starter 25 $/mies. (1000 zapytań) — zmiana jednej liczby w konfiguracji.

## Otwarte propozycje (czekają na decyzję)
- ✅ (9.12) Z zagranicy tylko przy oszczędności ≥ 400 zł i ≥ 12% vs Polska.
- ✅ (9.12) Bilety łączone: 🧩 wyjaśnienie + oferta na jednym bilecie; zmiana lotniska po drodze wyklucza STEAL.
- Zwijanie długich kart na telefonie.
