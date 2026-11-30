# Specyfikacja: dodatek Home Assistant – mostek magistrali czujników USB-UART → MQTT

Wersja specyfikacji: 1.1 (1.0 + ustalenia z sekcji 13)

## 0. Cel i zasady pracy

Dodatek (add-on) dla Home Assistant OS, napisany w Pythonie. Czyta komunikaty
z magistrali czujników podłączonej przez adapter USB-UART i publikuje je do HA
przez MQTT z auto-discovery. Adapter USB jest w HA **bramką**, a czujniki na
magistrali są **osobnymi urządzeniami** podłączonymi przez tę bramkę.

Zasady pracy:
- Przed implementacją przedstaw plan, strukturę repozytorium i propozycję schematu
  kontraktu do akceptacji. Zadaj pytania z sekcji 13.
- W razie wątpliwości pytaj, nie zgaduj.
- **Wszystko, co wygenerujesz (kod, komentarze, komunikaty logów, `DOCS.md`,
  `CHANGELOG.md`, README, opisy commitów), jest po angielsku.** Wyjątek: polskie
  tłumaczenia (`translations/pl.yaml`, polskie wersje nazw w kontrakcie domyślnym).
- Do komunikacji ze mną używaj języka polskiego.
- Ta specyfikacja jest źródłem prawdy. Jeśli implementacja wymaga odstępstwa,
  uzgodnij je ze mną i zaktualizuj ten plik.

## 1. Środowisko

- Home Assistant OS w maszynie wirtualnej. Adapter USB-UART jest przekazany do VM.
- Dodatek instalowany ze Sklepu z dodatkami (repozytorium dodatków z `repository.yaml`).
- Architektury: `amd64`, `aarch64`.
- Dostęp do portu szeregowego przez `uart: true`.
- Broker MQTT: dodatek Mosquitto. Dane połączenia pobierane z Supervisora
  (`services: mqtt:need`), z opcjonalnym nadpisaniem w opcjach (zewnętrzny broker).
- Dostęp do API HA (`homeassistant_api: true`) w celu odczytu języka systemu (sekcja 4.4).

## 2. Protokół magistrali

### 2.1 Ramka

```
[0x9E 0xAD][treść: ASCII hex, wielkie litery][0xD9 0xEA]
```

- Znaczniki początku (`0x9E 0xAD`) i końca (`0xD9 0xEA`) to **surowe bajty**.
  Leżą poza zakresem ASCII, więc nie kolidują z treścią.
- Treść to tekst ASCII: każdy bajt danych zapisany jako 2 znaki `0-9A-F`.
- Pola wielobajtowe są **little endian** (najpierw młodszy bajt).
- **Brak sumy kontrolnej.** Ramka jest poprawna, gdy:
  - ma oba znaczniki;
  - treść ma parzystą liczbę znaków;
  - treść zawiera wyłącznie znaki `0-9A-F` (małe litery = błąd);
  - długość danych po nagłówku zgadza się z profilem VID/PID z kontraktu.

### 2.2 Nagłówek treści (wspólny dla wszystkich czujników)

| Pole          | Typ        |
|---------------|------------|
| VID           | uint32 LE  |
| PID           | uint32 LE  |
| Numer seryjny | uint32 LE  |

### 2.3 Dane zależne od VID/PID (profile domyślne)

| VID/PID | Dane (w kolejności)                            | Skala            |
|---------|------------------------------------------------|------------------|
| 1/1     | temperatura int16 (U2)                         | 0,1 °C           |
| 1/2     | wilgotność uint8                               | 1 %RH            |
| 1/3     | temperatura int16 (U2), wilgotność uint8       | 0,1 °C / 1 %RH   |

### 2.4 Przykłady

VID=1, PID=3, SN=0x12345678, T=23,5 °C, RH=47 %:
```
9E AD "010000000300000078563412EB002F" D9 EA
```
(tekst w cudzysłowie = znaki ASCII)

Ujemna temperatura: −5,5 °C → raw −55 → `C9FF`.

### 2.5 Odporność parsera

Parser musi poprawnie obsłużyć:
- śmieci między ramkami (ignorowane);
- ramki pocięte na wiele odczytów z portu;
- urwane ramki: nowy znacznik początku przed znacznikiem końca oznacza
  resynchronizację od nowego znacznika;
- zbyt długie ramki: przekroczenie maksymalnej długości z kontraktu oznacza
  odrzucenie i resynchronizację;
