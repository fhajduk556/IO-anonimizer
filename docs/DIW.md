> Wersja Markdown dokumentacji inżynierii wymagań (v1.2), przekonwertowana z PDF. Rysunki w katalogu `docs/img/`. W razie rozbieżności wiążąca jest wersja zaakceptowana przez prowadzącego (PDF).

Inżynieria Oprogramowania, ćwiczenia projektowe, Grupa z10

# Dokumentacja inżynierii wymagań

**Projekt: System anonimizacji materiałów wideo i audio (Anonimizator multimediów) dla ReportersWatch Sp. z o.o.**

**Klient:** ReportersWatch Sp. z o.o., Karol Wiśniewski, Kierownik Działu Produkcji Wideo  

**Zespół:** 3 osoby (skład w rozdziale 2)  

**Termin realizacji:** 28.01.2027  

**Prowadzący:** Andrzej Matiolański  

**Wersja dokumentu:** 1.2  

## 1. Wstęp

### 1.1. Cel dokumentu

Dokument opisuje wymagania wobec systemu do automatycznej anonimizacji (pseudonimizacji) materiałów wideo i audio, zamówionego przez firmę ReportersWatch Sp. z o.o. Stanowi podstawę do planowania prac zespołu, projektu architektury, implementacji oraz testów akceptacyjnych. Struktura dokumentu odpowiada typowym elementom dokumentacji wymagań opisanym przez Sommerville’a [1] oraz normę ISO/IEC/IEEE 29148 [2].

### 1.2. Treść zamówienia klienta

Klient produkuje i dystrybuuje materiały wideo: nagrania reporterskie, szkoleniowe oraz transmisje wydarzeń na żywo. Coraz częściej w publikowanych materiałach pojawiają się osoby postronne i dane osobowe, a ręczna anonimizacja jest zbyt czasochłonna i podatna na błędy. Klient poszukuje wykonawcy systemu, który automatycznie usunie z nagrań informacje pozwalające zidentyfikować osoby, zarówno w obrazie (twarze, tablice rejestracyjne, dane widoczne na ekranie), jak i w dźwięku (dane osobowe wypowiadane przez rozmówców oraz sam głos).

Anonimizacja ma być skuteczna także wobec prób odtworzenia tożsamości. Uprawnione osoby mają mieć możliwość kontrolowanego odzyskania oryginalnego materiału w uzasadnionych przypadkach. System ma obsługiwać również transmisje na żywo. Ostateczną decyzję o publikacji zawsze podejmuje redaktor, dlatego istotna jest możliwość przejrzenia i poprawienia wyników przed wydaniem materiału.

### 1.3. Zakres systemu

System jest aplikacją webową z polskim interfejsem, wdrażaną lokalnie (on-premise) na serwerze z kartą graficzną GPU w infrastrukturze klienta. Zalogowany redaktor (logowanie z drugim składnikiem, 2FA) przesyła do 10 plików MP4, MOV lub MP3 (każdy do 30 minut, w rozdzielczości od 720p do 4K) albo uruchamia przetwarzanie transmisji RTSP na żywo. Wybiera, co ma zostać pseudonimizowane: twarze (FACE), tekst w kadrze wraz z tablicami rejestracyjnymi (TXT) oraz głos (VOICE), i wskazuje reportera, którego system rozpoznaje na podstawie zdjęć.

System wykrywa i śledzi obiekty do zamaskowania, rozpoznaje mowę w języku polskim i angielskim, wycisza wypowiadane dane osobowe oraz modyfikuje głosy wszystkich osób poza reporterem. Przed wydaniem pliku redaktor przegląda wynik, poprawia go i zatwierdza. Oryginały i dane potrzebne do odtworzenia są szyfrowane (AES-256) i przechowywane lokalnie przez skonfigurowany czas (od 5 sekund do 7 dni). Osoba uprawniona może w kontrolowany sposób odzyskać oryginał. System prezentuje statystyki dla pliku i globalne.

Poza zakresem projektu są: publikacja i dystrybucja materiałów (system wydaje plik lub strumień, ale go nie publikuje), montaż i edycja treści (cięcie, korekcja barwna), anonimizacja cech innych niż twarz, tekst i głos (sylwetka, ubiór, tatuaże, charakterystyczne otoczenie, treść wypowiedzi poza zdefiniowanymi kategoriami danych osobowych), języki nagrań inne niż polski i angielski, formaty inne niż MP4, MOV i MP3, protokoły transmisji inne niż RTSP, aplikacje mobilne, usługi chmurowe, integracja z systemami redakcyjnymi (CMS, MAM), rozpoznawanie tożsamości osób innych niż reporter oraz ocena zgodności publikacji z prawem (odpowiedzialność za publikację pozostaje przy redaktorze).

### 1.4. Założenia przyjęte przy interpretacji ustaleń

Ustalenia z klientem były zwięzłe. Tam, gdzie wymagały doprecyzowania, zespół przyjął poniższe założenia.

| Ustalenie z klientem | Przyjęta interpretacja |
|---|---|
| Format aplikacji: dowolny (web, standalone) | Aplikacja webowa uruchamiana lokalnie (on-premise) poleceniem docker compose na serwerze klienta z kartą GPU. Użytkownicy łączą się przeglądarką w sieci lokalnej. Materiały nie opuszczają serwera i nie trafiają do usług chmurowych. Powody: modele wymagają GPU, materiały zawierają dane osobowe, a klient żąda szyfrowania lokalnego. |
| Wynik: plik(i), RTSP | Dla plików wynikiem jest plik (lub kilka plików, po jednym na plik wejściowy). Dla transmisji wynikiem jest strumień RTSP udostępniany przez serwer RTSP systemu, z opcjonalnym zapisem do pliku. |
| Maksymalna długość: 30 min | Limit dotyczy każdego pliku i pojedynczej sesji transmisji (po 30 min sesja jest zamykana, redaktor może od razu uruchomić kolejną). Dodatkowo przyjęto limit 20 GB na plik (30 min w 4K H.265 to zwykle 6 do 12 GB). |
| Rozdzielczość: od 720p do 4K | Pliki: od 1280×720 do 3840×2160 (obowiązkowo). Transmisje: 720p i 1080p obowiązkowo, 4K jako funkcja opcjonalna zależna od sprzętu (przetwarzanie 4K w czasie rzeczywistym wymaga mocniejszego GPU). |
| Języki: polski i angielski | Dotyczy języka nagrań (rozpoznawanie mowy). Język jest wykrywany automatycznie, także gdy w jednym nagraniu występują oba. Fragment w innym języku jest oznaczany do ręcznej weryfikacji, a głos w nim nadal jest modyfikowany. |
| Interfejs: w języku polskim | Wszystkie teksty, komunikaty i raporty są po polsku. Teksty przechowywane w plikach tłumaczeń, aby dodanie angielskiego nie wymagało zmian w kodzie. |
| Transmisja: opóźnienie do 15 s | Całkowite opóźnienie od wejścia do wyjścia wynosi najwyżej 15 s (95. percentyl), w tym okno interwencji redaktora (domyślnie 3 s). Gdy system nie nadąża, przechodzi w tryb fail-closed: zaciemnia obraz i wycisza dźwięk, zamiast wypuszczać niezanonimizowany materiał. |
| Tożsamość wszystkich osób poza reporterem | Maskowane są wszystkie twarze poza twarzą reportera, a głos każdego mówcy poza reporterem jest modyfikowany. Jeżeli reporter nie został wskazany, chronione są wszystkie osoby. W razie wątpliwości co do rozpoznania reportera system maskuje twarz i oznacza ją do przeglądu (błąd w tę stronę jest bezpieczny). |
| Reporter: identyfikacja za pomocą zdjęć | Profil reportera zawiera 3 do 10 zdjęć referencyjnych, z których system wylicza wzorce twarzy. Zdjęcia nie zawierają informacji o głosie, dlatego głos reportera wskazuje redaktor, a system proponuje wybór na podstawie zbieżności czasowej wypowiedzi z obecnością twarzy reportera w kadrze. Przetwarzanie danych biometrycznych reportera wymaga jego zgody (art. 9 RODO). |
| Pseudonimizacja odwracalna | Każdy zamaskowany obiekt otrzymuje pseudonim (np. OSOBA-03), a oryginał i plan maskowania trafiają do szyfrowanego sejfu. Odzyskanie oryginału polega na jego odszyfrowaniu w kontrolowanej procedurze. Sam plik wynikowy nie zawiera informacji pozwalających odtworzyć oryginał (maski są nieodwracalne). Prawnie jest to pseudonimizacja (art. 4 pkt 5 RODO), więc dane w sejfie pozostają danymi osobowymi. |
| Szyfrowanie danych lokalnie (AES-256) | Wszystkie pliki na dysku serwera (oryginały, wyniki, podglądy, zdjęcia reportera, plany maskowania, transkrypcje) są szyfrowane algorytmem AES-256-GCM z osobnym kluczem dla każdego zadania. Komunikacja z przeglądarką odbywa się wyłącznie przez HTTPS. |
| Skuteczność: twarze 97%, tablice 95%, tekst 95%, WER 90% | Progi mierzone na zestawie testowym zespołu (rozdział 11). Dla obrazu jest to odsetek obiektów pokrytych maską. „WER 90%” zinterpretowano jako dokładność rozpoznawania mowy co najmniej 90%, czyli WER najwyżej 10%. |
| Interfejs GUI: WCAG 2.1 (AA) | Poziom AA dla wszystkich ekranów, w tym edytora przeglądu i konsoli transmisji. Weryfikacja narzędziem axe-core, testem klawiatury i kontrastu. |
| Logowanie: 2FA | Login i hasło oraz jednorazowy kod TOTP z aplikacji uwierzytelniającej (RFC 6238), z kodami awaryjnymi. Wybrano TOTP, bo działa bez poczty e-mail i dostępu do Internetu. |
| Retencja danych: konfiguracja od 5 s do 7 dni | Administrator ustawia czas przechowywania osobno dla plików i dla transmisji (domyślnie 24 h). Po jego upływie usuwany jest klucz zadania, a następnie pliki. Statystyki (same liczby) nie zawierają danych osobowych i są zachowywane. |
| Konfiguracja: FACE, TXT, VOICE (pola wyboru) | Trzy pola wyboru na zadanie. TXT obejmuje tablice rejestracyjne i pozostały tekst w kadrze (podopcje), VOICE obejmuje wyciszanie wypowiadanych danych osobowych i modyfikację głosu (podopcje). Domyślnie wszystko jest włączone. Co najmniej jedno pole musi być zaznaczone. |
| Statystyki: dla pliku i globalne (ile słów usunięto, wydajność, ilość przetworzonych danych) | Dwa widoki statystyk wybierane polami wyboru. „Usunięte słowa” to słowa wyciszone w dźwięku. Dodatkowo liczone są zamaskowane obiekty obrazu. |
| Śledzenie obiektu do maskowania | Wykryte obiekty są śledzone między klatkami, a maska podąża za obiektem. Luki w detekcji do 1 s są uzupełniane predykcją ruchu. |
| Decyzja redaktora (z zamówienia) | Plik wynikowy można pobrać dopiero po jawnym zatwierdzeniu przez redaktora. W transmisji, gdzie przegląd z góry nie jest możliwy, redaktor ma konsolę z przyciskiem awaryjnego zaciemnienia. |
| Rodzaj maski | Pełne, nieprzezroczyste zamalowanie. Rozmycie i pikselizacja bywają odwracalne metodami uczenia maszynowego, co przeczyłoby wymaganiu odporności na odtworzenie tożsamości. |
| Użytkownicy i zasoby | Do 20 kont, do 5 użytkowników pracujących jednocześnie, jedna sesja transmisji naraz. Zadania plikowe są przetwarzane w kolejce, po jednym na GPU, a transmisja ma priorytet. |
| Odzyskiwanie oryginału | Wniosek osoby z rolą Uprawniony wraz z uzasadnieniem, potwierdzenie kodem TOTP, zatwierdzenie przez Administratora (zasada dwóch osób), jednorazowy link ważny 15 minut i wpis w dzienniku audytu. |

