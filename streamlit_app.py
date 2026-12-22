import csv
import io
import math
from datetime import datetime
from urllib.request import Request, urlopen

import streamlit as st
from league_data import LEAGUES, source_url


def feldolgozas(raw, liga="E0"):
    if liga not in LEAGUES:
        raise ValueError("Ismeretlen bajnokság.")
    try:
        body = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        body = raw.decode("cp1252")
    olvaso = csv.DictReader(io.StringIO(body))
    mezok = {"Div", "Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG"}

    if not mezok.issubset(olvaso.fieldnames or []):
        raise ValueError("Hiányzó oszlopok az adatfájlban.")

    meccsek = []

    for s in olvaso:
        if s["Div"] != liga or not s["FTHG"] or not s["FTAG"]:
            continue

        h, v = int(s["FTHG"]), int(s["FTAG"])

        if min(h, v) < 0:
            raise ValueError("Érvénytelen gólszám.")

        try:
            datum = datetime.strptime(s["Date"], "%d/%m/%Y").date()
        except ValueError:
            datum = datetime.strptime(s["Date"], "%d/%m/%y").date()
        if not s["HomeTeam"] or not s["AwayTeam"] or s["HomeTeam"] == s["AwayTeam"]:
            raise ValueError("Érvénytelen csapatnév.")

        meccsek.append(
            (s["HomeTeam"], s["AwayTeam"], h, v, datum)
        )

    if len(meccsek) < 20:
        raise ValueError("Legalább 20 befejezett mérkőzés szükséges.")

    return meccsek


def goltabla(gh, gv):
    if not all(
        math.isfinite(x) and 0 < x <= 20
        for x in (gh, gv)
    ):
        raise ValueError("A gólátlag kívül esik a modell tartományán.")

    ph = [math.exp(-gh)]
    pv = [math.exp(-gv)]

    for k in range(1, 101):
        ph.append(ph[-1] * gh / k)
        pv.append(pv[-1] * gv / k)

    return [
        (h, v, p * q)
        for h, p in enumerate(ph)
        for v, q in enumerate(pv)
    ]


def becsles(meccsek, hazai, vendeg):
    lh = sum(m[2] for m in meccsek) / len(meccsek)
    lv = sum(m[3] for m in meccsek) / len(meccsek)

    h = [m for m in meccsek if m[0] == hazai]
    v = [m for m in meccsek if m[1] == vendeg]

    if not h or not v or min(lh, lv) <= 0:
        raise ValueError("Nincs elég megfelelő csapatadat.")

    hf = (sum(m[2] for m in h) + 5 * lh) / (len(h) + 5)
    hc = (sum(m[3] for m in h) + 5 * lv) / (len(h) + 5)
    vf = (sum(m[3] for m in v) + 5 * lv) / (len(v) + 5)
    vc = (sum(m[2] for m in v) + 5 * lh) / (len(v) + 5)

    gh = hf * vc / lh
    gv = vf * hc / lv

    p = [0.0, 0.0, 0.0]

    for a, b, esely in goltabla(gh, gv):
        index = 0 if a > b else 1 if a == b else 2
        p[index] += esely

    return (
        [x / sum(p) for x in p],
        gh,
        gv,
        len(h),
        len(v),
    )


def pontos_eredmenyek(gh, gv):
    tabla = sorted(
        goltabla(gh, gv),
        key=lambda r: (-r[2], r[0], r[1]),
    )

    return tabla[:5]