- każdą odrzuconą ramkę liczy jako błędną (sekcja 4.1).

## 3. Kontrakt

### 3.1 Rola

Opis komunikatów i profili czujników **nie może być zaszyty w kodzie**. Kontrakt
(YAML) opisuje protokół i typy czujników. Dodanie nowego typu czujnika wymaga
wyłącznie edycji kontraktu.

### 3.2 Lokalizacja i cykl życia

- Plik `contract.yaml` w katalogu konfiguracji dodatku (`addon_config`,
  widocznym w HA jako `/addon_configs/<slug>/`), edytowalny przez Samba / File editor.
- Przy pierwszym starcie, jeśli pliku nie ma, dodatek tworzy go z kontraktu
  domyślnego (profile 1/1, 1/2, 1/3).
- Walidacja przy wczytaniu, z czytelnymi błędami w logu (ścieżka do błędnego
  pola i powód).
- Przeładowanie po zmianie pliku bez restartu dodatku. Przy błędnym nowym
  kontrakcie zostaje ostatni poprawny, a błąd trafia do logu i do encji
  diagnostycznej bramki.

### 3.3 Zawartość

Kontrakt definiuje:

1. **`schema_version`**: wersja schematu kontraktu (sekcja 10.3).
2. **Ramkowanie:** znaczniki początku i końca, kodowanie (hex-ascii, wielkie
   litery), endianness, maksymalna długość treści.
3. **Nagłówek:** pola VID, PID, SN, ich typy i kolejność.
4. **Profile** identyfikowane parą VID/PID, każdy z polami:
   - `manufacturer`, `model`: tekst lub słownik języków (sekcja 4.4);
   - `report_interval`, `missed_reports`: opcjonalne (sekcja 6);
   - polityka publikacji: opcjonalna, na poziomie profilu (sekcja 5.2);
   - lista pól danych w kolejności występowania w ramce.
5. **Pole danych:**
   - `key`: identyfikator pola (`[a-z0-9_]+`), stały, używany w `unique_id`;
   - `type`: `int8 | uint8 | int16 | uint16 | int32 | uint32`;
   - `scale`, `precision`;
   - `device_class`, `unit`, `state_class` (sekcja 4.3);
   - `name`: tylko dla pól bez standardowego `device_class` (sekcja 4.4);
   - opcjonalny zakres poprawnych wartości (`min`, `max`, po przeskalowaniu).
     Wartość spoza zakresu nie jest publikowana i trafia do logu;
   - polityka publikacji: opcjonalna, nadpisuje ustawienia profilu (sekcja 5.2).
6. **`overrides`** (opcjonalnie): ustawienia dla konkretnych egzemplarzy, kluczowane
   tożsamością czujnika (VID, PID, SN). Na razie obejmuje `report_interval`
   i `missed_reports`.

### 3.4 Schemat (`schema_version: 1`, zaakceptowany)

```yaml
schema_version: 1                     # int, wymagane

framing:
  start: "9EAD"                       # surowe bajty znacznika jako hex; ≥1 bajt; bez bajtów ASCII 0-9/A-F
  end: "D9EA"
  encoding: hex_ascii_upper           # enum; w v1 tylko ta wartość
  endianness: little                  # little | big
  max_payload_chars: 256              # znaki między znacznikami; parzysta, ≥ długość nagłówka

header:                               # dokładnie klucze vid, pid, serial (dowolna kolejność); typy uint8..uint32
  - { key: vid,    type: uint32 }
  - { key: pid,    type: uint32 }
  - { key: serial, type: uint32 }

profiles:                             # para (vid, pid) unikalna
  - vid: 1
    pid: 3
    manufacturer: "DIY"               # tekst | {en: wymagane, <język>: ...}
    model: { en: "Temperature & humidity sensor", pl: "Czujnik temperatury i wilgotności" }
    report_interval: 10               # opcjonalne, s > 0
    missed_reports: 3                 # opcjonalne, int ≥ 1
    publish:                          # opcjonalne, każdy klucz opcjonalny
      mode: on_change                 # every | on_change
      deadband: 0                     # ≥ 0, jednostki po przeskalowaniu
      max_interval: 300               # s, 0 = wyłączone
      min_interval: 0                 # s, 0 = wyłączone
    fields:                           # kolejność jak w ramce; key unikalny w profilu
      - key: temperature              # [a-z0-9_]+, część unique_id – NIE zmieniać
        type: int16                   # int8|uint8|int16|uint16|int32|uint32
        scale: 0.1                    # domyślnie 1
        precision: 1                  # domyślnie: liczba miejsc po przecinku w scale
        device_class: temperature     # klasa sensora HA; jednostka walidowana względem klasy
        unit: "°C"
        state_class: measurement      # domyślnie measurement | total | total_increasing | none
        min: -40                      # opcjonalne, po przeskalowaniu
        max: 85
        publish: { deadband: 0.2 }    # opcjonalne, nadpisuje profil
      - key: humidity
        type: uint8
        device_class: humidity
        unit: "%"
        publish: { deadband: 1 }
      # pole bez device_class:
      # - key: dew_point_raw
      #   type: int16
      #   name: { en: "Dew point raw", pl: "Punkt rosy (surowy)" }   # tu wymagane
      # pole pomijane (zachowuje długość ramki, nie jest publikowane):
      # - { key: reserved, type: uint8, ignore: true }

overrides:                            # opcjonalne
  - { vid: 1, pid: 3, serial: 0x12345678, report_interval: 120 }   # serial: int (dozwolone 0x...)
```