## 2. Członkowie zespołu

### 2.1. Macierz kompetencji zespołu

Macierz obejmuje kompetencje kluczowe dla tego projektu. Zespół uzupełnia ją zgodnie ze stanem faktycznym: w nagłówkach wpisuje imiona i nazwiska, a w komórkach poziom każdej osoby. Skala: Posiada, Posiada (podstawy), Nie posiada.

| Kompetencje | Członek 1 Sebastian Salach | Członek 2 Kacper Gorzko | Członek 3 Franciszek Hajduk |
|---|---|---|---|
| Frontend (HTML, CSS, JavaScript, React) | Posiada | Nie posiada | Nie posiada |
| Dostępność interfejsów (WCAG 2.1) | Posiada | Nie posiada | Nie posiada |
| Backend (Python, REST API) | Posiada (podstawy) | Posiada | Posiada (podstawy) |
| Bazy danych (SQL) | Posiada (podstawy) | Posiada | Posiada (podstawy) |
| Widzenie komputerowe (OpenCV, detekcja i śledzenie obiektów) | Nie posiada | Posiada (podstawy) | Posiada |
| Uczenie maszynowe w praktyce (PyTorch, ONNX, uruchamianie gotowych modeli) | Nie posiada | Posiada (podstawy) | Posiada |
| Przetwarzanie mowy i tekstu (ASR, diaryzacja, rozpoznawanie nazw własnych) | Nie posiada | Posiada (podstawy) | Posiada |
| Przetwarzanie audio i wideo (FFmpeg, kodeki, RTSP) | Nie posiada | Posiada | Posiada |
| Kryptografia i bezpieczeństwo aplikacji (AES, 2FA, zarządzanie kluczami) | Posiada (podstawy) | Posiada | Posiada (podstawy) |
| Wdrożenie (Linux, Docker, GPU/CUDA) | Posiada (podstawy) | Posiada | Posiada (podstawy) |
| Ochrona danych osobowych (RODO) | Posiada | Nie posiada | Posiada (podstawy) |
| Znajomość UML | Posiada | Nie posiada | Posiada (podstawy) |
| Testowanie oprogramowania (w tym ocena jakości modeli) | Posiada | Posiada | Posiada (podstawy) |

### 2.2. Proponowany podział ról

Podział zakłada, że po uzupełnieniu macierzy zespół może zamienić osoby między rolami. Role dobrano tak, aby każdy moduł miał jednego właściciela, a punkty styku (plan maskowania, interfejsy modułów) były opisane w tym dokumencie.

| Rola | Zakres odpowiedzialności | Osoba |
|---|---|---|
| Frontend, UX i dostępność | Interfejs w języku polskim zgodny z WCAG 2.1 AA: formularz zadania, edytor przeglądu (podgląd, nakładka masek, oś czasu, transkrypcja), konsola transmisji, statystyki, administracja. Testy GUI i dostępności. Diagramy UML i redakcja dokumentacji. | Członek 1 |
| Backend, bezpieczeństwo i wdrożenie | API, logowanie z 2FA, role, sejf kluczy i szyfrowanie AES-256, retencja, odzyskiwanie oryginału, dziennik audytu, statystyki, kolejka zadań, serwer RTSP, Docker Compose z GPU. Testy bezpieczeństwa i obciążeniowe. | Członek 2 |
| Przetwarzanie obrazu i dźwięku (ML) | Detekcja i śledzenie twarzy, tablic i tekstu, rozpoznawanie reportera, rozpoznawanie mowy, diaryzacja, wykrywanie danych osobowych, modyfikacja głosu, renderer i pipeline transmisji. Zestawy testowe i pomiar skuteczności (NF-01 do NF-10). | Członek 3 |

Uwaga: rola 3 jest najbardziej obciążona. Jeżeli po uzupełnieniu macierzy okaże się, że osoba z kompetencjami audio ma mniej pracy, moduł dźwięku (ASR, dane osobowe, modyfikacja głosu) można przenieść na Członka 2, a Członek 3 skupi się na obrazie, rendererze i transmisji.

## 3. Pytania do klienta i uzyskane odpowiedzi

Zamówienie klienta nie wystarczało do rozpoczęcia prac. Nie określało formatów plików, rozdzielczości, długości materiałów, języków nagrań, miar skuteczności, sposobu rozpoznawania reportera, zasad odzyskiwania oryginału, przechowywania danych, wymagań bezpieczeństwa ani dostępności. Poniższe pytania sformułowano w celu uszczegółowienia wymagań. Odpowiedzi pochodzą z ustaleń z klientem.

| Pytanie | Odpowiedź | Uwagi |
|---|---|---|
| Jakie dane uznajemy za dane osobowe do ochrony? | Twarz (FACE), tekst (TXT) i głos (VOICE). | Dane osobowe w rozumieniu RODO. |
| Czyją tożsamość chronimy? | Wszystkich osób poza reporterem. | Reporter pozostaje rozpoznawalny. |
| Jak system ma rozpoznawać reportera? | Za pomocą zdjęć. | Głos reportera wskazuje redaktor. |
| Czy użytkownik wybiera, co jest pseudonimizowane? | Tak, pola wyboru FACE, TXT, VOICE. | Podopcje: tablice i pozostały tekst, wyciszanie danych i modyfikacja głosu. |
| Co dzieje się z głosem? | Modyfikacja głosu wszystkich osób poza reporterem. | Dodatkowo wyciszanie wypowiadanych danych osobowych (z zamówienia). |
| Czy obiekty mają być śledzone w czasie? | Tak, śledzenie obiektu do maskowania. | Maska podąża za obiektem. |
| Czy pseudonimizacja ma być odwracalna? | Tak. | Kontrolowane odzyskanie oryginału (rozdział 7.5). |
| Jak chronimy dane w systemie? | Szyfrowanie lokalne AES-256. Retencja konfigurowalna od 5 s do 7 dni. | Domyślnie 24 h. |
| W jakiej formie ma działać aplikacja? | Dowolnej (web, standalone). | Przyjęto web on-premise (rozdział 1.4). |
| Jakie formaty plików mają być obsługiwane? | MP4, MOV (wideo) i MP3 (audio). Kodeki wideo H.264 i H.265. | Wynik w tym samym formacie co wejście. |
| Jakie rozdzielczości? | Od 720p do 4K. | Transmisje 4K jako funkcja opcjonalna. |
| Jaka jest maksymalna długość materiału? | 30 minut. | Dotyczy pliku i sesji transmisji. |
| W jakich językach są nagrania? | Polski i angielski. | Język wykrywany automatycznie. |
| W jakim języku jest interfejs? | Polski. |  |
| W jakiej formie jest wynik? | Plik(i) oraz strumień RTSP. | RTSP dla transmisji. |
| Czy system obsługuje transmisje na żywo i z jakim opóźnieniem? | Tak, opóźnienie do 15 s. | Zamówienie i ustalenia z klientem. |
| Jakie skuteczności są wymagane? | Twarze 97%, tablice rejestracyjne 95%, tekst w kadrze 95%, WER 90%. | Interpretacja WER w rozdziale 1.4. |
| Jakie wymagania dla interfejsu graficznego? | WCAG 2.1, poziom AA. |  |
| Jak logują się użytkownicy? | Z uwierzytelnianiem dwuskładnikowym (2FA). | Hasło i kod TOTP. |
| Kto ostatecznie decyduje o publikacji? | Redaktor. | Plik do pobrania dopiero po zatwierdzeniu. |
| Jakie statystyki ma widzieć użytkownik? | Dla pliku i globalne: ile słów usunięto, wydajność, ilość przetworzonych danych. | Definicje w rozdziale 7.7. |
| Ile plików można przetwarzać naraz? | Plik(i), więc wiele plików. | Do 10 w jednym zadaniu. |
| Kto może odzyskać oryginał? | Osoby uprawnione. | Rola Uprawniony, zasada dwóch osób. |
| Jaki jest termin realizacji? | 28.01.2027. |  |

**Czy wszystkie wymagania klienta są możliwe do spełnienia?** TAK, z pięcioma zastrzeżeniami, które należy przekazać klientowi.

- **Brak gwarancji 100%.** Żaden detektor ani model rozpoznawania mowy nie jest bezbłędny. Dlatego wymagane skuteczności (97%, 95%, 95%, WER 10%) zapisano jako mierzalne progi na zestawie testowym, a odpowiedzialność za publikację pozostaje przy redaktorze (obowiązkowy przegląd).
- **Odporność na odtworzenie tożsamości nie może być absolutna.** Dla obrazu stosujemy pełne zamalowanie, dla głosu losową modyfikację sprawdzaną modelem weryfikacji mówcy. Rozpoznanie osoby po kontekście (treść wypowiedzi, otoczenie, sylwetka) pozostaje poza zakresem.
- **Odwracalność i odporność wzajemnie się ograniczają.** Rozwiązanie: plik wynikowy jest nieodwracalny, a oryginał leży osobno w szyfrowanym sejfie pod kontrolą dostępu. Jest to pseudonimizacja w rozumieniu RODO, więc dane w sejfie nadal są danymi osobowymi.
- **Transmisja 4K na żywo z limitem 15 s** wymaga bardzo mocnego sprzętu. Gwarantujemy 720p i 1080p. Cel WER 10% zależy od jakości nagrań (hałas, akcent, nakładanie się głosów).
- **Dwa ustalenia z klientem były zwięzłe** (RTSP i „WER 90%”). Przyjęto interpretacje z rozdziału 1.4.

## 4. Słownik pojęć

| Pojęcie | Definicja |
|---|---|
| Anonimizacja | Takie przetworzenie materiału, po którym osoby nie mogą zostać zidentyfikowane. W dokumencie używana potocznie, tak jak w zamówieniu klienta. |
| Pseudonimizacja | Przetworzenie danych tak, aby nie można ich było przypisać osobie bez dodatkowych informacji, które są przechowywane osobno i chronione (art. 4 pkt 5 RODO). Tutaj: dodatkowe informacje to zaszyfrowany oryginał i plan maskowania. |
| Maskowanie | Nieodwracalne ukrycie danych w pliku wynikowym: zamalowanie obrazu, zagłuszenie słowa lub modyfikacja głosu. |
| Dane osobowe (FACE, TXT, VOICE) | Twarz widoczna w kadrze, tekst w kadrze (w tym tablice rejestracyjne) i głos oraz wypowiadane dane osobowe. |
| Reporter | Osoba, której twarz i głos nie są maskowane. Rozpoznawana na podstawie zdjęć referencyjnych zapisanych w profilu reportera. |
| Redaktor | Użytkownik tworzący zadania, przeglądający wyniki i podejmujący decyzję o zatwierdzeniu materiału. |
| Uprawniony | Użytkownik z prawem składania wniosków o odzyskanie oryginalnego materiału. |
| Administrator | Użytkownik zarządzający kontami, profilami reporterów, retencją i zatwierdzający wnioski o odzyskanie. |
| Zadanie | Zlecenie przetworzenia od 1 do 10 plików z jedną konfiguracją (FACE, TXT, VOICE, reporter). |
| Sesja transmisji | Przetwarzanie jednego strumienia RTSP na żywo, trwające do 30 minut. |
| Plan maskowania | Zapis wyników analizy: ścieżki obiektów do zamaskowania, słowa do wyciszenia, mówcy i parametry modyfikacji głosu. Redaktor poprawia plan w przeglądzie, a renderer stosuje go do oryginału. |
| Ścieżka (track) | Ciąg wykryć tego samego obiektu w kolejnych klatkach, mający jeden identyfikator. |
| Pseudonim | Stała w obrębie pliku etykieta zamaskowanego obiektu, np. OSOBA-03, TABLICA-01, TEKST-12. |
| Detekcja, śledzenie | Wykrywanie obiektów w klatce oraz utrzymywanie ich tożsamości między klatkami (tracking). |
| Osadzenie twarzy (embedding) | Wektor liczb opisujący twarz, używany do porównania twarzy w kadrze ze zdjęciami reportera. |
| ASR, WER | Automatyczne rozpoznawanie mowy oraz miara błędu rozpoznawania: odsetek słów błędnie rozpoznanych, pominiętych lub dodanych. |
| Diaryzacja | Podział nagrania na segmenty przypisane do poszczególnych mówców. |
| NER | Rozpoznawanie nazw własnych w tekście (imiona, nazwiska, adresy), wspierane regułami dla numerów (PESEL, telefon). |
| Wyciszenie (beep) | Zastąpienie słowa zawierającego dane osobowe sygnałem 1 kHz. |
| Modyfikacja głosu | Zmiana wysokości i barwy głosu parametrami losowanymi dla zadania i mówcy, tak aby nie dało się rozpoznać mówcy, a mowa pozostała zrozumiała. |
| Sejf | Zaszyfrowany magazyn oryginałów i planów maskowania. Dostęp tylko w procedurze odzyskiwania. |
| Retencja, crypto-shredding | Czas przechowywania danych. Po jego upływie usuwany jest klucz zadania, co czyni dane nieodczytalnymi, a potem pliki. |
| AES-256-GCM | Szyfr blokowy z uwierzytelnianiem (NIST SP 800-38D) [6], wykrywający także modyfikację danych. |
| 2FA, TOTP | Uwierzytelnianie dwuskładnikowe. TOTP to jednorazowy kod czasowy z aplikacji uwierzytelniającej (RFC 6238) [5]. |
| RTSP | Protokół strumieniowania obrazu i dźwięku (RFC 2326) [8], używany na wejściu i wyjściu transmisji. |
| Opóźnienie transmisji | Czas od chwili pojawienia się klatki na wejściu do jej wydania na wyjściu. |
| Fail-closed | Zasada bezpiecznej awarii: gdy system nie zapewnia anonimizacji, wyjście jest zaciemnione i wyciszone. |
| Proxy podglądu | Zmniejszona kopia materiału (720p, H.264) generowana na potrzeby odtwarzania w przeglądarce w edytorze przeglądu. |
| RTF | Real-time factor: czas przetwarzania podzielony przez czas trwania materiału. |
| Czułość (recall) | Odsetek obiektów rzeczywiście obecnych, które system wykrył (tu: pokrył maską). |
| WCAG 2.1 AA | Wytyczne dostępności treści internetowych W3C [4], poziom AA. |