def visszateszt(meccsek):
    sorok = []
    pontos_sorok = []
    kihagyott = 0

    for nap in sorted({m[4] for m in meccsek}):
        mult = [m for m in meccsek if m[4] < nap]
        mai = [m for m in meccsek if m[4] == nap]

        if len(mult) < 60:
            kihagyott += len(mai)
            continue

        alap = [1.0, 1.0, 1.0]

        for m in mult:
            index = 0 if m[2] > m[3] else 1 if m[2] == m[3] else 2
            alap[index] += 1

        alap = [x / (len(mult) + 3) for x in alap]

        for m in mai:
            hazai_db = sum(x[0] == m[0] for x in mult)
            vendeg_db = sum(x[1] == m[1] for x in mult)

            if hazai_db < 3 or vendeg_db < 3:
                kihagyott += 1
                continue

            try:
                p, gh, gv, *_ = becsles(mult, m[0], m[1])
            except ValueError:
                kihagyott += 1
                continue

            y = (
                0 if m[2] > m[3]
                else 1 if m[2] == m[3]
                else 2
            )

            cel = [int(i == y) for i in range(3)]

            sorok.append((
                sum((a - b) ** 2 for a, b in zip(p, cel)),
                sum((a - b) ** 2 for a, b in zip(alap, cel)),
            ))

            # A pontos eredményeket ugyanazzal a múltbeli mintával
            # becsüljük, mint az 1X2 kimeneteleket.
            top = pontos_eredmenyek(gh, gv)
            valos = (m[2], m[3])
            pontos_sorok.append({
                "datum": nap.isoformat(),
                "hazai": m[0],
                "vendeg": m[1],
                "top1": int(valos == top[0][:2]),
                "top5": int(any(valos == (h, v) for h, v, _ in top)),
                "top1_becsult": top[0][2],
                "top5_becsult": sum(q for _, _, q in top),
                "valos_eredmeny": f"{m[2]}–{m[3]}",
                "elso_tipp": f"{top[0][0]}–{top[0][1]}",
                "top5_tippek": [(h, v, q) for h, v, q in top],
            })

    return sorok, kihagyott, pontos_sorok


def forma_mutatasa(meccsek, csapat):
    utolso = sorted(
        [m for m in meccsek if csapat in m[:2]],
        key=lambda m: m[4],
        reverse=True,
    )[:5]

    sorok = []

    for h, v, hg, vg, datum in utolso:
        otthon = h == csapat
        lott, kapott = (hg, vg) if otthon else (vg, hg)

        sorok.append({
            "Dátum": datum.strftime("%Y.%m.%d."),
            "Ellenfél": v if otthon else h,
            "Helyszín": "Hazai" if otthon else "Idegenben",
            "Lőtt": lott,
            "Kapott": kapott,
        })

    st.subheader(f"{csapat} – legutóbbi {len(sorok)} meccs")

    st.write(
        f"Gólok: {sum(r['Lőtt'] for r in sorok)} lőtt / "
        f"{sum(r['Kapott'] for r in sorok)} kapott"
    )

    st.dataframe(
        sorok,
        hide_index=True,
        use_container_width=True,
    )


@st.cache_data(ttl=86400)
def letoltes(kod, liga="E0"):
    url = source_url(kod, liga)

    keres = Request(
        url,
        headers={"User-Agent": "FootballValueAI/1.0"},
    )

    with urlopen(keres, timeout=30) as valasz:
        return feldolgozas(valasz.read(), liga)


