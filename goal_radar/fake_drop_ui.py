"""Opt-in mobile-first panel; in-session memory and manual export only."""
from dataclasses import asdict
from datetime import datetime, timezone
import json

import streamlit as st

from .fake_drop import Comparison, Quote, SOURCES, evaluate, parse_alert, utc

LABELS = {
    "INSUFFICIENT": "Hiányos vagy nem igazolt adat",
    "DUPLICATE": "Duplikált jelzés",
    "ANOMALY": "Anomália – ellenőrizendő",
    "NON_COMPARABLE": "Nem összehasonlítható 2,5-ös piac",
    "OUT_OF_WINDOW": "Időablakon kívüli / elavult adat",
    "NO_SIGNAL": "Nincs érdemi kétoldali jelzés",
    "UNCONFIRMED": "Egyforrásos, nem megerősített változás",
    "CROSS_SOURCE": "Másik forrásnál is látható változás",
}
FLAGS = {
    "INVALID_PREMATCH_TIME": "Érvénytelen mérkőzés előtti időrend.",
    "MARKET_OR_SOURCE_UNVERIFIED": "A rendes játékidő vagy forrás nem igazolt.",
    "STALE": "A riasztás tíz percnél régebbi a vizsgálat pillanatában.",
    "OUTSIDE_LAST_HOUR": "A riasztás nem az utolsó órában érkezett.",
    "LINE_SHIFT": "Megváltozott a gólvonal; az oddsok közvetlenül nem vethetők össze.",
    "LARGE_LINE_SHIFT": "Legalább 0,75 gólos vonalugrás, további ellenőrzés szükséges.",
    "OTHER_LINE": "Nem 2,5-ös piac.",
    "BOTH_ODDS_SHORTEN": "Mindkét odds rövidül; árrésváltozás is lehetséges.",
    "REVERSAL": "90 percen belüli visszafordulás a kézi előzményekben.",
    "DUPLICATE": "Ugyanaz a mérkőzés, idő és odds-pár már szerepel.",
    "REVIEW_EXISTING": "Meglévő jelzés kézi felülvizsgálata, nem új minta.",
}


