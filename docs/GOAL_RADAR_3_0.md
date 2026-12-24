# Football Value AI – GOAL RADAR 3.0, első offline fejlesztési szakasz

Kizárólag tét nélküli, rendes játékidős Over/Under 2.5 kutatás. Nincs szögletpiac,
fogadásküldés, tétméret, pénzmozgás vagy automatikus deploy.

## Revíziók és a #20-as draft PR

- Ellenőrzött main: `ebdc64c03de70caa7155ebba9a33e19c4e86c39c`.
- Ellenőrzött #20 head: `ba3e8ed1ddaca5da1a5a7ec5a99be7538a1f4488`,
  `feature/goal-markets-only`, nyitott draft.
- A #20 átalakítja a közös főoldalt, `goal_markets.py`-t, több ligát és az általános
  napló/Radar kódot. E fejlesztés ezeket **nem módosítja és nem másolja át**.
- Ez a PR csak új fájlokat ad a mainhez; a #20 érintett fájljaival nincs átfedés.
  A kiegészítést a #20 head kódja mellé is bemásoltuk és offline teszteltük.
  A többi nyitott #4/#5/#13/#14/#15 PR fájllistája is ellenőrizve: nincs
  érintett közös fájl. Az ottani modell-, piaci kutatási és TESZT-rendszereket nem fejlesztjük párhuzamosan.
- A meglévő `streamlit_app.becsles` importálódik, változatlanul. A modul importja
  nem futtatja a főoldalt, FPL-t vagy API-letöltést. A jövőben megváltozó modell
  új kódhash-t és külön prospektív protokollt igényel; eltérő hasheket nem poolozunk.

## Indítás és üzemmódok

```sh
python -m pip install -r requirements.txt
streamlit run goal_radar_app.py
```

Külön belépési pont, a működő `streamlit_app.py` nem változott. Nincs hozzáadott
függőség. A kezdeti képernyő **offline demó**: a kétligás, 400 mérkőzéses szintetikus
fixture fájlokból dolgozik, a szintetikus eredmények nem valós teljesítményadatok.
A demó egy külön `data/goal_radar_demo/<session-id>.sqlite3` fájlba ment.

Az offline fájlimport semmilyen hálózatot nem használ, exportot készít; nem jelenti
azt, hogy privát felhőmentés történt. Újratöltéskor a munkameneti export elveszhet,
ezért a letöltött JSON-t meg kell őrizni.

A **Meglévő privát tároló** csak a meglévő Radar-jelszavas `authorized()` kapun át
nyílik meg. Az új táblák létrehozása külön jelölőnégyzetet igényel. A meglévő
`ODDS_RADAR_DATABASE_URL`, `ODDS_RADAR_DB_PATH` és a változatlan
`odds_radar.cloud.CloudStore` használatos. Új API-kulcsot nem kérünk.
`sslmode=verify-full`, certifi CA, hosztnévellenőrzés és a titkok kezelése változatlan.
A fejlesztés alatt nem csatlakoztunk éles adatbázishoz és nem írtunk bele.

## A három elkülönített előrejelzés

1. **Statisztikai:** a meglévő becsles() adja a gh/gv paramétereket. Az öt
   ligaátlagos mintameccses simítás a meglévő modell része, nem újonnan igazolt súly.
   A teljes intenzitás `L = gh + gv`, ezért:
   - `P(Under 2.5) = exp(-L) * (1 + L + L²/2)`;
   - `P(Over 2.5) = 1 - P(Under 2.5)`;
   - `P(pontosan 2 gól) = exp(-L) * L²/2`.
   Az utóbbi az Under részhalmaza, nem harmadik, diszjunkt 2.5-ös piaci kimenetel.
2. **Piaci:** egyetlen iroda ugyanazon rendes játékidős 2.5-ös piacának két oldala.
   `p_over = (1/odds_over) / (1/odds_over + 1/odds_under)`, under a komplementere.
   Az eredeti oddsok, az overround, a módszer és az időbélyegek megmaradnak.
   A proporcionalizálás egy explicit árrés-eltávolítási feltevés, nem a piac
   "valódi" esélyének bizonyítása. Nincs különböző irodák legjobb oddsainak keverése.