Reguły walidacji poza typami:
- długość danych każdego profilu mieści się w `max_payload_chars`;
- nieznany `device_class` albo jednostka niezgodna z klasą to błąd;
- `name` przy `device_class` to ostrzeżenie, nazwa jest ignorowana;
- pole bez `device_class` i bez `name` (poza `ignore: true`) to błąd;
- słownik języków bez `en` to błąd;
- `min > max` to błąd;
- override wskazujący nieistniejący profil to ostrzeżenie;
- nieznane klucze to błąd (literówki nie przechodzą po cichu).

Przeładowanie: sprawdzanie `mtime` i skrótu treści co 5 s. Polling jest pewniejszy
niż inotify przy zapisie przez Sambę. Plik z `schema_version` nowszą niż obsługiwana
przy przeładowaniu jest traktowany jak każdy błędny kontrakt: zostaje ostatni poprawny.
Przy starcie bez poprawnego kontraktu mostek nie dekoduje ramek.

### 3.5 Pierwszeństwo ustawień

| Ustawienie              | Kolejność (od najwyższego)                       |
|-------------------------|--------------------------------------------------|
| Timeout dostępności     | `overrides` → profil → opcje dodatku             |
| Polityka publikacji     | pole → profil → opcje dodatku                    |

## 4. Model w Home Assistant

### 4.1 Bramka (adapter USB) = urządzenie

- Identyfikator oparty na numerze seryjnym adaptera (ze ścieżki
  `/dev/serial/by-id/`), a gdy go brak, na nazwie bramki z opcji dodatku.
- Encje diagnostyczne (`entity_category: diagnostic`):
  - stan połączenia z portem;
  - licznik poprawnych ramek;
  - licznik błędnych ramek;
  - licznik ramek od nieznanych VID/PID;
  - czas ostatniej ramki;
  - liczba znanych czujników;
  - stan kontraktu (OK / błąd, z opisem błędu w atrybucie).

### 4.2 Czujnik = urządzenie

- Tożsamość = VID + PID + numer seryjny. Nie adres ani kolejność na magistrali.
- `identifiers` wyprowadzone z tożsamości.
- `via_device` wskazuje bramkę.
- `manufacturer` i `model` z profilu, `model_id` = `VID:PID`, `serial_number` = SN.
- Każde pole danych z profilu to encja z `unique_id` wyprowadzonym z tożsamości
  urządzenia i `key` pola.
- Schemat `identifiers` i `unique_id` jest stały (sekcja 10.1).

### 4.3 Klasy i jednostki

- Pole ze standardowym parametrem **musi** mieć `device_class` ze standardowego
  zestawu HA dla sensorów oraz jednostkę dopuszczalną dla tej klasy (np. `°C`
  dla `temperature`, `%` dla `humidity`). Zgodność klasy i jednostki jest
  sprawdzana przy walidacji kontraktu.
- Pole z parametrem spoza standardowych klas nie ma `device_class`, ale wtedy
  wymaga `name` (sekcja 4.4).
- `state_class` domyślnie `measurement`, z możliwością nadpisania
  (np. `total_increasing` dla liczników).

### 4.4 Nazwy i tłumaczenia

