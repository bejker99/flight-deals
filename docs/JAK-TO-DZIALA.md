# Jak to wszystko działa

```
                ┌──────────── co 30 min ────────────┐
 cron-job.org ──►  GitHub Actions: TRACKER          │
                   1. pobiera ceny z Aviasales       │
                   2. ocenia (🔥 / 👀)               │
                   3. ważne potwierdza w Google      │
                   4. wysyła Telegram / SMS          │
                   5. buduje stronę ─────────────────┼──► GitHub Pages ◄── bejkerlata.pl (domena z OVH)
                └────────────────────────────────────┘          │
                                                                 ▼
                                                   telefon: aplikacja „Loty”
                                                   zakładki: Azja · Europa · Z zagranicy · 🔎 Szukaj
                                                                 │ (wyszukiwanie)
                                                                 ▼
                                    Cloudflare: SERWER WYSZUKIWARKI ──► Aviasales (za darmo)
                                    (flight-search.bejker.workers.dev) ──► Google Flights (z limitu)
```

## 1. Tracker
- Uruchamia go **cron-job.org co 30 min** (token GitHub wygasa **9.03.2027**). Harmonogram GitHuba to tylko zapas.
- Każdy przebieg (~5-6 min, GitHub Actions):
  1. Ceny z **Aviasales** (ceny znalezione przez innych w ostatnich dniach, do ~7 dni; zapisujemy, kiedy cenę znaleziono).
  2. Ocena tras wg progów z `config.toml` (historia cen, czas podróży - STEAL tylko do 24 h, bagaż).
  3. **Google Flights (SerpApi)** potwierdza każdy STEAL przed alertem + co 2 dni Tokio (`priority_every_days`). Tracker zużywa maks. 150 z 250 darmowych zapytań/mies. Sprawdzenie okazji = 1 zapytanie; drugie (szczegóły lotu powrotnego) tylko, gdy okazja się potwierdzi i idzie na kanał, więc za ten sam limit sprawdzamy do 2x więcej okazji. Tokio zawsze z powrotem.
  4. **Telegram** (🔥 osobno, 👀 zbiorczo, podsumowanie wieczorem), **SMS** tylko potwierdzony 🔥 do Azji (maks. 3/dzień). Bez powtórek, chyba że wyraźnie taniej.
  5. Buduje stronę i publikuje na GitHub Pages.
- Zasady jakości: cena starsza niż 3 dni może być STEAL tylko po potwierdzeniu w Google; Google ≥ 30% drożej → „STEAL niepotwierdzony”. Google pobierany jak zakładka „Najtaniej” (sort_by=2, deep_search). Google przez API nie widzi części taryf (np. Air China): jeśli w wynikach w ogóle nie ma linii z oferty, Google nie podważa ceny (STEAL zostaje, ale SMS dopiero po potwierdzeniu); przy dużej różnicy cen nie podpisujemy oferty liniami z Google (to inny lot).
- **Bilety łączone** (osobne bilety, przesiadka na własną rękę): w alercie i na karcie 🧩 z wyjaśnieniem ryzyka i najtańszą ofertą na jednym bilecie. **Zmiana lotniska po drodze** (np. MXP→BGY) → najwyżej 👀, nigdy 🔥/SMS (`[combo]` w config.toml).
- **Z zagranicy** (Berlin, Wilno, Praga, Wiedeń): alert i okazja tylko, gdy taniej niż z Polski o co najmniej 400 zł i 12% (`[abroad]` min_saving_pln / min_saving_pct).
- Dane: gałąź `data` (baza SQLite z historią), kod: gałąź `main`.

## 2. Strona i aplikacja
- **bejkerlata.pl** (domena OVH → DNS na GitHub Pages; hosting za darmo). Odświeża się po każdym przebiegu.
- **Aplikacja „Loty”** = ta sama strona zainstalowana na telefonie (PWA); offline pokazuje ostatnią wersję.
- Karta: cena, 🕒 wiek ceny (> 3 dni przygaszona), trasa, bagaż, ceny wg źródeł, przyciski Aviasales / Google / Kiwi / Skyscanner (nowa karta) i **🔄 Sprawdź teraz** (wyszukiwarka z tymi datami).