3. **Külső AI:** csak kézi/forrásolt JSON-import, forrásnévvel, referenciaazonosítóval,
   modellverzióval, elérhetőségi és megfigyelési idővel. Hiány esetén null.
   Nem generálunk, nem szimulálunk és nem utánozunk Szikra-előrejelzést.

Nincs közös súlyozott előrejelzés, rangsoroló pontszám vagy ajánlási küszöb.
A tízmeccses kis-minta jelzés óvatossági UI-szabály, nem validált megbízhatóság.

## Adat- és importformátum

A mérkőzés-JSON mezői:

```json
{"id":"provider-fixture-id","league":"E0","season":"2026/27",
 "home":"Home team","away":"Away team","kickoff":"2026-12-27T16:00:00+00:00"}
```

A feltöltött CSV kötelező oszlopai:
`Div,Date,HomeTeam,AwayTeam,FTHG,FTAG`, dátum `DD/MM/YYYY`.
Az azonos `Div` kerül be; a kevert ligák nem keverednek. UTF-8 és cp1252 támogatott.
Az eredmény nélküli sor kimarad, a duplikált vagy hibás eredmény hiba.
A modell az aktuális idényből és a rögzítés UTC-napját szigorúan megelőző napokból
használ adatot. A pillanatkép a teljes felhasznált történetet és annak hash-ét tárolja.

Az AI JSON a következő mezőket igényli (az értékeket a tényleges forrásból add meg,
ne a kimenetel ismeretében): `fixture_id`, `kickoff`, `line: 2.5`,
`period: "regulation"`, `over25` (0..1), `source`, `reference`, `verified: true`,
`available_at`, `observed_at`, `model_version`, `import_kind`.
Az Under az importált Over komplementere. A hiányzó vagy későn elérhető import hibát ad.
A manuális bevitel lehet kézzel összeállított JSON; az ellenőrzés operátori
nyilatkozat, **nem** a szolgáltató digitális hitelesítése.

A kiegészítő JSON egy lista; elemei: `feature`, `value`, `source`, `reference`,
`verified: true`, `available_at`, `observed_at`.
A feature lehet `xg_xga`, `home_away_form`, `lineup`, `motivation`, `tactics`.
Ezek csak forrásolt kontextusok: nem módosítják automatikusan a gólátlagokat.
Nem ellenőrzött, jövőbeli, duplikált vagy ismeretlen mezőt elutasítunk.
A hiányzó mező null, nem becsült/utólag kitalált adat. A `verified` operátori
ellenőrzést jelent; nem helyettesíti a történeti point-in-time archívumot.

## Pillanatképek, időzítés, deduplikáció

- Reggel: a mérkőzés Budapest szerinti napján 08:00–08:15, csak T-60 előtt.
- T-60: kezdés előtt 60 perctől 55 percig, a felső határ kizárva.
- T-15: kezdés előtt 15 perctől 10 percig, felső határ kizárva.
- T-5: külön bekapcsolandó, kezdés előtt 5 perctől a kezdésig, kezdés kizárva.

Ezek **operatív ablakok**, nem modellpontossági küszöbök. UTC tárolás, DST-helyes
Budapest-reggel. A payload külön captured_at, a tároló recorded_at időt rögzít.
A valódi prospektív mentés legfeljebb 30 másodperccel követheti a megfigyelést,
és a fázisnak mentéskor is nyitva kell lennie. Visszadátumozás tilos.

A UI kézi indítású. A `goal_radar.scheduler.tick()` tiszta, archívum-alapú ütemezőhook:
csak az aktuálisan nyitott fázisra készít mintát. **Nincs elindított daemon, cron,
24/7-garancia vagy új szolgáltatói lekérés.** Egy későbbi host-ütemező ezt hívhatja,
de annak éles bekötése nem része az offline első szakasznak. Alvó szervernél kimarad
az időablak; utólagos backfill nem jelölhető eredeti prospektív mintának.