- **Pole z `device_class`:** nazwy się nie podaje. Mostek nie wysyła `name`
  w discovery, a HA nadaje nazwę z klasy w języku systemu. Jeśli `name` jest
  mimo to podane, walidacja zgłasza ostrzeżenie, a nazwa jest ignorowana.
- **Pole bez `device_class`:** `name` jest wymagane.
- `name`, `manufacturer` i `model` mają postać tekstu albo słownika języków,
  np. `{en: "Dew point", pl: "Punkt rosy"}`. W słowniku klucz `en` jest
  **obowiązkowy**.
- Wybór wersji językowej: mostek odczytuje język systemu HA z API. Gdy słownik
  nie ma tego języka, używa `en`.
- Tłumaczenia etykiet i opisów opcji dodatku w katalogu `translations/`:
  `en.yaml` i `pl.yaml`.

## 5. Discovery i publikacja

### 5.1 Discovery

- Automatyczne wykrywanie: pierwsza poprawna ramka od nowej tożsamości o znanym
  VID/PID powoduje publikację discovery i pojawienie się urządzenia w HA.
- Nieznany VID/PID trafia do logu (z surową treścią) i licznika bramki, bez
  tworzenia urządzenia.
- Wiadomości discovery z flagą retain.
- Ponowna publikacja discovery po wiadomości birth HA
  (`homeassistant/status` = `online`).
- Zaproponuj discovery per urządzenie (wszystkie komponenty w jednej wiadomości)
  albo per encję i uzasadnij wybór.

### 5.2 Polityka publikacji stanów

Parametry (pierwszeństwo według sekcji 3.5):
- `mode`: `every` (każdy odczyt) lub `on_change` (tylko zmiany);
- `deadband`: minimalna zmiana wartości po przeskalowaniu, wymagana do publikacji
  w trybie `on_change`. Porównanie z **ostatnią opublikowaną** wartością, nie
  z ostatnio odebraną;
- `max_interval`: publikuj co najmniej co N sekund, nawet bez zmiany
  (0 = wyłączone);
- `min_interval`: nie publikuj częściej niż co N sekund (0 = wyłączone). Gdy
  wartość zmieni się w czasie blokady, po jej upływie publikowana jest najnowsza
  wartość, a nie zgubiona.

Wymagania:
- Stany publikowane z flagą retain.
- Polityka publikacji nie wpływa na dostępność (sekcja 6).

## 6. Dostępność

- Dostępnością zarządza mostek na podstawie **odebranych poprawnych ramek**,
  a nie publikacji MQTT. Nie używaj `expire_after`.
- Bramka: temat dostępności z LWT (offline przy utracie połączenia mostka
  z brokerem) oraz offline przy utracie portu szeregowego.
- Czujnik: własny temat dostępności. Timeout = `report_interval × missed_reports`,
  wyliczany według pierwszeństwa z sekcji 3.5.
- Encje czujnika mają dwa tematy dostępności (bramki i własny czujnika)
  z `availability_mode: all`. Awaria adaptera albo mostka od razu oznacza
  wszystkie czujniki jako niedostępne, bez czekania na ich timeouty.
- Czujnik wraca do „online” przy pierwszej poprawnej ramce.
- Po restarcie mostka zapamiętane czujniki startują jako niedostępne, dopóki
  nie nadejdzie od nich ramka.
- Przejścia online/offline są logowane na poziomie info.

## 7. Trwały stan

- Poznane czujniki (tożsamość, profil) zapamiętywane w `/data`, żeby po restarcie
  od razu przywrócić discovery.
- Plik stanu ma własną wersję schematu i migracje na tych samych zasadach co
  kontrakt (sekcja 10.3).

## 8. Opcje dodatku (UI HA)

- Port szeregowy: `device(subsystem=tty)`.
- Parametry portu: prędkość (domyślnie 115200), bity danych, parzystość,
  bity stopu (domyślnie 8N1).
- Nazwa bramki (gdy adapter nie ma numeru seryjnego).
- Opcjonalne nadpisanie połączenia MQTT (host, port, użytkownik, hasło).
- Poziom logowania. Na poziomie debug logowane są surowe ramki w hex.
- Wartości domyślne: `report_interval`, `missed_reports`, polityka publikacji
  (`mode`, `deadband`, `max_interval`, `min_interval`).
- Etykiety i opisy opcji przetłumaczone (sekcja 4.4).

