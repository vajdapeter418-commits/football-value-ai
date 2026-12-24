# Offline döntési jegyzőkönyv – #23

A kiindulás c93d332. LIVE_APPROVED = False. A modell, az adatminőség és a tét nélküli cél változatlan. Az infrastruktúrapróba külön engedélyhez kötött.

## Reprodukció

A workflow mindkét Python-verzión futtatja a unittest csomagot. A pgserver 0.1.4 Linux x86_64 wheel csak 3.12-ig érhető el. A CI kizárólag a Python segédkönyvtárát és az önálló szerver binárisait, könyvtárait használja, a cp312 Python-bővítményt kihagyja. A psycopg és függőségei a futó interpreterhez tartoznak. Az izolált feladat a stage.py engedélylistájából, uv sync --locked után ellenőrzi a tiltott ASGI kérést. Linux ARM64-re nincs megfelelő pgserver wheel.

## Költség és lefedettség

A projekt gyökeréből a `python -m neon_function.stress > docs/stress.csv` parancs állítja elő a 120 esetet. A hónap oszlop a 2027. március 28-i és október 31-i budapesti éjféltől induló 24 valós órát jelöli. A 13 liga egy-egy mérkőzése azonos időben, 17 eltelt óra után indul. A windows, next_check és idle_slot a meglévő időzítést alkalmazza. A meleg gyorsítótár példányonként külön él. Négy példány körforgásban kapja az eseményeket, a hidegindításokat 23-as maggal sorsoljuk. Egy eloszlásból nem következik üzemi garancia.

A hibás esetben minden tizedik esemény duplázódik. A T-60 öt perce két perc késéssel érkezik, ezért mind a 13 minta elvész. T-15-nél újraindítás és három perc adatbázishiba, T-5-nél foglalás utáni összeomlás történik. A maradék ablak elegendő a pótláshoz. A szimulátor azonnali feldolgozást és érvényes szintetikus előzményt feltételez. Az időben elérhető statisztikai mintákból maximum 36-hoz jut piaci adat, napi és teljes próbalimit mellett. T-5 nélkül 39 ablak van. A valódi gyűjtő adatminőségi ellenőrzéseit külön regresszió fedi le.

A calls a kézbesítések, accesses az adatbázist igénylő belépések száma. Ötperces ébrenlétet számolunk sikertelen kapcsolódásra is. A wakes az egybefüggő aktív szakaszok száma, a minutes az uniójuk hossza. A korábbi perces alap 1440 hívás, az utófutással 1444 aktív perc. A saving_pct kizárólag számításiidő-becslés. A Function hívásszám nem csökken. A daily és monthly CU-óra állandó kapacitást és 30 külön napot feltételez. A total_with_prior ehhez konzervatívan hozzáadja a közölt 11,29-et. A tényleges számlázási ciklus hátralévő hossza ismeretlen.

| CU | Egy meleg példány napi / havi | 100% hideg napi / havi |
|---|---|---|
| 0,25 | 1,146 / 34,375 | 6,017 / 180,5 |
| 0,5 | 2,292 / 68,75 | 12,033 / 361 |
| 1 | 4,583 / 137,5 | 24,067 / 722 |
| 2 | 9,167 / 275 | 48,133 / 1444 |

Az indulás és minden hosszabbítás előtt friss, hitelesített havi fogyasztást, más terheléseket és felső kapacitáskorlátot kell bekérni. A még lefoglalható összeg 68,71 CU-óra. A legrosszabb folyamatos ébrenlétet, leállítási késést és utófutást atomikusan le kell foglalni. Hiányos vagy elavult mérés, bizonytalan felső korlát vagy 80 feletti összeg esetén tiltás, tartós STOP, triggerletiltás és tulajdonosi riasztás szükséges. Az allowed csak offline döntési példa. Nincs éles költségkapu.

## Leállítási határok

Az elkülönített mobile_app csak memórián belüli HTTP-tesztre szolgál. A test_login megbízható szerveroldali tesztállításokat kap. Az éles integrációhoz aláírás-, issuer-, audience-, nonce-, idő- és MFA-ellenőrzés, Secure/HttpOnly/SameSite cookie, közös próbálkozásszámláló és visszavonás kell. A munkamenet legfeljebb öt perc. A STOP-hoz egyező Origin, XSRF-token, négy azonosító és egyszeri kérésazonosító kell. Öt kísérlet engedett percenként és munkamenetenként. A jelenlegi Streamlit űrlap külön tesztút marad.

A vezérlő helyi SQLite naplóját azonos fájlon osztják meg a tesztpéldányok. Az elfogadott STOP megelőzi a PostgreSQL-írást és a szimulált tiltást. A 204 visszaolvasott sikert, a 202 függő állapotot jelent. A status harmadik mezője a helyi tulajdonosi riasztás. Három kísérlet után a következő reconcile újra próbálkozik. A 24 órás határ UTC-ben kizáró, a tiltás végrehajtásához ekkor életben lévő független felügyelet kell. Nincs indított időzítő. A már futó műveletet a kapu nem vonja vissza. A helyi napló nem osztható meg automatikusan külön gépek között.

Élesítés előtt közös tartós vezérlés, független időzítő, valódi visszaolvasás és riasztás, valamint ellenőrzött költségkorlát szükséges. Egy későbbi kulcs nélküli, kézi, izolált infrastruktúrapróba csak külön jóváhagyással, előre rögzített idő- és CU-limittel, ellenőrzött takarítási tervvel javasolható.
