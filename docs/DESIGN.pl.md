LLM Council - Design Document
 ​Dec 9, 2026 · ​Oskar Cieśla



Cel i zakres
Aplikacja to lokalna, jednoosobowa wersja LLM Council: jedno pytanie trafia do kilku
modeli, modele oceniają się nawzajem anonimowo, a przewodniczący pisze odpowiedź
końcową. Powstaje jako fork repo karpathy/llm-council, rozbudowany o pięć rzeczy.

W zakresie v1

    Dwa tryby dostępu do modeli: jeden klucz OpenRouter albo osobne klucze do
    wybranych dostawców.
    Wybór składu rady i przewodniczącego w interfejsie, bez edycji kodu.
    Role/persony: członek rady to model plus opcjonalna rola (np. sceptyk, inżynier,
    marketer).
    Streaming: odpowiedzi wszystkich modeli pojawiają się na żywo, token po tokenie.
    Licznik kosztów: tokeny i koszt na model, etap, wiadomość i rozmowę.

Poza zakresem v1

    Logowanie, konta, wielu użytkowników, hosting w sieci.
    Baza danych - zostają pliki JSON.
    Narzędzia dla modeli (web search, pliki, obrazy).
    Eksport rozmów i statystyki skuteczności modeli w czasie - kandydaci na v2.

Dokument jest specyfikacją dla Claude Code. Sekcja "Plan wdrożenia" dzieli pracę na
etapy, które można zlecać po kolei.


Punkt wyjścia: repo Karpathy'ego
Fork daje działający szkielet: backend FastAPI na porcie 8001, frontend React + Vite na
5173, rozmowy w plikach JSON i gotową logikę trzech etapów. Opis poniżej pochodzi z
plików repo odczytanych z kopii z października-listopada 2026, więc po sklonowaniu
trzeba go porównać z aktualnym master .


 Plik                           Co robi dziś                    Co z nim robimy

  backend/config.py             Stała lista COUNCIL_MODELS ,    Zostają tylko wartości
                                CHAIRMAN_MODEL , klucz z .env   domyślne; skład rady
                                                                przechodzi do ustawień




                                                                                          1 / 15
 Plik                      Co robi dziś                         Co z nim robimy

 backend/openrouter.py      query_model() i                     Zastępuje go warstwa
                            query_models_parallel() ; bez       providerów
                           streamingu, bez odczytu usage ,
                           timeout 120 s, błąd = None

 backend/council.py        Etapy 1-3, anonimizacja "Response    Zostaje; przechodzi z
                           A/B/C", parsowanie "FINAL            kluczy-modeli na
                           RANKING:", średnia pozycja           identyfikatory członków

 backend/storage.py        JSON w data/conversations/ ;         Zapisuje pełne
                           nie zapisuje label_to_model ani      metadane, koszty i skład
                            aggregate_rankings                  rady

 backend/main.py           REST + endpoint SSE                  Nowe zdarzenia
                           /message/stream ze zdarzeniami       tokenowe, nowe
                           na poziomie etapu; host 0.0.0.0      endpointy, host
                                                                 127.0.0.1

 frontend/src/              App.jsx , ChatInterface.jsx ,       Zostaje; dochodzą
                            Stage1/2/3.jsx , jasny motyw        ustawienia, pasek rady,
                                                                koszty, widok na żywo


Trzy ograniczenia oryginału wpływają na projekt:

   Wyniki są słownikiem z nazwą modelu jako kluczem, więc ten sam model nie może
   zasiadać w radzie dwa razy. Persony wymagają zmiany klucza na identyfikator
   członka.
   Streaming istnieje tylko jako sygnały "etap się zaczął / skończył". Tekst przychodzi w
   całości po zakończeniu etapu.
   Pole usage z odpowiedzi API jest ignorowane, więc nie ma z czego liczyć kosztów.

Źródła: README, CLAUDE.md, backend/main.py, backend/openrouter.py.


