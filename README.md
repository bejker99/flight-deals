# flight-deals ✈️

Prywatny tracker okazji lotniczych z Polski do Azji (Chiny, Tajlandia, Korea, Japonia, Wietnam) oraz do Hiszpanii i Włoch.

📈 **Dashboard:** https://bejkerlata.pl/ · 🔎 **Wyszukiwarka:** https://bejkerlata.pl/szukaj.html — na telefonie: menu przeglądarki → „Dodaj do ekranu głównego” (działa jak aplikacja „Loty”)
🤖 **Powiadomienia:** bot na Telegramie (+ opcjonalnie SMS)

## Jak to działa

| Co | Jak często | Skąd |
|---|---|---|
| Ceny lotów w obie strony (ekonomiczna + biznes do Azji) | co pół godziny | Travelpayouts / Aviasales: ceny znalezione przez ich użytkowników w ostatnich dniach (do ~7 dni; wiek widać przy cenie) |
| Okazje z serwisów (Fly4free, Travel Dealz – biznes) | co pół godziny | RSS |
| Potwierdzenie okazji: aktualna cena, przesiadki, linie | przy każdej okazji + codziennie Tokio | Google Flights przez SerpApi |
| Podsumowanie dnia | codziennie po 20:00 | Telegram |
| Dashboard | po każdym uruchomieniu | GitHub Pages |

Dashboard ma trzy zakładki: **🌏 Azja**, **☀️ Europa**, **🌍 Z zagranicy**. Na każdej: **🎯 Jak daleko do okazji** (ranking wszystkich kierunków wg odległości od progu), karty z kalendarzem **📆 najtańszych miesięcy wylotu**, wykres cen dzień po dniu. Gdy dane mają ponad 3 h, na górze pojawia się ostrzeżenie.

**Lotniska:**
- WAW (Chopin + Modlin) jako główne,
- KRK, KTW, GDN, WRO, POZ — oferta dostaje dopisek „📍 wylot z …”, nic nie doliczamy.

- **Z zagranicy** (osobna zakładka 🌍 na dashboardzie, osobne alerty): Berlin, Wilno, Praga, Wiedeń — tylko Azja. Alert przychodzi tylko wtedy, gdy bilet jest poniżej progu **i tańszy niż najtańszy z Polski**. Dojazd na lotnisko jest po Twojej stronie.

**Bagaż:** do Azji oferty bez walizki rejestrowanej są oznaczone „🧳 bez walizki” (z typową dopłatą i najtańszą ofertą z walizką w cenie). Do Europy latasz z plecakiem, więc tego nie oznaczamy.

**Pobyt:** 5–14 dni, wylot za 3–300 dni.

### Ocena okazji
Z progami porównujemy **sam bilet w obie strony** — nic nie doliczamy. Brak walizki i wylot z innego miasta to tylko dopiski przy ofercie, decyzja jest Twoja. Cenę porównujemy z:
- **progami kwotowymi** w `config.toml`:
  - Japonia eko: Tokio 🔥 ≤ 2500 / 👀 ≤ 2800, Osaka ≤ 2500 / ≤ 3000,
  - Korea, Chiny, Hongkong eko: ≤ 2000 / ≤ 2400,
  - Tajlandia, Wietnam eko: ≤ 2200 / ≤ 2600,
  - Azja biznes: ≤ 5500 / ≤ 7000,
  - Włochy: ≤ 100 / ≤ 125,
  - Hiszpania: ≤ 140 / ≤ 175,
  - Kanary: ≤ 300 / ≤ 380,
- **historią**: 🔥 co najmniej 35% albo 👀 co najmniej 20% taniej niż typowo (mediana dziennych minimów z 60 dni). Działa po tygodniu zbierania danych.

Dodatkowo:
- **🔥 STEAL tylko do 24 h podróży** w każdą stronę (z przesiadkami). Dłuższa podróż dostaje najwyżej 👀. Jeśli trochę droższa oferta z krótszą podróżą też łapie się na STEAL, to ona jest w alercie, a tańsza i dłuższa trafia do „innych terminów”.
- **Bezpiecznik „zwykła cena”**: po 14 dniach zbierania danych cena poniżej progu jest okazją tylko wtedy, gdy jest też co najmniej 10% niższa niż typowa na tej trasie.

Ta sama okazja nie wraca, chyba że stanieje o 5% albo minie tydzień. Kierunki z `priority` (Tokio) są zawsze na górze.

