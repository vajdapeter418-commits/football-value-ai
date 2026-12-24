# Odds Radar – éles próba
A meglévő Football Value AI oldalsávjának külön, olvasási célú modulja. Aktív piacok: 1,5 / 2,5 / 3,5 / 4,5 alatt-felett és BTTS igen/nem; az 1X2 csak a korábbi mentett archívumban marad. A kód és a tesztek nem tartalmaznak kulcsot, jelszót vagy éles oddsadatot.

## Streamlit konfiguráció (a tulajdonosnak)
- A korábban beállított `ODDS_API_KEY` marad változatlan.
- A Streamlit Settings / Secrets felületen állíts be külön `ODDS_RADAR_PASSCODE` titkot, legalább 12 karakteres, egyedi erős hozzáférési kóddal. Sem a kulcsot, sem ezt a kódot ne tedd a publikus GitHub-repozitóriumba vagy chatbe.
- A szolgáltatói feltételek és a kvóta védelme érdekében a felületet célszerű priváttá tenni a Streamlit megosztási beállításaiban. A Radar saját kódos védelme ezt kiegészíti, de nem teljes értékű identitásszolgáltatás.
- Belépéskor a korábban indított, még aktív figyelés automatikusan folytatódik. Ez kreditet fogyaszthat.

## Próbaüzem
1. Oldalsáv: Odds Radar (60 perc).
2. Belépés a külön Radar hozzáférési kóddal.
3. Mai mérkőzések betöltése: az API aktuálisan aktív labdarúgó-ligáit járja végig. Az API dokumentációja szerint a liga- és eseménylisták nem fogyasztanak kreditet; hibás liga esetén a lista részleges.
4. Válassz egy közelgő meccset. Odds csak a kezdés előtti 60 percben olvasható.
5. Egyszeri frissítés, vagy a Szerveroldali figyelés indítása gombbal bekapcsolt, elmentett egymeccses háttérfigyelés. Alapértelmezés a próba során 15 perc, állítható 5/10/15 percre. Az egyetlen esemény totals, alternate_totals és btts piacainak lekérése legfeljebb 3 kredit (legfeljebb 10 irodával). A program napi 36 kreditnél megáll; tényleges API-költséget a válaszfejlécből rögzíti, ha az megvan. Nem automatikus előfizetés.
6. Az Oddsarchívum a kezdés budapesti napja szerint keres. A táblázat minden mentett mintát tartalmaz, az eredeti kezdéssel és UTC-időbélyegekkel. A keresés nem hívja az odds API-t.

## Privát mentés és helyreállítás

- **Újraindítás előtt** mentsd ki a még elérhető `data/odds_radar.sqlite3` fájlt az SQLite backup funkciójával (élő WAL mellett a főfájl másolása hiányos lehet). Az egyedi útvonalat az `ODDS_RADAR_DB_PATH` adja meg. Ha nincs meg a fájl, ellenőrizd a szolgáltató kötetmentéseit. A Git nem tartalmaz élő mentést. Az elveszett mintákat az aktuális odds nem állítja vissza.
- Hozz létre privát, mentésekkel védett PostgreSQL-adatbázist külön Radar-szerepkörrel, séma létrehozási joggal. A szolgáltató TLS-t támogató, nyilvánosan hitelesített gépnevét használd. A kapcsolati URI kizárólag a Streamlit Secrets `ODDS_RADAR_DATABASE_URL` értékébe kerüljön. Az alkalmazás ellenőrzi a tanúsítványt és a gépnevet. Az `odds_radar` sémát ne tedd elérhetővé publikus adat-API-n. A Radar egy tulajdonost kezel, a kód birtokosai közös adatokat látnak.
- Az első kapcsolódás előtt állítsd le a régi gyűjtőt. Az üres felhőtár egyszer, egy tranzakcióban átveszi a megadott helyi fájl eseményeit, mintáit, kreditnaplóját, beállításait, próbálkozásait és figyelését. A forrás változatlan marad. Ha a fájl csak másik gépen érhető el, még az első belépés előtt ott futtasd az alábbi parancsot a két környezeti változóval. Ez nem indít gyűjtést.

```bash
python -c 'import os, pathlib; from odds_radar.cloud import CloudStore; p=pathlib.Path(os.environ["ODDS_RADAR_DB_PATH"]).resolve(strict=True); CloudStore(os.environ["ODDS_RADAR_DATABASE_URL"], p).pool.close()'
```

- Az `odds_radar.initialization` tábla `imported` mezője jelzi az átvételt. Ellenőrizd a mintaszámot és a napi fogyasztást. Inicializált célba nincs újraimport. Ha nincs forrás, a régi napi fogyasztás sem ismert, ezért a következő budapesti napig ne indíts új fizetős lekérést. Helyi fejlesztéshez külön `ODDS_RADAR_LOCAL="1"` szükséges URL nélkül. Felhőhiba esetén nincs automatikus helyi váltás.

## Folyamatos futtatás
A Streamlit háttérszála kijelentkezés után is fut, amíg a szerver aktív. **Alvás vagy leállás közben nincs gyűjtés.** Újraindítás után az első sikeres Radar-belépés indítja újra a munkaszálat. A lejárt mérkőzésekhez nem kér oddsot, a kimaradt időpontokat nem tölti vissza. Garantált folyamatos működéshez külön, állandóan futó szolgáltatás kell. A külön CLI saját SQLite-naplót használ, ugyanazzal a kulccsal ne futtasd párhuzamosan.

A havi 500 kredit a teljes napi kínálat sűrű figyelésére nem elég. Az önálló program kulcsot kizárólag környezeti változóból kap, nincs kulcskérés HTML-en vagy Gitben. A felület alapértelmezett kötése localhost; hitelesítés nélkül nem tehető nyilvános internetre.

```bash
python -m odds_radar.core --live --interval 300 --daily-budget 16
```

A folytonos rendszer, a licencelt adatforrás valós lefedettsége és a szolgáltatói frissítési késleltetés még ellenőrizendő. A csomag sem fogadást nem indít, sem pénzmozgást nem végez.

Teszt: `python -m unittest discover -s tests -p 'test_odds_radar*.py' -v`.

A PostgreSQL-integrációs teszthez telepítsd a tesztkörnyezetbe a `pgserver` csomagot is. A teszt ideiglenes helyi szervert használ.