## 3. Wyszukiwarka (🔎 Szukaj)
- Strona = formularz; **serwer na Cloudflare** trzyma klucze, sprawdza PIN i pyta źródła.
- **Konkretne daty:** Aviasales za darmo (te dni albo ±3 dni) + **Google na żywo** top 5 (1 zapytanie; filtr przewoźnika, ocena „cena niska/typowa/wysoka”). Lot powrotny na kliknięcie (+1).
- **Elastyczne daty:** Aviasales za darmo → 5 najtańszych par dat; przy każdej „Sprawdź w Google” (1).
- Ochrona: licznik limitu (darmowe sprawdzanie), zapas dla trackera (5/dzień do końca miesiąca), pamięć wyników 6 h, PIN z blokadą po 10 błędach, bez Google działają Aviasales i linki.
- **Telegram `/szukaj`**: np. `/szukaj Tokio marzec biznes`, `/szukaj Seul 8.03-22.03`, `/szukaj z Krakowa do Bangkoku luty 10-14 dni QR` (wystarczy też sama wiadomość). Miesiąc → Aviasales za darmo; konkretne daty → także Google (1 z limitu). Odpowiada serwer wyszukiwarki (webhook), tylko w Twoim czacie; w odpowiedzi link do wyszukiwarki z tymi ustawieniami.
- Aviasales i Google się różnią: tańsze oferty pośredników (Aviasales) bywają prawdziwe, ale szybko znikają - sprawdzaj w linku.

## 4. Konta, koszty, daty
| Co | Do czego | Koszt | Pamiętaj |
|---|---|---|---|
| GitHub | kod, tracker, strona, sekrety | 0 zł | - |
| cron-job.org | uruchamianie co 30 min | 0 zł | token wygasa 9.03.2027 |
| OVH | domena bejkerlata.pl | ~72 zł/rok od 12.2027 | auto-odnawianie |
| Cloudflare | serwer wyszukiwarki | 0 zł | token bez wygasania |
| Travelpayouts | ceny Aviasales | 0 zł | - |
| SerpApi | Google Flights | 0 zł (250/mies.) | więcej: 25 $/mies. |
| SMSAPI | SMS | płatne za SMS | - |
| Telegram | powiadomienia | 0 zł | - |

Sekrety (repo → Settings → Secrets → Actions): TRAVELPAYOUTS_TOKEN, SERPAPI_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
SMSAPI_TOKEN, SMS_TO, CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID, SEARCH_PIN.

## 5. Gdy coś nie działa
- „⚠️ Dane nie były odświeżane od X h” → cron-job.org (historia, kod 204) i GitHub → Actions.
- „Zły PIN” → wpisz ponownie (sekret SEARCH_PIN).
- „Limit Google wykorzystany” → do końca miesiąca tylko Aviasales i linki.
- bejkerlata.pl nie działa, a bejker99.github.io/flight-deals tak → DNS w OVH.

## Zarabianie: linki partnerskie i publiczny kanał

- **Link partnerski Aviasales** - `config.toml` → `[affiliate] aviasales` (alerty, dashboard) oraz
  `worker/wrangler.toml` → `AFFILIATE_AVIASALES` (bot /szukaj i strona Szukaj). Szablon z `{url}` w miejscu
  zakodowanego adresu strony Aviasales (format z generatora linków Travelpayouts). Puste = zwykłe linki.
  Kiwi, Skyscanner i Google zostają bez zmian.
- **Publiczny kanał Telegram** - `config.toml` → `[channel] chat = "@nazwa_kanalu"`. Trafiają tam tylko 🔥 STEAL
  z wybranych grup/klas, potwierdzone tak samo jak do SMS-a, w momencie wysłania Twojego alertu. Ten sam bot,
  musi być administratorem kanału z prawem publikowania. Twoje prywatne alerty i SMS-y się nie zmieniają.
- **Co idzie na kanał** - `[channel.levels]`: Azja 🔥 i 👀 (👀 tylko ze świeżą ceną, do 72 h), Europa tylko 🔥.
  Codziennie po `summary_hour` (18:00) zestawienie najtańszych cen z każdej grupy, wysyłane bez dźwięku.
  Workflow „Kanał Telegram” (ręcznie) sprawdza uprawnienia bota i może wysłać oraz przypiąć wpis powitalny.
