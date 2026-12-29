# Fake Drop v1 – kézi, offline AsianOdds kutatási prototípus

**Nem fogadási ajánlás, nem manipulációdetektor, nem éles adatgyűjtő.**
Nincs adatbázis, Telegram-kliens, scraping, API-kulcs, HTTP-hívás, időzítő vagy
automatikus fogadás. The Odds API: 0 lekérdezés és 0 kredit. A #23 Neon drafttól
független ág; a meglévő Streamlit belépési pontot és gyűjtőt nem módosítja.

## Használat / adatforrás

A különálló Streamlit belépési pont: `fake_drop_app.py`
(azonos Streamlit-függőség, külön futtatás vagy külön jóváhagyott deploy).
A Telegram AsianOdds Dropping Odds FREE üzenet teljes szövege kézzel
illeszthető be, a közzététel eredeti ISO 8601 időpontjával és forrásjegyzettel.
Nem a másolás vagy egy képernyőkép készítésének idejét használjuk.
Csak az üzenetben szereplő `Line O U` tábla Was/Now sorait dolgozzuk fel.
Az 1X2 headline %-át és az ázsiai hendikepet nem használjuk.
A forrás szerinti kezdési idő UTC, évforduló esetén a közzétételhez képest
egyértelműen 0–7 napon belüli jövőbeli időpontot fogadunk el.
A rendes játékidőt a felhasználónak kell ellenőriznie; ha az nem látszik,
nem lehet igazolt jelzést adni. A gólvonalváltás ettől még megjelenik
a hibajelzésekben. Pontos név, liga és kezdés szükséges, nincs automatikus alias.

A szolgáltató aktuális formátumát/hozzáférési feltételeit és az automatikus
Telegram-hozzáférést nem ellenőriztük. A parser a bemutatott képernyőképek
szerkezetéhez készült; a nyers Telegram szöveg még éles mintát igényel.
A Telegram csatorna képernyőképén egy napos törlés látszott; automatikus
archívumot nem hozunk létre. Azonos fiókból olvasás vagy továbbítás
csak igazolt jogosultság és külön engedély után. Botot nem állítunk be.

## Döntési szabályok (nem kalibrált küszöbök)

- Két teljes, azonos 2,5-ös decimális odds-pár szükséges. Egész vagy
  negyedgólos vonal push/fél elszámolása miatt nem számítunk belőle 2,5-ös
  árrésmentes valószínűséget. Az elmozdulást a (régi − új)/régi képlettel
  számoljuk, az árrésmentes Over részesedést a két reciprok odds arányából.
- Lehetséges irányjelzés: legalább 5% relatív odds-csökkenés, a másik oldal
  emelkedik, és legalább 4 százalékpontos az árrésmentes változás.
  Mindkét oldal rövidülése külön anomália, nem következtetünk irányra.
- A 0,75 vagy nagyobb vonalugrás és a 90 percen belüli visszafordulás
  adatminőségi/rendellenességi jelzés. Nem tényállítás csalásról.
  Példa a megadott képekről: Hull–Leeds 2,25 → 4,0;
  Everton–Manchester City 4,0 → 3,0 → 4,0. Nem 2,5-ös oddsmozgások.
- T−60: a közzététel a kezdés előtti utolsó órában, a vizsgálat a közzétételtől
  maximum 10 percre és kezdés előtt. Hiányos, élő, jövőbeli vagy túl régi idő
  mellett nincs kontrollált irányjelzés. A korábbi anomáliákat címkézve
  lehet kutatni. A visszajátszás elkülönített, nem prospektív.
- Duplikáció: SHA-256 a normalizált csapat/verseny/kezdés, közzétételi idő,
  változási intervallum és két odds-pár alapján; az azonos 1X2 és Total
  értesítés nem két megfigyelés. Az új kézi kontrolladattal történő
  explicit felülvizsgálat ugyanazt az azonosítót használja.
- TotalCorner, OddsPortal és TippmixPro kézi kontroll: mindkét időpont,
  ugyanaz a konkrét iroda/feed a forráson belül, azonos 2,5 és mérkőzés,
  forráshivatkozás és kezelői ellenőrzés szükséges. Az időpontok az
  AsianOdds előtte/utána időpontjától maximum 5 perccel térhetnek el,
  nem lehetnek jövőbeliek a vizsgálat pillanatában. Ugyanazon szabály
  szerinti irány esetén CROSS_SOURCE. Ez nem igazolja az upstream
  függetlenséget vagy a gólok esélyét; több aggregátor osztozhat adatokon.
  A korabeli Was időpontot az üzenet „last N min” alapján közelítjük,
  nem állítjuk, hogy ez egy valóban azonosított szolgáltatói tick.

## Offline korlátok és további munka

A panel csak munkamenetben tárol legfeljebb 200 naplóbejegyzést módonként;
JSON exporttal menthető a kutatási napló. Nem ment automatikusan tartós
tárolóba, nem használja a Neon kapcsolatot. A bemásolt időbélyeget és
forrásazonosítást nem tudja önállóan hitelesíteni. Nincs hitelesített
valós mérkőzésre mért pontosság, és nincs oddsfolyam a hiányzó időszakokra.
Következő lépés: jogosult Telegram hozzáférés és formátum ellenőrzése,
valós, időbélyegzett minták gyűjtése, előre regisztrált, időrendi teszt
(legalább 300 lezárt meccs első értékeléshez), kalibráció, fals riasztások
és lefedettség mérése, majd külön döntés az integrációról és a saját
Telegram-riasztásról. Semmilyen automata aktiválás nincs.

Helyi regresszió: `python -m unittest discover -s tests -p test_fake_drop.py -v`