## 5. Wymagania użytkownika

Wymagania użytkownika opisują w języku naturalnym, co system ma robić. Są przeznaczone dla klienta i kierownictwa projektu.

| ID | Wymaganie użytkownika |
|---|---|
| WU-01 | Redaktor loguje się loginem, hasłem i jednorazowym kodem (uwierzytelnianie dwuskładnikowe). |
| WU-02 | Redaktor przesyła do przetworzenia pliki wideo (MP4, MOV) i audio (MP3) w różnych rozdzielczościach, do 30 minut każdy. |
| WU-03 | Redaktor wybiera, co ma zostać pseudonimizowane: twarze, tekst w kadrze (w tym tablice rejestracyjne) i głos. |
| WU-04 | System automatycznie wykrywa twarze, tablice rejestracyjne i tekst w kadrze oraz maskuje je, śledząc obiekty w czasie. |
| WU-05 | System rozpoznaje mowę po polsku i angielsku, wycisza wypowiadane dane osobowe i modyfikuje głosy. |
| WU-06 | Reporter, wskazany zdjęciami, pozostaje rozpoznawalny, a tożsamość wszystkich pozostałych osób jest chroniona. |
| WU-07 | Redaktor przegląda i poprawia wyniki przed wydaniem materiału i sam decyduje o jego zatwierdzeniu. |
| WU-08 | Redaktor może anonimizować transmisję na żywo z opóźnieniem do 15 sekund i w każdej chwili ją zaciemnić. |
| WU-09 | Anonimizacja jest skuteczna także wobec prób odtworzenia tożsamości z pliku wynikowego. |
| WU-10 | Osoba uprawniona może w uzasadnionym przypadku, w kontrolowany sposób, odzyskać oryginalny materiał. |
| WU-11 | Dane są szyfrowane lokalnie, a czas ich przechowywania można ustawić od 5 sekund do 7 dni. |
| WU-12 | Użytkownik widzi statystyki dla wybranego pliku oraz statystyki globalne. |
| WU-13 | Interfejs jest w języku polskim i dostępny dla osób z niepełnosprawnościami (WCAG 2.1 AA). |
| WU-14 | Administrator zarządza użytkownikami, profilami reporterów i ustawieniami przechowywania danych. |

## 6. Wymagania systemowe

Wymagania systemowe precyzują wymagania użytkownika i są przeznaczone dla architekta, programistów i testerów. Priorytety określono metodą MoSCoW: M (must, musi), S (should, powinien), C (could, może).

### 6.1. Wymagania funkcjonalne

#### Konta, uwierzytelnianie i role

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-01 | System umożliwia logowanie loginem i hasłem (min. 12 znaków) oraz drugim składnikiem: jednorazowym kodem TOTP. Bez poprawnego kodu logowanie jest niemożliwe. | M | WU-01, ustalenia |
| WF-02 | Przy pierwszym logowaniu użytkownik konfiguruje aplikację uwierzytelniającą (kod QR i sekret tekstowy) i otrzymuje 10 jednorazowych kodów awaryjnych. | M | WU-01 |
| WF-03 | Po 5 nieudanych próbach logowania (hasło lub kod) konto jest blokowane na 15 minut. | M | WU-01 |
| WF-04 | System rozróżnia role Redaktor, Uprawniony i Administrator. Uprawnienia opisuje macierz z rozdziału 7.6, a kontrola odbywa się po stronie serwera. | M | WU-14 |
| WF-05 | Administrator tworzy i dezaktywuje konta, nadaje role, nadaje hasło tymczasowe oraz resetuje drugi składnik po weryfikacji tożsamości użytkownika. | M | WU-14 |
| WF-06 | Użytkownik może się wylogować. Sesja wygasa po 30 minutach bezczynności. Trwająca sesja transmisji działa na serwerze i nie zależy od sesji przeglądarki. | M | WU-01 |

#### Profile reporterów

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-07 | Administrator tworzy, edytuje i usuwa profile reporterów (nazwa i 3 do 10 zdjęć JPG lub PNG). System sprawdza, że na każdym zdjęciu jest dokładnie jedna twarz o wysokości co najmniej 112 px i że wszystkie zdjęcia przedstawiają tę samą osobę. W przeciwnym razie odrzuca zdjęcie z komunikatem. Usunięcie profilu kasuje zdjęcia i osadzenia. | M | WU-06, ustalenia |
| WF-08 | Utworzenie profilu wymaga potwierdzenia, że reporter wyraził zgodę na przetwarzanie danych biometrycznych (art. 9 ust. 2 lit. a RODO). System zapisuje datę i osobę potwierdzającą. | M | RODO |

#### Zadania przetwarzania plików

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-09 | Redaktor dodaje od 1 do 10 plików przez przeciągnięcie na wyznaczony obszar lub przyciskiem „Dodaj pliki”. Wysyłanie jest wznawialne po przerwaniu połączenia i pokazuje postęp. | M | WU-02 |
| WF-10 | System waliduje każdy plik na serwerze (ffprobe i sygnatura, nie tylko rozszerzenie): kontener MP4, MOV lub MP3, kodek wideo H.264 lub H.265, rozdzielczość od 1280×720 do 3840×2160, czas do 30 minut, rozmiar do 20 GB. Plik niezgodny jest odrzucany z komunikatem podającym przyczynę, a pozostałe pliki są przyjmowane. | M | WU-02, ustalenia |
| WF-11 | Konfiguracja zadania obejmuje pola FACE, TXT i VOICE z podopcjami (rozdział 7.2), wybór reportera lub „brak” oraz podgląd ustawionej retencji. Domyślnie wszystko jest włączone, a co najmniej jedno pole musi być zaznaczone. Dla plików MP3 pola FACE i TXT są niedostępne. | M | WU-03, ustalenia |
| WF-12 | Zadania trafiają do kolejki. Statusy: przesłane, w kolejce, analiza, do przeglądu, renderowanie, gotowe, błąd, wygasłe. System pokazuje postęp w procentach i szacowany czas, odświeżane automatycznie. | M | WU-02 |
| WF-13 | Błąd przetwarzania jednego pliku nie przerywa pozostałych plików zadania, a redaktor widzi zrozumiały komunikat o przyczynie. Zadanie przerwane restartem serwera lub awarią workera jest wznawiane. | M | WU-02 |
| WF-14 | Plik wynikowy ma ten sam kontener i kodek wideo, tę samą rozdzielczość i liczbę klatek co plik wejściowy. Ścieżka dźwiękowa jest zapisana jako AAC (MP4, MOV) lub MP3. | M | ustalenia |
| WF-15 | Z pliku wynikowego usuwane są metadane i dodatkowe strumienie mogące zdradzać tożsamość: GPS, model urządzenia, tytuł, tagi ID3, okładki, napisy i dodatkowe ścieżki audio lub wideo. | M | WU-09 |
| WF-16 | Plik wynikowy można pobrać wyłącznie po zatwierdzeniu przez redaktora (WF-39). Próba pobrania wcześniej, także przez bezpośredni adres, kończy się odmową. | M | WU-07, zamówienie |
| WF-17 | Redaktor może pobrać wszystkie wyniki zadania w jednym archiwum ZIP. | S | ustalenia |

#### Analiza obrazu

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-18 | System wykrywa twarze (FACE) w materiale wideo, także w profilu, częściowo zasłonięte i w tle, o wysokości co najmniej 32 px. Wykrywanie działa w każdej klatce lub w co k-tej klatce (k nie większe niż 3), a pozostałe klatki obsługuje śledzenie. | M | WU-04, ustalenia |
| WF-19 | System wykrywa tablice rejestracyjne pojazdów o szerokości co najmniej 40 px. | M | WU-04, ustalenia |
| WF-20 | System wykrywa tekst w kadrze (napisy, ekrany monitorów i telefonów, dokumenty, tabliczki, plakietki) o wysokości znaków co najmniej 12 px. Domyślnie maskowany jest cały wykryty tekst. | M | WU-04, ustalenia |
| WF-21 | Wykryte obiekty są śledzone między klatkami i otrzymują identyfikator ścieżki. Maska podąża za obiektem, a luki w detekcji do 1 s są uzupełniane predykcją ruchu. Maska pojawia się już w pierwszej klatce, w której obiekt jest widoczny. | M | ustalenia |
| WF-22 | Maska to pełne, nieprzezroczyste zamalowanie. Obejmuje obiekt z marginesem (domyślnie 20% dla twarzy i 10% dla tablic i tekstu), a jej ruch jest wygładzany. | M | WU-09 |
| WF-23 | Każda ścieżka otrzymuje pseudonim (OSOBA-nn, TABLICA-nn, TEKST-nn) stały w obrębie pliku. Opcjonalnie pseudonim może być wyświetlany na masce. | M | ustalenia |
| WF-24 | System rozpoznaje twarz reportera, porównując osadzenia z profilem, i nie maskuje jej. Dla dopasowań niepewnych (między progami) twarz jest maskowana i oznaczana do przeglądu. | M | WU-06, ustalenia |