### Bagaż
To typowe zasady najtańszej taryfy danej linii (`flightdeals/airlines.py`), nie dane konkretnej rezerwacji:
- **w cenie**: linie z bagażem 23 kg w ekonomicznej na długich trasach (Air China, Qatar, Emirates, LOT, Turkish…),
- **tania linia**: tylko mały bagaż pod siedzenie → dopisek „bez walizki” z typową dopłatą `bag_cost` (500 zł w obie strony),
- **taryfa Light/Basic** (Lufthansa, Finnair, SAS, KLM…): zwykle bez walizki → ten sam dopisek.
- **Europa**: lecisz z plecakiem (`carry_on_only`), więc bez dopisków.

### Ograniczenia źródła cen
- Podaje linię tylko **pierwszego odcinka**. Ryanair/Wizz w locie do Azji oznacza bilety łączone (dashboard ostrzega).
- W klasie biznes podaje tylko sprzedawcę (agencję), a nie linię.
- Całą trasę (lotniska po drodze, godziny, łączny czas z czekaniem) odczytujemy z linku Aviasales. W klasie biznes link nie przychodzi, więc tam nie znamy czasu podróży i limity 24 h / 36 h nie działają.

### Powiadomienia
- **Telegram**:
  - 🔥 każdy STEAL osobno,
  - 👀 „warte uwagi” zbiorczo — osobna wiadomość dla Azji i dla Europy (Azja pierwsza),
  - 📰 wpisy z RSS,
  - 📊 podsumowanie dnia,
  - ⚠️ awarie źródeł.

  Pierwsza linia (widać ją na ekranie blokady) ma cenę, skąd, daty i najważniejsze haczyki: „⚠️ bez walizki, bilety łączone, 32 h w podróży”. Dalej: trasa, bagaż, tańsza opcja z walizką / z Warszawy, powód oceny, wynik z Google Flights i linki (Aviasales, Google Flights, Kiwi, Skyscanner).
  Spadek oceny (np. STEAL zniknął, została tańsza, ale długa 👀) nie daje nowego alertu.
- **Ceny według źródeł** (w alercie i na karcie): 💰 Aviasales (cena ze źródła + sprzedawca; w biznesie link otwiera wyszukiwanie tych dat w klasie biznes), 🔎 Google Flights na żywo (gdy sprawdzone). Gdy Google jest droższy o ≥ 30%, pojawia się ⚠️, a STEAL spada do 👀 „niepotwierdzony” (bez SMS-a). Cen z Kiwi i Skyscannera nie pobieramy — te przyciski tylko wyszukują te daty.
- **Strona**: ⭐ Tokio → 🔥 okazje teraz → 📊 jak daleko do okazji (5 kierunków, reszta po kliknięciu) → pozostałe kierunki. Przycisk 🌙/☀️ zmienia motyw.
- **SMS**: tylko STEAL (potwierdzony w Google, jeśli SerpApi jest skonfigurowane) i błędy taryfowe, maks. 3 dziennie.

## Konfiguracja

Sekrety: repo → **Settings → Secrets and variables → Actions**:

| Nazwa | Skąd | Do czego |
|---|---|---|
| `TRAVELPAYOUTS_TOKEN` | travelpayouts.com → Profile → API token | ceny (wymagane) |
| `TELEGRAM_BOT_TOKEN` | @BotFather | powiadomienia (wymagane) |
| `SERPAPI_KEY` | serpapi.com → darmowe konto → Your Private API Key | potwierdzanie w Google Flights (250 zapytań/mies. za darmo) |
| `SMSAPI_TOKEN`, `SMS_TO` | smsapi.pl → token OAuth; numer `48…` | SMS |

Wszystko inne (kierunki, progi, bagaż, priorytety, limity) jest w **`config.toml`**.

Ręczne uruchomienie: **Actions → Tracker lotów → Run workflow**:
- `test`: wiadomość testowa,
- `scan`: skan cen teraz,
- `run`: zwykłe uruchomienie.

Historia cen jest na gałęzi `data` (`flightdeals.db`, `STATUS.md`).

## Lokalnie
```bash
pip install -r requirements.txt pytest
python -m pytest
TRAVELPAYOUTS_TOKEN=... TELEGRAM_BOT_TOKEN=... python -m flightdeals scan
```