def main():
    from goal_markets import display_rows, probabilities, chronological_backtest, summarize

    st.title("⚽ Football Value AI – Gól Radar")
    st.caption("Tét nélküli kutatás • Összes gól és BTTS • Rendes játékidő")
    liga = st.selectbox("Bajnokság", list(LEAGUES), format_func=lambda code: LEAGUES[code].label)
    ideny = st.selectbox("Idény", ["2026/27", "2025/26"])
    kod = {"2026/27": "2627", "2025/26": "2526"}[ideny]
    try:
        with st.spinner("Adatok betöltése…"):
            meccsek = letoltes(kod, liga)
    except Exception:
        st.error(f"{LEAGUES[liga].label}: az adatbetöltés sikertelen vagy kevés a befejezett mérkőzés. Próbáld a másik idényt vagy bajnokságot.")
        return liga

    csapatok = sorted({t for m in meccsek for t in m[:2]})
    st.caption(f"{LEAGUES[liga].label} • {len(meccsek)} meccs • "
               f"{min(m[4] for m in meccsek):%Y.%m.%d.}–{max(m[4] for m in meccsek):%Y.%m.%d.}")
    elemzes, teszt = st.tabs(["Gólpiaci elemzés", "Gólpiaci visszateszt"])

    with elemzes:
        st.info("Statisztikai becslés kizárólag a kiválasztott bajnokság és idény eredményeiből, nem élő xG vagy odds. Kupameccsekre nincs külön modell.")
        with st.form("goal_analysis"):
            hazai = st.selectbox("Hazai csapat", csapatok, key=f"goal_home_{liga}_{kod}")
            vendeg = st.selectbox("Vendégcsapat", csapatok, index=min(1, len(csapatok)-1), key=f"goal_away_{liga}_{kod}")
            indul = st.form_submit_button("Gólelemzés indítása", use_container_width=True)
        if indul:
            if hazai == vendeg:
                st.error("Válassz két különböző csapatot.")
            else:
                try:
                    _, gh, gv, nh, nv = becsles(meccsek, hazai, vendeg)
                    probs = probabilities(gh, gv)
                except ValueError as hiba:
                    st.error(str(hiba))
                else:
                    st.subheader(f"{hazai} – {vendeg}")
                    st.metric("Becsült összes gól", f"{gh+gv:.2f}")
                    st.caption(f"Hazai: {gh:.2f} · Vendég: {gv:.2f} · {nh} hazai és {nv} idegenbeli meccs")
                    if min(nh, nv) < 10:
                        st.warning("Kevés adat — bizonytalan becslés (10 megfelelő meccs alatt).")
                    st.subheader("Gólok alatt / felett")
                    st.dataframe(display_rows(gh, gv), hide_index=True, use_container_width=True)
                    st.subheader("Mindkét csapat szerez gólt (BTTS)")
                    btts = probs["Mindkét csapat szerez gólt"]
                    col1, col2 = st.columns(2)
                    col1.metric("BTTS – Igen", f"{100*btts:.1f}%")
                    col2.metric("BTTS – Nem", f"{100*(1-btts):.1f}%")
                    st.caption("A valószínűség nem garantált találat; a megbízhatóságot a visszateszt mutatja.")
                    forma_mutatasa(meccsek, hazai)
                    forma_mutatasa(meccsek, vendeg)

    with teszt:
        st.subheader(f"Időrendi gólpiaci visszateszt – {LEAGUES[liga].label}")
        st.write("Csak az adott nap előtti eredményekből becslünk. Legalább 60 ligameccs és 3 megfelelő hazai, illetve idegenbeli meccs szükséges.")
        if st.button("Visszateszt indítása", use_container_width=True):
            with st.spinner("Visszateszt…"):
                rows, skipped = chronological_backtest(meccsek, becsles)
            st.metric("Tesztelt mérkőzések", len(rows))
            st.caption(f"Kihagyott mérkőzések: {skipped}")
            if rows:
                st.dataframe(summarize(rows), hide_index=True, use_container_width=True)
                st.caption("Brier: 0–1, kisebb érték jobb. Az alatt és BTTS-nem kimenetelek komplementerek; ugyanaz a Brier-értékük. A referencia a korábbi napok simított ligaátlaga.")
            else:
                st.info("Még nincs elég adat. Próbáld a 2025/26-os idényt.")
            st.caption("A végleges történeti adatok akkori szolgáltatói elérhetőségét és későbbi javításait archívum nélkül nem igazolja a teszt.")
            st.warning("Ez valószínűségi ellenőrzés, nem fogadási nyereségmérés.")

    with st.expander("Módszer és korlátok"):
        st.write("Az eredeti, független Poisson-gólmodell változatlan. Az összes gól várható értéke a két gólátlag összege. A sérülések, kezdők és ellenfélerősség külön nincsenek modellezve. Korábbi mérkőzéshez csak az időrendi visszateszt eredménye tekinthető előzetes becslésnek.")
    st.caption(f"Adatforrás: [Football-Data.co.uk – {liga}]({source_url(kod, liga)}), legfeljebb 24 órás gyorsítótár.")
    return liga


# FPL CSAPATHÍREK – a meglévő fájl legvégére másolandó

# FPL CSAPATHÍREK – mobilos játékoskártyák
import json as fpl_json
from datetime import datetime as fpl_ido, timezone as fpl_zona


@st.cache_data(ttl=1800)
def fpl_betoltes():
    keres = Request(
        "https://fantasy.premierleague.com/api/bootstrap-static/",
        headers={"User-Agent": "FootballValueAI/1.0"},
    )

    with urlopen(keres, timeout=25) as valasz:
        adat = fpl_json.load(valasz)

    if (
        not isinstance(adat.get("teams"), list)
        or not isinstance(adat.get("elements"), list)
    ):
        raise ValueError("Az FPL-adatforrás formátuma megváltozott.")

    if not adat["teams"] or not adat["elements"]:
        raise ValueError("Az FPL-adatforrás üres.")

    ido = fpl_ido.now(fpl_zona.utc).strftime(
        "%Y.%m.%d. %H:%M UTC"
    )

    return adat, ido