A privát tárolóban a mérkőzés JSON feltöltése után, az első ablak nyitása előtt
végezd el az előregisztrációt. A T-5 választása ekkor végleges. A
`goal_radar_registry` tárolja az időpontot és a fázislistát. A jelentés minden
regisztrált meccset beszámít, a teljesen kimaradtakat is. A fázisok lefedettsége
a rögzített és az adott fázisra regisztrált meccsek hányadosa. A modell
lefedettsége a lezárt, értékelt T-15 minták aránya a teljes listán.
A közelgő, nyitott és elmulasztott ablakok külön látszanak. Lezárt, kimaradt
ablakhoz egyszer adható indok a `goal_radar_misses` naplóban. Ez nem csökkenti
a nevezőt. A korábbi regisztrálatlan mintákat a jelentés külön számolja.

A validálás a tárolt történettel újrafuttatja a becslőt. Csak az aktuális verzió,
kódhash és a reprodukált gh és gv fogadható el. Más verziójú archívum olvasásához
a hozzá tartozó kód szükséges. A walk-forward az azonos liga, idény, hazai és
vendégcsapat, valamint UTC-kezdés ismétlődésekor az egész bemenetet elutasítja.

Az új `goal_radar_snapshots` és `goal_radar_results` táblák a meglévő adapteren
keresztül jönnek létre. Nincs meglévő séma átírás, törlés vagy adatok felülírása.
A mentés a Radar meglévő `BEGIN IMMEDIATE` / PostgreSQL advisory lock mechanizmusát
használja. Egy liga/idény/esemény/fázis egy bejegyzés. A pontos ismétlés idempotens;
eltérő tartalom vagy megváltozott kezdés hiba. Azonos csapatok/kezdés más esemény-ID-val
sem hozhat létre dupla mintát. A lánc hash-e a tartalmat és a recorded_at időt is fedi.

A napló API-ja append-only. DB-admin közvetlen írása ellen ez nem teljes védelem;
függetlenül megőrzött export/root nélkül egy teljes adatbázis-visszaállítás vagy
láncvég-csonkolás nem bizonyítható. A payloadok nem tartalmaznak kapcsolati titkot.

## A meglévő Radar és előrejelzési napló felhasználása

A `radar_quotes()` **csak olvas** a Radar meglévő observations táblájából.
Csak ugyanazon esemény, kezdés, iroda, piac, capture és szolgáltatói timestamp teljes
Over/Under párját fogadja el. Hiányzó/jövőbeli source_time, késői capture, vagy
elavult adat kizárást jelent. Minden piaci forrásnál, a kézi és visszatesztelt
oddsoknál is, időzónás forrásidő ≤ megfigyelés ≤ rögzítés szükséges.
A forrásidő legnagyobb megengedett kora reggel 15, T-60 esetén 10, T-15 esetén
5, T-5 esetén 2 perc. Ezek operatív határok. Kézi adatnál mindkét időt az
operátor adja meg és igazolja, a rendszer az időrendet és a frissességet ellenőrzi.
Nem nyúl az attempts/usage táblához, nem foglal kreditet és nem kerül meg limitet.
Az eredeti napi 36 / kérésenként legfeljebb 3 kredites pilot működés változatlan.
A reggeli piac hiányozhat, mert a meglévő Radar csak az utolsó órában gyűjt.

A `journal_snapshot()` a meglévő `forecast_cloud.restore_journal()` függvénnyel
ellenőrzi a régi napló hash-láncát, majd a fagyasztott történetből számol.
Az eredeti lambdákkal való eltérés hiba. Régi bejegyzés/import **nem** kap utólag
prospektív minősítést. Az import nem ír a korábbi naplóba.
A meglévő Journal több mint ötperces lead-time szabálya változatlan marad;
a külön GOAL RADAR-lánc tudja opcionálisan a T-5 fázist.

## Kiértékelés

