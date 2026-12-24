# GOAL RADAR 3.0 • egyszeri 24 órás próba

**Zárolt tervezet.** Sem telepítés, sem ütemezés, sem indítás nincs jóváhagyva.
A LIVE_APPROVED értéke False. A parancsok ebben a verzióban az adatbázis
megnyitása előtt visszatérnek. Nincs fogadás vagy tétkezelés.

## Futtatási döntés

| Megoldás | Becsült többletköltség | Megbízhatóság |
|---|---|---|
| Meglévő, folyamatosan üzemelő Linux gép és systemd | 0 Ft új bérlet, áram és forgalom külön | Ajánlott stabil hálózattal, NTP-vel és automatikus rendszerindítással |
| Saját mindig bekapcsolt gép | 10 W átlaggal 0,24 kWh/nap × saját tarifa | Alvás, routerhiba, áramszünet miatt ablakok veszhetnek el |
| Óradíjas Linux VM | Például 0,01 EUR/óra esetén 0,24 EUR/nap + lemez, IP, adó és forgalom | Külön költségjóváhagyás, régió és adatkezelés ellenőrzése szükséges |
| Ingyenes, elalvó webszolgáltatás vagy Actions cron | Csak meglévő ingyenes kereten belül 0 | Indulási késés és kihagyott ötperces ablakok miatt nem javasolt |

Számítási példák, nem ellenőrzött szolgáltatói ajánlatok. Ellenőrizni kell
a PostgreSQL aktív idő, kimenő forgalom és a meglévő API-csomag díjazását is.
Az alkalmazás leállása önmagában nem szünteti meg a VM számlázását.

## Csak külön írásos jóváhagyás és felülvizsgált engedélyező módosítás után

1. Ellenőrizd az engedélyezett commitot, a 13 liga aktív kínálatát, a pontos UTC órát,
   a mentést, a szolgáltatói díjszabást (egy totals piac, legfeljebb 10 iroda,
   legfeljebb egy kredit, ingyenes sports és events), és a felügyeletet.
   A reggeli előregisztrációhoz kezdj Budapest 08:00 előtt, például 06:00-kor.
   Egy nap alatt a késői meccsek eredménye hiányozhat.
2. Állítsd le és tiltsd le a régi workereket, minden külön kulcsfogyasztót és
   minden másolatot, beleértve a kézi kereséseket. Az azonos verziójú
   Radar-kliensek közös adatbázisban automatikusan kizárják egymást.
   Más adatbázis, korábbi bináris és külső kulcshasználat ellen nincs közös zár.
3. Ellenőrzött Linux gépen legyen a kód az /opt/goal-radar könyvtárban,
   a requirements.txt függőségei a .venv környezetben, külön goalradar
   felhasználóval. A root által védett /etc/goal-radar.env fájlba titokkezelőből
   kerüljön az ODDS_RADAR_DATABASE_URL és ODDS_API_KEY. Ne írd ezeket parancssorba.
   A meglévő privát adatbázist használd, verify-full és certifi ellenőrzéssel.
   Ne keverj demót a privát adattárral. A példafájlt csak ekkor telepítsd.
4. Az alábbi lépéseket rootként, külön engedélyezett verzióval végezd.
   A begin egyszeri és azonnal indítja a 86 400 másodperces órát.
   A T-5 opcionálisan a begin végére írt --t5 kapcsolóval kérhető.

```sh
cd /opt/goal-radar
install -m 0644 docs/goal-radar-trial.service.example /etc/systemd/system/goal-radar-trial.service
systemctl daemon-reload
systemd-run --wait --collect --uid=goalradar --working-directory=/opt/goal-radar -p EnvironmentFile=/etc/goal-radar.env /opt/goal-radar/.venv/bin/python -m goal_radar.worker begin --live
systemctl enable --now goal-radar-trial.service
systemctl status goal-radar-trial.service
```

5. Ellenőrizd a privát Streamlit nézetet. A frissítés kézi, a gyűjtő
   böngésző nélkül is működik. Három percnél régebbi jelzésnél vizsgáld meg
   a szolgáltatást. Újraindítás kizárólag a resume szolgáltatással történhet.
   Összeomláskor a munkazár legfeljebb 900 másodpercig élhet tovább.
   A kihagyott ablakokat nem pótoljuk. A JSON jelentés a privát panelen tölthető le.

## Vészleállítás

```sh
systemd-run --wait --collect --uid=goalradar --working-directory=/opt/goal-radar -p EnvironmentFile=/etc/goal-radar.env /opt/goal-radar/.venv/bin/python -m goal_radar.worker stop --live
```

