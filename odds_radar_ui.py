"""Private, quota-bounded Streamlit pilot for the standalone Odds Radar collector."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import hashlib
import hmac
import os
from pathlib import Path
import threading
import time

import streamlit as st
from odds_radar.core import API, BOOKMAKERS, BUD, Store, ProviderError, now, parse_time
from odds_radar.watch import WatchManager

PILOT_DAILY_LIMIT = 36
DEFAULT_DB = Path("data") / "odds_radar.sqlite3"

def secret(name):
    value = os.getenv(name)
    if value:
        return value
    try:
        return str(st.secrets.get(name, ""))
    except Exception:
        return ""

@st.cache_resource
def login_limiter():
    return {"lock":threading.Lock(),"failures":[]}

def check_passcode():
    configured = secret("ODDS_RADAR_PASSCODE")
    entered = st.session_state.pop("radar_passcode_input","")
    state = login_limiter()
    with state["lock"]:
        t=time.monotonic()
        state["failures"]=[when for when in state["failures"] if t-when<600]
        if len(state["failures"])>=5:
            st.session_state["radar_login_message"]="Túl sok próbálkozás. Várj 10 percet."
            return
        if len(configured)>=12 and hmac.compare_digest(entered.encode(),configured.encode()):
            st.session_state["radar_auth"]=hashlib.sha256(configured.encode()).hexdigest()
            st.session_state.pop("radar_login_message",None)
        else:
            state["failures"].append(t)
            st.session_state["radar_login_message"]="Hibás hozzáférési kód."

def authorized():
    configured=secret("ODDS_RADAR_PASSCODE")
    if len(configured)<12:
        st.info("A Radar védett. Az alkalmazás tulajdonosa a Streamlit Secrets-ben állítsa be a külön, legalább 12 karakteres ODDS_RADAR_PASSCODE értéket. Az API-kulcsot nem itt kell megadni.")
        return False
    expected=hashlib.sha256(configured.encode()).hexdigest()
    if not hmac.compare_digest(st.session_state.get("radar_auth",""),expected):
        with st.form("radar_access"):
            st.text_input("Radar hozzáférési kód",type="password",key="radar_passcode_input")
            st.form_submit_button("Belépés",on_click=check_passcode)
        if st.session_state.get("radar_login_message"):
            st.warning(st.session_state["radar_login_message"])
        return False
    if st.button("Kijelentkezés",key="radar_logout"):
        st.session_state.pop("radar_auth",None)
        st.rerun()
    return True

@st.cache_resource
def server_watch(db_path, fingerprint, _url):
    if _url:
        from odds_radar.cloud import CloudStore
        return WatchManager(CloudStore(_url, db_path))
    return WatchManager(Store(db_path))

def league_discovery(api):
    leagues=api.league_list()
    errors=[]
    count=0
    progress=st.progress(0,text="A napi futballkínálat felderítése…")
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures={pool.submit(api.discover,league,now()):league for league in leagues}
        for i,future in enumerate(as_completed(futures)):
            try:
                count+=future.result()
            except (ProviderError,ValueError,TypeError):
                errors.append(futures[future])
            progress.progress((i+1)/max(1,len(leagues)),
                              text=f"Ligák: {i+1}/{len(leagues)}")
    progress.empty()
    api.store.meta("league_count",len(leagues))
    api.store.meta("discovery_error_count",len(errors))
    return count,errors

def local_time(value):
    t=parse_time(value)
    return t.astimezone(BUD).strftime("%H:%M:%S") if t else "Nem ismert"

def run():
    st.title("⏱️ Odds Radar")
    st.caption("Utolsó 60 perc · 1,5–4,5 gól alatt/felett · BTTS · csak adatgyűjtés")
    if not authorized():
        return
    url=secret("ODDS_RADAR_DATABASE_URL").strip()
    if not url and secret("ODDS_RADAR_LOCAL") != "1":
        st.error("Hiányzik az ODDS_RADAR_DATABASE_URL. A védelem érdekében a figyelés nem indul üres helyi adatbázissal.")
        return
    db_path=secret("ODDS_RADAR_DB_PATH") or str(DEFAULT_DB)
    try:
        worker=server_watch(db_path, hashlib.sha256(url.encode()).hexdigest(), url)
        store=worker.store
        persisted=worker.state.get()
    except Exception:
        st.error("A Radar tárolója nem érhető el vagy az import sikertelen. Ellenőrizd a beállításokat és a mentést.")
        return
    if url:
        st.caption("Privát PostgreSQL · A mentett állapot betöltve.")
    else:
        st.warning("Helyi SQLite mód. Újratelepítéskor az adatok elveszhetnek.")
    st.caption("Leállt vagy alvó szerveren nincs gyűjtés. Belépéskor az aktív figyelés folytatódhat a kezdésig. A kimaradt minták nem pótolhatók.")
    today=now().astimezone(BUD).date()
    if st.checkbox("Oddsarchívum megnyitása"):
        date=st.date_input("Kezdés napja (Budapest)", value=today)
        records=store.archive(date.isoformat())
        if records:
            st.dataframe(records, hide_index=True, use_container_width=True)
            st.caption("A kezdés és a rögzítés időbélyege UTC-ben szerepel.")
        else:
            st.info("Erre a napra nincs mentett odds.")
    key=secret("ODDS_API_KEY")
    if not key:
        st.warning("Az ODDS_API_KEY hiányzik. Csak az archívum érhető el.")
        return
    api=API(key,store,BOOKMAKERS,PILOT_DAILY_LIMIT)
    worker.configure(api)
    st.success("API-kulcs be van állítva. Érvényességét a lekérdezés ellenőrzi.")
    st.caption("A szerveroldali figyelés a telefon lezárásától és kijelentkezéstől független, amíg a Streamlit szerver fut. A szolgáltató alvása/újraindítása megszakíthatja; 24/7 működés nem garantált.")
    if st.button("Mai mérkőzések betöltése",type="primary",key="radar_discover"):
        try:
            count,errors=league_discovery(api)
            if errors:
                st.warning(f"{len(errors)} liga adatát nem sikerült elérni; a lista részleges.")
            st.success(f"Ligák lekérdezve. {count} esemény érkezett a szolgáltatótól (következő nap első órája is).")
        except ProviderError as exc:
            st.error(str(exc))
    day=today.isoformat()
    if persisted and persisted["enabled"] and parse_time(persisted["kickoff"]) > now():
        day=parse_time(persisted["kickoff"]).astimezone(BUD).date().isoformat()
    data=store.dashboard(day)
    upcoming=[e for e in data["events"] if parse_time(e["kickoff"])>now()]
    st.metric(f"Hátralévő meccsek · {day}",len(upcoming))
    persisted=worker.state.get()
    available=[e for e in data["events"] if parse_time(e["kickoff"])>now() or e["series"] or
               (persisted and persisted["event_id"]==e["id"])]
    if not available:
        if persisted:
            st.caption("Utolsó figyelés: "+persisted["status"])
        st.info("A napi lista betöltésével indulhat a próba.")
        return
    league_names=sorted({e["league"] for e in available})
    league=st.selectbox("Bajnokság",["Összes"]+league_names,key="radar_league")
    matches=[e for e in available if league=="Összes" or e["league"]==league]
    labels={e["id"]:f"{local_time(e['kickoff'])[:5]} · {e['home']} – {e['away']} · {e['league']}"
            + (" · rögzített előzmények" if parse_time(e["kickoff"])<=now() else "") for e in matches}
    ids=list(labels)
    preferred=persisted["event_id"] if persisted and persisted["event_id"] in ids else ids[0]
    chosen=st.selectbox("Mérkőzés",ids,index=ids.index(preferred),format_func=labels.get,key="radar_match")
    selected=next(e for e in matches if e["id"]==chosen)
    from league_data import LEAGUES, SPORT_TO_LEAGUE
    goal_league = SPORT_TO_LEAGUE.get(selected["sport"])
    if goal_league and parse_time(selected["kickoff"]) > now():
        with st.expander(f"Gólpiaci előrejelzés mentése ({LEAGUES[goal_league].label})"):
            from forecast_journal_ui import capture_event
            capture_event({"id": selected["id"], "home_team": selected["home"],
                           "away_team": selected["away"], "commence_time": selected["kickoff"],
                           "sport_key": selected["sport"]})
    intervals=[5,10,15]
    default_interval=(persisted["interval"]//60 if persisted and persisted["event_id"]==chosen else 15)
    interval_minutes=st.selectbox("Figyelési időköz",intervals,index=intervals.index(default_interval),
                                   format_func=lambda m:f"{m} perc",key="radar_interval")
    st.caption(f"Egy teljes lekérdezés legfeljebb 3 kredit; a próba napi saját plafonja {PILOT_DAILY_LIMIT}. Ha a keret elfogy, automatikusan leáll.")
    @st.fragment(run_every=15)
    def live_panel():
        job=worker.state.get()
        if job:
            tracked=worker.state.event(job["event_id"])
            name=(tracked["home"]+" – "+tracked["away"]) if tracked else job["event_id"]
            if job["enabled"]:
                st.success(f"Szerveroldali figyelés: {name} · {job['interval']//60} perc")
                st.caption(f"{job['status']} · Munkafolyamat utolsó jelzése: {local_time(job['heartbeat'])}")
                if (now()-parse_time(job["heartbeat"])).total_seconds()>60:
                    st.warning("A háttérfolyamat jelzése régi; a szerver szünetelhetett.")
                if job["last_capture"]:
                    st.caption(f"Utolsó adatgyűjtés: {local_time(job['last_capture'])}")
                if st.button("Figyelés leállítása",key="radar_stop_watch"):
                    worker.stop(job["token"])
                    st.rerun()
            else:
                st.info(f"Utolsó figyelés: {name} · {job['status']}")
        active=bool(job and job["enabled"])
        minutes=(parse_time(selected["kickoff"])-now()).total_seconds()/60
        if not active and st.button("Szerveroldali figyelés indítása",type="primary",key="radar_start_watch",disabled=minutes<=0):
            try:
                worker.start(chosen,interval_minutes*60)
                st.rerun()
            except ValueError as exc:
                st.warning(str(exc))
        if active and job["event_id"]!=chosen:
            st.caption("Másik meccs figyelése fut. Új indításhoz először állítsd le.")
        day_now=now().astimezone(BUD).date().isoformat()
        budget=store.monthly_budget(now())
        left=budget['left'] if budget['fresh'] else 'Ismeretlen'
        a,b=st.columns(2)
        a.metric("Hátra a kezdésig",f"{max(0,int(minutes))} perc")
        b.metric("API-kredit maradék",left)
        st.caption(f"Saját mai keret: {store.used(day_now)} / {PILOT_DAILY_LIMIT} kredit")
        click=st.button("Oddsok frissítése (max. 3 kredit)",key="radar_snapshot",disabled=active or not (0<minutes<=60))
        if active:
            st.caption("Aktív figyelés alatt a kézi frissítés szünetel.")
        elif not (0<minutes<=60):
            st.info("Még nincs az utolsó órában, vagy már elkezdődött. Nincs oddslekérés.")
        elif click:
            try:
                result,rows=api.pilot_snapshot(selected,interval_minutes*60)
                if result=="ok":
                    st.success(f"Rögzítve: {rows} odds. A hiányzó irodák/piacok nem lettek becsülve." if rows else "Az adatforrás nem adott vissza használható oddsot.")
                elif result=="quota_unknown":
                    st.warning("Ismeretlen egyenleg. A díjmentes ellenőrzés nem igazolta a keretet, oddslekérés nem történt.")
                elif result=="quota":
                    st.warning("A napi vagy szolgáltatói kreditkeret nem enged további lekérést.")
                elif result=="wait":
                    st.caption("A következő lekérés az időköz lejártával esedékes.")
                else:
                    st.warning("A mérkőzés adata megváltozott, vagy már elkezdődött; a válasz nem került mentésre.")
            except ProviderError as exc:
                st.error(str(exc))
        event=next((e for e in store.dashboard(day)["events"] if e["id"]==chosen),None)
        if not event or not event["series"]:
            st.info("Még nincs rögzített odds az adott mérkőzéshez.")
            return
        import pandas as pd
        market=st.selectbox("Piac",["Mind","Gól 1.5","Gól 2.5","Gól 3.5","Gól 4.5","BTTS"],key="radar_market")
        series=[s for s in event["series"] if (s["market"].startswith("Gól ") or s["market"] == "BTTS")
                and (market=="Mind" or s["market"].startswith(market))]
        if not series:
            st.info("A kiválasztott piacot nem adta vissza az adatforrás.")
            return
        rows=[{
            "Iroda":s["book_title"],"Piac":s["market"],"Kimenetel":s["outcome"],
            "Első":s["first"],"Utolsó":s["last"],
            "Változás":f"{s['change']:+.2f}%" if s["change"] is not None else "—",
            "Visszafordulás":"Igen" if s["reversal"] else "",
            "Rögzítve":local_time(s["captured"]),"Forrás ideje":local_time(s["source_time"]),
            "Időbélyeg szintje":{"market":"Piac","bookmaker":"Iroda"}.get(s["source_scope"],"Ismeretlen")
        } for s in series]
        st.dataframe(pd.DataFrame(rows),hide_index=True,use_container_width=True)
        choices={f"{s['book_title']} • {s['market']} • {s['outcome']}":s for s in series}
        selected_series=choices[st.selectbox("Oddsdiagram",list(choices),key="radar_chart")]
        history=pd.DataFrame(selected_series["history"],columns=["Rögzítés","Odds"])
        history["Rögzítés"]=pd.to_datetime(history["Rögzítés"],utc=True).dt.tz_convert(BUD)
        st.line_chart(history.set_index("Rögzítés"))
        st.caption("Az első megfigyelés nem feltétlenül nyitó odds; a fő és alternatív piac külön szerepel. Az oddsmozgás nem igazolja, hogy a gólpiaci kimenetel bekövetkezik.")
    live_panel()

if __name__=="__main__":
    st.set_page_config(page_title="Football Value AI • Odds Radar",page_icon="⏱️")
    run()
