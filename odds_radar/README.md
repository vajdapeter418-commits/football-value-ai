# Odds Radar – éles próba
A meglévő Football Value AI oldalsávjának külön, olvasási célú modulja. Nem módosítja a korábbi elemző modellek működését. A kód és a tesztek nem tartalmaznak kulcsot, jelszót vagy éles oddsadatot.

## Streamlit konfiguráció (a tulajdonosnak)
- A korábban beállított `ODDS_API_KEY` marad változatlan.
- A Streamlit Settings / Secrets felületen állíts be külön `ODDS_RADAR_PASSCODE` titkot, legalább 12 karakteres, egyedi erős hozzáférési kóddal. Sem a kulcsot, sem ezt a kódot ne tedd a publikus GitHub-repozitóriumba vagy chatbe.
- A szolgáltatói feltételek és a kvóta védelme érdekében a felületet célszerű priváttá tenni a Streamlit megosztási beállításaiban. A Radar saját kódos védelme ezt kiegészíti, de nem teljes értékű identitásszolgáltatás.
- Az első adatlekérés csak a bejelentkezést követő kifejezett gombnyomásra vagy az automatikus próba bekapcsolására történik.

## Próbaüzem
1. Oldalsáv: Odds Radar (60 perc).
2. Belépés a külön Radar hozzáférési kóddal.
3. Mai mérkőzések betöltése: az API aktuálisan aktív labdarúgó-ligáit járja végig. Az API dokumentációja szerint a liga- és eseménylisták nem fogyasztanak kreditet; hibás liga esetén a lista részleges.
4. Válassz egy közelgő meccset. Odds csak a kezdés előtti 60 percben olvasható.
5. Egyszeri frissítés, vagy a Szerveroldali figyelés indítása gombbal bekapcsolt, elmentett egymeccses háttérfigyelés. Alapértelmezés a próba során 15 perc, állítható 5/10/15 percre. Az egyetlen esemény három piacának lekérése legfeljebb 3 kredit (legfeljebb 10 irodával). A program napi 36 kreditnél megáll; tényleges API-költséget a válaszfejlécből rögzíti, ha az megvan. Nem automatikus előfizetés.
6. Az oddsokat a `data/odds_radar.sqlite3` helyi adatbázisba rögzíti. A helyi tárolás Streamlit újraindításakor elveszhet; éles tartós archiváláshoz külön PostgreSQL vagy tartós kötet szükséges. A Git-repozitóriumot nem használja élő adatbázisként.

## Folyamatos futtatás
A Streamlit-folyamaton belüli daemon munkaszál nem függ a böngésző munkamenetétől. A kiválasztott meccs és időköz a helyi SQLite-adatbázisba kerül, a futás leállításig, kezdésig vagy kreditkorlátig tart. Kijelentkezéskor a gyűjtés nem áll le; az előzmények megtekintéséhez viszont újbóli belépés szükséges lehet. Ha a host leáll, újraindul vagy hibernálja az alkalmazást, a munkaszál is leállhat. A helyi adatbázis megőrzése nem garantált. Újbóli belépéskor a még elmentett aktív munka visszatér, ha a tároló megmaradt. Ezért a Streamlit-próba **nem** garantál 24/7 működést. A `core.py` tartalmazza a külön, több ligát csoportosan figyelő adatgyűjtőt; ezt külön, tartós háttérfuttató környezetben kell indítani. A havi 500 kredit a teljes napi kínálat sűrű figyelésére nem elég. Az önálló program kulcsot kizárólag környezeti változóból kap, nincs kulcskérés HTML-en vagy Gitben. A felület alapértelmezett kötése localhost; hitelesítés nélkül nem tehető nyilvános internetre.

```bash
python -m odds_radar.core --live --interval 300 --daily-budget 16
```

A folytonos rendszer, a licencelt adatforrás valós lefedettsége és a szolgáltatói frissítési késleltetés még ellenőrizendő. A csomag sem fogadást nem indít, sem pénzmozgást nem végez.

Teszt: `python -m unittest discover -s tests -p 'test_odds_radar*.py' -v`.