def fpl_kategoria(statusz, hir):
    szoveg = hir.casefold()

    tavozas = (
        "has joined",
        "has left",
        "has departed",
        "has been loaned",
        "has moved to",
        "contract terminated",
        "contract has expired",
    )

    if any(minta in szoveg for minta in tavozas):
        return "Távozás / kölcsönadás"

    if statusz == "s":
        return "Eltiltás"

    if statusz == "i":
        return "Sérülés"

    if statusz == "d":
        return "Kérdéses szereplés"

    return "Egyéb / ellenőrizendő"


def fpl_hirek(adat, csapat_id):
    statuszok = {
        "a": "Elérhetőként jelölve",
        "d": "Kérdéses",
        "i": "Sérültként jelölve",
        "s": "Eltiltottként jelölve",
        "u": "Nem elérhető",
        "n": "Nem elérhetőként jelölve",
    }

    sorok = []

    for j in adat["elements"]:
        if j.get("team") != csapat_id:
            continue

        statusz = j.get("status")
        hir = (j.get("news") or "").strip()
        esely = j.get("chance_of_playing_next_round")

        if (
            statusz == "a"
            and not hir
            and (esely is None or esely == 100)
        ):
            continue

        nev = " ".join(
            filter(
                None,
                [j.get("first_name"), j.get("second_name")],
            )
        )

        sorok.append({
            "nev": nev or j.get("web_name", "Ismeretlen"),
            "statusz": statuszok.get(
                statusz, "Ismeretlen státusz"
            ),
            "kategoria": fpl_kategoria(statusz, hir),
            "esely": esely,
            "hir": hir or "Nincs szöveges információ.",
            "hir_ideje": j.get("news_added") or "Nem közölt",
        })

    return sorted(sorok, key=lambda r: r["nev"])


def fpl_kartyak(sorok, cid):
    if not sorok:
        st.info(
            "Nincs megjeleníthető FPL-hír vagy figyelmeztetés. "
            "Ez nem igazolja, hogy minden játékos bevethető."
        )
        return

    kategoriak = [
        "Sérülés",
        "Eltiltás",
        "Kérdéses szereplés",
        "Távozás / kölcsönadás",
        "Egyéb / ellenőrizendő",
    ]

    for kategoria in kategoriak:
        darab = sum(
            r["kategoria"] == kategoria
            for r in sorok
        )
        st.write(f"{kategoria}: **{darab}**")

    valasztott = st.multiselect(
        "Megjelenített csoportok",
        kategoriak,
        default=kategoriak,
        key=f"fpl_csoportok_{cid}",
    )

    lathato = [
        r for r in sorok
        if r["kategoria"] in valasztott
    ]

    if not lathato:
        st.info(
            "A kiválasztott csoportokban nincs "
            "megjeleníthető játékos."
        )

    for kategoria in kategoriak:
        csoport = [
            r for r in lathato
            if r["kategoria"] == kategoria
        ]

        if not csoport:
            continue

        st.markdown(f"#### {kategoria}")

        for r in csoport:
            with st.container(border=True):
                st.text(r["nev"])
                st.write(f"FPL-státusz: {r['statusz']}")

                esely = r["esely"]

                if esely is None:
                    st.caption(
                        "FPL-játékesély: nincs közölt adat."
                    )
                else:
                    st.caption(
                        "FPL-játékesély a következő fordulóra: "
                        f"{esely}%"
                    )

                st.text(r["hir"])

                st.caption(
                    "A hír időpontja, a forrás szerint: "
                    f"{r['hir_ideje']}"
                )


