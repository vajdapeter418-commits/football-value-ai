# Inaktív Neon Functions prototípus

Kizárólag szintetikus, tét nélküli kutatás. A [korábbi jelentés](neon-functions.md) mérései a kiinduló állapotot írják le. A football-value-ai-radar frankfurti Free projektjéhez nincs kapcsolat. A fiók Python-jogosultságát a Functions menü önmagában nem igazolja.

## Ütemezés és költség

A privát tesztgyár percenként kaphat UTC eseményt. A fejléc és a törzs ellenőrzése után az AdaptiveDelivery a meleg példányon még az API-objektum létrehozása előtt kihagyja az üres perceket. Egy példány mindig ugyanahhoz az egyszeri próbához és adatbázishoz tartozik. Az első ciklus és a hidegindítás visszaolvassa az állapotot. Az aktív ciklus utáni következő ellenőrzés a legkorábbi az alábbiak közül.

- Legfeljebb 30 perc szünet, budapesti napváltás, az utolsó katalóguspróbálkozástól számított egy óra vagy a próba vége.
- Minden automatikusan regisztrált mérkőzés következő ablaka. Budapesti 08 órától legfeljebb 15 perc, T−60, T−15 és engedélyezett T−5 esetén öt perc. Ablakon belül percenként van ellenőrzés. A mentett fázisokat a gyűjtő kihagyja.

A késői, megváltozott, alias vagy elégtelen előzményű észlelés a panelen és a jelentésben látható. A kimaradt fázisokhoz nincs utólagos adatpótlás. A részleges felderítés hiba. A két katalógusfrissítés között megjelent és eltűnt esemény nem garantálható. Élesítés előtt független napi programmal kell egyeztetni a 13 liga lefedettségét, riasztani hiányzó ligára és a tervezett következő ellenőrzés túllépésére. A másnap hajnali meccsek előző napi ablakait a meglévő napi forrás korlátozza. Külön ritka cron önmagában rövidebb ablakot veszíthet, a változó cronhoz megbízható külső menetrend és független felügyelet kellene.

A becslés a projekt gyökeréből a `python -m neon_function.estimate` paranccsal reprodukálható. 30 napos kivetítés, 0,25 CU, az utolsó DB-művelet után öt perc ébrenlét, átfedések egyszer számítva. Nincs más forgalom, példánycsere, kézbesítési hiba vagy műveleti idő. A 13 kezdés óránként 10–22 UTC között van, T−5 aktív. Az egyszeri záróciklus külön legfeljebb kb. 0,021 CU-óra üresjáratot adhat a minimumon.

| Üzem | DB-t érintő perc/nap | Éber perc/nap | CU-óra/nap | CU-óra/30 nap |
|---|---:|---:|---:|---:|
| Minden perc | 1440 | 1440 | 6 | 180 |
| Üres nap | 48 | 240 | 1 | 30 |
| Egy kezdés | 79 | 275 | 1,146 | 34,375 |
| 13 külön kezdés | 271 | 515 | 2,146 | 64,375 |

A megadott 11,29/100 CU-óra után 88,71 maradt. A sűrűbb példában 24,335 CU-óra maradna további 30 ilyen nap után. 0,5 CU átlagon ugyanez már 128,75 CU-óra havonta. Folyamatos hidegindítás visszavihet a percenkénti terheléshez. A 2 CU felső határon folyamatosan akár 48 CU-óra/nap is lehet. A 40,37 MB/1 GB tárhelyet külön figyelni kell. Az ingyenesség nem garantált.

A Function meghívásszáma továbbra is 1440/nap és 43 200/30 nap, plusz újrakézbesítések és lezárás. A korábbi 0,2 s CPU és 1 s várakozás feltételezésével a felső tervezési példa 0,08 és 0,4 kapacitásóra/nap, 2,4 és 12/30 nap. Az üres gyors válaszok idejére nincs Neon-mérés. Indítás előtt mérni kell a tényleges CU-szintet, a pool és a privát panel hatását, az elalvást és az újrapróbálkozásokat. Javasolt legalább 20 CU-óra tartalék, bizonytalan mérésnél nincs automatikus folytatás. A napi és összesített 36, valamint a havi sportadat-kreditvédelem külön, változatlan korlát.

## Leállítás

A privát tároló meglévő belépése után csak szintetikus PostgreSQL-próbán jelenik meg a piros gomb. A RADAR_OFFLINE_OWNER külön, legalább 16 karakteres tesztkód, nem egyezhet az ODDS_RADAR_PASSCODE értékkel. Nincs alapértelmezett kód. A form külön jelölést kér. A szerver a próbaazonosítót és a szintetikus jelzőt újraellenőrzi a fizetős indítással közös írási zár alatt. A STOP és a kezelői bejegyzés egy tranzakció. Sikeres visszaolvasás után frissül a panel. A már elindult kérés még költséggel járhat. Nincs STOP-törlés vagy vezérlő URL. A tesztkódos védelem éles használata előtt friss tulajdonosi OIDC-munkamenet, MFA, XSRF-védelem és próbálkozáskorlát szükséges.

Későbbi, külön engedélyhez kötött leállítási terv.

1. Aktiválás előtt a gyűjtőtől független vezérlőben rögzíteni kell a projekt, ág, trigger, próba és a változtathatatlan UTC végidő egyezését. Előre időzített letiltás és jogosultságának igazolása nélkül nincs indítás. A vezérlő titka nem kerülhet a Functionbe.
2. STOP-nál azonnal, egyébként a kezdettől számított 24 óránál a vezérlő idempotensen letiltja a pontos triggert, majd visszaolvassa állapotát. Hiba esetén korlátozott újrapróbálás, tulajdonosi riasztás és kézi letiltás kell. A szolgáltatói műveletet és jogosultságát még tesztágon kell igazolni. A prototípus nem hív vezérlő API-t.
3. A DB-ben a STOP és az időkorlát a letiltás sikerétől függetlenül tiltja az új fizetős indítást. Külön, csak lezáró ciklus mentse a jelentést, ha az utolsó esemény elveszett. Az esemény- és percjelzőket legalább a 72 órás újrakézbesítési idő végéig őrizzük. A systemd alternatíva soha ne fusson együtt a triggerrel.

## Helyi csomag

A `python neon_function/stage.py /tmp/radar-package` új könyvtárba másolja a szükséges fájlokat. A célban `uv sync --locked --no-dev` használható. A main:app FastAPI belépési pont 403-at ad, nincs titokbetöltés, ütemezés vagy hálózati indítás. A synthetic_factory csak helyi, hamisított transporttal tesztelt gyár. Nyilvános szerveren a fejléc hamisítható. A Neon átjáró fejlécszűrését és a triggerazonosítót külön igazolni kell. A PostgreSQL kliens verify-full és certifi beállítása megmaradt. Az eldobható helyi socket nem teszteli a Neon TLS-láncot.

Python 3.14.10 x86-64 alatt a külön könyvtárból a belépési pont, CloudStore és a közös becslő Streamlit nélkül betölthető. A függőségek a zárolásból exportálva CPython 3.14 aarch64-manylinux_2_28 célra binárisan feloldhatók, kb. 28 MiB kibontva. ARM64 futtatás, Neon-indítás, éles terhelés és jogosultság nem igazolt. A forrás és a modellparaméterek egyezését a közös Poisson-függvények és a regresszió védik.