## 9. Wymagania niefunkcjonalne

- Automatyczne wznawianie połączenia z portem i z brokerem MQTT.
- Kod podzielony na moduły: parser ramek, kontrakt (wczytywanie, walidacja,
  migracje), dekoder, polityka publikacji i dostępności, warstwa MQTT/HA.
- Parser, dekoder, polityka publikacji i dostępność działają i dają się testować
  bez MQTT i bez sprzętu.
- Wersje zależności przypięte (obraz bazowy, `requirements.txt`).

## 10. Wersjonowanie i dostarczanie

### 10.1 Wersja dodatku

- Wersjonowanie semantyczne (`MAJOR.MINOR.PATCH`) w polu `version` w `config.yaml`,
  start od `0.1.0`:
  - MAJOR: zmiany niekompatybilne (np. format kontraktu wymagający migracji,
    zmiana identyfikatorów urządzeń lub encji);
  - MINOR: nowe funkcje kompatybilne wstecz;
  - PATCH: poprawki błędów.
- Każda wersja ma wpis w `CHANGELOG.md` (format Keep a Changelog), z wyraźnie
  oznaczonymi zmianami niekompatybilnymi i krokami dla użytkownika.
- Tag w gicie dla każdej wersji (`v1.2.3`).
- **Zmiana schematu `unique_id` lub `identifiers` jest zabroniona bez wersji
  MAJOR i migracji**, bo zerwałaby historię encji w HA.

### 10.2 Dostarczanie obrazów

- Workflow GitHub Actions budujący obrazy dla `amd64` i `aarch64` oficjalnymi
  akcjami z repozytorium `home-assistant/builder` (sekcja 13, pkt 2) i publikujący
  je w GHCR przy tagu wersji.
- Tryb dostarczania: gotowe obrazy z polem `image` w `config.yaml` (sekcja 13).
  Dockerfile musi pozwalać na lokalne zbudowanie dodatku (rozwój, dodatek lokalny).
- Kopia zapasowa dodatku obejmuje `/data` i katalog konfiguracji (kontrakt),
  tak żeby przywrócenie kopii sprzed aktualizacji przywracało pełny stan.

### 10.3 Wersja schematu kontraktu

- `schema_version` w kontrakcie to liczba całkowita, start od `1`, niezależna od
  wersji dodatku.
- Przy wczytaniu:
  - wersja obsługiwana: wczytaj;
  - wersja starsza z dostępną migracją: zrób kopię pliku
    (`contract.yaml.bak-v<N>-<data>`), zmigruj, zapisz i zaloguj, co zmieniono;
  - wersja nowsza niż obsługiwana albo brak migracji: odmów dekodowania
    z jasnym komunikatem w logu i w encji diagnostycznej stanu kontraktu.
    Nie nadpisuj pliku.
- Migracje jako osobne funkcje `vN → vN+1`, łączone łańcuchowo.
- `DOCS.md` zawiera tabelę: wersja dodatku → obsługiwane `schema_version`.

## 11. Testy i narzędzia

Testy jednostkowe (pytest):
- **Parser:** wszystkie trzy profile, temperatury ujemne, ramka pocięta na
  kawałki, śmieci między ramkami, małe litery, nieparzysta długość, zła długość
  dla profilu, brak znacznika końca, nowy znacznik początku w trakcie ramki,
  przekroczenie maksymalnej długości.
- **Kontrakt:** poprawny kontrakt domyślny, błędy schematu, niezgodna para
  klasa/jednostka, `name` przy `device_class` (ostrzeżenie), brak `name` bez
  `device_class` (błąd), słownik nazw bez `en` (błąd), zachowanie ostatniego
  poprawnego kontraktu po błędnej zmianie.
- **Dekoder:** wartości spoza zakresu `min`/`max`, nieznany VID/PID.
- **Nazwy:** wybór wersji językowej z fallbackiem na `en`.
- **Publikacja:** `every` vs `on_change`, strefa martwa z powolnym dryfem,
  `max_interval`, `min_interval` z publikacją najnowszej wartości po blokadzie,
  pierwszeństwo pole → profil → opcje.
- **Dostępność:** wyliczanie timeoutu z warstw, przejścia online/offline,
  wpływ dostępności bramki, stan po restarcie.
- **Wersjonowanie:** wczytanie aktualnej wersji, migracja łańcuchowa z kopią,
  odmowa dla wersji nowszej bez nadpisywania pliku, migracja pliku stanu.