A walk-forward JSON `records` listájának elemei:
`fixture` a fenti formában, `home_goals`, `away_goals`,
`result_available_at` (időzónás, legalább kezdés+90 perc), `result_verified: true`,
opcionálisan `market` és `external_ai` a fent leírt forrásmetaadatokkal.
A result_available_at tényleges elérhetőségi idő legyen, ne utólag kitalált idő.
A szintetikus fixture csak a kód ellenőrzésére szolgál.

Időrendi, kimeneteltől független bejárás. A tanítás:
- ugyanazon liga és idény;
- eredmény már elérhető volt a cutoff idején;
- a cutoff UTC-napjának összes mérkőzése kizárva;
- meglévő minimum 60 liga-, 3 hazai és 3 idegenbeli meccs.
A piaci/AI-adatnak is elérhetőnek és megfigyeltnek kell lennie a cutoff előtt.
A szintetikus jövőbeli eredmények megváltoztatása nem módosíthat korábbi becslést.

Metrikák: bináris Over-esemény Brier-score (0..1), log loss, 10 fix sávos
kalibráció, súlyozott ECE, forrásonkénti lefedettség, ligánkénti eredmények és
ligánkénti eligible/evaluated darabszám. Az Under komplementer, ugyanilyen bináris
pontszámot ad; nem duplázzuk a mintát. A numerikus log-clipping 1e-15, számlálóval,
nem modellezési szabály. A piaci összevetés külön, **azonos párosított mintán** is fut.
Piaci adat hiányakor nincs kitalált benchmark, csak a simított liga-referencia.
A forrásonkénti coverage nevezője a modell által kiértékelt minta; a teljes
modellcoverage külön a bemeneti mérkőzésekhez viszonyít. Egy ligában nulla értékelés
is látszik a külön league_coverage mezőben.

A prospektív protokoll előre rögzített T-15: **egy valódi mérkőzés egy minta**,
függetlenül a fázisok számától. Első áttekintési cél 300, teljes cél 500 lezárt
mérkőzés, nem automatikus validálási pecsét. A demó, replay és régi naplóimport
nem számít bele. Elhalasztott/megváltozott kezdésű mérkőzés eredményének mentését
az azonosságellenőrzés megtagadja; kézi külön vizsgálat szükséges.
Nincs mintaválasztás utólag a legjobb fázis alapján, illesztett súly vagy küszöb.
A fejlesztés nem teljesített valódi prospektív tesztet.

## Ellenőrzés és korlátok

```sh
python -m compileall -q .
python scripts/test_goal_radar_offline.py
# Teljes függőséges környezetben:
python -m pip install -r requirements.txt pgserver
python -m unittest discover -s tests -v
```

- A tiszta számítási és SQLite-integrációs tesztek futottak: időablakok, DST,
  null/hiányzó adat, gólvalószínűségek, no-vig, forrásonkénti elkülönítés,
  jövőbeli adat kizárása, ligaizoláció, konkurens mentés, hash-sértés, kvóta
  érintetlensége, naplóimport és a meglévő regressziók.
- Függőségkorlátos runner: main mellett **112 tesztbejegyzés, 102 sikeres,
  10 kihagyott**; #20 head mellett **123 bejegyzés, 113 sikeres, 10 kihagyott**.
  A kihagyott runtime-fájlok helyén a runner egyértelmű skip-bejegyzést ad;
  ezek nem futtatott UI-tesztek.
- A teljes unittest-discovery-t is megpróbáltuk: a hiányzó Streamlit/psycopg
  miatt sikertelen, nem tekintjük zöld teljes integrációs futásnak.
- Új célzott teszt: **15 teszt, 14 sikeres, 1 opcionális PostgreSQL skip**.
- A Streamlit AppTest és helyi PostgreSQL/psycopg/pgserver nem volt elérhető.
  A telepítés a környezet hálózati korlátozásán elakadt. A valódi UI-futás,
  360px mobilnézet és valódi PostgreSQL-tranzakciók ezért **nem igazoltak**.
- A PR CI-workflow valódi függőségekkel kísérli meg a teljes offline futást;
  semmit nem deployol és nem kap éles szolgáltatói titkot.