#### Analiza dźwięku

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-25 | System rozpoznaje mowę w języku polskim i angielskim z automatycznym wykrywaniem języka (także w obrębie jednego nagrania) oraz znacznikami czasu słów. | M | WU-05, ustalenia |
| WF-26 | System rozdziela mówców (diaryzacja) i przypisuje im segmenty mowy. | M | WU-05 |
| WF-27 | System wykrywa w transkrypcji wypowiadane dane osobowe z kategorii z rozdziału 7.8 (m.in. imię i nazwisko, adres, telefon, e-mail, PESEL, numer rejestracyjny) regułami i modelem rozpoznawania nazw własnych. | M | WU-05, zamówienie |
| WF-28 | Wykryte słowa są zastępowane sygnałem 1 kHz z marginesem 100 ms z każdej strony. Oryginalny dźwięk w tych miejscach nie jest zachowany w pliku wynikowym. | M | WU-05 |
| WF-29 | Głos każdego mówcy innego niż reporter jest modyfikowany (zmiana wysokości i formantów) parametrami losowanymi osobno dla zadania i mówcy. Zmodyfikowana mowa pozostaje zrozumiała. | M | WU-05, WU-09, ustalenia |
| WF-30 | Głos reportera: system proponuje mówcę na podstawie zbieżności czasowej mowy z obecnością twarzy reportera w kadrze, a redaktor potwierdza lub zmienia wybór (z odsłuchem próbek). Dla plików MP3 wybór wskazuje wyłącznie redaktor. | M | WU-06 |
| WF-31 | Fragmenty w nieobsługiwanym języku lub o niskiej pewności rozpoznania są oznaczane do przeglądu z ostrzeżeniem. Głos w nich jest nadal modyfikowany. | M | WU-05 |
| WF-32 | Po wyrenderowaniu system ponownie analizuje wynik (detektory i rozpoznawanie mowy) i zgłasza redaktorowi pozostałości do sprawdzenia (weryfikacja zwrotna). | S | WU-09 |

#### Przegląd i zatwierdzenie

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-33 | Po analizie redaktor otwiera edytor przeglądu: odtwarzacz z podglądem (proxy), nakładka masek, lista ścieżek na osi czasu i transkrypcja ze zaznaczonymi słowami. Zmiany są zapisywane automatycznie, a przegląd można dokończyć później w okresie retencji. | M | WU-07, zamówienie |
| WF-34 | Redaktor może wyłączyć i ponownie włączyć maskę dla ścieżki. Odmaskowanie wymaga potwierdzenia i jest zapisywane w dzienniku audytu. | M | WU-07 |
| WF-35 | Redaktor może dodać maskę ręczną (prostokąt i zakres czasu) w miejscu, którego system nie wykrył. | M | WU-07 |
| WF-36 | Redaktor może zmienić położenie i rozmiar maski w klatkach kluczowych. Maska ręczna może być śledzona automatycznie. | S | WU-07 |
| WF-37 | Redaktor może wyciszyć lub przywrócić dowolne słowo albo zakres w transkrypcji oraz dodać wyciszenie zakresu czasu. | M | WU-07 |
| WF-38 | Edytor pokazuje listę pozycji „do przeglądu” (niepewne twarze, niepewne wyciszenia, fragmenty w innym języku, wybór głosu reportera) z możliwością szybkiego przejścia do każdej z nich. | M | WU-07 |
| WF-39 | Redaktor zatwierdza wynik przyciskiem „Zatwierdź i wyrenderuj”. Przy nierozwiązanych pozycjach system wyświetla ostrzeżenie z ich liczbą i wymaga potwierdzenia. Po zatwierdzeniu system renderuje plik z planu maskowania nałożonego na oryginał. | M | WU-07, zamówienie |

#### Transmisje na żywo

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-40 | Redaktor uruchamia sesję transmisji: podaje adres RTSP źródła (z opcjonalnym loginem i hasłem), konfigurację FACE, TXT i VOICE oraz reportera. Jednocześnie działa jedna sesja, a trwa najwyżej 30 minut. | M | WU-08, ustalenia |
| WF-41 | System przetwarza strumień (H.264 lub H.265, 720p i 1080p) w czasie rzeczywistym i udostępnia zanonimizowany strumień RTSP chroniony loginem i hasłem. Przetwarzanie 4K jest funkcją opcjonalną. | M | WU-08, ustalenia |
| WF-42 | Konsola transmisji pokazuje podgląd wyjścia oraz na bieżąco opóźnienie, liczbę klatek na sekundę, obciążenie GPU, liczbę aktywnych masek i alarmy. | M | WU-08 |
| WF-43 | Przycisk „Zaciemnij i wycisz” natychmiast zastępuje wyjście czarnym obrazem i ciszą do czasu odwołania przez redaktora. | M | WU-08, zamówienie |
| WF-44 | Zasada fail-closed: gdy opóźnienie przekracza 12 s albo któryś moduł przestaje działać, system sam zaciemnia i wycisza wyjście, wyświetla alarm i wznawia wydawanie po odzyskaniu sprawności. | M | WU-08, WU-09 |
| WF-45 | Redaktor wskazuje głos reportera przyciskiem „To jest reporter” podczas jego wypowiedzi. System buduje profil głosu na czas sesji i przestaje go modyfikować. | M | WU-06 |
| WF-46 | Redaktor może w trakcie transmisji dodać maskę ręczną (prostokąt obowiązujący do odwołania). | S | WU-08 |
| WF-47 | System może zapisywać zanonimizowany wynik sesji do pliku oraz oryginał do sejfu (segmentami, zgodnie z retencją). | S | WU-10 |
| WF-48 | Po zakończeniu sesji (ręcznie lub po 30 minutach) system zamyka strumień i zapisuje statystyki sesji. | M | WU-12 |

#### Odzyskiwanie oryginału (pseudonimizacja odwracalna)

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-49 | Użytkownik z rolą Uprawniony składa wniosek o odzyskanie oryginału wybranego zadania w okresie retencji, podając uzasadnienie (min. 20 znaków) i numer sprawy. | M | WU-10, zamówienie |
| WF-50 | Złożenie wniosku wymaga ponownego podania kodu TOTP. Wniosek musi zatwierdzić Administrator, który nie jest wnioskodawcą (zasada dwóch osób). | M | WU-10 |
| WF-51 | Po zatwierdzeniu system udostępnia oryginał przez jednorazowy link ważny 15 minut. Każde pobranie jest zapisywane w dzienniku audytu (kto, kiedy, które zadanie, uzasadnienie). | M | WU-10 |
| WF-52 | Po upływie retencji odzyskanie jest niemożliwe, a system informuje o wygaśnięciu zadania. | M | WU-11 |
| WF-53 | Odtworzenie selektywne: odkrycie tylko wskazanego pseudonimu (np. jednej osoby) zamiast całego oryginału. | C | WU-10 |

#### Retencja i usuwanie danych

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-54 | Administrator ustawia czas przechowywania danych w zakresie od 5 sekund do 7 dni, osobno dla plików i dla transmisji (domyślnie 24 godziny). Wartości spoza zakresu są odrzucane. | M | WU-11, ustalenia |
| WF-55 | Po upływie retencji system usuwa klucz zadania (crypto-shredding), a następnie oryginał, dane pośrednie, plan maskowania, podgląd i wynik. Zadanie pozostaje na liście jako „wygasłe”, bez treści. | M | WU-11 |
| WF-56 | Redaktor (dla własnych zadań) i Administrator mogą ręcznie usunąć zadanie przed upływem retencji. | M | RODO |
| WF-57 | Dane robocze (klatki, fragmenty audio, transkrypcje) są przechowywane wyłącznie w pamięci lub w systemie plików w pamięci (tmpfs) i usuwane po zakończeniu etapu. | M | WU-11 |

#### Statystyki

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-58 | Ekran statystyk pozwala wybrać zakres polami wyboru: „Dla pliku” i „Globalne”. | M | WU-12, ustalenia |
| WF-59 | Statystyki dla pliku: liczba usuniętych (wyciszonych) słów, liczba zamaskowanych twarzy, tablic i fragmentów tekstu, liczba zmodyfikowanych głosów, wydajność (czas przetwarzania, RTF, średnie FPS) i ilość przetworzonych danych (rozmiar, czas materiału, liczba klatek). | M | WU-12, ustalenia |
| WF-60 | Statystyki globalne za wybrany okres (domyślnie 30 dni): sumy i średnie tych samych wielkości, liczba plików i sesji. Nie zawierają danych osobowych i są zachowywane po wygaśnięciu zadań. | M | WU-12, ustalenia |
| WF-61 | Statystyki można wyeksportować do pliku CSV. | C | WU-12 |

#### Administracja, audyt i interfejs

| ID | Opis wymagania | Prio. | Źródło |
|---|---|---|---|
| WF-62 | Dziennik audytu zapisuje logowania, zmiany konfiguracji i retencji, odmaskowania, zatwierdzenia, pobrania, wnioski o odzyskanie i usunięcia. Administrator może go przeglądać, ale nie może go zmieniać. | M | WU-10, WU-14 |
| WF-63 | Administrator może zmieniać progi czułości detektorów oraz włączać i wyłączać kategorie danych osobowych rozpoznawanych w mowie. | S | WU-14 |
| WF-64 | Wszystkie elementy interfejsu, komunikaty i raporty są w języku polskim, a teksty znajdują się w plikach tłumaczeń. | M | WU-13, ustalenia |
| WF-65 | Interfejs informuje redaktora, że wynik automatyczny wymaga przeglądu, a skuteczność wykrywania nie wynosi 100% (komunikat w edytorze i przy pobieraniu). | S | WU-07 |

### 6.2. Wymagania niefunkcjonalne

Wymagania niefunkcjonalne podzielono na produktowe, organizacyjne i zewnętrzne. Każde ma mierzalne kryterium, co pozwala je zweryfikować testem. Sposób pomiaru skuteczności opisuje rozdział 11.1.