- **Nieaktualne okazje** (`flightdeals/posts.py`, `[channel] expire`): każdy wpis z okazją jest zapisany (tabela
  `channel_posts`). Po każdym skanie, przez 10 dni: jeśli w aktualnych danych nie ma już nic do 10% drożej niż we
  wpisie (2 skany z rzędu), bot edytuje wpis: przekreślony nagłówek + „❌ Nieaktualne od 10.12, 14:20 - ...”.
  Edycja nie dzwoni. Odkrycia „gdziekolwiek” nie są pilnowane (tych kierunków nie skanujemy), ale liczą się do statystyk.
- **Oznaczenie reklamy** (rekomendacje UOKiK o linkach afiliacyjnych): pod każdym wpisem z linkami na kanale
  „ℹ️ Reklama: linki do biletów są afiliacyjne, cena dla Ciebie ta sama.” (`public.AD_NOTE`), na Threads
  „(link afiliacyjny, reklama)”, na stronie w stopce. Na Instagramie nie ma linków do biletów, więc bez oznaczenia.
- **Godzina sprawdzenia**: potwierdzona okazja ma „✅ sprawdzone w Google Flights o 14:20: X zł”.
- **Liczby na stronie** (`kapitan.trust_line`): „W ostatniej dobie przejrzałem N cen lotów do K kierunków” (suma ofert
  ze skanów z 24 h) oraz, od 15 okazji na kanale (`[site] trust_min_posts`), „od X: N okazji na kanale, średnio Y%
  taniej niż zwykle”.
- **Nowe kierunki** (sonda cen 09.12.2026 - `python -m flightdeals price-probe`): Europa poszerzona o Portugalię,
  Grecję, Cypr, Maltę, Gruzję i Maroko; grupa **Daleko** (Bali, Sri Lanka, Malediwy, Dubaj, Nowy Jork, Cancún) -
  tylko z WAW i KRK (`origins` w grupie), zakładka `daleko.html`.
- **Odkrycia „gdziekolwiek z Polski”** (`[discover]`, `flightdeals/discover.py`): co skan jedno zapytanie na polskie
  lotnisko bez celu. Okazja = świeża cena (do 48 h) poniżej limitu dla odległości (`bands`) albo - przy ≥ 14 dniach
  historii - o 40% taniej niż zwykle; kierunki zawsze tanie są pomijane. Na kanał najwyżej 6 dziennie, po 1 na raz,
  8:00-22:00. Podgląd na sucho: tryb `discover-probe` w workflow trackera.
- **Dodatki pod okazją** (`[extras]`, `flightdeals/extras.py`): na kanale linia „🧳 Na miejscu: 📶 internet (eSIM)
  · 🎟️ atrakcje i wycieczki”, na Threads osobne linie, jeśli mieszczą się w limicie znaków. eSIM (Yesim, 18%,
  cookie 90 dni) tylko do krajów spoza roamingu UE; strony krajów z yesim.app/llms.txt, inne kraje → yesim.app/pl/.
  Klook (2-5%) tylko dla Azji i grupy Daleko. Linki partnerskie robi API Travelpayouts raz na adres i SubID
  (baza: `partner:<sub>:<adres>`); gdy API odmówi, powód jest w `partner_err:...`, próba znowu następnego dnia,
  a post wychodzi bez dodatku. Raz dziennie przebieg przygotowuje linki dla wszystkich kierunków z configu.

## 📸 Instagram (Kapitan Okazja)

Każda okazja, która trafia na kanał Telegram, dostaje też kartę na Instagram (format 4:5, 1080×1350).

1. **Kolejka:** po wysłaniu na kanał okazja trafia do tabeli `social`. Na Instagram nie idą 👀 z biletami łączonymi.
2. **Karta:** krok „Karty na Instagram” w workflow rysuje ją w przeglądarce (Chromium, czcionki Inter i Noto Color Emoji). Przeglądarka instaluje się tylko wtedy, gdy w kolejce coś czeka.
3. **Strona:** karta trafia na bejkerlata.pl/ig/. Tam jest też podgląd wszystkich kart z opisami i stanem (czeka, opublikowana, przeterminowana).
4. **Publikacja:** w następnym przebiegu (~30 min) karta idzie na Instagram przez Graph API (`graph.facebook.com`, token systemowy Meta, który nie wygasa). Kolejność: 🔥, potem 🎯, potem 👀. Najwyżej 1 post na przebieg i 5 dziennie, tylko 8:00-23:00. Karty starsze niż 12 h nie są publikowane.

