# GOAL RADAR 3.0 – automatikus gyűjtő

**Állapot · letiltva.** A `python -m goal_radar.worker` kapcsolók mellett is
kilép, mielőtt titkot, hálózatot vagy adatbázist használna. Az éles futáshoz
külön jóváhagyás, a `LIVE_APPROVED` kódzár felülvizsgálata és explicit
`--live` kapcsoló kell. Nincs telepített folyamat vagy aktivált szolgáltatás.
A meglévő Streamlit főalkalmazás nem indul el a gyűjtővel.

## Mit lát és mit hagy ki?

| Forrás | Lefedettség és ellenőrzés | Várható Odds API-költség |
|---|---|---|
| The Odds API v4 sports és events | Aktív futball-ligák, szezonfogadások nélkül. Óránként az aktuális budapesti naptári nap, ligánként külön kérés. A szolgáltató azonosítója és UTC-kezdése az irányadó. | A két katalógusvégpont feltételezett díja 0 kredit. |
| The Odds API v4 odds | Egyetlen totals piac, legfeljebb 10 beállított iroda, ligánként legfeljebb 40 egyszerre esedékes esemény egy csomagban. Kizárólag rendes játékidős 2,5-ös Over és Under pár marad meg. | 1 kredit foglalása csomagonként. Egy önálló meccs 3, T-5 mellett 4 kredit lehet. |
| Radar observations és hitelesített naplóexport | Már meglévő friss, teljes oddsok újrahasználata. Az opcionális helyi forecast-journal-export-v1 lánc, forrás, esemény, idő és történethash ellenőrzése. A régi bejegyzést nem minősíti át. | 0 |
| Football-Data.co.uk mmz4281 | Liga és idény szerinti HTTPS CSV, átirányítás nélkül. Forráscím, SHA-256 és tényleges beolvasási idő. Azonos CSV legfeljebb óránként egyszer. Ez egyetlen forrás, független második megerősítés nincs. | 0 Odds API-kredit. A hozzáférési feltételeket az élesítés előtt ellenőrizni kell. |

A költségek tervezési értékek. Nem végeztünk élő díj- vagy lefedettségmérést.
A használható ligák a sportkatalógus és az ellenőrzött történeti megfeleltetések
metszetét adják. Önálló #21 esetén E0, D1, SP1, I1, F1. A #20 katalógusával
további E1, D2, SP2, I2, N1, P1 és T1 is elérhető. Az eltérő csapatneveket
nem párosítjuk automatikusan. Emiatt valódi meccsek kieshetnek. A szezonhatár
július 1. Az első ablak előtti regisztrációhoz legalább 60 lezárt ligameccs,
3 hazai és 3 vendégelőzmény kell a rögzítés UTC-napját megelőző időszakból.
A történet legfeljebb 24 órás lehet. Az xG, xGA, kezdő, forma, taktika,
motiváció és külső AI hiányzó értékei üresek maradnak.

## Működés és újraindítás

A külön Python-folyamat ciklusonként 60 másodpercet vár. A `--once` egyszeri
ellenőrzésre, a `--t5` az új regisztrációknál a negyedik fázisra szolgál.
A `--journal` helyi export elérési útját fogadja. A későbbi működéshez a
meglévő ODDS_API_KEY és ODDS_RADAR_DATABASE_URL beállítások, ugyanaz a
Radar-adatbázis és azonos előfizetés szükséges minden folyamatban.
A meglévő CloudStore TLS-ellenőrzést és PostgreSQL tranzakciós zárolást használ.
A Streamlit csak megjeleníti a gyűjtő állapotát a privát Napló fülön.

- A munkafolyamat foglalása 15 percig, a közös szolgáltatói kérésé 90 másodpercig
  érvényes. Szabályos befejezéskor felszabadulnak. Összeomláskor a lejárat
  után lehet folytatni. Egyetlen workerpéldány ajánlott. A lejáraton túl húzódó
  folyamatra a zár nem ad korlátlan garanciát.
- A Radar meta, events, attempts, observations és usage táblái mellett az új
  adatokat az előregisztrációs, fázis-, kimaradási és eredményláncok őrzik.
  Csak a gyűjtőhöz rendelt regisztrációkat kezeli. Érvényes korábbi próbálkozás
  után nem ismétli ugyanazt a fizetős fáziskérést. Hiba esetén ezért hiány
  maradhat. A reggeli minta nem lazítja az eredeti Radar 60 perces időhatárát.