Narzędzia:
- Symulator: skrypt generujący ramki dla kilku wirtualnych czujników (różne
  profile, ujemne temperatury, okresowe błędne ramki, czujnik, który milknie)
  na wirtualny port szeregowy (np. `socat` pty), do testów bez sprzętu.

## 12. Rezultat

Repozytorium dodatków zawierające:
- `repository.yaml`;
- katalog dodatku: `config.yaml`, `Dockerfile`, `requirements.txt`, skrypt
  startowy, kod źródłowy, kontrakt domyślny, `translations/en.yaml`,
  `translations/pl.yaml`, `DOCS.md`, `CHANGELOG.md`;
- testy i symulator;
- workflow GitHub Actions (sekcja 10.2);
- `README.md` repozytorium;
- tę specyfikację (`SPEC.md`), aktualizowaną przy uzgodnionych zmianach.

`DOCS.md` obejmuje: instalację (w tym przekazanie USB do VM), opcje, opis
kontraktu z przykładem dodania nowego typu czujnika, pierwszeństwo ustawień,
diagnostykę i rozwiązywanie problemów, tabelę wersji schematu kontraktu.

## 13. Ustalenia (zaakceptowane 2026-11-30)

1. **Tożsamość:** zawsze VID+PID+SN. SN jest unikalny w obrębie pary VID/PID.
   Jeden adapter (port) na instancję dodatku.
2. **Dostarczanie:** gotowe obrazy multi-arch z GHCR,
   `image: ghcr.io/sensorsimpl/sensorbus` (bez `{arch}`). Repozytorium:
   `https://github.com/SensorSimpl/ha-sensors-bus`, slug `sensorbus`, licencja MIT.
   Budowanie: akcje kompozytowe z repozytorium `home-assistant/builder`
   (`prepare-multi-arch-matrix`, `build-image`, `publish-multi-arch-manifest`,
   wersja 2026.09.0). Stara pojedyncza akcja `home-assistant/builder` jest
   wycofana, więc `build.yaml` nie jest używany. Obraz bazowy przypięty w
   Dockerfile: `ghcr.io/home-assistant/base-python:3.13-alpine3.24-2026.11.1`.
3. **Wartości domyślne** (czujniki nadają co 10 s):
   - opcje dodatku: `report_interval` 10 s, `missed_reports` 3 (timeout 30 s),
     `mode` `on_change`, `deadband` 0, `max_interval` 300 s, `min_interval` 0;
   - profile 1/1–1/3: `report_interval` 10, `missed_reports` 3, `deadband`
     temperatury 0,2 °C, wilgotności 1 %, pozostałe z opcji.