Ustawienia: `[instagram]` w config.toml. `publish = false` oznacza tylko podgląd, bez publikacji.
Token: sekret `INSTAGRAM_TOKEN`. Sprawdzenie bez publikowania: Actions → Tracker lotów → Run workflow → `ig-check`.

## 🎬 Reels (codziennie)

- `[reels]` w `config.toml`, kod: `flightdeals/reels.py` (wybór i publikacja), `flightdeals/reel.py` (wideo).
- Od 18:00 przebieg wybiera okazję dnia z aktualną ceną: 🔥 przed 🎯 i 👀, potem największy rabat; bez
  powtórki miasta z 3 dni. Gdy dziś nic nie wpadło - najlepsza wciąż aktualna cena z 3 dni.
- Wideo 1080×1920, 10 s: miasto widać od 1. klatki, cena wpada po pół sekundy, na końcu plansza z linkiem
  do kanału i prośbą o wysłanie znajomemu (udostępnienia najmocniej zwiększają zasięg). Podkład i efekty są
  generowane w kodzie (zero praw autorskich). Okładka: klatka z 5,7 s.
- Rysuje je krok „Karty na Instagram” (doinstalowuje ffmpeg tylko wtedy), plik trafia na bejkerlata.pl/ig/,
  kolejny przebieg publikuje: Instagram Reels (kontener przetwarza się chwilę - sprawdzany w kolejnych
  przebiegach), Threads jako wideo (gdy tej okazji nie było tam dziś jako karty) i MP4 na Twój prywatny
  Telegram z gotowym opisem do TikToka. Podgląd: bejkerlata.pl/ig/.
- Hashtagi: najwyżej 5 (limit Instagrama od grudnia 2025), także w opisach kart.
- Karty, slajdy, plansza końcowa reelsa i opisy (Instagram, TikTok) kierują najpierw na stronę
  (kapitanokazja.pl, `[site] public_url`), bo nie każdy ma Telegrama; kanał jest linijkę niżej jako alerty.
- **Daleki lot co najmniej co 3. dzień:** jeśli przez 2 dni reels pokazywał Europę, trzeciego dnia wieczorem
  idzie daleki lot (Azja, Daleko albo odkrycie z szeroko znanych miejsc, np. Los Angeles, Zanzibar, Mauritius;
  mniej znane, jak Wyspy Zielonego Przylądka, się nie liczą i w ogóle nie idą do reelsów, tylko na kanał). Najpierw z okazji z kanału; gdy tam nic
  nie ma, aktualna cena z bazy: 🔥/👀 według progów, a gdy takiej nie ma, najwyżej 20% powyżej progu 👀 i podróż
  do 24 h w jedną stronę. Taki lot nie był na kanale, więc w opisie jest strona kierunku z ceną
  (kapitanokazja.pl/loty/...). `far_every_days`, `far_near` w `[reels]`.
  Kierunki „marzeń” (`far_dream`: Tokio, Osaka, Bangkok, Bali, Malediwy, Nowy Jork, Cancún, Phuket, Seul) przy podobnej
  cenie mają pierwszeństwo, ale tylko w tych samych granicach ceny.
- **Drugi film na TikToka (południe):** między 10:00 a 13:00 powstaje drugi film z inną okazją niż wieczorna,
  na zmianę daleki lot i Europa. Najpierw mocna okazja z kanału z ostatniej doby (🔥, 🎯 albo co najmniej 25%
  taniej niż zwykle), a gdy jej nie ma: aktualne ceny (w Europie tylko 🔥 według progów, daleki lot w tych samych
  granicach co wieczorem; w opisie strona kierunku). `[reels.noon] from_prices = false` wyłącza ceny. Przychodzi
  tylko na Twój prywatny Telegram z opisem i podpowiedzią „wrzuć 12:00-13:00”. Instagram i Threads dalej
  dostają jeden reels wieczorem. `[reels.noon]` w `config.toml`.