- Budapest 08:00–08:15, T-60 és T-15 után 5 perc, opcionálisan T-5-től kezdésig.
  A forrás maximális kora rendre 15, 10, 5 és 2 perc. A lezárt ablakok nem
  pótolhatók. A hiány oka bekerül a naplóba. Hiányzó piac mellett a statisztikai
  minta külön menthető. A benchmark az első érvényes iroda kulcs szerinti
  sorrendben. Az oddseltéréseket külön, ugyanazon iroda és esemény előző
  érvényes párjához viszonyítjuk. Nincs legjobb árakból összerakott pár.
- A végeredményhez a CSV Div, Date, Time, HomeTeam, AwayTeam, FTHG és FTAG
  mezői szükségesek. A brit helyi időből képzett UTC-kezdésnek pontosan
  egyeznie kell. Hiányzó vagy kétértelmű idő, új időpont, néveltérés esetén
  nincs automatikus lezárás. Legalább két órát várunk. A végleges adat ideje
  az első ellenőrzött beolvasás ideje, nem egy kitalált lefújási idő.
  A végleges eredményt nem írjuk át. A T-15 értékelése egy meccset egyszer
  számol, a hiányos meccsek a nevezőben maradnak.

## Az odds időbélyegének pontossága

Elsődleges a piaci `last_update` (`source_scope=market`). Ha a mező hiányzik,
üres vagy null, az azonos fogadóiroda `last_update` mezője használható
(`source_scope=bookmaker`). Ez az iroda más piacainak változását is tükrözheti.
A hibás, jövőbeli vagy túl régi piaci időt frissebb irodai idő sem írja felül.
Az irodai időre azonos fáziskorlátok vonatkoznak. A rögzítési idő nem forrásidő.

Az új `observation_times` kiegészítő tábla az eredeti Radar-sorok átírása
nélkül tárolja az időbélyeg szintjét. A korábbi időbélyegek ismeretlen
pontosságúak (`legacy_unknown`). Azonos pár két oldalának időpontja és
pontossági szintje is egyezzen.

## Közös keret

A budapesti napi plafon 36, a hívó ennél kisebb limitje is érvényes.
A havi helyi összesítés UTC-naptári hónapra készül. A szolgáltatói keret a
páros x-requests-used és x-requests-remaining fejléc összege. Érvényessége
24 óra, hónapváltáskor új megerősítés kell. Az adott hónapon belül kisebb
keretre csökkenhet, nagyobbra automatikusan nem nő. A tényleges előfizetési
fordulónapot és keretet éles válasz nélkül nem igazoltuk. Más fordulónap
esetén a helyi keret a szükségesnél korábban is leállíthatja a gyűjtést.

Hiányzó vagy lejárt havi adatnál a fizetős kérés előtt a Radar a közös
szolgáltatói záron belül díjmentes `GET /v4/sports/` kéréssel ellenőrzi a
keretet. Egy régi, önmagában tárolt nulla egyenleg sem akadályozza ezt.
Az automatikus keretfrissítést percenként legfeljebb egyszer kísérli meg.
Hálózati hiba, érvénytelen lista vagy hiányos fejlécpár esetén az állapot
`quota_unknown`. Nincs foglalás vagy oddslekérés, az időzített figyelő
a következő esedékes alkalommal újrapróbálhatja. Az igazoltan elégtelen
keret `quota` állapotot ad és leállítja a figyelőt.

A napi és havi ellenőrzés és a foglalás egyetlen tranzakció. A fizetős Radar
hívások is friss megerősítést igényelnek. Hiányzó fejléceknél a katalógus
frissülhet, az odds nem. Az x-requests-last igazítja a foglalást, bizonytalan
hibánál a teljes becslés terheli a keretet. A 36 kredit felső határ, nem
napi cél. Például 500 kredit 30 napra átlagosan 16,7 kredit naponta.
Más adatbázisban vagy közvetlenül használt kulcs fogyasztását csak a következő
szolgáltatói egyenleg jelezheti. A teljes kínálat minden fázisa nem garantált.

## Gazdaságos üzemeltetés és tesztelés

1. Már működő otthoni Linux gép vagy NAS, egy systemd szolgáltatással és
   hibánál újraindítással. Nincs új tárhely-előfizetés, az áram és a hálózat
   költsége fennmarad. A gép alvó állapota kimaradást okoz.
2. Meglévő állandó szerver külön folyamataként is futtatható. Csak már
   rendelkezésre álló kapacitást használjunk. Ingyenes, elalvó tárhely vagy
   késve induló ütemezett CI nem garantálja az ötperces ablakokat.

Offline ellenőrzéshez a projekt gyökeréből, a CI függőségeivel futtatható a
`python -m unittest discover -s tests -p test_goal_collector.py -v`.
A tesztek saját átmeneti SQLite- és PostgreSQL-adatbázisban szimulálnak
teljes napot. Prospektív tesztadat soha ne kerüljön a valódi naplóba.