Architektura docelowa
Układ pozostaje dwuczęściowy (React + FastAPI), a jedyną nową warstwą jest rejestr
providerów między logiką rady a zewnętrznymi API.




                                                                                          2 / 15
architektura · frontend, 3 etapy, warstwa providerów, 2 tryby kluczy

Etapy nie znają dostawców: każde wywołanie modelu przechodzi przez warstwę
providerów, a ustawienie key_mode decyduje, dokąd trafia.

Backend - moduły

     providers/ - wspólny interfejs i adaptery: OpenRouter, OpenAI-compatible
    (bezpośrednie klucze), Anthropic.
     council.py - orkiestracja trzech etapów; pracuje na liście członków, nie na liście
    modeli.
     settings.py - odczyt i zapis data/settings.json (tryb kluczy, presety rady,
    persony).
     pricing.py - cennik modeli i przeliczanie tokenów na koszt.

     storage.py - rozmowy w JSON, rozszerzone o metadane i koszty.
     main.py - endpointy REST i strumień SSE.

Frontend - nowe elementy

     Settings - modal z zakładkami Rada, Persony, Klucze.

     CouncilBar - pasek nad polem wpisywania: aktywny preset, członkowie,
    przewodniczący.
     CostBadge - koszt przy zakładce modelu, przy etapie, przy wiadomości i w nagłówku
    rozmowy.



                                                                                          3 / 15
    Stage1/2/3 - renderują tekst przyrostowo ze zdarzeń strumienia.



Warstwa providerów
Aplikacja ma jedno ustawienie key_mode z dwiema wartościami, przełączane w zakładce
Klucze. Logika rady nie wie, który tryb działa - zawsze woła ten sam interfejs.


                  Tryb 1: openrouter                 Tryb 2: direct

 Klucze           Jeden: OPENROUTER_API_KEY          Osobny na dostawcę:
                                                     ANTHROPIC_API_KEY ,
                                                     OPENAI_API_KEY , GOOGLE_API_KEY ,
                                                      XAI_API_KEY

 Dostępne         Cały katalog OpenRouter            Tylko modele dostawców, dla których
 modele                                              jest klucz

 Lista modeli w   Z endpointu modeli OpenRouter      Z pliku data/models.json
 UI                                                  utrzymywanego ręcznie

 Ceny             Z katalogu OpenRouter              Z data/models.json

 Zalety           Najprostsza konfiguracja, jeden    Brak pośrednika, własne limity i rabaty
                  rachunek                           u dostawcy


Interfejs providera

 class Provider(Protocol):
      async def stream(
           self, model: str, messages: list[dict], system: str | None
      ) -> AsyncIterator[Delta | Usage | ProviderError]: ...


    Delta niesie fragment tekstu, Usage - liczbę tokenów wejścia i wyjścia (oraz koszt,
    jeśli API go podaje), ProviderError - komunikat błędu.
    Błąd jednego modelu nie przerywa pracy pozostałych. To zachowanie oryginału i
    zostaje.
    Timeout jest ustawiany per wywołanie; domyślnie 120 s, dla modeli rozumujących
    konfigurowalny wyżej.

Adaptery

 1. OpenAICompatProvider(base_url, api_key) - jedna klasa obsługuje OpenRouter,
    OpenAI, xAI i każde inne API w formacie chat completions. Różni je tylko adres i klucz.
 2. AnthropicProvider - natywne Messages API, bo prompt systemowy i format
    strumienia są tam inne.


                                                                                           4 / 15
 3. Google: do sprawdzenia przy implementacji, czy wystarczy endpoint zgodny z
   OpenAI, czy potrzebny jest osobny adapter.

Rejestr

get_provider(member) wybiera adapter na podstawie key_mode i pola provider
członka rady. W trybie direct model bez klucza jest w UI wyszarzony z podpisem "brak
klucza". Trybu mieszanego nie ma: w trybie direct działają wyłącznie modele dostawców z
podanym kluczem, nawet jeśli klucz OpenRouter też jest ustawiony.