- **Tło wideo:** z sekretem `PIXABAY_API_KEY` (albo `PEXELS_API_KEY`) reels ma pod spodem nagranie z miasta
  z Pixabay/Pexels (darmowa licencja, także komercyjna, bez wymogu podpisu; `flightdeals/stock.py`). Poziome
  nagrania są przycinane do pionu. Najpierw samo miejsce, potem ujęcia z lotu ptaka,
  bez powtórek tego samego nagrania. Bez klucza albo gdy nic nie pasuje, zostaje kolorowe tło.

## 🎠 Karuzele (wtorek, czwartek, sobota)

- `[carousel]` w `config.toml`, kod: `flightdeals/carousel.py`. Najwyżej jedna dziennie, na Instagramie i Threads.
- Wtorek: „Gdzie polecisz za mniej niż X zł?” (Europa; X to okrągły próg tuż nad najdroższą pozycją, np. 200 zł).
  Czwartek: „5 najtańszych dalekich lotów z Polski” (Azja, Dubaj, Ameryka, egzotyka). Sobota: „Top 5 lotów z ...”
  (co tydzień inne lotnisko: Warszawa, Kraków, Katowice, Gdańsk, Wrocław, Poznań).
- Tylko świeże ceny (do 72 h), bez biletów łączonych, najwyżej 2 kierunki z jednego kraju. Mniej niż 4 pozycje
  = tego dnia karuzeli nie ma.