def fpl_panel():
    st.divider()
    st.header("Csapathírek és kézzel rögzített kezdők")

    st.info(
        "Ez a panel az FPL jelenlegi adatait mutatja, "
        "a fenti idényválasztótól függetlenül. "
        "A csapatokat itt külön válaszd ki. "
        "Az információk nem módosítják a modell esélyeit."
    )

    if st.button(
        "FPL-csapathírek betöltése",
        key="fpl_inditas",
    ):
        st.session_state["fpl_panel_aktiv"] = True

    if not st.session_state.get("fpl_panel_aktiv"):
        return

    try:
        with st.spinner("FPL-adatok betöltése…"):
            adat, ido = fpl_betoltes()

    except Exception as hiba:
        st.error(
            "Az FPL-adatok most nem tölthetők be. "
            "A futballelemzés ettől még használható."
        )

        with st.expander("FPL-hiba részletei"):
            st.text(f"{type(hiba).__name__}: {hiba}")

        return

    st.caption(
        f"Utolsó sikeres lekérés: {ido} · "
        "Legfeljebb 30 perces gyorsítótár."
    )

    st.warning(
        "Az FPL-jelzés nem teljes sérüléslista és "
        "nem hivatalos kezdőcsapat. A játékesély az "
        "FPL következő fordulójára vonatkozik, "
        "nem a kezdés esélye. A hiányzó adat "
        "nem jelent biztos játékot."
    )

    st.caption(
        "A csoportosítás az FPL-státusz és egyes angol "
        "hírfordulatok alapján készül. Az eredeti hírt "
        "mindig megmutatjuk. A hír időpontja nem feltétlenül "
        "az állapot utolsó ellenőrzése."
    )

    csapatok = {
        c["name"]: c["id"]
        for c in adat["teams"]
    }
    nevek = sorted(csapatok)

    hazai = st.selectbox(
        "Csapathírek – hazai",
        nevek,
        key="fpl_hazai",
    )

    vendeg = st.selectbox(
        "Csapathírek – vendég",
        nevek,
        index=min(1, len(nevek) - 1),
        key="fpl_vendeg",
    )

    if hazai == vendeg:
        st.warning(
            "A csapathírekhez két különböző csapatot válassz."
        )
        return

    datum = st.date_input(
        "A vizsgált mérkőzés dátuma",
        key="fpl_meccsnap",
    )

    st.caption(
        "A kezdőket csapatonként és dátumonként külön "
        "kezeljük. Csak ebben a böngészőmunkamenetben "
        "maradnak meg; nem készül tartós mentés."
    )

    for nev in [hazai, vendeg]:
        cid = csapatok[nev]

        st.subheader(nev)
        sorok = fpl_hirek(adat, cid)
        fpl_kartyak(sorok, cid)

        azonosito = f"{cid}_{datum.isoformat()}"

        with st.expander(
            f"{nev} – hivatalos kezdő kézi rögzítése"
        ):
            st.caption(
                "Csak a klub vagy a versenyszervező "
                "közzététele után írd be. Játékosonként "
                "egy sor, összesen 11 különböző név."
            )

            szoveg = st.text_area(
                "Kezdő játékosok",
                key=f"fpl_xi_{azonosito}",
            )

            forras = st.text_input(
                "A közlés forrásának webcíme",
                key=f"fpl_forras_{azonosito}",
            )

            megerositve = st.checkbox(
                "Ellenőriztem a hivatalos közlést "
                "ehhez a meccshez.",
                key=f"fpl_ok_{azonosito}",
            )

            jatekosok = [
                s.strip()
                for s in szoveg.splitlines()
                if s.strip()
            ]

            if megerositve:
                if (
                    len(jatekosok) != 11
                    or len({j.casefold() for j in jatekosok}) != 11
                ):
                    st.warning(
                        "Pontosan 11 különböző játékost "
                        "adj meg, külön sorokban."
                    )

                elif not forras.strip().startswith(
                    ("https://", "http://")
                ):
                    st.warning(
                        "Add meg a hivatalos közlés webcímét is."
                    )

                else:
                    st.success(
                        "Felhasználó által hivatalos forrásból "
                        "ellenőrzöttként megjelölve. "
                        "Az alkalmazás a közlést nem hitelesítette."
                    )

            elif jatekosok:
                st.info(
                    "Kézi jegyzet – a hivatalos közlés "
                    "még nincs visszaigazolva."
                )

    st.caption(
        "Forrás: Fantasy Premier League. "
        "A hírek az eredeti nyelven jelennek meg."
    )


if __name__ == "__main__":
    st.set_page_config(page_title="Football Value AI", page_icon="⚽", layout="centered")
    oldal = st.sidebar.radio("Funkció", ["Gólpiaci elemzés és FPL", "Odds Radar (60 perc)", "Tippek naplója", "Korábbi 1X2 archívum", "API-kapcsolat ellenőrzése"])
    if oldal == "Korábbi 1X2 archívum":
        from detective_ui import archive_run
        archive_run()
    elif oldal == "Odds Radar (60 perc)":
        from odds_radar_ui import run
        run()
    elif oldal == "Tippek naplója":
        from forecast_journal_ui import run
        run()
    elif oldal == "API-kapcsolat ellenőrzése":
        from api_connection_ui import run
        run()
    else:
        if main() == "E0":
            fpl_panel()