Rada: modele, persony, przewodniczący
Członek rady to para model + opcjonalna persona, z własnym identyfikatorem. Dzięki
temu ten sam model może zasiadać kilka razy w różnych rolach, a rada z jednego dostawcy
nadal daje różne perspektywy.

Pojęcia

   Członek - {id, provider, model, persona_id?, label} . label to nazwa
   pokazywana w zakładkach, np. "Claude - sceptyk".
   Persona - {id, name, system_prompt} . Prompt systemowy dodawany do wywołania
   członka w etapie 1.
   Przewodniczący - {provider, model} . Może, ale nie musi być członkiem rady. Nie ma
   persony.
   Preset - nazwany skład: lista członków + przewodniczący. Jeden preset jest domyślny.

Persony startowe (edytowalne, można dodawać własne)


 Persona                 Zadanie w promptach

 Sceptyk                 Szuka słabych założeń, ryzyk i brakujących
                         dowodów

 Inżynier                Ocenia wykonalność, koszt wdrożenia i prostsze
                         alternatywy

 Marketer                Patrzy od strony klienta, pozycjonowania i
                         sprzedaży

 Adwokat użytkownika     Pilnuje prostoty i tego, czego naprawdę potrzebuje
                         odbiorca


Zasady




                                                                                     5 / 15
   Persona działa tylko w etapie 1. W etapie 2 każdy członek ocenia jako neutralny
   recenzent, żeby ranking mierzył jakość odpowiedzi, a nie zgodność z rolą.
   Recenzenci nie widzą ani modelu, ani persony autora - tylko "Response A/B/C".
   Odpowiedzi są tasowane przed nadaniem etykiet.
   Przewodniczący dostaje pełny obraz: odpowiedzi, recenzje, ranking zbiorczy i nazwy
   person, żeby mógł zaznaczyć, z jakiej perspektywy pochodzi dany argument.
   Minimum to 2 członków; UI ostrzega powyżej 6, bo koszt etapu 2 rośnie z kwadratem
   liczby członków.
   Skład można zmienić przed każdym pytaniem. Wiadomość zapisuje skład, którym
   została wygenerowana.


Przepływ trzech etapów i streaming
Każde pytanie przechodzi trzy etapy, a tekst każdego wywołania płynie do przeglądarki
na żywo jednym połączeniem SSE.

 1. Etap 1 - pierwsze opinie. Wszyscy członkowie dostają pytanie równolegle, każdy ze
   swoją personą. Zakładki wypełniają się jednocześnie.
 2. Etap 2 - recenzja. Odpowiedzi są tasowane i podpisywane "Response A/B/C". Każdy
   członek ocenia wszystkie i kończy sekcją "FINAL RANKING:". Backend parsuje
   ranking i liczy średnią pozycję każdej odpowiedzi.
 3. Etap 3 - werdykt. Przewodniczący dostaje pytanie, odpowiedzi, recenzje i ranking
   zbiorczy, a potem pisze odpowiedź końcową.

Zasady wykonania

   Wywołania w etapie 1 i 2 idą przez asyncio równolegle; zdarzenia z różnych członków
   przeplatają się w jednym strumieniu i są rozróżniane po member_id .
   Etap 2 rusza dopiero po zakończeniu etapu 1 przez wszystkich członków (albo po ich
   błędzie/timeoutcie).
   Członek, który zawiódł w etapie 1, nie jest oceniany i nie ocenia. Jeśli zostanie mniej
   niż 2 odpowiedzi, etap 2 jest pomijany, a przewodniczący pracuje na tym, co jest.
   Przy pierwszej wiadomości rozmowy osobne, tanie wywołanie generuje tytuł (tak jak
   w oryginale).
   Przycisk Stop zamyka połączenie; backend anuluje trwające zadania i zapisuje to, co
   zdążyło powstać, ze statusem cancelled .
   Historia rozmowy: do kolejnych pytań przekazywane są wcześniejsze pytania
   użytkownika i odpowiedzi końcowe z etapu 3, bez etapów 1-2. Działa to jak w zwykłym
   czacie: rada zna historię bieżącej rozmowy. Rozmowy są od siebie odizolowane i nic nie




                                                                                         6 / 15
    przechodzi między czatami. Oryginał traktuje każde pytanie osobno, więc to jest
    zmiana.