4. **Discovery per urządzenie** (`homeassistant/device/<device_id>/config`):
   - urządzenie pojawia się w HA od razu, ze wszystkimi encjami;
   - jedna wiadomość retained na urządzenie;
   - `device`, `origin` i dostępność podane raz;
   - zmiana profilu to podmiana jednej wiadomości (usunięty komponent wysyłany jako
     `{"platform": "sensor"}`).

   Wymaga HA ≥ 2024.11 (sprawdzone w kodzie: obsługa `components` pojawia się
   w 2024.11.0), zadeklarowane jako `homeassistant: "2024.11.0"` w `config.yaml`.
   Zalecane HA ≥ 2026.11: starsze wersje przy usunięciu pojedynczej encji albo
   wyłączonego komponentu usuwają całe urządzenie (home-assistant/core#186084).
   Zweryfikowane w kodzie HA: encja sensora MQTT bez `name`,
   ale z `device_class`, dostaje przetłumaczoną nazwę klasy.
5. **Schemat kontraktu:** sekcja 3.4.
6. **Identyfikatory (stałe, sekcja 10.1):**
   - urządzenie czujnika: `sensorbus_<vid:08x>_<pid:08x>_<sn:08x>`;
   - encja czujnika: `<device_id>_<key>`;
   - bramka: `sensorbus_gw_<numer seryjny adaptera albo nazwa bramki, slug>`;
   - encja bramki: `<gateway_id>_<diag_key>`.

   Numer seryjny adaptera jest odczytywany z sysfs (pyserial `list_ports`), co działa
   niezależnie od formatu nazwy w `/dev/serial/by-id/`. `serial_number` czujnika to
   SN jako 8 cyfr hex, wielkimi literami.
7. **Tematy MQTT** (`<sid>` = `<vid:08x>_<pid:08x>_<sn:08x>`, `<gid>` = id bramki):
   - `sensorbus/gateway/<gid>/availability`: `online`, `port_lost`
     (utrata portu) albo `offline` (LWT);
   - `sensorbus/gateway/<gid>/<diag_key>` oraz `.../contract/attributes` (JSON);
   - `sensorbus/sensor/<sid>/availability` (`online` / `offline`);
   - `sensorbus/sensor/<sid>/<key>`: osobny temat na pole, retained.

   Encje czujników mają dwa wpisy dostępności (temat bramki z szablonem
   „tylko `online` = dostępne” i temat czujnika) z `availability_mode: all`.
   Encje diagnostyczne bramki zależą tylko od LWT (szablon „`offline` =
   niedostępne”), żeby przy utracie portu pokazywały stan „rozłączony”, a nie
   „niedostępny”.
8. **Liczniki:** nieznany VID/PID liczony tylko w liczniku „nieznane”. Wartość spoza
   `min`/`max` nie czyni ramki błędną: czujnik jest online, w logu pojawia się
   ostrzeżenie z limitem częstości. Liczniki nie są utrwalane
   (`state_class: total_increasing`).
9. **Polityka publikacji:** warunki sprawdzane przy każdej odebranej ramce.
   `max_interval` publikuje najnowszą wartość, gdy przyjdzie ramka, a od ostatniej
   publikacji minęło ≥ N s. Nie ma timera, więc milczący czujnik nie jest
   „odświeżany” starą wartością. `min_interval` ma timer: po końcu blokady
   publikuje najnowszą odebraną wartość, jeśli spełnia warunki trybu. W trybie
   `every` `deadband` jest ignorowany.
10. **Usunięcie urządzenia w HA:** mostek czyści swoje tematy retained i zapomina
    czujnik. Czujnik, który dalej nadaje, wraca przy następnej ramce. Mostek sam
    niczego nie usuwa.
11. **Pola pomijane:** `ignore: true` (dekodowane dla długości, niepublikowane).
12. **MQTT:** bez TLS w 0.1.0. Prefiks discovery stały: `homeassistant`.
13. **Kontrakt domyślny:** `manufacturer: "DIY"`, nazwy modeli en/pl.
14. **Rozwój:** symulator obsługuje pty (Linux/WSL, `os.openpty`) i serwer TCP.
    Mostek uruchomiony poza Supervisorem (tryb deweloperski, argumenty CLI)
    przyjmuje URL pyserial, np. `socket://localhost:5555`.
15. **Walidacja klas HA:** tabela `device_class` → dopuszczalne jednostki
    i `state_class` jest generowana skryptem z kodu HA i zapisana w kodzie
    dodatku. To wiedza o HA, nie opis protokołu, więc sekcja 3.1 jej nie dotyczy.
16. **Diagnostyka bramki (ustalone przy implementacji):** „czas ostatniej ramki”
    to czas ostatniej *poprawnej* ramki (znany profil). Wartości diagnostyczne
    są publikowane tylko przy zmianie, najwyżej co 60 s (od 0.1.2; wcześniej
    5 s), a po każdym połączeniu z brokerem wysyłane są w całości. Stan portu
    i kontraktu idą od razu. Encja „ostatnia poprawna ramka” jest domyślnie
    wyłączona (`enabled_by_default: false`), bo przy każdej aktualizacji tworzy
    wpis w dzienniku HA (test na HA OS, 2026-11-30).
17. **Logi (ustalone przy implementacji):** ostrzeżenia o nieznanym VID/PID
    (z surową treścią) i o wartościach spoza zakresu są ograniczone do jednego
    na 10 minut na VID/PID albo na pole czujnika; pozostałe wystąpienia trafiają
    na poziom debug. Odrzucone ramki są logowane na poziomie debug.
18. **Język przy starcie (od 0.1.2):** gdy API HA jeszcze nie odpowiada (start
    całego systemu, HTTP 502), mostek ponawia odczyt języka co 5 s przez
    maksymalnie 120 s, zanim opublikuje discovery. Potem przyjmuje `en`, a język
    poprawia przy wiadomości birth HA. Zauważone przy teście na HA OS 2026-11-30:
    bez tego nazwy urządzeń przez ~30 s były po angielsku.