- Slajdy 1080×1350: okładka z listą i cenami → karta każdego kierunku (jak zwykłe karty, z plakietką „🏆 #1 z 5”)
  → slajd „Lecicie razem?” z prośbą o wysłanie znajomemu, linkiem do kanału i bota.
- Od 15:00 zestawienie trafia do kolejki, slajdy rysuje krok „Karty na Instagram”, a przebieg między 18:00 a 22:00
  publikuje (gdy slajdy są już na bejkerlata.pl/ig/). Podgląd: bejkerlata.pl/ig/ (sekcja 🎠 Karuzele).
- Gdy slajdy są gotowe (zwykle ok. 15:30), od razu przychodzą na Twój prywatny Telegram jako album z gotowym
  opisem: na TikToku wrzucasz je w trybie zdjęć (Dodaj → Zdjęcia, po kolei). `[carousel] tiktok = false` wyłącza.

## 📊 Raport tygodniowy

- W poniedziałek od 9:00 na Twój prywatny Telegram: okazje, posty, reelsy i sprzedaż z API statystyk
  Travelpayouts (prowizja wg programu i SubID). Pola API sprawdzane raz i zapisane w bazie
  (`tp_stats_fields`); gdy API odmówi, powód jest w `tp_stats_err`, a raport idzie bez sprzedaży.
  Wynik sprzedaży zostaje też w bazie (`report_sales:RRRR-TT`).
- 👥 Liczba obserwujących kanał: zapisywana raz dziennie (`members:RRRR-MM-DD`, Telegram getChatMemberCount),
  w raporcie stan i zmiana tydzień do tygodnia. Kliknięć w linki API Travelpayouts nie podaje, są tylko w panelu.
- Na każdej zakładce strony jest przycisk „Dołącz” do kanału na Telegramie.

## 🧵 Threads

Te same karty co na Instagram, ale z krótszym tekstem (limit 500 znaków) i klikalnym linkiem do biletów oznaczonym „(link partnerski)”, SubID `threads`. Najpierw próbujemy krótkiego linku z API Travelpayouts. Jeśli się nie uda, idzie link partnerski do wyszukiwania Aviasales na te same daty.

- **Token:** zdobywany raz w trybie `threads-auth` (pole `code` = kod z paska adresu po autoryzacji). Przebieg odnawia go co tydzień. W bazie jest zaszyfrowany kluczem z sekretu `THREADS_APP_SECRET`, bo gałąź data jest publiczna.
- **Ostrzeżenie:** gdy do wygaśnięcia tokenu zostanie mniej niż 10 dni, przyjdzie ostrzeżenie na prywatny Telegram.
- **Ręcznie:** `threads-publish` publikuje gotową kartę od razu.
- **Ustawienia:** `[threads]` w config.toml (5 postów dziennie, 8:00-23:00, karty do 12 h).

## 🌐 Dwie strony: prywatna i publiczna

- **bejkerlata.pl** to Twój widok analityczny (`flightdeals/dashboard.py`): priorytet, tabele „jak daleko do okazji”
  i wysłanych alertów, progi, strona „z zagranicy”, wyszukiwarka z PIN-em. Ma `noindex`, więc nie trafia do Google.
- **kapitanokazja.pl** to strona dla obserwujących (`flightdeals/kapitan.py`): nowe kafelki, przycisk kanału, bez
  Twoich prywatnych rzeczy. Generuje się do `data/kapitan/`, a podgląd jest pod bejkerlata.pl/kapitan/.
- Linki partnerskie z publicznej strony mają SubID `www`, więc w raporcie tygodniowym widać je osobno.
- Podpięcie domeny: puste repo `bejker99/kapitanokazja` z GitHub Pages (gałąź `main`), sekret
  `KAPITAN_PAGES_TOKEN` (token z zapisem tylko do tego repo) i `public_url` w `[site]` w config.toml.
  Od tej chwili posty na kanale linkują do kapitanokazja.pl.

## 🔍 Strony kierunków i lotnisk (Google)

- **Co to jest:** `flightdeals/seo.py`, wywoływane z `kapitan.write_all`. Do `data/kapitan/loty/` trafia strona
  każdego kierunku (np. `loty/bangkok.html`), każdego polskiego lotniska (np. `loty/z-krakowa.html`) i spis
  `loty/` z linkami do wszystkich. Na zakładkach jest przycisk „✈️ Wszystkie kierunki”, link w stopce i link
  z każdego kafelka (w szczegółach), więc Google do nich trafi.
- **Strona kierunku:** najtańszy bilet teraz i typowa cena, tabela z najtańszą ofertą z każdego lotniska
  (z linkiem partnerskim, SubID `www`), wykres najniższej ceny dnia, najniższa cena w historii, najtańsze miesiące
  wylotu, klasa biznes (gdy grupa ją ma i są dane), krótkie pytania i odpowiedzi z danych (z FAQPage dla Google),
  podobne kierunki i data aktualizacji.
- **Strona lotniska:** najtańsza oferta z tego lotniska do każdego kierunku (Europa, Azja, Daleko), od najtańszej,
  z oznaczeniem 🔥 / 👀 (te same oceny co na kanale) albo „taniej niż zwykle o N%”, i porównanie z Warszawą.
- **Bez pustych stron:** strona kierunku idzie do Google (mapa strony, bez `noindex`) dopiero, gdy ma aktualną
  ofertę i co najmniej tydzień historii albo ceny w 3 miesiącach wylotu; strona lotniska, gdy ma ceny do co
  najmniej 5 kierunków (`MIN_HISTORY_DAYS`, `MIN_MONTHS`, `MIN_ORIGIN_ROWS` w `seo.py`). Reszta ma `noindex`.
  Bez `public_url` w `[site]` (podgląd) wszystkie mają `noindex`.
- **Adresy:** z polskiej nazwy kierunku bez ogonków (`seo.slug`). Odmiana: `DEST_GEN` (dopełniacz: „do Aten”)
  i `DEST_NA` (wyspy: „na Majorkę”). Nowy kierunek w configu = dopisz go do `DEST_GEN` (pilnuje tego test).
- **Błąd w tych stronach nie psuje zakładek:** zakładki powstają dalej, tylko bez linków do `loty/`.
  Workflow kopiuje `loty/` na kapitanokazja.pl i do podglądu (bejkerlata.pl/kapitan/loty/).

## 🎯 Bot Kapitana: alerty z Twojego lotniska

- **Co robi:** każdy w bocie wybiera lotniska (Warszawa, Kraków, Katowice, Gdańsk, Wrocław, Poznań), kierunki
  (Europa / Azja / Daleko) i budżet (do 300 / 500 / 1000 / 2000 / 3000 zł albo bez limitu). Po każdym skanie
  dostaje tylko okazje (🔥/👀, te same progi co kanał, cena do 72 h) z tych lotnisk i w tym budżecie.
- **Gdzie co jest:** rozmowa z botem = serwer na Cloudflare (`worker/src/kapitan.js`, webhook `/kapitan`).
  Przyciski są bezstanowe (wybór jest zapisany w samych przyciskach), zapis do KV tylko raz, po wyborze budżetu:
  klucz `sub:<numer czatu>`, ustawienia w metadanych. Dopasowanie i wysyłka = tracker (`flightdeals/personal.py`),
  po każdym skanie: pobiera subskrypcje (`/api/subs`, PIN) i wysyła przez bota.
- **Bez spamu:** 8:00-22:00, najwyżej 3 wiadomości dziennie i 3 okazje w wiadomości, ta sama trasa znowu po 14 dniach
  albo gdy co najmniej 10% taniej (`[personal]` w config.toml). Kto zablokował bota, tego subskrypcja znika.
- **Dane osobowe:** tylko numer czatu i ustawienia. `/stop` usuwa wszystko. `/moje` pokazuje ustawienia.
- **Uruchomienie:** bot z BotFathera → sekret `KAPITAN_BOT_TOKEN` w GitHubie → ręcznie workflow „Wyszukiwarka
  (serwer)” (podłącza webhook, komendy i opis bota) → nazwa bota w `[personal] bot` (przycisk na stronie).
- Linki do biletów mają SubID `osobisty` (w raporcie tygodniowym: „bot Kapitana (osobiste alerty)”).

## ⚡ Błąd cenowy, dźwięk na kanale, ankieta, dodatki

- **⚡ BŁĄD CENOWY?** (`[error_fare]`, `deals.is_error_fare`): STEAL co najmniej 50% taniej niż zwykle (z historii)
  i taniej o co najmniej 800 zł. Bez historii cen nigdy (nie wiemy, co jest „zwykle”). Taka okazja idzie pierwsza
  (dostaje limit Google), na kanale zawsze z dźwiękiem, z instrukcją: kup od razu, hotel dopiero po potwierdzeniu
  biletu. Oznaczenie też na karcie IG, w reelsie, na Threads, w Twoim alercie i SMS-ie („BLAD CENOWY?”).
- **Dźwięk na kanale** (`[channel] loud_per_day`, `loud_hours`): najwyżej 2 wpisy dziennie z dźwiękiem (🔥),
  8:00-22:00; 👀, odkrycia, zestawienie i ankieta zawsze cicho. Przy częstych powiadomieniach ludzie wyciszają kanał.
- **📤 Wyślij znajomemu**: pod każdym wpisem z okazją przycisk, który otwiera wybór czatu z linkiem do wpisu.
- **Ankieta** (`[channel.poll]`): w niedzielę po 12:00 „Dokąd najchętniej polecisz (pora roku)?”, wielokrotny wybór.
  Tydzień później bot ją zamyka, a wyniki dostajesz prywatnie.
- **🔁 Nadal aktualne** (`[channel.still]`, `posts.still_valid`): gdy przez 24 h na kanał nie weszła żadna nowa okazja
  ani odkrycie, raz dziennie między 12 a 15 idzie jeden cichy wpis z 3-5 najlepszymi cenami, które wciąż są
  w systemie (🔥/👀 według progów, świeże, bez biletów łączonych, max 1 kierunek z kraju, max 2 dalekie),
  od najtańszej, z linkiem do zakupu przy każdej. Sam ten wpis nie liczy się jako „nowa okazja”, więc przy dłuższej
  ciszy pójdzie też następnego dnia. Mniej niż 3 ceny = nic nie wysyłamy.
- **Dodatki:** 🚗 auto na miejscu (DiscoverCars) przy wyspach i regionach, gdzie bez auta trudno (`extras.CAR_DEST`);
  ✈️ AirHelp (odszkodowanie 250-600 € za opóźniony lub odwołany lot) na stronie i w poniedziałkowym zestawieniu.
  Działają, gdy programy DiscoverCars i AirHelp są dołączone w Travelpayouts (inaczej po prostu ich nie ma).