Parsowanie rankingu

Zostaje logika oryginału: najpierw lista numerowana po nagłówku "FINAL RANKING:", a
gdy jej brak - wyrażenie regularne wyłapujące "Response X" w kolejności wystąpienia.
Ranking, którego nie da się odczytać, jest oznaczany w UI i nie wchodzi do średniej.


Licznik kosztów
Każde wywołanie modelu zapisuje tokeny wejścia, tokeny wyjścia i koszt w USD, a
interfejs sumuje je na czterech poziomach: członek, etap, wiadomość, rozmowa.

Skąd biorą się liczby

    Tokeny - z pola usage zwracanego przez API na końcu strumienia. Przy części API w
    formacie OpenAI trzeba o nie poprosić osobną opcją strumienia; do potwierdzenia w
    dokumentacji każdego dostawcy.
    Koszt w trybie openrouter - jeśli odpowiedź zawiera gotowy koszt, bierzemy go
    wprost. W przeciwnym razie tokeny × cena z katalogu modeli OpenRouter.
    Koszt w trybie direct - tokeny × cena z data/models.json (USD za milion tokenów
    wejścia i wyjścia). Ceny wpisuje się ręcznie, a plik ma pole prices_updated .
    Każdy rekord ma cost_source : provider (koszt podany przez API) albo estimated
    (wyliczony z cennika). UI oznacza wartości szacowane tyldą.

Rekord zużycia

 {"member_id": "m2", "stage": 2, "model": "...", "input_tokens": 4210,
  "output_tokens": 655, "cost_usd": 0.0183, "cost_source": "estimated"}


Co widać w UI

    Przy zakładce członka: koszt jego wywołania w danym etapie.
    Przy nagłówku etapu: suma etapu.
    Pod odpowiedzią końcową: suma wiadomości z rozbiciem na etapy i liczbą tokenów.
    W nagłówku rozmowy: suma rozmowy. W ustawieniach: suma z bieżącego miesiąca.

Waluta

Domyślnie USD. Przełącznik w nagłówku aplikacji zmienia wyświetlanie wszystkich kwot
na PLN. Koszty są zawsze zapisywane w USD i przeliczane dopiero przy wyświetlaniu.

Kurs USD/PLN aktualizuje się sam i na żądanie:




                                                                                       7 / 15
    Automatycznie - przy każdym uruchomieniu aplikacji, zanim pojawi się pole do
    wpisania pytania, backend pobiera bieżący kurs.
    Ręcznie - przycisk odświeżania obok przełącznika waluty pobiera kurs w dowolnym
    momencie.
    Źródło - publiczne API kursów NBP (średni kurs USD, tabela A); nie wymaga klucza.
    Założenie tego dokumentu, do zmiany na inne źródło.
    Gdy pobranie się nie uda - aplikacja używa ostatniego zapisanego kursu i pokazuje
    jego datę obok kwot; brak sieci nie blokuje pracy.
    Zapis - kurs i data pobrania trafiają do settings.json . Najechanie na przycisk
    odświeżania pokazuje kurs i datę.
    Endpointy - GET /api/exchange-rate zwraca zapisany kurs z datą, POST
    /api/exchange-rate/refresh pobiera nowy.

Etap 2 jest zwykle najdroższy: każdy z N członków czyta N odpowiedzi, więc tokeny
wejścia rosną jak N². Wywołanie generujące tytuł też jest liczone, jako etap title .



Model danych i API
Stan aplikacji to trzy rodzaje plików w data/ plus klucze w .env ; backend wystawia REST
do ustawień i rozmów oraz jeden strumień SSE na wiadomość.