| ID | Typ | Wymaganie | Miara / kryterium |
|---|---|---|---|
| NF-01 | Produktowe (jakość obrazu) | Skuteczność maskowania twarzy innych niż reporter (twarze o wysokości co najmniej 32 px). | Min. 97% twarzy (instancji klatka × twarz) pokrytych maską w co najmniej 90% powierzchni |
| NF-02 | Produktowe (jakość obrazu) | Skuteczność maskowania tablic rejestracyjnych (szerokość co najmniej 40 px). | Min. 95% tablic pokrytych maską w co najmniej 90% powierzchni |
| NF-03 | Produktowe (jakość obrazu) | Skuteczność maskowania tekstu w kadrze (wysokość znaków co najmniej 12 px). | Min. 95% słów pokrytych maską w co najmniej 90% powierzchni |
| NF-04 | Produktowe (jakość dźwięku) | Dokładność rozpoznawania mowy w języku polskim i angielskim na nagraniach od studyjnych po reporterskie. | WER najwyżej 10% (poprawnych min. 90% słów) |
| NF-05 | Produktowe (jakość dźwięku) | Skuteczność wyciszania wypowiadanych danych osobowych przed przeglądem redaktora. | Min. 85% wypowiedzianych danych osobowych wyciszonych |
| NF-06 | Produktowe (precyzja) | Ograniczenie nadmiarowego maskowania, aby materiał pozostał użyteczny. | Maski bez obiektu: najwyżej 10% dla twarzy i tablic, 20% dla tekstu |
| NF-07 | Produktowe (rozpoznawanie reportera) | Rozpoznawanie twarzy reportera w kadrze (twarz co najmniej 64 px). | Czułość min. 90%. Cudza twarz uznana za reportera: najwyżej 0,5% |
| NF-08 | Produktowe (odporność) | Niemożność odtworzenia tożsamości z obrazu wynikowego. | Niezależny model rozpoznawania twarzy: trafienie rank-1 na zamaskowanych twarzach najwyżej 5% przy galerii 50 osób |
| NF-09 | Produktowe (odporność) | Niemożność rozpoznania mówcy po zmodyfikowanym głosie. | Model weryfikacji mówcy (ECAPA-TDNN) uznaje głos po modyfikacji za głos oryginalnego mówcy w najwyżej 5% par (próg EER) |
| NF-10 | Produktowe (użyteczność materiału) | Zrozumiałość mowy po modyfikacji głosu. | WER na mowie zmodyfikowanej nie większy niż WER oryginału powiększony o 5 punktów procentowych |
| NF-11 | Produktowe (wydajność) | Czas przetwarzania pliku (analiza i renderowanie) na serwerze referencyjnym. | RTF do 2,0 dla 1080p, do 4,0 dla 4K, do 0,3 dla MP3 |
| NF-12 | Produktowe (wydajność) | Opóźnienie transmisji od wejścia do wyjścia dla 720p i 1080p przy 25 klatkach/s. | Do 15 s dla 95% czasu sesji w teście 30 minut, bez gubienia klatek |
| NF-13 | Produktowe (wydajność) | Czas odpowiedzi interfejsu dla operacji bez przetwarzania (logowanie, lista zadań, statystyki) oraz start podglądu w edytorze. | Do 1 s dla 95% żądań przy 5 użytkownikach. Start podglądu do 3 s |
| NF-14 | Produktowe (obciążenie) | Kolejka zadań i jednoczesna transmisja. | 10 plików po 30 min w kolejce bez utraty zadań, a transmisja równolegle zachowuje NF-12 |
| NF-15 | Produktowe (zasoby) | Serwer referencyjny: GPU NVIDIA z min. 12 GB VRAM, 8 rdzeni CPU, 32 GB RAM, 2 TB dysku NVMe. | Wymagania NF-11 i NF-12 spełnione na serwerze referencyjnym |
| NF-16 | Produktowe (bezpieczeństwo) | Szyfrowanie wszystkich danych w spoczynku (oryginały, wyniki, podglądy, plany, transkrypcje, zdjęcia reportera) algorytmem AES-256-GCM z kluczem zadania chronionym kluczem głównym. | Brak jawnych plików multimedialnych na dysku po zakończeniu zadań, brak kluczy w repozytorium i bazie |
| NF-17 | Produktowe (bezpieczeństwo) | Komunikacja wyłącznie szyfrowana: HTTPS (TLS 1.2 lub nowszy), ciasteczka sesji z flagami HttpOnly, Secure i SameSite, wyjściowy strumień RTSP chroniony hasłem. | Brak dostępu przez HTTP, skan nagłówków bez błędów krytycznych |
| NF-18 | Produktowe (bezpieczeństwo) | Hasła przechowywane jako skrót Argon2id zgodnie z OWASP ASVS [7], drugi składnik TOTP, blokada po 5 próbach. | Brak haseł jawnych w bazie, test blokady zaliczony |
| NF-19 | Produktowe (bezpieczeństwo) | Redaktor ma dostęp wyłącznie do własnych zadań. Role egzekwowane po stronie serwera. | Próba dostępu do cudzego zadania lub funkcji administratora zwraca 403 lub 404 |
| NF-20 | Produktowe (dokładność retencji) | Egzekwowanie czasu przechowywania. | Klucz usunięty do 5 s, a pliki do 60 s po upływie retencji |
| NF-21 | Produktowe (rozliczalność) | Operacje wrażliwe zapisywane w dzienniku audytu, który jest tylko do dopisywania. | 100% operacji testowych widocznych w dzienniku, brak możliwości zmiany wpisu |
| NF-22 | Produktowe (niezawodność) | Awaria workera, serwera lub modułu nie powoduje utraty zadań ani ujawnienia niezanonimizowanego materiału. | Wznowienie zadania po awarii. Zaciemnienie transmisji do 1 s od awarii |
| NF-23 | Produktowe (użyteczność) | Nowy redaktor wykonuje pierwsze zadanie (przesłanie, konfiguracja, przegląd, pobranie) bez instrukcji. | Do 10 min w teście z 3 osobami spoza zespołu |
| NF-24 | Produktowe (dostępność) | Interfejs zgodny z WCAG 2.1 poziom AA [4]: kontrast, obsługa klawiaturą, etykiety, struktura nagłówków, atrybut języka. | Automatyczny audyt axe-core bez błędów krytycznych i poważnych, ręczny test klawiatury ścieżek głównych |
| NF-25 | Produktowe (przenośność) | Obsługa przeglądarek na komputerach. | Dwie ostatnie wersje Chrome, Firefox, Edge, Safari, ekran od 1280 px |
| NF-26 | Organizacyjne | Wdrożenie w kontenerach Docker na serwerze Linux z GPU. | Uruchomienie jednym poleceniem docker compose up |
| NF-27 | Organizacyjne | Kod w repozytorium Git z historią zmian wszystkich członków zespołu i automatycznymi testami. | Repozytorium udostępnione prowadzącemu |
| NF-28 | Organizacyjne | Modele (detekcja, OCR, rozpoznawanie mowy, NER, modyfikacja głosu) ukryte za interfejsami modułów. | Wymiana modelu wymaga zmiany jednego modułu i konfiguracji |
| NF-29 | Zewnętrzne (prawne) | Przetwarzanie zgodne z RODO [3]: minimalizacja danych, ochrona w fazie projektowania (art. 25), bezpieczeństwo (art. 32), zgoda reportera na dane biometryczne (art. 9). Ocenę skutków dla ochrony danych (DPIA) wykonuje klient, a system dostarcza dane do jej przygotowania. | Opis przetwarzania i zgody w dokumentacji, usunięcie danych na żądanie |
| NF-30 | Zewnętrzne (licencje) | Licencje modeli i bibliotek zgodne ze sposobem użycia. Zwrócić uwagę na licencje AGPL, modele tylko do zastosowań niekomercyjnych i patenty kodeków H.264 i H.265. | Lista zależności i licencji w repozytorium, ryzyko zgłoszone klientowi |
| NF-31 | Organizacyjne | Termin oddania działającej wersji. | Do 28.01.2027 |

## 7. Ustalony format danych

### 7.1. Obsługiwane formaty

| Kategoria | Format | Rozszerzenia | Kodeki | Uwagi |
|---|---|---|---|---|
| Wideo | MP4 | .mp4 | wideo H.264, H.265; audio AAC | Wejście i wynik w tym samym kontenerze i kodeku. |
| Wideo | MOV | .mov | wideo H.264, H.265; audio AAC lub PCM | Wynik w MOV, audio zapisane jako AAC. |
| Audio | MP3 | .mp3 | MPEG-1 Layer III | Tylko VOICE. Wynik w MP3, tagi ID3 usunięte. |
| Transmisja | RTSP | rtsp:// | wideo H.264, H.265; audio AAC lub G.711 | Wejście z systemu źródłowego, wyjście z serwera systemu. |
| Zdjęcia reportera | JPG, PNG | .jpg, .jpeg, .png | nie dotyczy | 3 do 10 zdjęć, twarz co najmniej 112 px. |

Ograniczenia wejścia: rozdzielczość od 1280×720 do 3840×2160, czas do 30 minut, rozmiar do 20 GB. Materiał o zmiennej liczbie klatek (VFR) jest przed analizą normalizowany do stałej liczby klatek, a plik wynikowy zachowuje parametry oryginału. Rozpoznawane są wszystkie ścieżki audio, a w wyniku powstaje jedna.

### 7.2. Konfiguracja zadania i parametry domyślne

Konfiguracja zadania odzwierciedla pola wyboru ustalone z klientem. Pozostałe wartości są stałymi startowymi, które zespół stroi na zestawie testowym w pierwszym inkremencie, a administrator może je zmieniać (WF-63).

| Parametr | Wartość domyślna |
|---|---|
| FACE (twarze) | Włączone. Maskowane są wszystkie twarze poza twarzą reportera. |
| TXT (tekst w kadrze) | Włączone. Podopcje: tablice rejestracyjne (włączone), pozostały tekst (włączony). |
| VOICE (głos) | Włączone. Podopcje: wyciszanie wypowiadanych danych osobowych (włączone), modyfikacja głosów poza reporterem (włączona). |
| Reporter | Brak (chronione są wszystkie osoby). Redaktor wybiera profil z listy. |
| Maska | Czarne, pełne zamalowanie. Margines 20% dla twarzy i 10% dla tablic i tekstu. Podtrzymanie maski po zaniku detekcji do 1 s. |
| Detekcja | Twarze i tablice co 2. klatkę, tekst co 5. klatkę, pozostałe klatki obsługuje śledzenie. Dla 4K detekcja na kafelkach. Pewność od 0,50: maska. Od 0,25 do 0,50: maska i oznaczenie do przeglądu. |
| Rozpoznanie reportera | Podobieństwo kosinusowe osadzeń: od 0,50 reporter (bez maski), od 0,35 do 0,50 maska i oznaczenie do przeglądu, poniżej 0,35 maska. Wartości startowe do strojenia. |
| Rozpoznawanie mowy | Model klasy Whisper large-v3, automatyczny wybór języka, znaczniki słów, wykrywanie aktywności głosowej. Słowa o pewności poniżej 0,5 są oznaczane do przeglądu. |
| Wyciszenie | Sygnał 1 kHz o poziomie −20 dBFS. Margines 100 ms z każdej strony słowa. |
| Modyfikacja głosu | Przesunięcie wysokości o 3 do 6 półtonów w losowym kierunku i przesunięcie formantów o współczynnik 0,85 do 1,20. Parametry losowane osobno dla mówcy i zadania, zapisane w planie. |
| Wynik wideo | Kodek jak w wejściu, CRF 18 (lub równoważna jakość NVENC), rozdzielczość i liczba klatek bez zmian, audio AAC 192 kb/s, 48 kHz. Wynik MP3: 192 kb/s CBR. |
| Transmisja | Okno interwencji redaktora 3 s, próg fail-closed 12 s, maksymalna długość sesji 30 min, rozpoznawanie mowy w oknach 5 s z 1 s zakładki, wyjście H.264 i AAC. |
| Retencja | Pliki 24 h, transmisje 24 h. Zakres od 5 s do 7 dni. |
| Sesja i blokady | Sesja wygasa po 30 min bezczynności. Blokada konta 15 min po 5 błędnych próbach. Link do oryginału ważny 15 min. |

### 7.3. Struktury danych

| Encja | Pola |
|---|---|
| User | id (uuid)<br>login (string, unikalny)<br>password_hash (Argon2id)<br>role (enum: redaktor, uprawniony, admin)<br>totp_secret (zaszyfrowany)<br>recovery_codes (skróty)<br>active (bool)<br>failed_attempts (int), locked_until (epoch) |
| ReporterProfile | id (uuid)<br>name (string)<br>consent_at (epoch), consent_by (uuid)<br>photos[] (ścieżki do plików zaszyfrowanych, 3..10)<br>embeddings (zaszyfrowane) |
| Job | id (uuid), owner_id (uuid)<br>kind (enum: file, live)<br>config (JSON: face, txt{plates, other}, voice{mute_pii, modify})<br>reporter_id (uuid, opcjonalny)<br>status (enum: przesłane, w kolejce, analiza, do przeglądu, renderowanie, gotowe, błąd, wygasłe)<br>created_at, finished_at, approved_at, approved_by<br>retention_s (int, 5..604800), expires_at (epoch)<br>key_id (uuid) |
| MediaItem | id (uuid), job_id (uuid)<br>original_name (string, zaszyfrowana)<br>container (enum: mp4, mov, mp3)<br>video_codec (enum: h264, h265)<br>width, height (int), fps (float), duration_s (float)<br>size_bytes (int, mniej niż 21 474 836 480)<br>status (enum), progress (0..100), error (string)<br>original_path, proxy_path, plan_path, result_path |
| Plan maskowania | Plik JSON zaszyfrowany kluczem zadania (rozdział 7.4) |
| Statistics | media_id lub live_id (uuid)<br>words_muted, faces, plates, text_regions, voices_modified (int)<br>process_s (float), rtf (float), avg_fps (float)<br>bytes_in, bytes_out (int), duration_s (float), frames (int)<br>Brak danych osobowych. Zachowywane po wygaśnięciu zadania. |
| LiveSession | id (uuid), job_id (uuid)<br>source_url (zaszyfrowany)<br>started_at, ended_at (epoch)<br>blackout (bool), fail_closed_events (int)<br>latency_p50_ms, latency_p95_ms (int) |
| RecoveryRequest | id (uuid), job_id (uuid)<br>requested_by, approved_by (uuid)<br>reason (string, min. 20 znaków), case_no (string)<br>status (enum: oczekuje, zatwierdzony, odrzucony, pobrany, wygasły)<br>created_at, approved_at, token_hash, token_expires_at (epoch) |
| AuditLog | id (int), ts (epoch), user_id (uuid)<br>action (string), object_type, object_id<br>details (JSON bez treści materiałów)<br>prev_hash, hash (łańcuch skrótów) |
| Key | key_id (uuid)<br>wrapped_dek (bytes, klucz zadania zaszyfrowany kluczem głównym)<br>created_at, destroyed_at (epoch) |

