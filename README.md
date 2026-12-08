# flight-deals ✈️

Prywatny tracker okazji lotniczych. Co godzinę (GitHub Actions, za darmo):

- **RSS**: sprawdza Fly4free, Secret Flying i Travel Dealz, filtruje po Twoich kierunkach i wyłapuje błędne taryfy oraz klasę biznes.
- **Skan cen** (co ~3 h): Travelpayouts/Aviasales, kalendarze cen z WAW i innych polskich lotnisk do Azji, Hiszpanii i Włoch, pobyt 5–14 dni, klasa ekonomiczna + biznes (Azja).
- **Ocena**: porównuje z progami z `config.toml` i z historią („typowa najniższa cena” = mediana dziennych minimów z 60 dni).
- **Powiadomienia**:
  - 🔥 STEAL: Telegram + SMS,
  - 👀 Warte uwagi: Telegram,
  - 📊 podsumowanie dnia na Telegramie po 20:00.
- **Status**: plik `STATUS.md` na gałęzi `data` (najtańsze ceny dnia, ostatnie okazje).

## Konfiguracja (jednorazowo, wszystko da się z telefonu)

### 1. Travelpayouts (ceny)
1. Załóż konto na travelpayouts.com.
2. Dołącz do programu **Aviasales**.
3. W panelu: Profile → **API token**. Skopiuj go.

### 2. Bot na Telegramie (powiadomienia)
1. Na Telegramie napisz do **@BotFather** → `/newbot` → podaj dowolną nazwę. Dostaniesz **token**.
2. Otwórz swojego nowego bota i napisz mu `/start`. Dzięki temu bot wie, do kogo pisać.

### 3. Sekrety w GitHubie
Repo → **Settings → Secrets and variables → Actions → New repository secret**:

| Nazwa | Wartość | Wymagane |
|---|---|---|
| `TRAVELPAYOUTS_TOKEN` | token z Travelpayouts | tak |
| `TELEGRAM_BOT_TOKEN` | token od BotFathera | tak |
| `SMSAPI_TOKEN` | token OAuth z smsapi.pl | do SMS |
| `SMS_TO` | Twój numer, np. `48600123456` | do SMS |
| `TELEGRAM_CHAT_ID` | ID czatu (zwykle niepotrzebne, wykrywane samo) | nie |

### 4. Start
Repo → **Actions → Tracker lotów → Run workflow**:
- `test`: wiadomość testowa na Telegram (i SMS), sprawdza połączenie,
- `scan`: wymusza skan cen od razu,
- `run`: zwykłe uruchomienie.

Potem wszystko dzieje się samo, co godzinę.

## Dostosowanie
Wszystko jest w **`config.toml`**: lotniska, kierunki, progi cenowe (STEAL / warte uwagi), długość pobytu, limit SMS. Plik da się edytować w aplikacji GitHub albo przez Claude.

## Jak to działa i ograniczenia
- Ceny z Travelpayouts to **cache wyszukiwań z ostatnich dni**, a nie ceny na żywo. W powiadomieniu są linki do Kiwi, Skyscannera i Google Flights z wpisanymi datami, żeby od razu sprawdzić aktualną cenę.
- Przez pierwszy tydzień nie ma jeszcze historii, więc działają tylko progi kwotowe z `config.toml`.
- Klasa biznes w darmowych danych bywa uboga. Dużo okazji w biznesie przyjdzie z RSS.
- **Bagaż**: ceny porównujemy „z bagażem rejestrowanym”. Gdy bilet prawdopodobnie go nie obejmuje (tania linia, a w Europie także najtańsze taryfy linii tradycyjnych), do oceny doliczamy szacunek (`bag_cost`: 500 zł Azja / 250 zł Europa, w obie strony). W powiadomieniu widać cenę biletu i cenę z bagażem. To heurystyka na podstawie linii lotniczej, a nie dane o konkretnej taryfie.
- Do ceny z lotniska innego niż Warszawa doliczana jest „kara” za dojazd (300 zł Azja / 100 zł Europa), żeby nie zgłaszać okazji tylko o grosze tańszych.
- Historia cen jest na gałęzi `data` (zawsze 1 commit, nadpisywany).

## Lokalnie
```bash
pip install -r requirements.txt pytest
python -m pytest
TRAVELPAYOUTS_TOKEN=... TELEGRAM_BOT_TOKEN=... python -m flightdeals scan
```