Pliki


 Plik                               Zawartość

  data/settings.json                 key_mode , lista person, lista presetów, id presetu
                                    domyślnego, waluta wyświetlania (USD/PLN),
                                    ostatni kurs USD/PLN z datą pobrania, motyw

  data/models.json                  Modele dla trybu direct : dostawca, id, nazwa,
                                    ceny, prices_updated

  data/conversations/<id>.json      Rozmowa: {id, created_at, title,
                                    messages[]}

  .env                              Klucze API; nigdy nie trafiają do data/ ani do
                                    frontendu


Wiadomość asystenta (rozszerzenie formatu oryginału)




                                                                                           8 / 15
 {
     "role": "assistant",
     "status": "complete",
     "council": {"members": [...], "chairman": {...}},
     "stage1": [{"member_id": "m1", "content": "...", "error": null}],
   "stage2": [{"member_id": "m1", "content": "...", "parsed_ranking": ["C",
 "A", "B"]}],
     "stage3": {"content": "..."},
     "label_to_member": {"A": "m2", "B": "m1", "C": "m3"},
     "aggregate_rankings": [{"member_id": "m3", "avg_position": 1.33, "votes":
 3}],
   "usage": [ ...rekordy zużycia... ]
 }


label_to_member i aggregate_rankings są zapisywane na dysk. W oryginale istnieją
tylko w odpowiedzi API i znikają po odświeżeniu strony.

Endpointy




                                                                                   9 / 15
 Metoda      Ścieżka                                    Opis

 GET         /api/conversations                         Lista rozmów (istnieje)

 POST        /api/conversations                         Nowa rozmowa (istnieje)

 GET         /api/conversations/{id}                    Rozmowa z pełnymi metadanymi
                                                        (istnieje, rozszerzona)

 DELETE      /api/conversations/{id}                    Usunięcie rozmowy (nowy)

 POST        /api/conversations/{id}/message/stream     Treść {content, council?} ;
                                                        strumień SSE (istnieje,
                                                        rozszerzony)

 GET         /api/settings                              Ustawienia bez sekretów (nowy)

 PUT         /api/settings                              Zapis trybu kluczy, person i
                                                        presetów (nowy)

 GET         /api/models                                Modele dostępne w bieżącym
                                                        trybie, z cenami (nowy)

 GET         /api/providers/status                      Dla każdego dostawcy: czy klucz
                                                        jest ustawiony, bez jego wartości
                                                        (nowy)

 GET         /api/usage/summary                         Suma kosztów z bieżącego
                                                        miesiąca (nowy)


Niestrumieniowy POST .../message z oryginału zostaje usunięty, żeby utrzymywać
jedną ścieżkę.

Zdarzenia strumienia


 Zdarzenie                           Dane                                Status

  stage1_start , stage2_start ,      -                                   istnieje
  stage3_start

  member_delta                       {stage, member_id, text}            nowe

  member_complete                    {stage, member_id, usage}           nowe

  member_error                       {stage, member_id, message}         nowe

  stage1_complete ,                  Wyniki etapu                        istnieje
  stage3_complete




                                                                                       10 / 15
 Zdarzenie                          Dane                                Status

 stage2_complete                    Wyniki + label_to_member ,          istnieje
                                    aggregate_rankings

 title_complete                     {title}                             istnieje

 complete                           Suma usage wiadomości               istnieje,
                                                                        rozszerzone

 error                              {message}                           istnieje


W etapie 3 member_id ma wartość chairman .



Interfejs
Układ oryginału zostaje: lista rozmów po lewej, czat po prawej, każda odpowiedź
podzielona na trzy etapy. Dochodzą cztery elementy.

Pasek rady (nad polem wpisywania)

   Lista rozwijana z presetami i chipy członków: nazwa modelu + persona.
   Osobny chip przewodniczącego.
   Kliknięcie chipa otwiera szybką edycję (zmiana modelu, persony, usunięcie); przycisk
   "+" dodaje członka.
   Zmiana dotyczy następnego pytania i nie nadpisuje presetu, dopóki nie klikniesz
   "Zapisz jako preset".