### 7.4. Format planu maskowania

Plan maskowania jest wynikiem analizy oraz jedynym wejściem renderera. Edytor przeglądu zmienia wyłącznie plan, dzięki czemu analiza, przegląd i renderowanie są niezależnymi etapami. Przykład (skrócony):

```json
{ "version": 1, "fps": 25, "width": 1920, "height": 1080, "duration_s": 761.0,
  "config": { "face": true, "txt": { "plates": true, "other": true },
              "voice": { "mute_pii": true, "modify": true } },
  "reporter": { "profile_id": "7c1e...", "speaker": "S0" },
  "tracks": [
    { "id": "T-002", "pseudonym": "OSOBA-01", "type": "face", "state": "masked",
      "source": "auto", "conf": 0.93, "review": false,
      "keyframes": [ { "t": 12.40, "box": [812, 240, 96, 118] },
                     { "t": 12.44, "box": [815, 241, 96, 118] } ] },
    { "id": "T-005", "pseudonym": "TABLICA-01", "type": "plate", "state": "masked",
      "source": "auto", "conf": 0.88, "review": false, "keyframes": [ ... ] },
    { "id": "T-009", "pseudonym": "REPORTER", "type": "face", "state": "reporter",
      "source": "auto", "conf": 0.97, "review": false, "keyframes": [ ... ] } ],
  "speakers": [ { "id": "S0", "role": "reporter" },
                { "id": "S1", "role": "other", "pitch_semitones": -4.2, "formant_ratio": 1.18 } ],
  "mute": [ { "start": 83.12, "end": 83.74, "text": "Kowalski", "category": "nazwisko",
              "speaker": "S1", "state": "muted", "source": "auto" } ],
  "flags": [ { "type": "low_conf_face", "track": "T-007" },
             { "type": "foreign_language", "start": 410.0, "end": 422.5 } ] }
```

Pole `state` ścieżki przyjmuje wartości masked, unmasked (odmaskowana przez redaktora) i reporter. Pole `source` przyjmuje auto lub manual.

### 7.5. Odzyskiwanie oryginału i zarządzanie kluczami

- **Klucz główny** (32 bajty losowe) generowany przy instalacji i przechowywany jako sekret kontenera, poza bazą i repozytorium. Kopię offline wykonuje administrator. Utrata klucza oznacza utratę wszystkich danych.
- **Klucz zadania** (32 bajty losowe) jest tworzony przy przyjęciu zadania. Zapisany w bazie wyłącznie w postaci zaszyfrowanej kluczem głównym.
- **Szyfrowanie plików:** AES-256-GCM segmentami po 1 MiB, z unikalnym nonce i danymi uwierzytelnianymi (identyfikator zadania i numer segmentu), co uniemożliwia podmianę lub przestawienie segmentów. Odczyt i zapis są strumieniowe, więc pliki rzędu 20 GB nie wymagają dużej pamięci.
- **Wygaśnięcie:** usunięcie klucza zadania (crypto-shredding) natychmiast czyni dane nieodczytalnymi, nawet jeśli kopie plików zostałyby na nośnikach.
- **Odzyskanie:** Uprawniony składa wniosek (stan „oczekuje”), Administrator inny niż wnioskodawca go zatwierdza, Uprawniony pobiera oryginał jednorazowym linkiem ważnym 15 minut (stan „pobrany”). Link wygasa po użyciu lub po czasie (stan „wygasły”). Każdy krok trafia do dziennika audytu.

### 7.6. Role i uprawnienia

| Funkcja | Redaktor | Uprawniony | Administrator |
|---|---|---|---|
| Tworzenie zadań, przegląd i zatwierdzanie własnych zadań | ✔ | — | — |
| Uruchamianie i obsługa transmisji na żywo | ✔ | — | — |
| Pobieranie własnych wyników (po zatwierdzeniu) | ✔ | — | — |
| Statystyki globalne i dla własnych plików | ✔ | ✔ | ✔ |
| Składanie wniosków o odzyskanie oryginału | — | ✔ | — |
| Zatwierdzanie wniosków o odzyskanie (nie własnych) | — | — | ✔ |
| Zarządzanie użytkownikami, profilami reporterów, retencją | — | — | ✔ |
| Przeglądanie dziennika audytu | — | — | ✔ |
| Dostęp do treści cudzych zadań | — | — | — |

Administrator widzi metadane zadań (status, rozmiar, czas), ale nie ma dostępu do ich treści. Oryginał można obejrzeć wyłącznie w procedurze odzyskiwania.

### 7.7. Obliczanie statystyk

| Statystyka | Wzór / definicja | Uwagi |
|---|---|---|
| Usunięte słowa | Liczba słów w stanie „muted” w zatwierdzonym planie | Wyciszenia automatyczne i ręczne. |
| Zamaskowane twarze, tablice, tekst | Liczba ścieżek danego typu w stanie „masked” | Twarz reportera nie jest liczona. |
| Zmodyfikowane głosy | Liczba mówców o roli „other” |  |
| Czas przetwarzania | Koniec renderowania minus początek analizy (s) | Bez czasu oczekiwania w kolejce i przeglądu. |
| RTF | Czas przetwarzania podzielony przez czas materiału | Poniżej 1: szybciej niż czas rzeczywisty. |
| Średnie FPS analizy | Liczba przeanalizowanych klatek podzielona przez czas analizy obrazu | Dla MP3 nie dotyczy. |
| Ilość przetworzonych danych | Rozmiar wejścia i wyniku (bajty), czas materiału (s), liczba klatek |  |
| Statystyki globalne | Sumy, średnie i mediana RTF dla zadań i sesji z wybranego okresu | Dane liczbowe bez danych osobowych. |

Przykład: materiał reportaz_ulica.mp4 trwa 12:41 (761 s), przetwarzanie trwało 475 s (07:55), więc RTF = 475 / 761 = 0,62. W planie jest 37 wyciszonych słów, 14 ścieżek twarzy, 3 tablice i 22 fragmenty tekstu, co system pokazuje na ekranie statystyk (Rys. 3).

### 7.8. Kategorie danych osobowych w mowie

| Kategoria | Przykład wypowiedzi | Metoda wykrywania |
|---|---|---|
| Imię i nazwisko | Marek Kowalski, pan Nowak | Model rozpoznawania nazw własnych i słowniki imion |
| Adres zamieszkania | ulica Długa dwanaście, Floriańska 3 | Model nazw własnych i reguły (ulica z numerem) |
| Numer telefonu | sześćset dwanaście, trzysta czterdzieści pięć… | Reguły na zapisie cyfrowym i słownym liczb |
| Adres e-mail | jan kropka kowalski małpa serwer kropka pl | Reguły (małpa, kropka) |
| PESEL, numer dokumentu | ciąg 11 cyfr, seria i numer dowodu | Reguły i suma kontrolna PESEL |
| Numer rejestracyjny pojazdu | K R jeden dwa trzy cztery pięć | Reguły wzorców tablic |
| Numer rachunku bankowego | ciąg 26 cyfr | Reguły (IBAN) |
| Data urodzenia | urodzony trzeciego maja tysiąc dziewięćset osiemdziesiątego piątego | Reguły i kontekst słów kluczowych |

Nazwy miejscowości i instytucji same w sobie nie są wyciszane. Administrator może włączać i wyłączać kategorie (WF-63).

### 7.9. Warunki sterujące

- Zadanie plikowe trafia do kolejki, gdy każdy plik przeszedł walidację, a konfiguracja ma co najmniej jedno zaznaczone pole.
- Worker pobiera zadania w kolejności zgłoszeń, po jednym na GPU. Aktywna transmisja ma priorytet nad analizą plików.
- Plik wynikowy powstaje dopiero po zatwierdzeniu planu. Każde kolejne zatwierdzenie tworzy nowy plik wynikowy.
- Zasada „w razie wątpliwości maskuj”: obiekt o pewności powyżej progu niskiego jest maskowany i oznaczany do przeglądu.
- W transmisji klatka trafia na wyjście dopiero po upływie bufora i zakończeniu jej analizy. W przeciwnym razie jest zaciemniana. Do czasu wskazania głosu reportera modyfikowane są wszystkie głosy.
- Czas wygaśnięcia zadania plikowego liczony jest od zakończenia analizy, a segmentu transmisji od jego zakończenia. Retencję krótszą niż 1 godzina dla plików system oznacza ostrzeżeniem, bo może uniemożliwić przegląd.

## 8. Model systemu

### 8.1. Opis tabelaryczny

|  |  |
|---|---|
| Aktorzy | Redaktor, Uprawniony, Administrator, źródło strumienia RTSP, odbiorca strumienia RTSP, harmonogram (zegar systemowy). |
| Opis | Celem systemu jest automatyczne usuwanie z materiałów wideo i audio informacji pozwalających zidentyfikować osoby. Redaktor wybiera, co pseudonimizować, system wykrywa i śledzi twarze, tablice i tekst, wycisza wypowiadane dane osobowe i modyfikuje głosy poza reporterem. Redaktor przegląda i zatwierdza wynik, a oryginał pozostaje w szyfrowanym sejfie do czasu wygaśnięcia retencji. |
| Dane | Konta i role, profile reporterów (zdjęcia, osadzenia), pliki wejściowe, konfiguracja zadania, plan maskowania, pliki wynikowe, strumienie RTSP, wnioski o odzyskanie, statystyki, dziennik audytu. |
| Wyzwalacz | Kliknięcie „Rozpocznij przetwarzanie” po dodaniu poprawnych plików i wyborze konfiguracji, albo „Uruchom transmisję”. |
| Odpowiedź | Plan maskowania do przeglądu, po zatwierdzeniu plik wynikowy, lub zanonimizowany strumień RTSP. Status, postęp i statystyki. W razie błędu komunikat po polsku. |
| Uwagi | Przetwarzanie lokalne, bez usług chmurowych. Dane szyfrowane AES-256. Retencja od 5 s do 7 dni. Decyzja o publikacji należy do redaktora. |

### 8.2. Szkice interfejsu użytkownika

Szkice odwzorowują ustalenia z klientem: pola wyboru FACE, TXT i VOICE, wybór między statystykami dla pliku i globalnymi oraz konsolę transmisji z ograniczeniem opóźnienia do 15 s. Układ ma charakter poglądowy, a ostateczny wygląd powstanie w trakcie implementacji z zachowaniem WCAG 2.1 AA.

![Rys. 1. Szkic ekranu nowego zadania i konfiguracji](img/rys01-ekran-nowego-zadania.png)

*Rys. 1. Szkic ekranu nowego zadania i konfiguracji*

![Rys. 2. Szkic edytora przeglądu wyników](img/rys02-edytor-przegladu.png)

*Rys. 2. Szkic edytora przeglądu wyników*

![Rys. 3. Szkic ekranu statystyk (dla pliku i globalne)](img/rys03-ekran-statystyk.png)

*Rys. 3. Szkic ekranu statystyk (dla pliku i globalne)*

![Rys. 4. Szkic konsoli transmisji na żywo](img/rys04-konsola-transmisji.png)

*Rys. 4. Szkic konsoli transmisji na żywo*

### 8.3. Diagram przypadków użycia

![Rys. 5. Diagram przypadków użycia](img/rys05-przypadki-uzycia.png)

*Rys. 5. Diagram przypadków użycia*

### 8.4. Diagram przepływu danych

![Rys. 6. Diagram przepływu danych](img/rys06-przeplyw-danych.png)

*Rys. 6. Diagram przepływu danych*

## 9. Diagramy sekwencji UML

Diagramy przedstawiają trzy główne scenariusze. Pierwszy to przetwarzanie pliku: logowanie, konfiguracja, analiza, przegląd, zatwierdzenie i pobranie wyniku. Drugi to transmisja na żywo z przyciskiem awaryjnym i trybem fail-closed. Trzeci to kontrolowane odzyskanie oryginału.