- A meglévő adatbázis tartalmát, TLS-ét és titkait nem vizsgáltuk élesben.
  Nincs szolgáltatói kompatibilitási/keret-vizsgálat, új API-integráció vagy éles kredit.
- Következő kapu: CI/AppTest/helyi PostgreSQL, majd külön jóváhagyott,
  ellenőrzött forrásokból végzett 300–500 mérkőzéses prospektív adatgyűjtés.
  Súlyozás és modellmódosítás csak külön, időrendben elkülönített teszt alapján.

## Teljes függőséges végső CI-eredmény

A kódot és kibővített integrációs tesztet tartalmazó
`4dbb29c12b29b7c65254736099a7ef1c646a555a` commit GitHub Actions futása
valódi Streamlit/psycopg/pgserver függőségekkel **123/123 sikeres teszt,
0 skip** eredménnyel végződött:
https://github.com/vajdapeter418-commits/football-value-ai/actions/runs/51433345110

A helyi függőséghiány továbbra is fennáll; a fenti helyi korlátok nem jelentik azt,
hogy a CI is kihagyta az AppTest/PostgreSQL teszteket. A CI új AppTestje ellenőrzi
a demó megjelenését és számítását hálózati hívás nélkül, valamint a privát mód
jelszavas kapuját. Az új, valódi eldobható PostgreSQL-teszt ellenőrzi a táblák
létrehozását, a payload mentését/visszaolvasását, a két konkurens tranzakció
idempotenciáját, az adapter újranyitását, az eredményrögzítést és annak
duplikációvédelmét. A használati napló változatlanul üres maradt.

Tényleges 360px böngészős vizsgálat, éles PostgreSQL/TLS roundtrip,
host-ütemező és prospektív éles adatgyűjtés nem történt. A CI eldobható
PostgreSQL-je nem az éles TLS-kapcsolat tesztje. A végső dokumentációs commit
csak ezt a jelentést frissíti, a fenti tesztelt kódot nem módosítja.

## Mobilos offline próbaüzem

A külön demó indítása a projekt gyökeréből, telepített függőségekkel

```sh
python -m streamlit run goal_radar_preview.py --server.address=127.0.0.1 --browser.gatherUsageStats=false
```

A demó a beépített szintetikus fájlokat használja. Nincs feltöltés, kézi odds,
privát tároló vagy valódi eredményrögzítés. A helyi demó SQLite-napló
munkamenetenként külön fájlt kap. Új böngészőmunkamenet előtt töltsd le a
megőrzendő JSON-t. A szerveren a fájl a munkamenet után is megmaradhat.

1. A Pillanatkép fülön válassz fázist, majd ments és töltsd le a JSON-t.
2. A Tesztnaplóban ellenőrizd a fázist és a két valószínűséget. Az azonos
   mentés megismétlése nem hoz létre új sort.
3. A Visszateszt fülön indítsd el a futást. A 400 szintetikus mérkőzésből
   280 értékelhető, 120 esetben kevés az előzmény. A grafikon a modell
   becslését és a tényleges arányt mutatja. A sávok pontos adatai a lenyitható
   táblázatban vannak. A demó nem ad valós teljesítménybecslést.

Az import helyi próbájához a különálló `goal_radar_app.py` indítót használd
Offline fájlimport módban. A `tests/fixtures/goal_radar` mappából a
`synthetic_history.csv` az előzmény, a `synthetic.json` fájl `fixture` objektuma
önálló JSON-ként a meccs, a teljes JSON a visszateszt bemenete.

### Böngészős ellenőrzés

Chromiumban, érintéses mobilnézettel, 820 CSS-pixel magasság mellett a
360, 393 és 412 CSS-pixeles szélességeken a grafikon rendre 328, 361 és
380 pixel széles volt. A képernyőn belül maradtak a fülek, a gombok és a
jelentéstáblák. Mindhárom méreten sikerült a CSV- és JSON-import,
a pillanatkép, a napló és a visszateszt letöltése, valamint a kalibrációs
tábla kinyitása. A letöltött demóminta egyezett a napló tartalmával.
Fizikai készüléken és Safari alatt külön ellenőrzés szükséges.
