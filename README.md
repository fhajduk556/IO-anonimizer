# Anonimizator multimediów (ReportersWatch)

> Dokumentacja projektu: co robi aplikacja, jak ją uruchomić, jak z niej korzystać,
> co znajduje się w poszczególnych katalogach i jak bezpiecznie rozwijać kod.

Anonimizator to **system on-premise do pseudonimizacji materiałów wideo i audio**.
Działa lokalnie, bez usług chmurowych i bez telemetrii. Backend to FastAPI w Pythonie
3.12, interfejs to lekki SPA w czystym JavaScriptcie, dane trzymane są w SQLite,
a analiza obrazu i dźwięku korzysta z lokalnych modeli ONNX / Whisper i opcjonalnie
z karty NVIDIA (CUDA, NVENC, NVDEC).

Aplikacja obsługuje dwa tryby pracy:

* **pliki** – przesyłanie MP4/MOV/MP3, analiza, ręczny przegląd planu maskowania,
  zatwierdzenie, renderowanie i pobranie wyniku,
* **transmisje na żywo** – wejście RTSP, analiza w oknach, bufor opóźnienia,
  wyjście RTSP przez MediaMTX, z zasadą fail-closed.

---

## Spis treści

1. [Najważniejsze informacje](#najważniejsze-informacje)
2. [Architektura i przepływ danych](#architektura-i-przepływ-danych)
3. [Role i uprawnienia](#role-i-uprawnienia)
4. [Szybkie uruchomienie na Windows](#szybkie-uruchomienie-na-windows)
5. [Uruchomienie w Dockerze](#uruchomienie-w-dockerze)
6. [Konfiguracja i zmienne środowiskowe](#konfiguracja-i-zmienne-środowiskowe)
7. [Interfejs użytkownika](#interfejs-użytkownika)
8. [API HTTP](#api-http)
9. [Struktura katalogów i opis plików](#struktura-katalogów-i-opis-plików)
10. [Jak edytować i rozwijać projekt](#jak-edytować-i-rozwijać-projekt)
11. [Bezpieczeństwo, retencja i audyt](#bezpieczeństwo-retencja-i-audyt)
12. [Testy, narzędzia i diagnostyka](#testy-narzędzia-i-diagnostyka)
13. [Modele i licencje](#modele-i-licencje)
14. [Ograniczenia i uwagi wdrożeniowe](#ograniczenia-i-uwagi-wdrożeniowe)
15. [Artefakty runtime i pliki niezwiązane z aplikacją](#artefakty-runtime-i-pliki-niezwiązane-z-aplikacją)

---

## Najważniejsze informacje

| Element | Rozwiązanie |
|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2, SQLite |
| Frontend | HTML + CSS + JavaScript ES modules, bez frameworka i bez build-stepu |
| Baza danych | `data/anonimizator.db` (SQLite, WAL, klucze obce, triggery audytu) |
| Obraz | OpenCV, ONNX Runtime GPU, YuNet, SFace, PP-OCRv4, YOLOv9-t |
| Dźwięk | faster-whisper / CTranslate2, sherpa-onnx, spaCy, parselmouth |
| Media | FFmpeg / ffprobe, PyAV, NVENC/NVDEC lub fallback CPU |
| Transmisje | MediaMTX (RTSP), Caddy (TLS) w Dockerze |
| Bezpieczeństwo | Argon2id, TOTP, kody awaryjne, AES-256-GCM, crypto-shredding, audyt |
| Wdrożenie | Windows (`setup.ps1` + `run.ps1`) albo Docker Compose z GPU |

### Co jest anonimizowane

| Obszar | Zakres | Technologia |
|---|---|---|
| **FACE** | wszystkie twarze poza reporterem; pełne, nieprzezroczyste maski; margines 20%; pseudonimy `OSOBA-01`, `OSOBA-02`… | YuNet na CUDA + SFace do rozpoznania reportera |
| **TXT – tablice** | tablice rejestracyjne; margines 10%; pseudonimy `TABLICA-01`… | YOLOv9-t end2end, kafelkowanie dla 4K |
| **TXT – pozostały tekst** | napisy, ekrany, dokumenty, plakietki; pseudonimy `TEKST-01`… | detektor PP-OCRv4 DB |
| **VOICE – dane osobowe** | wypowiedziane imiona i nazwiska, adresy, telefony, e-maile, PESEL/dokumenty, rejestracje, rachunki, daty urodzenia; sygnał 1 kHz, −20 dBFS, margines ±100 ms | faster-whisper large-v3-turbo + reguły + spaCy NER |
| **VOICE – modyfikacja głosu** | głosy wszystkich poza reporterem; wysokość 3–6 półtonów, formanty 0,85–1,20 | diaryzacja sherpa-onnx + Praat „Change gender” (parselmouth) |

Dodatkowo: śledzenie obiektów ByteTrack z filtrem Kalmana, podtrzymanie maski do 1 s,
wstępne maskowanie przed pierwszym wykryciem, usuwanie metadanych wejścia i wyników,
weryfikacja zwrotna wyniku po renderowaniu.

---

## Architektura i przepływ danych

```
Przeglądarka
    │  HTTPS, cookie sesyjne, X-Requested-With: anonimizator
    ▼
Caddy (Docker) / Uvicorn HTTPS (Windows)
    │
    ▼
FastAPI (app/main.py)
    ├── app/api/*              routing, role, walidacja żądań
    ├── app/security/*         logowanie, TOTP, szyfrowanie, audyt
    ├── app/worker.py          trwała kolejka GPU: analiza → renderowanie
    ├── app/retention.py       terminy, niszczenie kluczy, usuwanie plików
    ├── app/engine/*           modele, analiza, plan, renderer, live
    └── SQLite                 użytkownicy, zadania, media, audyt, statystyki
    │
    ├── data/vault/*.enc       zaszyfrowane oryginały, podglądy, plany, wyniki
    ├── data/master.key        klucz główny (lub ANON_MASTER_KEY_FILE)
    ├── work/*                 tymczasowe odszyfrowane pliki, czyszczone po etapie
    └── MediaMTX :8554/anon    wyjście RTSP transmisji
```

### Przepływ zadania plikowego

1. **Utworzenie zadania** – redaktor tworzy job; powstaje osobny klucz DEK
   i termin retencji.
2. **Przesyłanie** – plik jest wysyłany fragmentami (domyślnie 8 MiB), z możliwością
   wznowienia. Fragmenty inne niż ostatni muszą być wielokrotnością 1 MiB.
3. **Walidacja** – po odebraniu całości serwer sprawdza sygnaturę pliku i robi `ffprobe`:
   format, kodek, rozdzielczość, czas trwania, liczbę ścieżek audio.
4. **Kolejka** – poprawny plik trafia do trwałej kolejki (`w kolejce`).
   Worker przetwarza jeden plik naraz na GPU.
5. **Analiza** – powstaje podgląd 720p oraz plan maskowania:
   ścieżki twarzy/tablic/tekstu, transkrypcja, mówcy, wyciszenia, flagi przeglądu.
   Status zmienia się na `do przeglądu`.
6. **Przegląd** – redaktor odsłuchuje/ogląda materiał, poprawia maski, wyciszenia
   i role mówców. Plan jest zapisywany automatycznie z wersjonowaniem.
7. **Zatwierdzenie** – jeśli są nierozwiązane pozycje, trzeba je jawnie potwierdzić.
   Plik przechodzi w `zatwierdzone`, a następnie w `renderowanie`.
8. **Renderowanie** – nakładane są maski, modyfikowany jest dźwięk, usuwane są metadane;
   wynik jest ponownie analizowany w celu wykrycia pozostałości.
9. **Pobranie** – dopiero po statusie `gotowe`, zatwierdzeniu i istnieniu wyniku
   można pobrać plik lub ZIP z całego zadania.
10. **Retencja** – po terminie klucz jest niszczony, a pliki usuwane; status `wygasłe`.

### Przepływ transmisji na żywo

```
Kamera / źródło RTSP
    │
    ▼
LiveSessionRunner (app/engine/live.py)
    ├── dekodowanie PyAV
    ├── detekcja obrazu (te same modele co dla plików)
    ├── okna audio 5 s z zakładką 1 s: ASR, PII, modyfikacja głosu
    ├── bufor opóźnienia ~10 s (5 s okna + 3 s interwencji + 2 s zapasu)
    └── FFmpeg (NVENC) → MediaMTX → RTSP :8554/anon
```

Zasada **fail-closed**: klatka lub próbka, której analiza nie zakończyła się przed
terminem wydania, jest zastępowana czernią/ciszą. Watchdog zaciemnia wyjście przy
awarii modułu obrazu (już po ok. 1 s) lub zbyt dużym opóźnieniu (domyślnie 12 s).
Jednocześnie może działać tylko jedna sesja. Maksymalny czas sesji to 30 minut.
Redaktor może ręcznie włączyć zaciemnienie, dodać maski prostokątne, oznaczyć głos
reportera i zatrzymać transmisję. Po zakończeniu sesja może zapisać zaszyfrowany
materiał wynikowy oraz segmenty oryginału.

### Trwałość i wznowienia

Kolejka jest zapisana w bazie, więc po restarcie:
* analiza i renderowanie wracają do kolejki,
* walidacja przesłanych plików jest powtarzana,
* transmisje, których nie da się wznowić, są oznaczane jako `przerwane`,
* krytyczny błąd CUDA powoduje restart procesu (kod wyjścia 75); `run.ps1` uruchamia
  serwer ponownie, a zadania są wznawiane.

---

## Role i uprawnienia

| Rola | Widzi / może |
|---|---|
| `redaktor` | Tworzy zadania plikowe, przesyła pliki, przegląda i zatwierdza plany, pobiera wyniki, prowadzi transmisje, widzi własne statystyki plików. |
| `uprawniony` | Składa wnioski o odzyskanie oryginału, przegląda własne wnioski, pobiera zatwierdzony oryginał jednorazowym linkiem, widzi statystyki globalne. |
| `admin` | Zarządza kontami, profilami reporterów, ustawieniami, audytem i metadanymi zadań; zatwierdza lub odrzuca wnioski o odzyskanie; widzi stan systemu i GPU. **Nie ma dostępu do treści materiałów.** |

Zasady dodatkowe:

* Logowanie jest dwuetapowe: **hasło + TOTP**.
* Konto `admin` powstaje tylko przy pierwszym starcie, gdy tabela użytkowników jest pusta.
* Hasło tymczasowe nowego konta jest pokazywane jednorazowo; przy pierwszym logowaniu
  użytkownik musi zmienić hasło i skonfigurować TOTP.
* Po 5 nieudanych próbach konto jest blokowane na 15 minut.
* Sesja wygasa po 30 minutach bezczynności; frontend dodatkowo wylogowuje po tym czasie.
* Hasło musi mieć co najmniej 12 znaków.
* Administrator widzi metadane zadań, ale nie może odtworzyć ani pobrać materiału.
* Odzyskanie oryginału wymaga wniosku, kodu TOTP, zatwierdzenia przez **inną osobę**
  oraz jednorazowego linku ważnego 15 minut. Administrator, który utworzył konto
  wnioskodawcy lub ostatnio nadał mu hasło/2FA, nie może zatwierdzić jego wniosku.

---

## Szybkie uruchomienie na Windows

### Wymagania

* Windows 10/11,
* karta NVIDIA ze sterownikiem ≥ 560 (zalecane; aplikacja ma fallback CPU, ale jest
  znacznie wolniejsza),
* Python 3.12,
* ok. 15 GB miejsca na środowisko, modele i dane,
* FFmpeg i MediaMTX w `tools/` (są dołączone w typowym pakiecie projektu).

### Instalacja jednorazowa

W katalogu projektu:

```powershell
.\setup.ps1
```

Skrypt:

1. tworzy `.venv` przez `py -3.12 -m venv .venv`,
2. instaluje `requirements.txt`,
3. usuwa CPU-owy `onnxruntime` i instaluje `onnxruntime-gpu[cuda,cudnn]`,
4. instaluje `nvidia-cublas-cu12` i `nvidia-cudnn-cu12`,
5. pobiera modele ONNX, Whisper i spaCy (`python -m app.cli models`),
6. sprawdza GPU, FFmpeg, NVENC/NVDEC (`python -m app.cli check`).

Jeśli PowerShell blokuje skrypty:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

### Uruchomienie

```powershell
.\run.ps1
```

Serwer wystartuje pod adresem:

```
https://localhost:8443
```

`run.ps1` działa w pętli: gdy proces zakończy się kodem 75 (awaria GPU), uruchamia
serwer ponownie po 3 sekundach. Inne kody kończą pętlę.

Można też uruchomić bezpośrednio:

```powershell
.\.venv\Scripts\python.exe -m app.main
```

### Pierwsze logowanie

1. Otwórz `https://localhost:8443`.
2. Odbierz tymczasowe hasło z pliku `data\PIERWSZE_LOGOWANIE.txt`.
3. Zaloguj się jako `admin`.
4. Zeskanuj kod QR w aplikacji TOTP (np. Google Authenticator, Microsoft Authenticator,
   1Password) i potwierdź kodem.
5. Zapisz **10 kodów awaryjnych** – każdy jest jednorazowy.
6. Ustaw nowe hasło. Plik `PIERWSZE_LOGOWANIE.txt` zostanie wtedy usunięty.

### Certyfikat TLS

Przy pierwszym uruchomieniu aplikacja generuje samopodpisany certyfikat w
`data/certs/server.crt` i `data/certs/server.key` (ważność 825 dni, SAN: `localhost`,
`anonimizator.local`, `127.0.0.1`, nazwa hosta i adres IP). Przeglądarka pokaże
ostrzeżenie – w środowisku produkcyjnym zastąp certyfikat certyfikatem z firmowego CA.

Jeśli przeglądarka nie akceptuje certyfikatu samopodpisanego, do testów interfejsu
można użyć lokalnego pośrednika HTTP:

```powershell
.\.venv\Scripts\python.exe tools\dev_proxy.py
# http://127.0.0.1:8090
```

### MediaMTX na Windows

Jeśli `tools\mediamtx\mediamtx.exe` istnieje, a port 8554 jest wolny, aplikacja
uruchamia MediaMTX automatycznie. Konfiguracja jest generowana do `data\mediamtx.yml`
z szablonu `deploy\mediamtx.yml`, z hasłami z `data\rtsp.json` lub zmiennych `ANON_RTSP_*`.

Wyjście transmisji:

```
rtsp://<serwer>:8554/anon
```

Do odbioru potrzebny jest login i hasło odbiorcy (`ANON_RTSP_READ_USER` /
`ANON_RTSP_READ_PASS`). Publikacja jest dozwolona tylko dla użytkownika publikującego.

---

## Uruchomienie w Dockerze

Wariant dla Linuxa z GPU. Wymaga **NVIDIA Container Toolkit** oraz działającego
sterownika NVIDIA na hoście.

### 1. Klucz główny

Klucz główny musi mieć dokładnie 32 bajty i leżeć poza wolumenem z bazą:

```bash
mkdir -p secrets
openssl rand -out secrets/master.key 32
```

Domyślna ścieżka jest wskazywana przez `MASTER_KEY_FILE` w `docker-compose.yml`
(`./secrets/master.key`). Nie umieszczaj klucza w repozytorium ani w tym samym
wolumenie co `data/`.

### 2. Plik `.env`

Utwórz `.env` w katalogu projektu:

```dotenv
RTSP_PUBLISH_PASS=zmien-mnie-publikacja
RTSP_READ_PASS=zmien-mnie-odbior

# opcjonalnie
# RTSP_PUBLISH_USER=anon_publisher
# RTSP_READ_USER=odbiorca
# MASTER_KEY_FILE=./secrets/master.key
```

Hasła muszą być zgodne z konfiguracją MediaMTX. Compose przekazuje je do aplikacji
jako `ANON_RTSP_*` oraz do MediaMTX.

### 3. Start

```bash
docker compose up -d --build
```

Pierwszy start może potrwać, ponieważ budowany jest obraz z CUDA, Pythonem,
FFmpeg i bibliotekami. Następnie pobierz modele do wolumenu:

```bash
docker compose exec app python -m app.cli models
docker compose exec app python -m app.cli check
```

Jeśli modele nie zostaną pobrane wcześniej, aplikacja spróbuje pobrać je przy starcie,
ale jawne wywołanie `models` jest pewniejsze i łatwiejsze do zdiagnozowania.

### 4. Adresy i pierwsze logowanie

* UI: `https://anonimizator.local` lub `https://localhost` (Caddy, TLS),
* RTSP: `rtsp://<serwer>:8554/anon`,
* hasło administratora:

```bash
docker compose exec app cat /data/PIERWSZE_LOGOWANIE.txt
```

Dla domeny `anonimizator.local` dodaj wpis w DNS lub w pliku `hosts` na stacji
roboczej. Caddy wystawia certyfikat z własnego CA – zaufaj certyfikatowi Caddy
albo podmień konfigurację na publiczną domenę / własny certyfikat w `deploy/Caddyfile`.

### 5. Co robi Compose

* `app` – aplikacja na GPU, port wewnętrzny 8000, `ANON_HTTPS=0` (TLS kończy Caddy),
  `ANON_COOKIE_SECURE=1`, `shm_size: 16gb` na dane robocze,
* `mediamtx` – serwer RTSP, port 8554, konfiguracja z `deploy/mediamtx.yml`,
* `caddy` – TLS i reverse proxy na portach 443/80, limit body 20 GB, timeouty 1 h,
* sieć `internal`, wolumeny `data`, `models`, `caddy`, sekret `master_key`.

---

## Konfiguracja i zmienne środowiskowe

Wszystkie ustawienia aplikacji mają prefiks `ANON_` (poza standardowym
`FORWARDED_ALLOW_IPS`, który czyta Uvicorn). Wartości logiczne akceptują
`1`, `true`, `yes`, `tak`.

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `ANON_DATA_DIR` | `./data` | baza, sejf, certyfikaty, sekrety RTSP, notatka pierwszego logowania |
| `ANON_MODELS_DIR` | `./models` | modele ONNX i katalog `whisper/` |
| `ANON_WORK_DIR` | `./work` | tymczasowe odszyfrowane pliki; na Windows poza folderem chmurowym trafia do `%LOCALAPPDATA%\Anonimizator\work` |
| `ANON_FFMPEG` | `ffmpeg` | ścieżka do FFmpeg; jeśli istnieje `tools/ffmpeg/bin/ffmpeg.exe`, jest wybierany automatycznie |
| `ANON_FFPROBE` | `ffprobe` | ścieżka do ffprobe |
| `ANON_MASTER_KEY_FILE` | brak | ścieżka do 32-bajtowego klucza głównego; bez niej tworzony jest `data/master.key` |
| `ANON_DB_URL` | `sqlite:///data/anonimizator.db` | URL bazy SQLAlchemy |
| `ANON_HOST` | `0.0.0.0` | adres nasłuchu |
| `ANON_PORT` | `8443` | port aplikacji |
| `ANON_HTTPS` | `1` | czy Uvicorn ma sam terminować TLS |
| `ANON_COOKIE_SECURE` | wartość `ANON_HTTPS` | flaga `Secure` ciasteczka sesji; w Dockerze ustawiona na `1` |
| `ANON_ASR_MODEL` | `large-v3-turbo` | model Whispera w faster-whisper |
| `ANON_ASR_COMPUTE` | `int8_float16` | typ obliczeń Whispera na CUDA |
| `ANON_USE_GPU` | `1` | czy używać CUDA, jeśli jest dostępna |
| `ANON_RTSP_SERVER` | `rtsp://127.0.0.1:8554` | adres MediaMTX |
| `ANON_RTSP_PUBLISH_USER` | `anon_publisher` | użytkownik publikujący transmisję |
| `ANON_RTSP_PUBLISH_PASS` | losowy, zapisany w `data/rtsp.json` | hasło publikacji |
| `ANON_RTSP_READ_USER` | `odbiorca` | użytkownik odbierający transmisję |
| `ANON_RTSP_READ_PASS` | losowy, zapisany w `data/rtsp.json` | hasło odbioru |

W Dockerze dodatkowo:

* `FORWARDED_ALLOW_IPS=*` – zaufanie nagłówkom Caddy, aby audyt widział adres klienta,
* `ANON_RTSP_*` są ustawiane z `.env`,
* `ANON_MASTER_KEY_FILE=/run/secrets/master_key`,
* `ANON_DATA_DIR=/data`, `ANON_MODELS_DIR=/models`, `ANON_WORK_DIR=/dev/shm/anon`.

### Parametry strojone przez administratora

Znajdują się w tabeli `settings` i są edytowane w `#/admin/ustawienia`:

| Parametr | Domyślnie | Znaczenie |
|---|---:|---|
| `retention_files_s` | 86400 (24 h) | retencja zadań plikowych; dozwolone 5 s – 7 dni |
| `retention_live_s` | 86400 (24 h) | retencja transmisji; dozwolone 5 s – 7 dni |
| `face_conf_mask` | 0.50 | próg pewności maskowania twarzy |
| `face_conf_review` | 0.25 | próg kierowania twarzy do przeglądu |
| `plate_conf_mask` | 0.50 | próg pewności maskowania tablic |
| `plate_conf_review` | 0.25 | próg kierowania tablic do przeglądu |
| `text_conf_mask` | 0.50 | próg pewności maskowania tekstu |
| `text_conf_review` | 0.25 | próg kierowania tekstu do przeglądu |
| `reporter_sim_accept` | 0.50 | próg akceptacji podobieństwa twarzy reportera |
| `reporter_sim_review` | 0.35 | próg niepewności reportera |
| `margin_face` | 0.20 | margines maski twarzy |
| `margin_plate` | 0.10 | margines maski tablicy |
| `margin_text` | 0.10 | margines maski tekstu |
| `hold_s` | 1.0 | podtrzymanie maski po zaniku detekcji (0–5 s) |
| `asr_low_conf` | 0.5 | próg niskiej pewności słowa |
| `beep_hz` | 1000.0 | częstotliwość sygnału wyciszenia |
| `beep_dbfs` | −20.0 | poziom sygnału wyciszenia |
| `beep_margin_s` | 0.10 | margines sygnału wokół słowa |
| `pitch_min_st` | 3.0 | minimalne przesunięcie wysokości głosu |
| `pitch_max_st` | 6.0 | maksymalne przesunięcie wysokości głosu |
| `formant_min` | 0.85 | minimalny współczynnik formantów |
| `formant_max` | 1.20 | maksymalny współczynnik formantów |
| `pii_categories` | wszystkie `true` | które kategorie PII są wykrywane i wyciszane |

Walidacja ustawień pilnuje m.in., że próg `*_review` nie może być wyższy niż
`*_mask`, a retencja mieści się w przedziale 5 s – 7 dni. Każda zmiana trafia do audytu.

---

## Interfejs użytkownika

Frontend jest SPA opartym na hashu URL. Serwer dla każdej ścieżki nie-API zwraca
`web/index.html`, a pliki statyczne są pod `/static/`.

### Trasy

| Trasa | Widok | Role |
|---|---|---|
| `#/logowanie` | logowanie, TOTP, kody awaryjne, zmiana hasła | publiczna |
| `#/zadania` | lista zadań i plików, postęp, pobieranie, usuwanie | `redaktor` |
| `#/nowe` | nowe zadanie, przesyłanie, konfiguracja FACE/TXT/VOICE | `redaktor` |
| `#/przeglad/<media_id>` | edytor planu maskowania | `redaktor` |
| `#/transmisja` | start, podgląd i konsola transmisji | `redaktor` |
| `#/odzyskiwanie` | wnioski o oryginał i pobieranie linkiem | `uprawniony` |
| `#/statystyki` | statystyki plików i globalne, eksport CSV | wszyscy zalogowani |
| `#/admin` | administracja; zakładki `users`, `reporters`, `settings`, `audit`, `jobs`, `recovery`, `system` | `admin` |

### Typowy workflow redaktora

1. **Nowe zadanie** → przeciągnij pliki lub wybierz je.
   Dozwolone: `.mp4`, `.mov`, `.mp3`; maks. 10 plików; każdy < 20 GiB.
2. Zaznacz zakres: FACE, TXT (tablice / pozostały tekst), VOICE (wyciszanie PII /
   modyfikacja głosu). Dla samego MP3 dostępne jest tylko VOICE.
3. Opcjonalnie wybierz profil reportera i sprawdź domyślny czas retencji.
4. Poczekaj na upload i walidację wszystkich plików, a następnie kliknij start.
5. W `#/zadania` obserwuj postęp i etap. Po analizie pojawi się przycisk przeglądu.
6. W edytorze:
   * odtwarzaj podgląd 720p,
   * przełączaj nakładkę kontur/wypełnienie,
   * dodawaj ręczne maski (prostokąt + typ + zakres czasu),
   * edytuj kluczowe klatki istniejącej maski,
   * oznaczaj ścieżki jako `masked`, `unmasked` lub `reporter`,
   * klikaj słowa w transkrypcji, aby je wyciszyć/przywrócić,
   * dodawaj wyciszenia zakresów,
   * ustawiaj rolę mówcy (reporter / inna osoba),
   * rozwiązuj pozycje z zakładki „Do przeglądu”.
7. Zatwierdź. Jeśli pozostają nierozwiązane pozycje, aplikacja poprosi o potwierdzenie.
8. Po renderowaniu pobierz pojedynczy plik lub ZIP z wynikami.

Skróty w edytorze: spacja – play/pause, strzałki – przewijanie o klatkę
(Shift – o 1 s), Escape – anulowanie rysowania maski.

Plik można pobrać dopiero, gdy ma status `gotowe`, został zatwierdzony i ma wynik.
Każde pobranie, także częściowe (HTTP Range), jest zapisywane w audycie.

### Transmisja

1. W `#/transmisja` podaj adres `rtsp://…`, opcjonalnie login i hasło źródła.
2. Zaznacz FACE/TXT/VOICE, wybierz reportera i zdecyduj, czy nagrywać materiał.
3. Po starcie zobaczysz podgląd (odświeżany co 400 ms), metryki opóźnienia,
   FPS, zużycie GPU, liczbę masek, wyciszonych słów i zdarzeń fail-closed.
4. Dostępne akcje: zaciemnienie/wyłączenie zaciemnienia, oznaczenie głosu reportera,
   rysowanie masek ręcznych na podglądzie, usuwanie masek, stop.
5. Po zakończeniu sesja trafia do historii; jeśli nagrywano, można pobrać wynik.

### Administracja

* **users** – tworzenie kont, zmiana roli, aktywacja/dezaktywacja, reset hasła,
  reset 2FA, odblokowanie; limit 20 kont.
* **reporters** – profile 3–10 zdjęć, zgoda na dane biometryczne, walidacja jednej
  twarzy na zdjęciu i spójności osób; zdjęcia i osadzenia są szyfrowane.
* **settings** – retencja, progi, kategorie PII.
* **audit** – podgląd dziennika, weryfikacja łańcucha skrótów, stronicowanie.
* **jobs** – wyłącznie metadane zadań (bez treści), możliwość usunięcia zadania.
* **recovery** – zatwierdzanie/odrzucanie wniosków z kodem TOTP.
* **system** – GPU, ONNX Runtime, CTranslate2 CUDA, model ASR, NVENC, NVDEC,
  zajętość workera.

---

## API HTTP

Wszystkie odpowiedzi błędów mają pole `detail` (tekst lub obiekt z `message` /
`errors`). Dokumentacja OpenAPI/Swagger jest wyłączona (`docs_url=None`).

### Konwencje

* Ciasteczko sesji: `anon_session` (`HttpOnly`, `SameSite=Strict`, `Secure` zależnie
  od konfiguracji).
* Żądania zmieniające stan (`POST`, `PUT`, `PATCH`, `DELETE`) do `/api/*` wymagają
  nagłówka:

  ```
  X-Requested-With: anonimizator
  ```

  Bez niego API zwraca `403` (ochrona CSRF).
* Automatyczne odświeżanie w tle może wysłać `X-Background: 1`, aby nie przedłużać
  sesji.
* Pobieranie podglądu/wyniku obsługuje `Range`; pojedyncze odpowiedzi częściowe są
  ograniczane do 16 MiB.
* Typowe kody: `400` złe dane, `401` brak/wygasła sesja, `403` brak roli/CSRF,
  `404` brak obiektu, `409` konflikt stanu, `410` dane wygasły, `422` walidacja
  żądania, `423` konto zablokowane, `500` błąd wewnętrzny, `503` modele jeszcze
  się wczytują.

### Endpointy

| Metoda | Ścieżka | Rola | Opis |
|---|---|---|---|
| GET | `/api/health` | publiczny | prosty health-check |
| POST | `/api/auth/login` | publiczny | hasło; zwraca `next: totp/setup` |
| GET | `/api/auth/totp-setup` | sesja po haśle | sekret, URI i QR TOTP |
| POST | `/api/auth/totp-setup` | sesja po haśle | potwierdzenie TOTP, 10 kodów awaryjnych |
| POST | `/api/auth/totp` | sesja po haśle | kod TOTP albo kod awaryjny |
| POST | `/api/auth/change-password` | zalogowany | zmiana hasła (min. 12 znaków) |
| POST | `/api/auth/logout` | zalogowany | wylogowanie |
| GET | `/api/auth/me` | zalogowany | login, rola, wymóg zmiany hasła, idle |
| GET | `/api/admin/users` | `admin` | lista kont |
| POST | `/api/admin/users` | `admin` | nowe konto + hasło tymczasowe |
| PATCH | `/api/admin/users/{uid}` | `admin` | rola, aktywność, reset hasła/2FA, unlock |
| GET | `/api/admin/settings` | `admin` | tunables i zakresy retencji |
| PUT | `/api/admin/settings` | `admin` | zapis tunables |
| GET | `/api/admin/audit` | `admin` | dziennik + status łańcucha |
| GET | `/api/admin/jobs` | `admin` | metadane zadań |
| GET | `/api/admin/system` | `admin` | GPU, ORT, NVENC/NVDEC, worker |
| GET | `/api/reporters` | zalogowany | lista profili reporterów |
| POST | `/api/admin/reporters` | `admin` | profil + zdjęcia + zgoda |
| POST | `/api/admin/reporters/{rid}/photos` | `admin` | dodanie zdjęć |
| GET | `/api/admin/reporters/{rid}/photos/{idx}` | `admin` | miniatura zdjęcia |
| DELETE | `/api/admin/reporters/{rid}/photos/{idx}` | `admin` | usunięcie zdjęcia |
| PATCH | `/api/admin/reporters/{rid}` | `admin` | zmiana nazwy profilu |
| DELETE | `/api/admin/reporters/{rid}` | `admin` | usunięcie profilu i klucza |
| POST | `/api/jobs` | `redaktor` | utworzenie zadania |
| GET | `/api/jobs/defaults` | `redaktor` | domyślna retencja |
| GET | `/api/jobs` | `redaktor` | zadania właściciela (maks. 200) |
| GET | `/api/jobs/{jid}` | `redaktor` | szczegóły zadania |
| DELETE | `/api/jobs/{jid}` | właściciel lub `admin` | natychmiastowe wygaśnięcie i purge |
| POST | `/api/jobs/{jid}/files` | `redaktor` | dodanie pliku do zadania |
| DELETE | `/api/media/{mid}` | `redaktor` | usunięcie pliku przed startem |
| GET | `/api/media/{mid}/upload` | `redaktor` | stan uploadu |
| PUT | `/api/media/{mid}/upload?offset=…` | `redaktor` | fragment pliku (wznawialnie) |
| POST | `/api/jobs/{jid}/start` | `redaktor` | walidacja konfiguracji i kolejka |
| GET | `/api/media/{mid}/plan` | `redaktor` | plan, pozycje przeglądu, media, job |
| PUT | `/api/media/{mid}/plan` | `redaktor` | zapis planu z `plan_version` |
| POST | `/api/media/{mid}/retry` | `redaktor` | ponowienie po błędzie |
| POST | `/api/media/{mid}/approve` | `redaktor` | zatwierdzenie planu |
| GET | `/api/media/{mid}/proxy` | `redaktor` | strumień podglądu 720p |
| GET | `/api/media/{mid}/download` | `redaktor` | wynik po zatwierdzeniu |
| GET | `/api/jobs/{jid}/download.zip` | `redaktor` | ZIP zatwierdzonych wyników |
| POST | `/api/live/start` | `redaktor` | start sesji RTSP |
| GET | `/api/live/status` | `redaktor` | stan, metryki, alarmy, maski |
| POST | `/api/live/stop` | `redaktor` | stop sesji |
| POST | `/api/live/blackout` | `redaktor` | włącz/wyłącz zaciemnienie |
| POST | `/api/live/reporter-voice` | `redaktor` | potwierdzenie głosu reportera |
| POST | `/api/live/masks` | `redaktor` | ręczna maska prostokątna |
| DELETE | `/api/live/masks/{mid}` | `redaktor` | usunięcie maski ręcznej |
| GET | `/api/live/preview.jpg` | `redaktor` | podgląd JPEG |
| GET | `/api/live/history` | `redaktor` | historia sesji |
| GET | `/api/live/recording/{mid}` | `redaktor` | pobranie nagrania |
| GET | `/api/recovery/jobs` | `uprawniony` | zadania w okresie retencji (metadane) |
| POST | `/api/recovery` | `uprawniony` | wniosek + TOTP |
| GET | `/api/recovery` | `uprawniony`/`admin` | lista wniosków |
| POST | `/api/recovery/{rid}/decision` | `admin` | zatwierdzenie/odrzucenie + TOTP |
| POST | `/api/recovery/{rid}/link` | `uprawniony` | jednorazowy link 15 min |
| GET | `/api/recovery/download/{token}` | `uprawniony` | pobranie oryginału |
| GET | `/api/stats/files` | zalogowany | statystyki własnych plików |
| GET | `/api/stats/files/{sid}` | zalogowany | szczegóły własnych statystyk |
| GET | `/api/stats/global?days=30` | zalogowany | agregaty globalne (1–3650 dni) |
| GET | `/api/stats/export.csv?scope=files|global` | zalogowany | CSV z BOM i średnikiem |

---

## Struktura katalogów i opis plików

Poniższe ścieżki są względne wobec katalogu głównego projektu.

```
anonimizator/
├── app/                     kod backendu
│   ├── api/                 trasy FastAPI
│   ├── engine/              modele, analiza, renderer, live
│   ├── security/            auth, krypto, audyt
│   ├── cli.py
│   ├── config.py
│   ├── db.py
│   ├── main.py
│   ├── retention.py
│   ├── storage.py
│   └── worker.py
├── web/                     frontend SPA
│   ├── css/app.css
│   ├── i18n/pl.json
│   ├── js/app.js
│   ├── js/core.js
│   ├── js/views/*.js
│   └── index.html
├── tests/                   testy pytest
├── tools/                   narzędzia, audyty, benchmarki, FFmpeg, MediaMTX
├── deploy/                  Caddyfile i mediamtx.yml
├── data/                    runtime: baza, sejf, klucze, certyfikaty
├── work/                    runtime: tymczasowe odszyfrowane pliki
├── models/                  runtime: modele ONNX / Whisper
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── pytest.ini
├── setup.ps1
├── run.ps1
└── README.md
```

### Pliki główne

| Plik | Odpowiedzialność |
|---|---|
| `README.md` | ten dokument. |
| `requirements.txt` | zależności runtime i testowe (FastAPI, SQLAlchemy, krypto, OpenCV, ONNX Runtime GPU, faster-whisper, sherpa-onnx, spaCy, PyAV, pytest, httpx, jiwer). |
| `pytest.ini` | konfiguracja pytest: `testpaths = tests`. |
| `setup.ps1` | jednorazowa instalacja Windows: venv, zależności, CUDA, modele, `check`. |
| `run.ps1` | pętla uruchomienia serwera; kod 75 oznacza restart po awarii GPU. |
| `Dockerfile` | obraz `nvidia/cuda:12.6.3-cudnn-runtime-ubuntu24.04`, Python 3.12, FFmpeg, zależności, użytkownik `anon` (UID 10001), start `python -m app.main`. |
| `docker-compose.yml` | usługi `app`, `mediamtx`, `caddy`; GPU, wolumeny, sekret klucza głównego, sieć wewnętrzna. |
| `.gitignore` | ignoruje `.venv`, `__pycache__`, logi, `data/`, `work/`, `secrets/`, `.env`, `models/`, binaria `tools/ffmpeg` i `tools/mediamtx` oraz część artefaktów testowych. |
| `cublas.log`, `install.log`, `models.log` | **generowane logi** instalacji/pobierania; nie są kodem aplikacji. |

### `app/` – rdzeń backendu

| Plik | Odpowiedzialność |
|---|---|
| `app/__init__.py` | pakiet aplikacji. |
| `app/main.py` | tworzy `FastAPI`, montuje routery i `/static`, serwuje SPA, dodaje nagłówki bezpieczeństwa i CSRF, obsługuje wyjątki, bootstrap admina, certyfikat TLS, start MediaMTX, startup modeli, worker i retencję. |
| `app/config.py` | `Settings`, odczyt `ANON_*`, katalogi, limity, domyślne tunables, `load_rtsp_secrets()`, wybór lokalnego FFmpeg. |
| `app/db.py` | modele SQLAlchemy (`User`, `SessionToken`, `Key`, `ReporterProfile`, `Job`, `MediaItem`, `Statistics`, `LiveSession`, `RecoveryRequest`, `AuditLog`, `Setting`), silnik SQLite, WAL, migracje kolumn, sesje, tunables. |
| `app/worker.py` | trwała kolejka GPU, analiza i renderowanie, mapowanie statusów, postęp/ETA, obsługa błędów, retry po awarii CUDA, wznawianie zadań, statystyki. |
| `app/retention.py` | pętla retencji co 1 s, wyznaczanie terminów, `expire_job()`, niszczenie klucza przed usunięciem plików, ponawianie nieudanego purge, obsługa porzuconych uploadów. |
| `app/storage.py` | ścieżki sejfu, AAD, odczyt/zapis planu, odszyfrowana nazwa pliku, `workspace()` czyszczący katalog tymczasowy, `purge_job_files()`, `clean_work_dir()`. |
| `app/cli.py` | polecenia `models`, `create-user`, `verify-audit`, `check`. |

### `app/api/` – trasy HTTP

| Plik | Odpowiedzialność |
|---|---|
| `app/api/__init__.py` | pakiet routerów. |
| `app/api/auth_routes.py` | logowanie hasłem, konfiguracja TOTP, logowanie TOTP/kodem awaryjnym, zmiana hasła, logout, `/me`. |
| `app/api/admin_routes.py` | konta, ustawienia/tunables, audyt, metadane zadań, stan systemu; generowanie haseł tymczasowych. |
| `app/api/job_routes.py` | zadania plikowe: tworzenie, upload wznawialny, walidacja, start, plan, zapis planu, retry, approve, proxy, download, ZIP. |
| `app/api/live_routes.py` | start/stop/status transmisji, blackout, głos reportera, maski ręczne, podgląd, historia, nagranie; finalizacja sesji i statystyki. |
| `app/api/recovery_routes.py` | wnioski o oryginał, decyzja administratora, jednorazowy link, pobranie oryginału. |
| `app/api/reporter_routes.py` | profile reporterów i zdjęcia; walidacja twarzy, spójność osób, szyfrowanie osadzeń. |
| `app/api/stats_routes.py` | statystyki plików, agregaty globalne, eksport CSV. |

### `app/engine/` – analiza, renderowanie i transmisje

| Plik | Odpowiedzialność |
|---|---|
| `app/engine/__init__.py` | pakiet silnika. |
| `app/engine/analysis.py` | analiza wideo i audio, detekcja/tracking, rozpoznanie reportera, budowa planu, postęp, współpraca z live (spowalnianie analizy plików, gdy trwa transmisja). |
| `app/engine/asr.py` | faster-whisper / CTranslate2, detekcja języka PL/EN, transkrypcja ze znacznikami słów. |
| `app/engine/diarization.py` | diaryzacja przez sherpa-onnx: segmentacja pyannote 3.0 + osadzenia mówców, scalanie tur. |
| `app/engine/gpu.py` | udostępnianie DLL CUDA z pakietów pip, wybór providerów ONNX Runtime, status GPU, wykrywanie krytycznych błędów CUDA, kod restartu 75. |
| `app/engine/live.py` | `LiveSessionRunner`: wejście RTSP, bufory, detekcja, ASR, modyfikacja głosu, fail-closed, watchdog, enkodowanie RTSP/MP4, metryki i maski. |
| `app/engine/media.py` | walidacja przez sygnaturę i ffprobe, dekodowanie klatek, ekstrakcja/miks audio, podgląd 720p, wybór NVENC/NVDEC i fallback CPU. |
| `app/engine/models.py` | rejestr modeli, pobieranie ONNX i archiwum sherpa, `ensure_all()`. |
| `app/engine/pii.py` | wykrywanie PII w tekście: reguły liczb słownych, PESEL, telefonów, e-maili, adresów, rejestracji, rachunków, dat + spaCy NER PL/EN. |
| `app/engine/plan.py` | struktura planu, pseudonimy, interpolacja prostokątów, `review_items()`, statystyki planu, usuwanie pól runtime. |
| `app/engine/renderer.py` | nakładanie masek, modyfikacja/wyciszanie dźwięku, składanie wyniku, usuwanie metadanych, weryfikacja zwrotna pozostałości. |
| `app/engine/tracking.py` | uproszczony ByteTrack z filtrem Kalmana, śledzenie twarzy/tablic/tekstu. |
| `app/engine/vision.py` | detektory YuNet, SFace, PP-OCRv4, YOLOv9-t; kafelkowanie, NMS, CUDA Graph, fallback OpenCV DNN. |
| `app/engine/voice.py` | modyfikacja głosu PSOLA + formanty, sygnał wyciszenia 1 kHz, regiony mówców. |
| `app/engine/warmup.py` | sekwencyjne wczytanie i rozgrzanie modeli przy starcie; flaga `ready` blokująca start transmisji do czasu gotowości. |

### `app/security/` – uwierzytelnianie, krypto, audyt

| Plik | Odpowiedzialność |
|---|---|
| `app/security/__init__.py` | pakiet bezpieczeństwa. |
| `app/security/auth.py` | Argon2id, walidacja hasła, TOTP, kody awaryjne, sesje dwustopniowe, cookie, role, limity bezczynności. |
| `app/security/crypto.py` | AES-256-GCM, klucz główny, DEK per zadanie, segmenty 1 MiB z AAD, zapis/odczyt strumieniowy, `Range`, bezpieczne usuwanie, `KeyDestroyed`. |
| `app/security/audit.py` | append-only dziennik z łańcuchem SHA-256, blokada zapisu, `verify_chain()`. |

### `web/` – frontend

| Plik | Odpowiedzialność |
|---|---|
| `web/index.html` | szkielet SPA: topbar, nawigacja, main, announcer, toasts, dialog, ładowanie `app.js`. |
| `web/css/app.css` | cały styl interfejsu, layout, responsywność, dostępność, badge, tabele, edytor, konsola live. |
| `web/i18n/pl.json` | słownik tłumaczeń; klucze muszą pokrywać się z `t('...')` w JS. |
| `web/js/app.js` | routing hash, nawigacja zależna od roli, przekierowania, automatyczne wylogowanie po bezczynności. |
| `web/js/core.js` | `api()` z CSRF, obsługa błędów i 401, `h()`, formularze, dialogi, toasty, formatowanie, zakładki, `download()`. |
| `web/js/views/login.js` | logowanie hasłem, TOTP, konfiguracja TOTP, kody awaryjne, zmiana hasła. |
| `web/js/views/jobs.js` | lista zadań, odświeżanie co 2 s, postęp, retry, przegląd, pobieranie, ZIP, usuwanie. |
| `web/js/views/newjob.js` | nowe zadanie, drag & drop, upload fragmentami, wznawianie, konfiguracja FACE/TXT/VOICE, reporter, retencja. |
| `web/js/views/review.js` | odtwarzacz, nakładki, oś czasu, ręczne maski, transkrypcja, wyciszenia, mówcy, autosave, zatwierdzanie, pobieranie. |
| `web/js/views/live.js` | formularz startu, konsola, podgląd, blackout, głos reportera, maski, metryki, historia, nagranie. |
| `web/js/views/recovery.js` | wybór zadania, wniosek z TOTP, lista wniosków, generowanie linku i pobranie. |
| `web/js/views/stats.js` | statystyki plików i globalne, wybór zakresu dni, eksport CSV. |
| `web/js/views/admin.js` | zakładki administracji: użytkownicy, reporterzy, ustawienia, audyt, zadania, odzyskiwanie, system. |

### `tests/` – testy automatyczne

| Plik | Zakres |
|---|---|
| `tests/conftest.py` | ustawia tymczasowe `ANON_DATA_DIR` i `ANON_WORK_DIR`, `ANON_HTTPS=1`, inicjalizuje bazę. |
| `tests/test_api_auth.py` | logowanie, TOTP, kody awaryjne, role, sesje, blokady. |
| `tests/test_audit_voice.py` | łańcuch audytu i modyfikacja/wyciszanie głosu. |
| `tests/test_crypto.py` | szyfrowanie segmentowe, AAD, uszkodzenia, `KeyDestroyed`. |
| `tests/test_frontend.py` | składnia modułów ES (jeśli jest Node.js) i spójność kluczy tłumaczeń. |
| `tests/test_hardening.py` | konfiguracja bezpieczeństwa, katalogi chmurowe, nagłówki/limity. |
| `tests/test_pii.py` | wykrywanie kategorii PII i przypadki graniczne. |

### `tools/` – narzędzia deweloperskie i audytowe

Narzędzia nie są częścią ścieżki runtime aplikacji. Część z nich wymaga działającego
serwera, kont testowych albo GPU; uruchamiaj je tylko na środowisku testowym.

#### Audyty silnika

| Plik | Opis |
|---|---|
| `tools/audit_eng_live.py` | Symuluje transmisję (fałszywe RTSP, detektor i enkoder), liczy klatki z widoczną twarzą i scenariusze awarii. |
| `tools/audit_eng_pii_audio.py` | Sprawdza kategorie PII, granice okien live, sygnał wyciszenia i parametry głosu. |
| `tools/audit_eng_plate_real.py` | Test detekcji realistycznej tablicy EU (czcionka, pas PL, obramowanie). |
| `tools/audit_eng_plate_scale.py` | Bada skuteczność detektora tablic w zależności od rozmiaru tablicy na wejściu. |
| `tools/audit_eng_plate_text.py` | Sprawdza pokrycie tablic przez kafelki i detektor tekstu. |
| `tools/audit_eng_tracking.py` | Analizuje wideo z zamockowanymi detektorami i sprawdza pokrycie maskami. |
| `tools/audit_eng_vision.py` | Czułość detektorów dla twarzy, tablic i tekstu (WF-18/19/20). |

#### Audyty plików i API

| Plik | Opis |
|---|---|
| `tools/audit_files_common.py` | Wspólny klient HTTP: logowanie redaktora/admina, upload, oczekiwanie na walidację. |
| `tools/audit_files_mkmedia.py` | Generuje media testowe MP4/MOV/MP3 do `testdata/audit/`. |
| `tools/audit_files_process1.py` | Faza 1: zadanie z MP4/MOV/MP3, metadane, dodatkowe strumienie, analiza. |
| `tools/audit_files_process2.py` | Faza 2: edycje planu, zatwierdzenie, renderowanie, pobranie i ZIP. |
| `tools/audit_files_static.py` | Audyt statyczny: klucze tłumaczeń, teksty na sztywno, adresy API frontendu vs trasy FastAPI. |
| `tools/audit_files_stats.py` | Audyt audytu, statystyk, CSV i zachowania po wygaśnięciu. |
| `tools/audit_files_validate.py` | Walidacja uploadu, wznawianie, limity, blokada startu, odmowa pobrania. |
| `tools/audit_files_verify.py` | Weryfikacja wyników przez ffprobe, piksele, dźwięk i ZIP. |

#### Audyty bezpieczeństwa

| Plik | Opis |
|---|---|
| `tools/audit_sec_api.py` | Testy runtime API i bezpieczeństwa; tworzy tymczasowe konta `audsec_`. |
| `tools/audit_sec_recovery.py` | Workflow odzyskiwania i walidacja profili reporterów. |
| `tools/audit_sec_retention.py` | Retencja 5 s, crypto-shredding, czystość katalogu roboczego. |

#### Benchmarki i narzędzia pomocnicze

| Plik | Opis |
|---|---|
| `tools/bench_audio.py` | Analiza audio bez serwera. |
| `tools/bench_ort.py` | Porównanie CUDA vs IO binding + CUDA Graph. |
| `tools/bench_vision.py` | Szybki test detektorów na pliku wideo lub sekundzie. |
| `tools/check_js.ps1` | Składnia wszystkich modułów JS przez `node --check` (kopie `.mjs`). |
| `tools/dev_proxy.py` | HTTP → HTTPS do testów UI, `http://127.0.0.1:8090`. |
| `tools/e2e.py` | End-to-end przez API: logowanie TOTP, reporter, upload, analiza, approve, pobranie. |
| `tools/live_test.py` | Publikuje plik do MediaMTX jako źródło RTSP, uruchamia sesję i mierzy opóźnienie. |
| `tools/show_plan.py` | Podgląd planu ostatniego zadania redaktora. |
| `tools/test_totp.py` | Bieżący kod TOTP konta testowego z `testdata/e2e_state.json`; tylko lokalnie. |

#### Zależności binarne w `tools/`

| Ścieżka | Opis |
|---|---|
| `tools/ffmpeg/bin/ffmpeg.exe`, `ffprobe.exe`, `ffplay.exe` | lokalny FFmpeg; `config.py` wybiera go automatycznie, jeśli `ANON_FFMPEG` nie zostało nadpisane. |
| `tools/ffmpeg/LICENSE.txt`, `doc/` | licencja i dokumentacja FFmpeg. |
| `tools/mediamtx/mediamtx.exe` | lokalny serwer RTSP uruchamiany przez aplikację, jeśli port 8554 jest wolny. |
| `tools/mediamtx/mediamtx.yml` | lokalna konfiguracja MediaMTX. |
| `tools/mediamtx/auto.crt`, `auto.key`, `LICENSE` | certyfikat lokalny i licencja MediaMTX. |

### `deploy/` – konfiguracja wdrożenia

| Plik | Opis |
|---|---|
| `deploy/Caddyfile` | TLS 1.2/1.3 z wewnętrznym CA, HSTS, kompresja, limit body 20 GB, reverse proxy do `app:8000`, przekierowanie HTTP → HTTPS. Dla domeny publicznej zmień `tls internal` i adresy. |
| `deploy/mediamtx.yml` | RTSP na 8554, tylko TCP/UDP RTSP, wyłączone RTMP/HLS/WebRTC/SRT/API, konta publikacji i odbioru, ścieżka `anon` tylko do odczytu dla odbiorcy. |

### `models/` – modele runtime

Katalog jest ignorowany przez git i wymagany do działania analizy. Zawiera m.in.:

* `face_detection_yunet_2023mar.onnx` – detekcja twarzy,
* `face_recognition_sface_2021dec.onnx` – rozpoznanie reportera,
* `ch_PP-OCRv4_det_infer.onnx` – detekcja tekstu,
* `yolo-v9-t-640-license-plates-end2end.onnx` – tablice,
* `sherpa-onnx-pyannote-segmentation-3-0/model.onnx` – diaryzacja,
* `3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx` – osadzenia mówców,
* `whisper/` – model faster-whisper pobrany przez CLI.

Modele pobiera `python -m app.cli models`. Aplikacja działa offline po ich pobraniu;
przy braku modeli start może się udać, ale analiza nie będzie działać.

### `data/` – dane runtime

Katalog jest ignorowany przez git i zawiera dane wrażliwe. Jego zawartość zależy
od wdrożenia:

```
data/
├── anonimizator.db        SQLite (+ -wal, -shm)
├── master.key             32-bajtowy klucz główny (jeśli brak ANON_MASTER_KEY_FILE)
├── certs/
│   ├── server.crt         certyfikat TLS
│   └── server.key         klucz TLS
├── rtsp.json              wygenerowane hasła RTSP, jeśli nie podano ich w env
├── mediamtx.yml           wygenerowana konfiguracja MediaMTX
├── PIERWSZE_LOGOWANIE.txt tymczasowe hasło admina (usuwane po zmianie hasła)
├── gpu_crashes.json       liczniki awarii GPU (tworzone po błędach)
└── vault/
    ├── <job_id>/
    │   ├── <media_id>.orig.enc
    │   ├── <media_id>.proxy.enc
    │   ├── <media_id>.plan.enc
    │   └── <media_id>.result.enc
    └── reporters/
        └── <reporter_id>/
            ├── photo0.enc …
            └── embeddings.enc
```

Wszystkie pliki w `vault/` są szyfrowane AES-256-GCM. Klucz główny opakowuje
klucze zadań (DEK); zniszczenie DEK czyni dane nieczytelnymi nawet przed usunięciem
plików.

### `work/` – dane tymczasowe

Katalog na odszyfrowane pliki robocze. Jest czyszczony przy starcie i po każdym
etapie analizy/renderowania. W Dockerze zastępuje go `tmpfs` (`/dev/shm/anon`),
aby dane nie trafiały na trwały dysk. Nie umieszczaj `work/` w folderze
synchronizowanym z chmurą.

### `testdata/` – dane testowe

Zawiera przykładowe media, wyniki benchmarków, zdjęcia, pliki audio i artefakty
audytów (`testdata/audit_eng/`, `testdata/e2e_state.json`). To **nie jest** część
aplikacji runtime. `testdata/e2e_state.json` może zawierać hasła i sekrety TOTP
kont testowych – nie publikuj go i nie używaj na produkcji.

---

## Jak edytować i rozwijać projekt

### Zasady ogólne

* Kod backendu jest w `app/`; trasy dodawaj w `app/api/`, logikę w `app/engine/`.
* Każde żądanie zmieniające stan do `/api/*` musi przechodzić przez `api()` w
  `web/js/core.js`, bo tylko ono dodaje nagłówek CSRF.
* Nowe trasy chronione dodawaj z zależnością `auth.require_role(...)` lub
  `auth.current_user`.
* Operacje istotne bezpieczeństwowo (logowanie, zmiany planu, pobrania, retencja,
  administracja) powinny wywoływać `audit(...)`.
* Komunikaty błędów dla użytkownika pisz po polsku; szczegóły techniczne zostawiaj
  w logach serwera.
* Nie commituj `data/`, `work/`, `secrets/`, `.env`, modeli ani binariów.

### Dodanie nowej trasy API

1. Wybierz lub utwórz plik w `app/api/`.
2. Zdefiniuj `router = APIRouter(prefix=..., tags=[...])`.
3. Dodaj funkcję z `Depends(auth.current_user)` lub `Depends(auth.require_role("..."))`.
4. Zapisz zmiany przez `db_session()` / `get_db` i dodaj `audit(...)`.
5. Podepnij router w `app/main.py` w pętli `app.include_router(...)`.
6. Dodaj wywołanie w `web/js/core.js`/widoku, przetestuj CSRF i role.

### Dodanie nowego widoku SPA

1. Utwórz `web/js/views/nowy.js` eksportujący funkcję widoku.
2. Dodaj trasę w `routes` w `web/js/app.js` (regex, rola, opcjonalnie `nav`).
3. Dodaj pozycję nawigacji i tłumaczenia w `web/i18n/pl.json`.
4. Pamiętaj o `cleanup` zwracanym przez widok (interval, event listenery).
5. Uruchom `tools\check_js.ps1` i `python -m pytest tests/test_frontend.py`.

### Dodanie modelu

1. Dopisz wpis do `REGISTRY` w `app/engine/models.py` (plik, URL/archiwum, licencja,
   opis).
2. Wywołaj `ensure_model()`/`ensure_all()` lub dodaj logikę do `models`.
3. Jeśli model wymaga nowego detektora, dodaj go w `app/engine/vision.py` za wspólnym
   interfejsem.
4. Zaktualizuj `app/engine/warmup.py`, aby model był rozgrzewany przy starcie.
5. Zaktualizuj tabelę licencji w tym README.

### Dodanie parametru strojenia

1. Dodaj klucz i wartość domyślną do `DEFAULT_TUNABLES` w `app/config.py`.
2. Jeśli parametr ma walidację, dopisz ją w `PUT /api/admin/settings`
   (`app/api/admin_routes.py`).
3. Dodaj pole w `web/js/views/admin.js` i tłumaczenie `tun.*` w `pl.json`.
4. Użyj `get_tunables(s)` w miejscu obliczeń.

### Dodanie kategorii PII

1. Dopisz kategorię do `CATEGORIES` w `app/engine/pii.py`.
2. Dodaj detekcję/reguły i etykietę.
3. Dodaj klucz do `DEFAULT_TUNABLES["pii_categories"]`.
4. Dodaj tłumaczenie `pii.*` i checkbox w panelu administracji.
5. Dodaj test w `tests/test_pii.py`.

### Zmiany w bazie

Baza jest tworzona przez `Base.metadata.create_all()` w `init_db()`. Projekt nie
używa pełnego systemu migracji – dla nowych kolumn SQLite dopisz prostą migrację
`ALTER TABLE` w `init_db()` (wzorem `totp_last_step` i `provisioned_by`).
Nie usuwaj istniejących tabel/kolumn bez osobnej migracji danych.

### Plan maskowania – struktura

Plan jest szyfrowanym JSON-em i jedynym wejściem renderera. Najważniejsze pola:

* `version`, `fps`, `width`, `height`, `duration_s`, `frames`,
* `config` – FACE/TXT/VOICE i `show_pseudonyms`,
* `reporter` – profil, mówca, propozycja, potwierdzenie,
* `tracks` – ścieżki `face`/`plate`/`text`/manualne; `state`:
  `masked`, `unmasked`, `reporter`; `source`: `auto`/`manual`;
  `keyframes` z `t` i `box`; `pseudonym`, `conf`, `review`, `resolved`,
* `speakers`, `turns`, `words` – diaryzacja i transkrypcja,
* `mute` – wyciszenia słów i zakresów,
* `flags` – pozycje do przeglądu i pozostałości po renderowaniu,
* `default_voice` – parametry modyfikacji głosu.

Pseudonimy są stabilne w obrębie pliku: `OSOBA-01`, `TABLICA-01`, `TEKST-01`,
`RĘCZNA-01`, `REPORTER`. Automatycznych ścieżek nie można usunąć – można je
odmaskować, co jest zapisywane w audycie.

### Statusy

* **Job**: `przesłane`, `w kolejce`, `analiza`, `do przeglądu`, `renderowanie`,
  `gotowe`, `błąd`, `wygasłe`, `przerwane` (live).
* **Media**: `przesyłanie`, `walidacja`, `przesłane`, `odrzucony`, `w kolejce`,
  `analiza`, `do przeglądu`, `zatwierdzone`, `renderowanie`, `gotowe`, `błąd`,
  `wygasłe`, `oryginał` (segmenty live).
* **Recovery**: `oczekuje`, `zatwierdzony`, `odrzucony`, `wygasły`, `pobrany`.

Jeśli dodajesz status, zaktualizuj mapowanie w `refresh_job_status()` w
`app/worker.py`, etykiety `status.*` w `pl.json` i widoki, które filtrują statusy.

### Testowanie po zmianach

```powershell
.\.venv\Scripts\python.exe -m pytest
.\tools\check_js.ps1
```

Testy nie uruchamiają pełnego serwera na produkcyjnych danych – `conftest.py`
tworzy tymczasowe katalogi. Testy frontendu wymagają Node.js; bez Node.js test
składni jest pomijany.

---

## Bezpieczeństwo, retencja i audyt

### Uwierzytelnianie i sesje

* Hasła: **Argon2id** (parametry domyślne OWASP), minimalna długość 12 znaków.
* Drugi składnik: **TOTP** (RFC 6238), okno ±30 s, ochrona przed powtórnym użyciem
  tego samego kroku czasowego.
* 10 jednorazowych kodów awaryjnych, przechowywanych jako skróty Argon2id.
* 5 nieudanych prób hasła lub TOTP → blokada 15 minut i unieważnienie sesji.
* Sesja dwustopniowa: etap `password` → etap `full`; cookie `anon_session`
  (`HttpOnly`, `SameSite=Strict`, `Secure` zależnie od konfiguracji).
* Bezczynność 30 minut; żądania tła z `X-Background: 1` nie przedłużają sesji.
* Role: `redaktor`, `uprawniony`, `admin`; brak roli = brak dostępu.

### Szyfrowanie

* **AES-256-GCM** dla plików i metadanych wrażliwych.
* Klucz główny 32 B (`data/master.key` lub `ANON_MASTER_KEY_FILE`) opakowuje
  losowe klucze zadań (DEK).
* Pliki szyfrowane segmentami po 1 MiB; każdy segment ma unikalny nonce i AAD
  zawierający kontekst oraz numer segmentu. Umożliwia to streaming i `Range`
  bez odszyfrowywania całości oraz utrudnia przestawianie segmentów.
* Profile reporterów: zdjęcia i osadzenia twarzy mają osobny klucz i AAD.
* Po zniszczeniu klucza (`destroy_key`) dane są natychmiast nieczytelne
  (crypto-shredding), nawet jeśli pliki fizycznie jeszcze istnieją.

### Retencja

* Domyślnie **24 h**, konfigurowalne w zakresie **5 s – 7 dni**.
* Dla plików termin jest liczony od zakończenia analizy; dla transmisji od
  zakończenia sesji; zadania z błędem/przerwane również dostają termin.
* Po terminie: najpierw zniszczenie klucza, potem usunięcie plików.
* Nieudane usunięcie (np. plik zablokowany w Windows) jest ponawiane.
* Porzucone uploady (`przesłane` bez startu) wygasają po 24 h.
* `work/` jest czyszczony przy starcie i po etapach; w Dockerze jest w RAM.
* Ostrzeżenie przy starcie, jeśli `data/` lub `work/` leży w folderze
  synchronizowanym z chmurą (OneDrive, Dropbox, Google Drive, iCloud).

### Dziennik audytu

* Tabela `audit_log` jest tylko do dopisywania; triggery SQLite blokują `UPDATE`
  i `DELETE`.
* Każdy wpis zawiera `prev_hash` i `hash` (SHA-256 z poprzedniego skrótu, czasu,
  użytkownika, akcji, obiektu i szczegółów).
* `python -m app.cli verify-audit` oraz panel administracji sprawdzają łańcuch.
* Audytowane są m.in. logowania, zmiany haseł/2FA, tworzenie kont, zmiany planu,
  zatwierdzenia, pobrania (także częściowe), retencja, odzyskiwanie i zmiany ustawień.

### Nagłówki i ochrona przeglądarki

* CSP bez skryptów inline (`default-src 'self'`, `script-src 'self'`).
* `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, restrykcyjne `Permissions-Policy`.
* HSTS przy HTTPS.
* `Cache-Control: no-store` dla API i `no-cache` dla `/static/`.
* CSRF przez wymagany nagłówek `X-Requested-With: anonimizator`.
* Brak telemetrii i usług chmurowych.

### Transmisje

* Tylko jedna sesja naraz.
* Fail-closed: brak wyniku analizy = czarna klatka / cisza.
* Watchdog: obraz nie odpowiada > 1 s → zaciemnienie; opóźnienie audio/analizy
  > 12 s → fail-closed.
* Ręczny blackout i maski działają natychmiast.
* Wyjście RTSP wymaga hasła odbiorcy; publikacja tylko systemowa.
* Po zakończeniu sesji nagranie i segmenty oryginału są szyfrowane i objęte retencją.

---

## Testy, narzędzia i diagnostyka

### Testy

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m pytest tests/test_api_auth.py -q
.\tools\check_js.ps1
```

`pytest.ini` wskazuje `tests/`. Testy nie wymagają GPU, ale testy silnika mogą
wymagać modeli lub być pomijane zależnie od środowiska.

### CLI administracyjne

```powershell
.\.venv\Scripts\python.exe -m app.cli models
.\.venv\Scripts\python.exe -m app.cli check
.\.venv\Scripts\python.exe -m app.cli create-user jan redaktor
.\.venv\Scripts\python.exe -m app.cli create-user anna uprawniony
.\.venv\Scripts\python.exe -m app.cli create-user admin2 admin
.\.venv\Scripts\python.exe -m app.cli verify-audit
```

`create-user` wypisuje hasło tymczasowe; użytkownik musi je zmienić przy pierwszym
logowaniu i skonfigurować TOTP.

### Testy end-to-end i live

```powershell
.\.venv\Scripts\python.exe tools\e2e.py testdata\test720.mp4
.\.venv\Scripts\python.exe tools\live_test.py
```

Wymagają działającego serwera, kont testowych i (dla live) MediaMTX. Stan testów
może być zapisany w `testdata/e2e_state.json`; traktuj go jak sekret.

### Typowe problemy

| Objaw | Przyczyna / rozwiązanie |
|---|---|
| `Brak modeli` przy starcie | Uruchom `python -m app.cli models`; sprawdź `ANON_MODELS_DIR` i połączenie sieciowe przy pierwszym pobieraniu. |
| Brak CUDA / wolne przetwarzanie | Sprawdź sterownik NVIDIA, `python -m app.cli check`, `ANON_USE_GPU`; aplikacja może działać na CPU. |
| `503 Modele są jeszcze wczytywane` przy starcie live | Poczekaj do ok. minuty; warmup ładuje modele sekwencyjnie. |
| Ostrzeżenie certyfikatu | Zaufaj certyfikatowi z `data/certs` lub podmień go na certyfikat CA. |
| `403 Brak nagłówka żądania aplikacji` | Brak `X-Requested-With: anonimizator`; używaj `api()` z `core.js`. |
| `401 Sesja wygasła` | Minęło 30 min bezczynności; zaloguj się ponownie. |
| `423 Konto zablokowane` | 5 nieudanych prób; odczekaj 15 min lub administrator może odblokować konto. |
| `410 Zadanie wygasło` | Minął termin retencji; klucz został zniszczony, dane są nieczytelne. |
| `409 Plan został zmieniony w innym oknie` | Ktoś zapisał nowszą wersję; odśwież edytor. |
| Transmisja nie startuje | Sprawdź, czy `tools/mediamtx/mediamtx.exe` istnieje, port 8554 jest wolny i nie trwa inna sesja. |
| Brak miejsca | Sprawdź `data/`, `work/`, `models/`; worker zgłasza błąd dysku. |
| Restart po awarii GPU | `run.ps1` uruchamia serwer ponownie po kodzie 75; zadania są wznawiane, live oznaczany jako przerwany. |

### Logi

Logi trafiają na standardowe wyjście procesu (konsola / `docker compose logs`).
Dodatkowo w katalogu głównym mogą pojawić się `install.log`, `models.log`,
`cublas.log` – są to artefakty instalacji i diagnostyki, nie źródła aplikacji.

---

## Modele i licencje

| Model | Zastosowanie | Licencja |
|---|---|---|
| YuNet 2023mar (OpenCV Zoo) | detekcja twarzy | MIT |
| SFace 2021dec (OpenCV Zoo) | rozpoznanie twarzy reportera | Apache-2.0 |
| PP-OCRv4 det (PaddleOCR, ONNX z RapidOCR) | detekcja tekstu | Apache-2.0 |
| YOLOv9-t license plates (open-image-models) | detekcja tablic | MIT |
| Whisper large-v3-turbo (OpenAI, CTranslate2) | rozpoznawanie mowy | MIT |
| pyannote segmentation 3.0 (ONNX, sherpa-onnx) | diaryzacja | MIT |
| 3D-Speaker ERes2Net base | osadzenia mówców | Apache-2.0 |
| spaCy `pl_core_news_sm` / `en_core_web_sm` | NER | GPL-3.0 (pl) / MIT (en), używane bez modyfikacji, lokalnie |

Biblioteki: FastAPI (MIT), OpenCV (Apache-2.0), ONNX Runtime (MIT), CTranslate2 (MIT),
faster-whisper (MIT), sherpa-onnx (Apache-2.0), Praat/parselmouth (GPL-3.0),
FFmpeg (LGPL/GPL – zależnie od builda), MediaMTX (MIT), SQLAlchemy (MIT),
cryptography (Apache/BSD), Caddy (Apache-2.0).

Przed wdrożeniem komercyjnym zweryfikuj warunki licencji modeli i builda FFmpeg
oraz sposób dystrybucji aplikacji.

---

## Ograniczenia i uwagi wdrożeniowe

* Skuteczność automatycznego wykrywania **nie wynosi 100%** – dlatego każdy wynik
  pliku wymaga przeglądu i zatwierdzenia. Pozycje niepewne są wyróżnione.
* W transmisji na żywo wszystkie głosy poza reporterem dostają jeden wspólny,
  losowy zestaw parametrów; rozróżnianie mówców w oknach 5 s byłoby zbyt zawodne.
* Dla języków innych niż PL/EN fragment jest oznaczany do przeglądu.
* Model Whisper i modele ONNX są pobierane z internetu przy pierwszym użyciu;
  po pobraniu aplikacja działa lokalnie.
* Karta NVIDIA jest zalecana; fallback CPU działa, ale jest znacznie wolniejszy
  i może nie spełniać wymagań czasu rzeczywistego dla live.
* Administrator nie ma dostępu do treści; nie należy obchodzić tego przez
  bezpośredni dostęp do `data/vault` – klucze i pliki są tam chronione.
* Klucz główny jest krytyczny: jego utrata uniemożliwia odczyt sejfu. W produkcji
  trzymaj go poza wolumenem z bazą i rób bezpieczne kopie.
* Samopodpisany certyfikat jest wyłącznie do wdrożenia lokalnego; w sieci firmowej
  użyj certyfikatu z CA.
* Przed wdrożeniem zmień domyślne hasła RTSP i wszystkie sekrety z `.env`.
* Nie uruchamiaj narzędzi audytowych na danych produkcyjnych – część z nich tworzy
  konta, zadania i pliki testowe.

---

## Artefakty runtime i pliki niezwiązane z aplikacją

W katalogu projektu mogą występować pliki, które **nie są źródłami aplikacji**.
Nie edytuj ich i nie traktuj jako części systemu:

| Ścieżka | Charakter |
|---|---|
| `data/` | runtime: baza, sejf, klucz główny, certyfikaty, sekrety RTSP, notatka pierwszego logowania. |
| `work/` | runtime: tymczasowe odszyfrowane pliki, czyszczone automatycznie. |
| `models/` | runtime: pobrane modele; wymagane, ale nie są kodem. |
| `tools/ffmpeg/`, `tools/mediamtx/` | runtime: binaria i konfiguracje zewnętrznych narzędzi. |
| `.venv/`, `.pytest_cache/`, `__pycache__/` | lokalne środowisko i cache Pythona. |
| `out/` | **niezwiązane artefakty Java** – skompilowane klasy `.class` z innych projektów; aplikacja Python ich nie używa. |
| `.vscode/settings.json` | zawiera wyłącznie ustawienie debugowania Java (`java.debug.settings.onBuildFailureProceed`); nie konfiguruje aplikacji. |
| `cublas.log`, `install.log`, `models.log` | generowane logi instalacji, pobierania modeli i CUDA; diagnostyka, nie źródła. |
| `testdata/` | dane testowe, benchmarki i artefakty audytów; `e2e_state.json` może zawierać sekrety testowe. |
| `secrets/` | klucz główny do Dockera; ignorowany przez git, nigdy nie publikuj. |

Jeśli w repozytorium lub katalogu roboczym pojawiają się dodatkowo katalogi
`Lab1`, `Lab4`, `SamochodGUI`, `lab2`, `labb3`, `po2025`, pliki `.idea/` albo
`Projekty.txt`, są to pozostałości innego projektu Java i **nie należą do
Anonimizatora**. Nie mieszaj ich z kodem aplikacji ani nie dodawaj do dokumentacji
wdrożeniowej.

---

## Szybka ściąga

```powershell
# Windows – pierwszy raz
.\setup.ps1
.\run.ps1
# https://localhost:8443

# Diagnostyka
.\.venv\Scripts\python.exe -m app.cli check
.\.venv\Scripts\python.exe -m app.cli verify-audit

# Testy
.\.venv\Scripts\python.exe -m pytest
.\tools\check_js.ps1

# Docker
docker compose up -d --build
docker compose exec app python -m app.cli models
docker compose exec app cat /data/PIERWSZE_LOGOWANIE.txt
```

W razie wątpliwości zacznij od `app/main.py` (start aplikacji), `app/worker.py`
(przetwarzanie), `app/engine/plan.py` (plan maskowania) i `web/js/app.js` (routing
interfejsu).