![Rys. 7. Diagram sekwencji dla scenariusza przetwarzania pliku](img/rys07-sekwencja-przetwarzanie-pliku.png)

*Rys. 7. Diagram sekwencji dla scenariusza przetwarzania pliku*

![Rys. 8. Diagram sekwencji dla scenariusza transmisji na żywo](img/rys08-sekwencja-transmisja-na-zywo.png)

*Rys. 8. Diagram sekwencji dla scenariusza transmisji na żywo*

![Rys. 9. Diagram sekwencji dla scenariusza odzyskania oryginału](img/rys09-sekwencja-odzyskanie-oryginalu.png)

*Rys. 9. Diagram sekwencji dla scenariusza odzyskania oryginału*

## 10. Projekt architektury systemu

![Rys. 10. Architektura systemu](img/rys10-architektura-systemu.png)

*Rys. 10. Architektura systemu*

System składa się z interfejsu w przeglądarce oraz czterech głównych komponentów uruchomionych na jednym serwerze z GPU, za odwrotnym proxy obsługującym HTTPS. Analiza, przegląd i renderowanie są oddzielnymi etapami połączonymi planem maskowania (rozdział 7.4).

**Komponent 1. Dostęp i bezpieczeństwo.** Uwierzytelnianie z TOTP, role, sejf kluczy, szyfrowanie AES-256-GCM, retencja z usuwaniem kluczy oraz dziennik audytu. Element krytyczny, bo od niego zależy, kto widzi materiały zawierające dane osobowe i czy dane da się odczytać po wygaśnięciu retencji.

**Komponent 2. Silnik anonimizacji.** Workery na GPU. Moduł obrazu wykrywa twarze, tablice i tekst, śledzi je i rozpoznaje reportera. Moduł dźwięku rozpoznaje mowę, dzieli ją na mówców, znajduje dane osobowe, wycisza je i modyfikuje głosy. Renderer (FFmpeg) nakłada maski, składa plik i usuwa metadane. Jest to najbardziej krytyczny element systemu: od niego zależą skuteczność anonimizacji (NF-01 do NF-10), czas przetwarzania i jakość wyniku. Modele są ukryte za interfejsami modułów, więc można je wymieniać po benchmarku.

**Komponent 3. Zadania, przegląd i statystyki.** API zadań (przyjęcie, walidacja, kolejka, plan maskowania, zatwierdzenie), obsługa wniosków o odzyskanie oryginału oraz statystyki. Odpowiada za to, aby żaden niezatwierdzony wynik nie opuścił systemu.

**Komponent 4. Transmisje na żywo.** Pipeline czasu rzeczywistego korzystający z tych samych modeli co Komponent 2, serwer RTSP, bufor opóźnienia, watchdog fail-closed i przycisk awaryjny. Jest krytyczny, bo błąd oznacza wyjście niezanonimizowanej transmisji, a limit 15 s zostawia niewiele zapasu.

**Zasoby.** Serwer referencyjny (NF-15): GPU NVIDIA z min. 12 GB VRAM, 8 rdzeni CPU, 32 GB RAM, 2 TB NVMe. Jedno GPU obsługuje w danej chwili jedną sesję transmisji i jedno zadanie plikowe, przy czym transmisja ma priorytet.

## 11. Kryteria akceptacji

Każde wymaganie o priorytecie M ma odpowiadający mu test akceptacyjny. Poniżej najważniejsze scenariusze.

### 11.1. Zestawy testowe i sposób pomiaru skuteczności

Progi skuteczności (NF-01 do NF-10) są weryfikowane na zestawach przygotowanych przez zespół. Dane testowe zawierają wyłącznie osoby, które wyraziły zgodę, dane fikcyjne lub zbiory publiczne o odpowiedniej licencji.

| Zestaw | Zawartość | Użycie |
|---|---|---|
| ZT-W (wideo) | Co najmniej 12 nagrań (łącznie min. 45 min): 720p, 1080p i 4K, H.264 i H.265, wnętrza i plener, tłum, tablice rejestracyjne, ekrany z tekstem. Adnotacje co 1 s w narzędziu CVAT: twarze, tablice, słowa tekstu, reporter. | NF-01 do NF-03, NF-06, NF-07, NF-11 |
| ZT-A (audio) | Co najmniej 20 nagrań polskich i angielskich (łącznie min. 60 min), od studyjnych po reporterskie z hałasem, z transkrypcją wzorcową i oznaczonymi fikcyjnymi danymi osobowymi. | NF-04, NF-05, NF-09, NF-10 |
| ZT-R (rozpoznawanie) | Zdjęcia 3 reporterów testowych oraz galeria 50 osób z publicznego zbioru twarzy. Próbki głosu do testu weryfikacji mówcy. | NF-07, NF-08, NF-09 |

Pokrycie obiektu przez maskę liczone jest jako część powierzchni ramki adnotacji zakrytej maską. Instancja jest zaliczona, gdy pokrycie wynosi co najmniej 90%. Skuteczność to odsetek zaliczonych instancji (czułość). WER liczony jest po normalizacji tekstu (wielkość liter, interpunkcja).

### 11.2. Scenariusze testowe

| ID testu | Wymaganie | Scenariusz | Oczekiwany wynik |
|---|---|---|---|
| T-01 | WF-01, WF-02, WF-03 | Logowanie z poprawnym hasłem i błędnym kodem, potem z poprawnym. Następnie 5 błędnych prób. | Błędny kod odrzucony, poprawny wpuszcza. Po 5 próbach blokada na 15 min. |
| T-02 | WF-04, NF-19 | Redaktor wywołuje adres panelu administratora i pobiera zadanie innego redaktora przez podmianę identyfikatora. | Odmowa (403 lub 404). |
| T-03 | WF-07, WF-08 | Utworzenie profilu reportera z 5 zdjęciami. Próba dodania zdjęcia innej osoby, zdjęcia bez twarzy i profilu bez zgody. | Poprawny profil zapisany. Pozostałe przypadki odrzucone z komunikatem. |
| T-04 | WF-09, WF-10 | Przesłanie: poprawnego MP4 1080p, pliku tekstowego z rozszerzeniem .mp4, materiału 31 min, 480p i MKV. Przerwanie wysyłania w połowie. | Poprawny plik przyjęty, reszta odrzucona z przyczyną. Wysyłanie wznowione. |
| T-05 | WF-11 | Odznaczenie wszystkich pól FACE, TXT, VOICE. Dodanie pliku MP3. | Blokada rozpoczęcia z komunikatem. Dla MP3 pola FACE i TXT niedostępne. |
| T-06 | WF-18, WF-21, WF-22, NF-01 | Przetworzenie zestawu ZT-W z włączonym FACE. | Min. 97% twarzy pokryte maską, maska podąża za ruchem. |
| T-07 | WF-19, NF-02 | Przetworzenie nagrań z tablicami rejestracyjnymi. | Min. 95% tablic pokrytych maską. |
| T-08 | WF-20, NF-03 | Przetworzenie nagrań z ekranami i napisami. | Min. 95% słów tekstu pokrytych maską. |
| T-09 | WF-24, NF-07 | Materiał z reporterem i dwiema osobami postronnymi, w tym osobą podobną do reportera. | Reporter bez maski, pozostali zamaskowani, pozycje niepewne oznaczone. |
| T-10 | WF-25, WF-27, WF-28, NF-04, NF-05 | Przetworzenie ZT-A. Ponowne rozpoznanie mowy na wyniku. | WER najwyżej 10%. Min. 85% danych osobowych wyciszonych. Wyciszonych słów nie da się odczytać w wyniku. |
| T-11 | WF-29, NF-09, NF-10 | Modyfikacja głosów w ZT-A i test weryfikacji mówcy. Głos reportera porównany z oryginałem. | Najwyżej 5% par uznanych za tego samego mówcę. WER wzrasta o najwyżej 5 p.p. Głos reportera bez zmian. |
| T-12 | WF-30, WF-45 | Zadanie z twarzą reportera. Zmiana wskazanego mówcy w przeglądzie. | System proponuje właściwego mówcę w min. 80% nagrań. Po zmianie nowy mówca niezmodyfikowany, poprzedni zmodyfikowany. |
| T-13 | WF-31 | Nagranie z fragmentem po niemiecku. | Fragment oznaczony do przeglądu, głos zmodyfikowany. |
| T-14 | WF-33 do WF-39 | W przeglądzie: odmaskowanie ścieżki, dodanie maski ręcznej, wyciszenie dodatkowego słowa, przywrócenie słowa, zatwierdzenie. | Wynik odzwierciedla wszystkie zmiany, odmaskowanie widoczne w dzienniku audytu. |
| T-15 | WF-16 | Próba pobrania wyniku przed zatwierdzeniem, także bezpośrednim adresem. | Odmowa dostępu. |
| T-16 | WF-14, WF-15 | Analiza wyniku narzędziem ffprobe dla pliku z GPS, tytułem, tagami ID3 i okładką. | Kontener, kodek, rozdzielczość i liczba klatek jak w wejściu. Brak metadanych i dodatkowych strumieni. |
| T-17 | WF-22, NF-08 | Rozpoznanie twarzy niezależnym modelem na zamaskowanych twarzach (galeria 50 osób). | Trafienie rank-1 najwyżej 5%. |
| T-18 | WF-32 | Weryfikacja zwrotna na wyniku z celowo pominiętą maską. | Pozostałość zgłoszona do przeglądu. |
| T-19 | NF-11 | Pliki 30 min: 1080p, 4K i MP3 na serwerze referencyjnym. | RTF do 2,0 (1080p), 4,0 (4K), 0,3 (MP3). |
| T-20 | WF-40, WF-41, WF-42, NF-12 | Źródło RTSP z pliku testowego (30 min, 1080p, 25 klatek/s). Odtworzenie wyniku w zewnętrznym odtwarzaczu. | Opóźnienie do 15 s dla 95% czasu, twarze zamaskowane, strumień wymaga hasła. |
| T-21 | WF-43 | Kliknięcie „Zaciemnij i wycisz” w trakcie sesji. | Czarny obraz i cisza na wyjściu do 1 s, wznowienie po odwołaniu. |
| T-22 | WF-44, NF-22 | Zatrzymanie procesu detekcji i sztuczne obciążenie GPU w trakcie sesji. | Zaciemnienie do 1 s, alarm, automatyczne wznowienie po odzyskaniu sprawności. |
| T-23 | WF-45, WF-48 | Wskazanie głosu reportera w trakcie sesji i zakończenie sesji. | Głos reportera niezmodyfikowany od chwili wskazania. Statystyki sesji zapisane. |
| T-24 | WF-49 do WF-52 | Wniosek bez kodu TOTP, zatwierdzenie przez wnioskodawcę, poprawny przebieg, drugie użycie linku, próba po wygaśnięciu retencji. | Odmowy w trzech pierwszych i ostatnim przypadku. Pobrany oryginał ma identyczny skrót. Wpisy w dzienniku. |
| T-25 | WF-54, WF-55, NF-20 | Retencja 5 s, 7 dni, 4 s i 8 dni. Sprawdzenie po upływie 5 s. | Wartości 5 s i 7 dni przyjęte, 4 s i 8 dni odrzucone. Klucz usunięty do 5 s, pliki do 60 s, zadanie „wygasłe”, statystyki zachowane. |
| T-26 | WF-57, NF-16 | Skan nośnika po zakończeniu zadań: sygnatury plików multimedialnych, nagłówki szyfrowania, przegląd repozytorium pod kątem kluczy. | Brak jawnych plików multimedialnych i kluczy. Pliki mają strukturę AES-256-GCM. |
| T-27 | WF-58 do WF-60 | Zadanie wzorcowe (3 twarze, 2 tablice, 5 wyciszonych słów). Widok „Dla pliku” i „Globalne”. | Liczby zgodne z wzorcem, a globalne równe sumie zadań. |
| T-28 | WF-62, NF-21 | Wykonanie operacji wrażliwych i próba zmiany wpisu w dzienniku. | 100% operacji widocznych. Zmiana niemożliwa. |
| T-29 | NF-14, WF-13, NF-22 | 10 plików po 30 min w kolejce i równoległa sesja na żywo. Zabicie workera w trakcie analizy. | Wszystkie pliki przetworzone, transmisja do 15 s. Zadanie wznowione bez utraty. |
| T-30 | NF-24, WF-64 | Audyt axe-core wszystkich ekranów, obsługa wyłącznie klawiaturą, sprawdzenie kontrastu i języka strony. | Brak błędów krytycznych i poważnych. Wszystkie ścieżki główne dostępne z klawiatury. |