def review_panel():
    st.title("Fake Drop – offline")
    st.caption("AsianOdds · rendes játékidő, Over/Under 2,5")
    st.info("Kizárólag kézzel bemásolt adatok. Nem fogadási ajánlás; "
            "az anomália nem bizonyít manipulációt. The Odds API: 0 kredit.")
    mode = st.radio("Vizsgálat", ["Most", "Történeti visszajátszás"], horizontal=True)
    history = st.session_state.setdefault("fd_history_"+mode, [])
    reports = st.session_state.setdefault("fd_reports_"+mode, [])
    selected = st.multiselect("Kézi kontrollforrások (opcionális)", SOURCES)
    if mode == "Történeti visszajátszás":
        st.caption("A forrás eredeti időbélyegét és a korabeli elemzés időpontját add meg. "
                   "Nem valós idejű vagy prospektív mérés.")
    st.caption("A Telegramban másold ki a teljes üzenetet, ne csak a táblázatot. "
               "Az eredeti közzétételi időpont kell, nem a másolás ideje.")
    with st.form("fd_import"):
        raw = st.text_area("AsianOdds üzenet", height=250, max_chars=16000)
        observed = st.text_input("Eredeti közzététel (ISO 8601, időzónával)",
                                 placeholder="2026-12-29T19:00:00+01:00")
        reference = st.text_input("Csatorna és üzenethivatkozás vagy azonosítható forrásjegyzet",
                                  max_chars=300)
        attested = st.checkbox("Ellenőriztem az eredeti időpontot és a rendes játékidős gólpiacot.")
        review_existing = st.checkbox("Meglévő jelzés felülvizsgálata új kézi kontrolladattal.")
        as_of_text = ""
        if mode == "Történeti visszajátszás":
            as_of_text = st.text_input("Korabeli vizsgálati idő (ISO 8601, időzónával)")
        comparisons = []
        for source in selected:
            st.subheader(source)
            book = st.text_input("Konkrét fogadóiroda / azonosítható feed",key=f"fd_book_{source}")
            ref = st.text_input("Forráshivatkozás",key=f"fd_ref_{source}")
            b_at = st.text_input("Korábbi jegyzés ideje (ISO)",key=f"fd_b_at_{source}")
            a_at = st.text_input("Friss jegyzés ideje (ISO)",key=f"fd_a_at_{source}")
            old_o = st.text_input("Korábbi Over 2,5",key=f"fd_bo_{source}")
            old_u = st.text_input("Korábbi Under 2,5",key=f"fd_bu_{source}")
            new_o = st.text_input("Friss Over 2,5",key=f"fd_ao_{source}")
            new_u = st.text_input("Friss Under 2,5",key=f"fd_au_{source}")
            checked = st.checkbox("Ugyanaz a mérkőzés, kezdés, iroda/feed és rendes játékidős 2,5-ös piac; mindkét jegyzést ellenőriztem.",
                                  key=f"fd_checked_{source}")
            comparisons.append((source,book,ref,b_at,a_at,old_o,old_u,new_o,new_u,checked))
        submitted=st.form_submit_button("Jelzés vizsgálata",type="primary",use_container_width=True)
    if submitted:
        try:
            now=datetime.now(timezone.utc)
            as_of=utc(as_of_text) if mode=="Történeti visszajátszás" else now
            if as_of>now:
                raise ValueError("A vizsgálati idő nem lehet a jövőben.")
            alert=parse_alert(raw,observed,full_time_confirmed=attested,source_reference=reference)
            evidence=[]
            for source,book,ref,b_at,a_at,oo,ou,no,nu,checked in comparisons:
                if not checked:
                    raise ValueError(f"{source}: a kontrollforrás még nincs ellenőrizve.")
                odds=[float(s.replace(",",".")) for s in (oo,ou,no,nu)]
                evidence.append(Comparison(source,ref,book,alert.fixture,utc(b_at),utc(a_at),
                                           Quote(2.5,*odds[:2]),Quote(2.5,*odds[2:]),checked))
            known = any(x.fingerprint==alert.fingerprint for x in history)
            if review_existing and (not known or not evidence):
                raise ValueError("Felülvizsgálathoz meglévő jelzés és kézi kontrolladat szükséges.")
            r=evaluate(alert,as_of=as_of,history=history,comparisons=evidence,review_existing=review_existing)
            r["mode"]=mode
            r["evaluated_at"]=as_of.isoformat()
            r["source_reference"]=alert.source_reference
            r["full_time_confirmed"]=alert.full_time_confirmed
            r["manual_comparisons"]=[asdict(x) for x in evidence]
            st.session_state["fd_last"]=r
            if r["status"]!="DUPLICATE" and alert.observed<=as_of<alert.kickoff:
                if len(reports)>=200:
                    st.warning("Munkamenetenként 200 naplóbejegyzés a korlát. Exportáld a naplót; új minta nem lett eltárolva.")
                else:
                    if not known:
                        history.append(alert)
                    reports.append(r)
        except (ValueError,TypeError,OverflowError) as exc:
            st.session_state.pop("fd_last",None)
            st.error(f"Nem értékelhető: {exc}")
    r=st.session_state.get("fd_last")
    if r and r["mode"]==mode:
        st.divider()
        st.subheader("Eredmény")
        st.write(f"{r['fixture'][0]} – {r['fixture'][1]}")
        st.caption("Vizsgálati idő: "+r["evaluated_at"]+" · "+r["mode"])
        st.write(LABELS[r["status"]])
        st.write(f"Gólvonal: {r['before']['line']:g} → {r['after']['line']:g}")
        if r["movement"]:
            m=r["movement"]
            st.write(f"Over 2,5 odds: {r['before']['over']:.2f} → {r['after']['over']:.2f}")
            st.write(f"Under 2,5 odds: {r['before']['under']:.2f} → {r['after']['under']:.2f}")
            st.metric("Árrésmentes Over piaci változás",
                      f"{m['p_over_after']:.1%}",f"{m['p_over_delta']*100:+.1f} százalékpont")
        else:
            st.caption("Eltérő vagy nem 2,5-ös vonal: nincs számított 2,5-ös elmozdulás.")
        for flag in r["flags"]:
            st.warning(FLAGS[flag])
        if r["confirmed_sources"]:
            st.write("Egyező kézi források: "+", ".join(r["confirmed_sources"]))
            st.caption("Az aggregátorok közös upstream feedet használhatnak; a függetlenség nem igazolt.")
        for error in r["comparison_errors"]:
            st.warning(error["source"]+": "+error["reason"])
    st.divider()
    st.caption(f"Munkamenetben tárolt egyedi minták: {len(history)} · naplóbejegyzések: {len(reports)}. Nincs adatbázis vagy automatikus mentés.")
    if reports:
        st.download_button("Kutatási napló letöltése (JSON)",
                           json.dumps(reports,ensure_ascii=False,indent=2,default=str),
                           file_name="fake-drop-naplo.json",mime="application/json")
    st.caption("A küszöbök kísérletiek, nem igazolt előrejelzési szabályok. "
               "Éles figyelés, Telegram-bot, hitelesített adatforrás és visszateszt még nincs.")

def run():
    st.set_page_config(page_title="Fake Drop – GOAL RADAR",page_icon="🔎",layout="centered")
    review_panel()