Ellenőrizd az aktív vészjelzést és a jelentést. A stop tartós és egyirányú.
A már elindított kérés költsége fennmaradhat. A stop tranzakció várhat
a folyamatban lévő kérés válaszfejlécére. Ha nincs adatbázis vagy azonnal
meg kell szakítani a folyamatot, minden gépen azonnal végezd el a következőt.

```sh
systemctl disable --now goal-radar-trial.service
```

Kapcsolathiba után először rögzítsd a stop jelzést. A jelentéshez ezután
egyszeri resume --live --once futtatható ugyanazzal a systemd-run paranccsal,
a begin --live helyére írva. Normál lejárat és jelentésmentés után is tiltsd
le a szolgáltatást. A zár a régi Radar számára is megmarad, feloldása külön
felülvizsgálandó művelet. Ne töröld a vezérlőrekordokat.

## Értelmezés és határok

A határidő UTC, a napi keret Budapest, a havi keret UTC szerint működik.
A 36 kredites próbalimit a foglalásokat is magában foglalja. Az igazolt
összeg az x-requests-last fejlécből származik. A kísérletszám a küldés
előtti számláló, összeomláskor felülbecsülhet. Az ismeretlen egyenleg
csak díjmentes ellenőrzést enged. A fizetős kérés előtt a közös tranzakciós
zár védi a döntést. Futó I/O és a jelentés elkészítése túlnyúlhat a határon.
Kieséskor a jelentés a következő sikeres helyreállításkor készül el.
Adatbázis-kiesés alatt a helyi systemd napló is szükséges a hibák feltárásához.
A jelentés csak a próbában automatikusan regisztrált, azonosított mintákat
értékeli. A T-15 Brier, log loss és kalibráció leíró érték, az első tervezett
felülvizsgálat 300, a cél 500 valódi lezárt meccs. A 24 óra technikai teszt.

## Költség, munkazár és lefedettség

A [v4 díjszabás](https://the-odds-api.com/liveapi/guides/v4/) alapján az
engedélyezett oddslekérések felső határa a kért piacok száma szorozva a
megkezdett tízes irodacsoportok számával. A próba egy totals piacot és
legfeljebb tíz irodát kér. Ismeretlen útvonal, piac, költség vagy eltérő
becslés esetén nincs fizetős küldés. Indulás előtt a tulajdonos ellenőrizze
a szolgáltatónál az aktuális díjszabást. A napi és a teljes keret külön-külön
36 kredit. Hiányzó, ismételt vagy hibás x-requests-last esetén a teljes
foglalás bizonytalan terhelés marad.

Előre nem jelezhető szolgáltatói díjváltozással szemben abszolút fogyasztási
garancia nem adható. A válasz valódi terhelését a rendszer a törzs olvasása
előtt könyveli. A foglalásnál magasabb díjjal együtt tartós vészleállítást
ment. Például 35 után 2 kredit terhelésekor 37 igazolt kredit és 0 elkölthető
kredit látszik. A korábbi terhelésből semmit nem vonunk le. A már elküldött
kérést kapcsolatvesztéskor sem lehet visszavonni. Ha az elszámolás mentése
meghiúsul, a korábban mentett foglalás marad érvényes.

A két 900 másodperces munkazár 300 másodpercenként megújul. Minden megszerzés
új, egyedi azonosítót kap. A megújítás, foglalás, küldés és mentés során a
rendszer a tranzakciós záron belül ellenőrzi a tulajdonost és a lejáratot.
A sikertelen megújítás letiltja a régi worker további munkáját. Összeomlás
után a legutolsó megújítástól számított lejárat teszi lehetővé az átvételt.

A JSON counts mezőjét jeleníti meg a mobilpanel. A próba kezdete beletartozik
az időszakba, a vége már kívül esik. Az átfedés nélküli fázis outside.
A rögzített fázis piaci oddsszal captured, nélküle statistics_only.
A rögzítés nélkül lezárult ablak missed. A határidő vagy korai leállítás
miatt be nem fejezhető, egyébként a próbát érintő fázis interrupted.
A lefedettség a két rögzített kategória összege osztva ugyanezen összeg és
a missed számának összegével. Üres nevezőnél nincs százalék. A még nyitott,
későbbi, megszakadt és kívül eső ablakok külön látszanak. A pending_result
az igazolt eredményre váró, legalább egy mintával rendelkező meccseket
egyszer számolja. A modellértékelés továbbra is csak a T-15 mintát használja.