## 12. Ryzyka projektowe

### 12.1. Rejestr ryzyk

| Ryzyko | Skutek | Działanie zapobiegawcze |
|---|---|---|
| Cele skuteczności (97%, 95%, 95%, WER 10%) trudne do osiągnięcia w trudnych nagraniach (ruch, małe obiekty, hałas) | Niespełnienie NF-01 do NF-05 | Benchmark modeli w pierwszym inkremencie, strojenie progów, detekcja kafelkowana dla 4K, zasada „w razie wątpliwości maskuj”, obowiązkowy przegląd. |
| Zakres duży w stosunku do zespołu 3-osobowego i terminu | Niepełna implementacja | Gotowe modele zamiast własnych, inkrementy (12.2), najpierw priorytet M, wymagania S i C przy zapasie czasu, transmisja po trybie plikowym. |
| Opóźnienie transmisji powyżej 15 s lub niewystarczające GPU | Naruszenie NF-12, ryzyko wypuszczenia materiału | Priorytet transmisji, fail-closed, 720p i 1080p jako gwarantowane, detekcja na zmniejszonym obrazie, test obciążeniowy T-20 i T-29. |
| Odtworzenie tożsamości mimo maskowania (słaba modyfikacja głosu, kontekst, metadane) | Naruszenie RODO, utrata zaufania klienta | Pełne zamalowanie, losowe parametry głosu, testy NF-08 i NF-09, usuwanie metadanych, informacja o ograniczeniach (WF-65). |
| Błędne rozpoznanie reportera (odsłonięcie cudzej twarzy) | Ujawnienie tożsamości | Konserwatywny próg, maskowanie w razie wątpliwości, limit NF-07 dla cudzych twarzy, przegląd. |
| Utrata lub wyciek klucza głównego | Utrata danych albo ich ujawnienie | Klucz jako sekret poza repozytorium i bazą, kopia offline, ograniczony dostęp do serwera, procedura rotacji, dokumentacja wdrożenia. |
| Przetwarzanie danych biometrycznych reportera (art. 9 RODO) | Ryzyko prawne | Zgoda reportera (WF-08), minimalizacja, szyfrowanie, usunięcie na żądanie, DPIA po stronie klienta. |
| Licencje modeli i bibliotek (AGPL, modele tylko niekomercyjne, patenty kodeków, GPL w FFmpeg) | Ograniczenia w komercyjnym wdrożeniu | Wybór modeli o liberalnych licencjach, lista licencji w repozytorium (NF-30), zgłoszenie klientowi. W projekcie dydaktycznym użycie dopuszczalne. |
| Dane testowe zawierają dane osobowe | Naruszenie RODO w trakcie projektu | Nagrania własne za zgodą, dane fikcyjne, zbiory publiczne, usunięcie danych po zakończeniu projektu. |
| Zwięzłe ustalenia z klientem wymagające interpretacji (RTSP, WER 90%, retencja, zakres tekstu) | Praca w złym kierunku | Jawne zapisanie przyjętych interpretacji (rozdział 1.4), konfigurowalność tam, gdzie to możliwe. |
| Zbyt duże zaufanie redaktora do automatu | Publikacja z odsłoniętymi danymi | Obowiązkowe zatwierdzenie, lista pozycji do przeglądu, weryfikacja zwrotna, komunikaty o ograniczeniach. |
| Zróżnicowane pliki wejściowe (VFR, HDR, 10-bit, obrót, uszkodzone, wiele ścieżek) | Błędy przetwarzania | Walidacja ffprobe, normalizacja przed analizą, odrzucanie z komunikatem, testy na zróżnicowanych plikach. |
| Duże zużycie miejsca na dysku (4K, kopie, podglądy) | Brak miejsca, awarie | Retencja, usuwanie danych pośrednich, limit 20 GB na plik, NF-15. |

### 12.2. Proponowany plan inkrementów

Plan porządkuje pracę tak, aby po każdym inkremencie powstawała działająca wersja. Całość ma być gotowa do 28.01.2027.

| Inkrement | Zakres | Wymagania i testy |
|---|---|---|
| I1. Szkielet i obraz | Docker Compose, konta z 2FA, role, szyfrowanie i sejf kluczy, przesyłanie i walidacja, kolejka, detekcja i śledzenie twarzy, tablic i tekstu, renderer, prosty podgląd i pobranie, benchmark modeli i zestaw ZT-W. | WF-01 do WF-06, WF-09 do WF-16, WF-18 do WF-23, WF-54 do WF-57. Testy T-01, T-02, T-04 do T-08, T-15, T-16, T-26. |
| I2. Dźwięk, reporter i przegląd | Profile reporterów i rozpoznawanie twarzy, rozpoznawanie mowy, diaryzacja, dane osobowe, wyciszanie, modyfikacja głosu, pełny edytor przeglądu, zatwierdzanie, ZT-A. | WF-07, WF-08, WF-24 do WF-31, WF-33 do WF-39. Testy T-03, T-09 do T-14, T-17. |
| I3. Transmisje na żywo | Pipeline czasu rzeczywistego, serwer RTSP, konsola, przycisk awaryjny, fail-closed, oznaczanie głosu reportera. | WF-40 do WF-45, WF-48. Testy T-20 do T-23. |
| I4. Odzyskiwanie, statystyki i dopracowanie | Wnioski o odzyskanie, statystyki, dziennik audytu, dostępność WCAG, testy obciążeniowe i akceptacyjne, wymagania S i C przy zapasie czasu. | WF-49 do WF-53, WF-58 do WF-65. Testy T-18, T-19, T-24, T-25, T-27 do T-30. |

## 13. Ewolucja systemu

Architektura powinna umożliwić rozwój bez przebudowy. Przewidywane kierunki zmian:

- tryb selektywny dla tekstu (maskowanie tylko danych osobowych) i konfigurowalne kategorie danych,
- odtworzenie selektywne: odkrycie wskazanego pseudonimu zamiast całego oryginału (WF-53),
- dodatkowe formaty (MKV, WebM, WAV, AAC) i protokoły (SRT, RTMP, WebRTC, RTSPS),
- transmisje 4K i skalowanie poziome (wiele GPU, wiele równoległych sesji),
- rozpoznawanie reportera po głosie na podstawie próbki oraz wielu reporterów w jednym materiale,
- syntetyczny głos zastępujący modyfikację sygnałową oraz kolejne języki nagrań i interfejsu,
- anonimizacja dodatkowych cech: sylwetka, tatuaże, logotypy, charakterystyczne otoczenie,
- integracja z systemami redakcyjnymi (CMS, MAM), logowanie jednokrotne (SSO) i klucze sprzętowe (WebAuthn),
- raporty zgodności dla inspektora ochrony danych oraz interfejs API do integracji.

## 14. Sugerowany język i technologie implementacji

| Warstwa | Technologia |
|---|---|
| Frontend | TypeScript, React, Vite, dostępne komponenty (np. React Aria lub Radix UI), nakładka masek w SVG lub canvas, biblioteka tłumaczeń, axe-core w testach |
| Backend i API | Python 3.12, FastAPI, Pydantic, SQLAlchemy, WebSocket dla konsoli transmisji |
| Kolejka i workery | Redis oraz Celery lub RQ, osobny kontener workera z dostępem do GPU |
| Obraz | OpenCV, PyTorch lub ONNX Runtime (CUDA). Detekcja twarzy i tablic: lekki detektor typu YuNet, SCRFD lub YOLO (po sprawdzeniu licencji). Tekst: PaddleOCR (detekcja). Śledzenie: ByteTrack [11]. Rozpoznanie reportera: model typu ArcFace lub SFace |
| Dźwięk | faster-whisper (model klasy Whisper large-v3 [10]), diaryzacja pyannote.audio lub SpeechBrain, dane osobowe: Microsoft Presidio ze spaCy (pl, en) i własnymi regułami, modyfikacja głosu: WORLD (pyworld) lub Praat, test weryfikacji mówcy: SpeechBrain ECAPA-TDNN |
| Media | FFmpeg z NVENC i NVDEC, PyAV, MediaMTX (serwer RTSP), wznawialne przesyłanie plików (protokół tus lub własne fragmentowanie) |
| Bezpieczeństwo | biblioteka cryptography (AES-256-GCM), pyotp (TOTP), argon2-cffi (Argon2id) |
| Baza danych | PostgreSQL |
| Wdrożenie | Docker Compose, NVIDIA Container Toolkit, odwrotne proxy Caddy z certyfikatem TLS (urząd wewnętrzny lub certyfikat klienta) |
| Testy i jakość | pytest, Playwright, axe-core, jiwer (WER), CVAT (adnotacje), k6 lub Locust (obciążenie), trufflehog (wykrywanie sekretów) |

**Uzasadnienie:** Python ma dojrzałe biblioteki do widzenia komputerowego, rozpoznawania mowy i przetwarzania tekstu, a FastAPI pozwala szybko zbudować API z walidacją danych i obsługą dużych plików. Praca na gotowych, wstępnie wytrenowanych modelach działających lokalnie jest realna dla zespołu trzyosobowego i spełnia wymóg, by materiały nie opuszczały serwera. FFmpeg jest standardem w obróbce wideo, obsługuje akcelerację sprzętową i wszystkie wymagane kodeki, a MediaMTX upraszcza obsługę RTSP. Rozdzielenie analizy, przeglądu i renderowania przez plan maskowania ułatwia edytor, odzyskiwanie oryginału i testy. React z gotowymi dostępnymi komponentami ułatwia spełnienie WCAG 2.1 AA, a Docker Compose zapewnia identyczne uruchomienie u każdego członka zespołu i na serwerze klienta. Konkretne modele należy wybrać po benchmarku na zestawach testowych, zwracając uwagę na licencje (NF-30).

## Literatura

[1] Sommerville I., Software Engineering, 10th edition, Pearson, 2016.

[2] ISO/IEC/IEEE 29148:2018, Systems and software engineering. Life cycle processes. Requirements engineering.

[3] Rozporządzenie Parlamentu Europejskiego i Rady (UE) 2016/679 z dnia 27 kwietnia 2016 r. (RODO), Dz.U. UE L 119 z 4.05.2016.

[4] W3C, Web Content Accessibility Guidelines (WCAG) 2.1, W3C Recommendation, 2018.

[5] M’Raihi D. i in., TOTP: Time-Based One-Time Password Algorithm, RFC 6238, IETF, 2011.

[6] Dworkin M., Recommendation for Block Cipher Modes of Operation: Galois/Counter Mode (GCM) and GMAC, NIST SP 800-38D, 2007.

[7] OWASP Foundation, Application Security Verification Standard 4.0.3, 2021.

[8] Schulzrinne H., Rao A., Lanphier R., Real Time Streaming Protocol (RTSP), RFC 2326, IETF, 1998.

[9] Rozporządzenie Parlamentu Europejskiego i Rady (UE) 2024/1689 z dnia 13 czerwca 2024 r. w sprawie sztucznej inteligencji (AI Act), Dz.U. UE L z 12.07.2024.

[10] Radford A. i in., Robust Speech Recognition via Large-Scale Weak Supervision, arXiv:2212.04356, 2022.

[11] Zhang Y. i in., ByteTrack: Multi-Object Tracking by Associating Every Detection Box, ECCV 2022.

[12] Europejska Rada Ochrony Danych (EDPB), Guidelines 01/2025 on Pseudonymisation, 2025.