Ustawienia (modal, trzy zakładki)

   Rada - tworzenie, edycja i usuwanie presetów; wybór domyślnego. Lista modeli z
   wyszukiwarką, ceną za milion tokenów i dostawcą.
   Persony - lista z edytorem promptu systemowego.
   Klucze - przełącznik trybu openrouter / direct , status każdego klucza (ustawiony /
   brak), instrukcja edycji .env , przycisk "Sprawdź połączenie".

Widok odpowiedzi na żywo

   Etap 1: zakładki członków wypełniają się równolegle; kropka przy zakładce pokazuje
   stan (pisze, gotowe, błąd).
   Etap 2: zakładki recenzji, pod każdą odczytany ranking; na końcu tabela zbiorcza ze
   średnią pozycją i prawdziwymi nazwami członków.
   Etap 3: odpowiedź przewodniczącego, wyróżniona tłem, zawsze widoczna bez
   klikania.




                                                                                      11 / 15
    Etapy 1 i 2 zwijają się po zakończeniu etapu 3, żeby odpowiedź końcowa była na
    wierzchu.
    Przycisk Stop w trakcie generowania; "Ponów" przy członku, który zwrócił błąd, jest
    kandydatem na v2.

Koszty

Plakietki opisane w sekcji "Licznik kosztów". Kwoty poniżej 0,01 USD pokazywane są z
czterema miejscami po przecinku.

Motyw

