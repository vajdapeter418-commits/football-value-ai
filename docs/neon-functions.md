# GOAL RADAR 3.0 – Neon Functions döntési jelentés

> Frissítés a #23-as PR-ban. Az [inaktív prototípus](neon-prototype.md) tartalmazza az új költségmodellt, a mobilos STOP-ot és a csomagolást. Az alábbiak a korábbi állapotot dokumentálják.

A #22 utáni 60f6f3a alapján a külön Linux-szerver kiváltható egy 24 órás próbához, ha a projekt régiója, Python-jogosultsága és szabad kerete megfelelő. A folyamatos havi működéshez a Free keret várhatóan kevés. Élesítésre még nincs jóváhagyás. A két LIVE_APPROVED érték False. Az új modul csak szintetikus próbát fogad, önálló belépési pontot, titkot, automatikus indítást és telepítési konfigurációt nem tartalmaz.

## Hivatalos források és korlátok

- [Áttekintés](https://neon.com/docs/compute/functions/overview) és [csomagok](https://neon.com/docs/introduction/plans). Functions minden csomagban elérhető. Támogatott AWS régiók Ohio, Észak-Virginia, Frankfurt és Szingapúr. A Functions menü önmagában nem igazolja a konkrét fiók Python-hozzáférését. Fiókellenőrzés később, külön engedéllyel.
- [Python](https://neon.com/docs/compute/functions/python). ASGI 3, FastAPI, Python 3.14, Linux arm64, Neon CLI legalább 9.20.0, uv projekt és aktuális uv.lock, python314 runtime. A dokumentáció psycopg[binary,pool] példát ad. A neon dev kihagyja a Pythont. Helyben FastAPI TestClient használható.
- A requirements.txt és FastAPI függőségeit uv-val, csak bináris csomagokból feloldottuk a 3.14/aarch64-manylinux_2_28 célra. Streamlit 1.69.0, certifi 2026.11.20, psycopg és binary 3.3.11, pool 3.3.4, FastAPI 0.168.4. A telepített fa kb. 405 MiB. Ez csomagelérhetőségi ellenőrzés, az ARM kódot nem futtattuk. A Streamlit maradjon külön, előtte ellenőrizni kell a közvetett modellimportokat. A tényleges csomag méretét és indulását még mérni kell.
- [Futtatási korlátok](https://neon.com/docs/compute/functions/reference/runtime-limits). 256 MiB tömörített, 1 GiB kibontott csomag, 2048 MiB memória. Az első válaszbájtig 15 perc, stream esetén 15 perc inaktivitás, háttérmunka esetén 15 perc. Leállításkor SIGINT után 5 másodperc maradhat. Alapból 100 egyidejű meghívás fiókonként. Nincs feltételezett soros végrehajtás vagy Python-példányonként garantált kapacitás.
- Ugyanezen dokumentáció szerint IP Allow vagy Private Networking mellett a Function nem éri el a Postgrest DATABASE_URL útján. Nincs rögzített kimenő IP-tartomány. Ezek a beállítások a Function publikus URL-jét sem védik. Ilyen projektnél a biztonsági beállítások gyengítése helyett maradjon a systemd lehetőség.
- [Ütemezés](https://neon.com/docs/compute/functions/triggers/schedule) és [kézbesítés](https://neon.com/docs/compute/functions/triggers/overview). Öt mezős UTC cron, minimum egy perc (`* * * * *`). Minden esemény külön POST, 2xx a válasz befejezésekor siker. Egyéb válaszra, 4xx-re is, többszöri újrapróbálás lehetséges 72 óráig. Pontos darabszámra nincs vállalás. 503 mellett a Retry-After 1–900 s közé szorítva érvényesülhet. Késés, sorrendcsere, duplázás, végleges elvesztés és kikapcsolás után már sorba állított hívás is lehetséges.

## Feldolgozás és biztonság

A goal_radar/neon_offline.py egy hívásra egy új API objektumot és legfeljebb egy trial.tick ciklust használ. Az állapot a CloudStore tábláiban marad. Nincs várakozó ciklus vagy nyitva tartott klienskapcsolat. A systemd alternatíva változatlan. A két üzemmódot később is egymást kizárva válasszuk.

1. A Neon átjáró eltávolítja a külső X-Neon-* fejléceket. Csak ezen az útvonalon hiteles az X-Neon-Trigger-Invocation-Id jelenléte. Közvetlenül elérhető helyi ASGI szerveren hamisítható. Kötelező a törzsbeli egyezés, az engedélyezett trigger ID, a schedule típus és az 1-es verzió. Az azonosító nem titok. A tesztgyárat tilos nyilvánosan megnyitni.
2. A próbaazonosítóhoz tartozó eseményt és UTC percet a meta táblában egyetlen advisory lock alatt, a ciklus előtt véglegesítjük. A már lefoglalt esemény vagy perc 204-et kap. Összeomláskor az adott perc elveszhet. Bizonytalan fizetést nem ismétlünk. A trial-loop, goal-worker és provider zárak, tulajdonos-ellenőrzés, napi és próbaösszesített 36, havi védelem és váratlan költség miatti STOP változatlanok. A jelölőket legalább az újrakézbesítési idő végéig őrizzük.
3. Csak a jelenlegi UTC perc fogadható el. A Collector az aktuális idővel dolgozik. Budapest szerint reggel 08:00-tól legfeljebb 15 perc, T−60, T−15 és opcionális T−5 esetén öt perc az ablak. A lejárt ablak kimaradás, visszatöltés nincs. Megmarad a 13 liga, az Over/Under 2,5 modell és a piaci frissességvizsgálat. Egy lassú ciklus további perceket blokkolhat. A 15 perces platformkorlát előtt külön puha időkeret, hálózati időkorlát és terheléspróba szükséges. Mérjük a késést, a busy, stale és duplicate arányt, a kimaradásokat és az utolsó sikeres heartbeat korát.
4. A privát Streamlit panelen tervezett STOP csak szerveroldalon ellenőrzött tulajdonosi OIDC azonosítóval, MFA-val, friss munkamenettel, XSRF védelemmel és megerősítéssel legyen elérhető. Ne legyen publikus stop URL. A szerver az aktuális próbára hívja az odds_radar.trial.stop műveletet, naplózza az időt és a kezelőt, majd visszaolvasással igazolja a STOP-ot. Sikertelen DB műveletnél láthatóan bizonytalan a leállítás. A dispatch ugyanazon tranzakciós zár alatt ellenőrzi a STOP-ot és indítja a kérést. A már indult hívás költsége fennmaradhat, a STOP commitja után új nem indulhat. A jelzőt újrakézbesítés sem törli. A mobilpanel és a letölthető JSON megmarad, a gomb itt terv.
5. Csak szerveroldali titkok, külön legkisebb jogosultságú DB szerep, elkülönített migráció, naplókból kizárt URL-ek, kulcsok és nyers kivételek. A CloudStore verify-full és certifi CA beállítása kötelező. Ellenőrizni kell az injektált DATABASE_URL hostját és TLS paramétereit. Kis, példányonként újrahasznált pool, folyamatonkénti inicializálás, lokális import nélkül. DB-hiba esetén nincs fizetős tartalékút. A helyi Unix socket nem teszteli a Neon tanúsítványát.

## Költségmodell

A [csomagoldal](https://neon.com/docs/introduction/plans#functions) alapján, USD-ben, változatlan díjakat és 30 napot feltételezve. A havi oszlop egy folyamatos terhelési modell. A próba 24 óránál lejár, nem indul újra. Percenként 0,2 s CPU és 1 s I/O várakozás tervezési feltételezés, nem Neon-mérés. Óra = hívásszám × másodperc / 3600. A hívások közti üresjáratért Functions díj nincs.

| Tétel | 24 óra | 30 nap | Free projektenként |
|---|---:|---:|---:|
| Alaphívás | 1 440 | 43 200 | 1 000 000/hó |
| Aktív kapacitásóra | 0,08 | 2,4 | 10/hó |
| Várakozási kapacitásóra | 0,40 | 12 | 400/hó |
| PostgreSQL 0,25 CU | 6 CU-óra | 180 CU-óra | 100/hó |
| Nyilvános kimenő forgalom 20 kB/hívás mellett | 28,8 MB | 864 MB | 5 GB/hó |
| Új adatok 2 kB/perc és 52 × 20 kB/nap mellett | 3,92 MB | 117,6 MB | 1 GB összesen |

Külön számolandó a lezáró hívás (+1 a tesztben), az ismétlések, a konzol, a panel, a korábbi adatok, indexek, jelentések, forrásgyorsítótár és a projekt többi használata. A forgalom és tárhely példaszámítás. Mérendő az adatbázisméret változása, a tényleges kimenő bájtok és a CPU/I/O bontás. A Free fiók tárhelyplafonja összesen 20 GB. A havi 10 aktív óra 0,833 s átlagos CPU-t enged hívásonként, 1 s már 12 órát igényel. A napló ismételt teljes beolvasása és a hidegindítás külön kockázat.

Free esetén 0 USD csak rendelkezésre álló keret mellett. Az ötperces automatikus elalvást a perces DB-hozzáférés akadályozza. 0,25 CU mellett más terhelés nélkül is kb. 400 óra után elfogy a havi keret. 0,5 CU átlagnál már 12 és 360 CU-óra a két érték. CU-kimerüléskor a DB felfüggesztve, forgalmi limitnél a HTTP 402 is várható a ciklusváltásig vagy csomagváltásig. Tárhelyhiánykor az új helyet igénylő írások hibáznak. A Functions saját kereteinek pontos túllépési válaszát a hivatkozott oldal nem rögzíti, kieséssel kell tervezni.

Launch példa a teljes fogyasztásra, Free levonás nélkül. Aktív 0,10 USD/óra, várakozás 0,025 USD/óra, hívás 0,60 USD/millió, DB 0,106 USD/CU-óra. Functions napi 0,018864, havi 0,56592 USD. DB 0,636 és 19,08 USD. Együtt kb. **0,65 és 19,65 USD** plusz tárhely (0,35 USD/GB-hó, a fenti lineáris havi növekmény átlaga kb. 0,021 USD), esetleges további szolgáltatások és adó. A modell a Launch 500 GB forgalmán belül marad. A sportadat-kreditek külön kezelendők, napi 36 keretből nem következik havi 1080 felhasználható kredit.

## Későbbi telepítés és visszaállás

1. Tulajdonosi jóváhagyás után ellenőrizni a régiót, Python-jogot, szabad kereteket és az esetleges díjakat. Pénzügyi jóváhagyás nélkül nincs csomagváltás.
2. Külön uv csomag, rögzített függőségek, ASGI belépési pont, ellenőrzött triggerazonosító, Neon-specifikus konfiguráció, STOP felület és monitorozás kódellenőrzése. A szintetikus gyár helyett külön ellenőrzött éles bekötés szükséges. A jelző átírása önmagában nem aktivál semmit.
3. Csak telepítési engedéllyel elkülönített, üres tesztágon, sportkulcs nélkül mérni a hidegindítást, érvénytelen külső POST elutasítását, TLS-t, duplikációt, STOP-versenyt és költséget. Triggeraktiváláshoz is előzetes engedély kell.
4. Újabb, kifejezett éles engedéllyel egyetlen próbát inicializálni, systemd nélkül. STOP vagy lejárat azonnal tiltja az új kérést. Az első sikeres záróciklus menti a jelentést. Ha elmarad, később csak lezárás szükséges. Az ütemezőt külön le kell tiltani, mert a próba lejárata önmagában nem szünteti meg a meghívások és a DB ébren tartásának költségét.
5. Hiba esetén tartós STOP, ellenőrzött visszaolvasás, trigger letiltása, függő költségek egyeztetése és jelentésexport. DB-kiesésnél a trigger letiltása mellett szolgáltatói kulcsvisszavonás is szükséges lehet. Systemd-re visszatérés csak külön engedéllyel, aktív zár és függő kézbesítés kizárása után, a napló megőrzésével.

## Offline ellenőrzés

Helyi Python 3.12.14, pgserver 0.1.4, eldobható PostgreSQL 16.2, szintetikus óra, HTTP-válaszok és CSV. Reprodukció elkülönített, titkok nélküli környezetben a requirements.txt, pgserver, fastapi és httpx telepítése után:

```sh
python -m unittest discover -s tests -v
python -m unittest discover -s tests -p test_neon_offline.py -v
```

- A #22 állapotán a teljes korábbi sor 176/176, kihagyás nélkül. Tartalmazza a havi és napi korlátot, éjfélváltást, tulajdonosvesztést, váratlan díjat, TLS-beállításokat, Streamlit panelt és jelentést.
- Új PostgreSQL-es vizsgálatok külön futtatva. Négy párhuzamos átadásból egy feldolgozás és három duplikátum, azonos percre más azonosítóval is védelem. A STOP után nincs új fizetés. A T−15 esemény ötperces késéssel elutasítva, lezárt ablakra nincs pótlás. A lefoglalás utáni hibát új kapcsolatkészlettel és 59 másodperces késéssel szimuláltuk. Hiányzó és eltérő fejléc, adatbázishiba, TLS-hiba, ismételt POST is szerepelt. A 13 ligás tesztben 52 statisztikai pillanatképhez 36 szintetikus fizetős kérés tartozott.
- Teljes nap egy mérkőzéssel, 1 440 perc, percenként új API objektum, 0–11 s késés és egy lezáró esemény. Négy szintetikus terhelés, automatikus lejárat, mentett jelentés. Két átfedő célzott futásban 4/4 és 6/6 siker, összesen hét külön új teszt. A Starlette a TestClient httpx támogatásának későbbi kivezetésére figyelmeztetett.
- Összesen 183 külön teszt sikeres. A próba nem mérte a Neon tényleges ütemezési pontosságát, hidegindítását, számlázását vagy a fiók jogosultságát. Éles API-hívás, kredit, DB-írás, telepítés, trigger, háttérgyűjtő-indítás és fizetős infrastruktúra nélkül készült.