Jasny i ciemny, z przełącznikiem w nagłówku aplikacji; przy pierwszym uruchomieniu
według ustawienia systemu. Kolory oryginału (np. główny #4a90e2 i tło etapu 3
#f0fff0 ) przechodzą na zmienne CSS z dwoma zestawami wartości.



Klucze i bezpieczeństwo
Klucze API żyją wyłącznie w pliku .env na dysku i w pamięci backendu; przeglądarka
nigdy ich nie dostaje.

    .env jest w .gitignore (tak jak w oryginale). Repo dostaje plik .env.example z
    pustymi nazwami zmiennych.
    UI nie ma pola do wpisywania kluczy. Zakładka Klucze pokazuje tylko status
    "ustawiony / brak" i mówi, którą zmienną dopisać. To świadome uproszczenie: brak
    endpointu, który przyjmuje lub zwraca sekrety.
    Backend nasłuchuje na 127.0.0.1 , nie na 0.0.0.0 jak w oryginale. Bez tego każdy w
    tej samej sieci Wi-Fi mógłby wysyłać zapytania na Twój koszt.
    CORS dopuszcza tylko http://localhost:5173 .
    Klucze nie trafiają do logów ani do komunikatów błędów przekazywanych do
    frontendu; błędy dostawców są skracane do kodu i krótkiego opisu.
    data/ też jest w .gitignore , bo rozmowy mogą zawierać prywatne treści.
    U dostawców warto ustawić limit wydatków na kluczu. To jedyne twarde
    zabezpieczenie przed pętlą lub pomyłką w konfiguracji.


Plan wdrożenia w Claude Code
Praca dzieli się na siedem etapów; każdy kończy się działającą aplikacją i osobnym
commitem, więc można je zlecać Claude Code pojedynczo.




                                                                                       12 / 15
 Etap              Zakres                                  Gotowe, gdy

 0. Fork i         Sklonować repo, uv sync , npm           Pytanie przechodzi 3 etapy w
 uruchomienie      install , klucz OpenRouter w .env ,     niezmienionej aplikacji
                   zaktualizować identyfikatory modeli w
                   config.py

 1. Porządki w     Członkowie z id zamiast kluczy-         Ten sam model działa w radzie
 rdzeniu           modeli; zapis label_to_member ,         dwa razy; ranking zbiorczy
                   aggregate_rankings i składu rady;       widać po odświeżeniu strony
                   host 127.0.0.1 ; usunięcie endpointu
                   niestrumieniowego

 2. Warstwa        Interfejs Provider ,                    Ta sama rada odpowiada w
 providerów        OpenAICompatProvider ,                  trybie openrouter i w trybie
                   AnthropicProvider , rejestr,            direct
                   key_mode , /api/providers/status

 3. Streaming      Providery strumieniują; zdarzenia       Wszystkie zakładki etapu 1
 tokenów            member_delta/complete/error ;          piszą jednocześnie; Stop
                   frontend renderuje przyrostowo;         zapisuje częściowy wynik
                   przycisk Stop

 4. Koszty         Odczyt usage , pricing.py ,             Suma wiadomości zgadza się
                    data/models.json , rekordy zużycia w   z panelem dostawcy z
                   wiadomości, przełącznik USD/PLN,        dokładnością do zaokrągleń
                   automatyczne pobieranie kursu i
                   przycisk odświeżania, CostBadge ,
                   /api/usage/summary

 5. Rada w UI      settings.json , /api/settings ,         Zmiana składu i
                   /api/models , modal Ustawienia,         przewodniczącego bez
                   motyw jasny i ciemny, CouncilBar ,      dotykania kodu
                   presety

 6. Persony        Persony w ustawieniach, prompt          Dwóch członków na tym
                   systemowy w etapie 1, etykiety w        samym modelu z różnymi
                   zakładkach, nazwy person w prompcie     personami daje wyraźnie
                   przewodniczącego                        różne odpowiedzi


Wskazówki dla Claude Code

   Na start zaktualizować CLAUDE.md w repo: dopisać link do tego dokumentu (albo jego
   eksport jako DESIGN.md ) i regułę "jeden etap = jeden commit".
   Backend uruchamiać jako uv run python -m backend.main z katalogu głównego;
   importy względne tego wymagają.



                                                                                        13 / 15
   Po zmianie portów poprawić jednocześnie backend/main.py i frontend/src/api.js .
   Testy jednostkowe są potrzebne w trzech miejscach: parsowanie rankingu, liczenie
   średniej pozycji, przeliczanie tokenów na koszt. Do testów providerów wystarczy
   atrapa zwracająca stały strumień.
   Etapy 3 i 4 dotykają tych samych adapterów. Jeśli Claude Code ma pracować ciągiem,
   można je połączyć.


Ryzyka i otwarte decyzje
Największe ryzyko to koszt etapu 2 przy większej radzie; pozostałe dotyczą różnic między
API dostawców i jakości parsowania rankingu.


 Ryzyko                        Skutek                       Ograniczenie

 Koszt etapu 2 rośnie jak N²   Rada 6 członków jest         Ostrzeżenie w UI powyżej 6;
                               wielokrotnie droższa niż 3   licznik kosztów; limit
                                                            wydatków na kluczu

 Model nie trzyma formatu      Ranking nie wchodzi do       Zapasowe wyrażenie
 "FINAL RANKING:"              średniej                     regularne; oznaczenie w UI;
                                                            ranking pokazany pod
                                                            recenzją do weryfikacji

 Różnice API w trybie          Inny format strumienia,      Dwa adaptery i test z atrapą;
 direct                        promptu systemowego i        każdy dostawca sprawdzany
                               usage                        osobno w etapie 2 planu

 Modele rozumujące             Timeout 120 s ucina          Timeout konfigurowalny per
 odpowiadają długo             odpowiedź                    model

 Ceny w models.json się        Koszt szacowany odbiega      Pole prices_updated ,
 starzeją                      od rachunku                  oznaczenie "szacowane",
                                                            porównanie z panelem
                                                            dostawcy

 Identyfikatory modeli w       Aplikacja nie rusza po       Etap 0 planu zaczyna się od
 repo są nieaktualne           sklonowaniu                  ich aktualizacji

 Brak pliku licencji w repo    Niejasne zasady dalszej      Bez znaczenia przy użytku
 (stan z odczytanej kopii)     publikacji forka             własnym; sprawdzić przed
                                                            upublicznieniem


Otwarte decyzje




                                                                                          14 / 15
Google w trybie direct : endpoint zgodny z OpenAI czy osobny adapter - do
rozstrzygnięcia po sprawdzeniu dokumentacji.




                                                                            15 / 15
