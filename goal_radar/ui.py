"""Separate mobile-first UI. No automatic requests, workers, or API credits."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import uuid

import streamlit as st

from forecast_journal import canonical, digest
from odds_radar.core import Store
from .adapters import journal_snapshot, radar_quotes
from .core import FEATURES, STAGES, fixture, snapshot, windows
from .evaluation import prospective_report, walk_forward
from .model import load_history
from .storage import SnapshotStore

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / 'tests' / 'fixtures' / 'goal_radar'


def json_file(upload):
    if upload.size > 2 * 1024 * 1024:
        raise ValueError('A JSON legfeljebb 2 MB lehet')
    return json.loads(upload.getvalue())


@st.cache_resource
def local_store(token):
    # Separate from every existing Radar/journal database; demo never migrates it.
    return SnapshotStore(Store(ROOT/'data'/'goal_radar_demo'/f'{token}.sqlite3'))


@st.cache_resource
def private_store(fingerprint, _url, _legacy):
    from odds_radar.cloud import CloudStore
    return SnapshotStore(CloudStore(_url, _legacy))


def mobile_layout():
    st.html("""
    <style>
    .gr-table {width:100%; table-layout:fixed; font-size:1rem}
    .gr-table th, .gr-table td {padding:6px 3px; text-align:right; overflow-wrap:anywhere}
    .gr-table th:first-child, .gr-table td:first-child {text-align:left; width:33%}
    .gr-table tr {border-bottom:1px solid #90909055}
    @media (max-width: 600px) {
      .stMainBlockContainer {padding:4rem 1rem 2rem}
      .stMain h1 {font-size:clamp(1.35rem,6.6vw,1.9rem)}
      .stMain h2, .stMain h3 {font-size:1.2rem}
      .stMain p, .stMain small, .stMain .gr-table td, .stMain .gr-table th {
        overflow-wrap:anywhere; font-size:1rem; line-height:1.45
      }
      .stMain [role=tablist] {gap:4px}
      .stMain [role=tab] {flex:1; min-height:46px}
      .stMain [role=tab] p {font-size:1rem}
      .stMain button, .stMain [role=radiogroup] label, .stMain .stCheckbox label,
      .stMain [data-baseweb=select] > div {min-height:44px}
      .stMain .stButton button, .stMain .stDownloadButton button {width:100%; white-space:normal}
      .stMain input {font-size:16px}
    }
    </style>
    """)


def compact_table(headers, rows):
    from html import escape
    def cells(tag, values):
        return ''.join(f'<{tag}>{escape(str(v))}</{tag}>' for v in values)
    body = ''.join(f"<tr>{cells('td', row)}</tr>" for row in rows)
    st.html(f"""<table class="gr-table"><thead><tr>{cells('th', headers)}</tr></thead>
                <tbody>{body}</tbody></table>""")


def daily_overview(store, saved, demo=False):
    from .collector import movements, overview
    from .core import BUD
    t = datetime.now(timezone.utc)
    info = overview(store.backend, t)
    month = info['month']
    state = info['status']
    st.subheader('Napi áttekintés')
    st.caption(f"{info['day']} · Budapest")
    if demo or not state:
        st.write('Automatikus gyűjtés kikapcsolva.' if demo else 'Nincs gyűjtőállapot.')
    else:
        last = datetime.fromisoformat(state['at'])
        st.write('Friss állapot' if t-last < timedelta(minutes=5) else 'Elavult állapot')
        st.caption(f"Utolsó ciklus · {last.astimezone(BUD):%Y-%m-%d %H:%M}")
        if state['error']:
            st.warning(f"Gyűjtési hiba · {state['error']}")
    st.write(f"Napi kreditfoglalás · {info['used']} / 36")
    if month['fresh']:
        st.write(f"Havi keret · {month['limit']} kredit · felhasználható {month['left']}")
    else:
        st.caption('Nincs friss, igazolt havi keret. Fizetős lekérés tiltva.')
    st.caption(f"Havi helyi fogyasztás foglalásokkal · {month['local']}")
    statuses = {'registered':'Regisztrált','alias':'Duplikált','late':'Elkésett',
                'changed':'Módosult','insufficient_history':'Kevés adat'}
    if info['catalogue']:
        compact_table(['Kezdés','Meccs','Állapot'], [
            (datetime.fromisoformat(v['fixture']['kickoff']).astimezone(BUD).strftime('%H:%M'),
             f"{v['fixture']['home']} – {v['fixture']['away']}",statuses.get(v['status'],v['status']))
            for v in sorted(info['catalogue'].values(), key=lambda x:x['fixture']['kickoff'])])
    else:
        st.caption('Ma még nincs automatikusan feltárt mérkőzés.')
    matches = {}
    for row in movements(saved):
        f = row['fixture']
        if datetime.fromisoformat(f['kickoff']).astimezone(BUD).date().isoformat()==info['day']:
            matches.setdefault((f['league'],f['id'],f['home'],f['away']),[]).append(row)
    for (league, event_id, home, away), series in matches.items():
        with st.expander(f'{league} · {home} – {away} · {event_id}'):
            def price(value, change):
                return f'{value:.2f}' + (f' ({change:+.2f})' if change is not None else '')
            st.caption('Zárójelben az előző, azonos irodájú megfigyeléshez képesti változás.')
            st.caption('Az időbélyeg szintje az iroda neve alatt látható. Az irodai idő több piacra vonatkozhat.')
            scopes = {'market':'piaci', 'bookmaker':'irodai'}
            compact_table(['Iroda','Fázis','Over','Under'], [
                (f"{q['book']} ({scopes.get(q['source_scope'], 'ismeretlen')})",q['stage'],price(q['over'],q['delta_over']),price(q['under'],q['delta_under']))
                for q in series])


def calibration_chart(bins):
    import altair as alt
    import pandas as pd
    points = pd.DataFrame([{'Sáv':f"{v['lower']:.0%}–{v['upper']:.0%}",
                            'Forrás':label, 'Arány':v[key]}
                           for v in bins for label,key in [('Becsült','predicted'),('Tény','observed')]])
    return alt.Chart(points).mark_bar().encode(
        x=alt.X('Sáv:N',sort=None,axis=alt.Axis(title=None,labelAngle=-90)),
        xOffset='Forrás:N',
        y=alt.Y('Arány:Q',scale=alt.Scale(domain=[0,1],nice=False),
                axis=alt.Axis(format='.0%',values=[0,.25,.5,.75,1],title=None)),
        color=alt.Color('Forrás:N',legend=alt.Legend(orient='bottom',title=None)),
        tooltip=['Sáv:N','Forrás:N',alt.Tooltip('Arány:Q',format='.1%')]
    ).properties(height=260).configure_axis(labelFontSize=14).configure_legend(labelFontSize=15)


def report_ui(report):
    st.metric('Kiértékelt mérkőzések', report['evaluated'])
    st.caption(f"Modell-lefedettség: {report['model_coverage']:.1%} · Összesen: {report['eligible']}")
    if report['skipped']:
        reasons={'insufficient_history':'Kevés előzmény','unverified_result':'Nem igazolt eredmény',
                 'missed_T-15':'Kimaradt T-15','pending_result':'Függő eredmény','pending_T-15':'T-15 még hátravan'}
        for key,count in report['skipped'].items():
            if count:
                st.caption(f'{reasons.get(key,key)} · {count} mérkőzés')
    if report.get('league_coverage'):
        compact_table(['Liga','Összes','Értékelt'], [(k,v['eligible'],v['evaluated'])
                      for k,v in report['league_coverage'].items()])
    labels={'statistical':'Modell','league_baseline':'Ligaátlag','market':'Piac','external_ai':'Külső AI'}
    if not report['evaluated']:
        return
    for scope,group in [('Összes liga',report['overall']), *report['by_league'].items()]:
        st.subheader(scope)
        compact_table(['Forrás','N','Brier','Arány'], [
            (label, group[k]['n'], f"{group[k]['brier']:.3f}" if group[k]['n'] else '–',
             f"{group[k]['coverage']:.0%}") for k,label in labels.items()])
        pair=group['market_paired']
        if pair['market']['n']:
            st.caption(f"Azonos piaci mintán N={pair['market']['n']} · Modell Brier {pair['model']['brier']:.3f} · Piac {pair['market']['brier']:.3f}")
        with st.expander(f'Log loss és ECE · {scope}'):
            compact_table(['Forrás','Log loss','ECE'], [
                (label,f"{group[k]['log_loss']:.4f}",f"{group[k]['ece']:.4f}")
                for k,label in labels.items() if group[k]['n']])
    st.subheader('Over 2,5 · kalibráció')
    st.caption('A modell becslése és a tényleges arány a nem üres valószínűségi sávokban.')
    st.altair_chart(calibration_chart(report['overall']['statistical']['calibration']),
                    use_container_width=True, theme=None)
    with st.expander('Kalibrációs táblázatok'):
        for k,label in labels.items():
            values=report['overall'][k]['calibration']
            if values:
                st.write(label)
                compact_table(['Sáv','N','Becsült','Tény'], [
                    (f"{v['lower']:.0%}–{v['upper']:.0%}",v['n'],f"{v['predicted']:.1%}",f"{v['observed']:.1%}")
                    for v in values])
    st.warning('Nincs igazolt modell-súly, küszöb vagy profit. Az offline minták nem számítanak prospektív teljesítésnek.')


def trial_panel(db):
    from .trial import read, status, KEY
    st.subheader('24 órás kutatás')
    state = read(db)
    if not state:
        st.caption('PostgreSQL elérhető · nincs előkészített próba')
        return
    info = status(db,state,datetime.now(timezone.utc))
    counts = json.loads(db.setting(KEY+':counts','{}'))
    st.caption('PostgreSQL elérhető · ' + ('Szintetikus' if state['synthetic'] else 'Valódi minta'))
    labels = dict(starting='Indulásra vár', running='Működik', stale='Elmaradt jelzés',
                  expired='Lejárt', stopped='Leállítva')
    due = db.setting(KEY + ':next')
    if due and info['phase'] == 'stale' and datetime.now(timezone.utc) < datetime.fromisoformat(due):
        labels['stale'] = 'Tervezett szünet ' + due + ' időpontig'
    st.metric('Gyűjtő',labels[info['phase']])
    if state['synthetic'] and not info['stopped'] and info['seconds']:
        from .emergency import control
        control(db, state)
    latest = max((item['payload']['captured_at'] for item in SnapshotStore(db).snapshots()
                  if item['payload'].get('trial_id') == state['id']), default='—')
    st.write('Utolsó sikeres pillanatkép', latest)
    st.write('Utolsó jelzés',info['heartbeat'] or '—')
    st.write('Hátralévő idő',str(timedelta(seconds=int(info['seconds']))))
    st.write('Vészleállítás', 'aktív' if info['stopped'] else 'inaktív')
    st.write(f"Igazolt {info['confirmed']} · bizonytalan {info['uncertain']} · maradt {info['left']}/36")
    st.write(f"Most felhasználható {info['available']} · napi terhelés {info['daily']}/36")
    st.write(f"Mérkőzés {counts.get('detected',0)} · kész {counts.get('captured',0)} · kimaradt {counts.get('missed',0)}")
    st.write(f"Csak statisztika {counts.get('statistics_only',0)} · megszakadt {counts.get('interrupted',0)}")
    st.write(f"Időszakon kívül {counts.get('outside',0)} · eredményre vár {counts.get('pending_result',0)}")
    if state['synthetic']:
        observed = json.loads(db.setting(KEY + ':fixtures', '{}'))
        skipped = [item for item in observed.values() if item['status'] != 'registered']
        if skipped:
            st.warning(f'Nem regisztrált vagy módosult mérkőzések száma {len(skipped)}')
            with st.expander('Észlelési kivételek'):
                for item in skipped:
                    st.write(item['fixture']['league'], item['fixture']['id'], item['status'])
    ratio = counts.get('coverage')
    st.write('Lefedettség', '—' if ratio is None else f'{ratio:.1%}')
    if info['overrun']:
        st.error('A szolgáltató a foglalásnál többet számolt fel.')
    st.write('Utolsó hiba',info['errors'][-1]['code'] if info['errors'] else '—')
    data = db.setting(KEY+':report')
    if data:
        st.download_button('Technikai zárójelentés',data,'goal-radar-24h.json','application/json')
    st.button('Állapot frissítése')


def run(*, preview=False):
    st.set_page_config(page_title='GOAL RADAR 3.0',page_icon='⚽',layout='centered')
    mobile_layout()
    st.title('⚽ GOAL RADAR 3.0')
    st.caption('Kizárólag tét nélküli Over/Under 2.5 kutatás · 0 éles API-hívás')
    mode='Offline demó' if preview else st.radio('Adatmód',['Offline demó','Offline fájlimport','Meglévő privát tároló'])
    demo=mode=='Offline demó'
    data=json.loads((DEMO/'synthetic.json').read_text())
    raw=(DEMO/'synthetic_history.csv').read_bytes() if demo else None
    fx=data['fixture'] if demo else None
    store=None
    if demo:
        st.warning('SZINTETIKUS DEMÓ. Ezek nem valódi mérkőzések vagy empirikus kutatási eredmények.')
        token=st.session_state.setdefault('gr_demo_id',uuid.uuid4().hex)
        store=local_store(token)
    else:
        if mode=='Meglévő privát tároló':
            from odds_radar_ui import authorized, secret
            if not authorized():return
            url=secret('ODDS_RADAR_DATABASE_URL').strip()
            if not url:
                st.error('A meglévő PostgreSQL-kapcsolat nincs beállítva. Nem kérünk új API-kulcsot.')
                return
            if st.checkbox('Megnyitom a privát tárolót és engedélyezem az új kutatási táblák létrehozását'):
                try:
                    store=private_store(hashlib.sha256(url.encode()).hexdigest(),url,
                                        secret('ODDS_RADAR_DB_PATH') or 'data/odds_radar.sqlite3')
                    trial_panel(store.backend)
                except Exception:
                    st.error('A privát tároló nem érhető el. Titkos kapcsolatadatot nem jelenítünk meg.')
                    return
        raw_file=st.file_uploader('Korábbi eredmények CSV',type=['csv'])
        fx_file=st.file_uploader('Mérkőzésazonosság JSON',type=['json'])
        if fx_file:
            raw=raw_file.getvalue() if raw_file else None
            try:fx=fixture(json_file(fx_file))
            except (ValueError,KeyError,TypeError):
                st.error('Érvénytelen mérkőzés-JSON. A mezőket lásd a dokumentációban.')
                return
    tabs=st.tabs(['Pillanatkép','Visszateszt','Tesztnapló' if demo else 'Napló'])
    with tabs[0]:
        include_t5=st.checkbox('Opcionális T-5 fázis') if fx else False
        if fx and mode=='Meglévő privát tároló':
            if store and st.button('Előregisztráció az első fázis előtt'):
                try:
                    store.register(fx, include_t5=include_t5)
                    st.success('Mérkőzés előregisztrálva.')
                except ValueError as exc:
                    st.error(str(exc))
        if fx is None or raw is None:
            st.info('Válassz offline demót, vagy töltsd fel a mérkőzést és a CSV-t.')
        else:
            stage=st.selectbox('Pillanatkép fázisa',list(STAGES if include_t5 else STAGES[:-1]),
                               format_func=lambda v: 'Reggel' if v=='morning' else v)
            if mode=='Meglévő privát tároló':
                captured=datetime.now(timezone.utc)
                kind='prospective'
            else:
                captured=windows(fx['kickoff'],include_t5)[stage][0]+timedelta(seconds=30)
                kind='offline_fixture' if demo else 'historical_replay'
            st.write(f"{fx['home']} – {fx['away']} · {fx['league']} · {fx['season']}")
            st.caption(f"Rögzítési idő: {captured.isoformat()} · Kezdés: {fx['kickoff']}")
            st.caption('Reggel: Budapest 08:00–08:15; T-60 és T-15: az adott perc után 5 perc; T-5: kezdésig. Kimaradt fázist nem pótolunk visszamenőleg. Nincs automatikus háttérütemező.')
            source_ref='synthetic_offline_fixture' if preview else st.text_input('Eredményadatok forrása / hivatkozása',value='synthetic_offline_fixture' if demo else '')
            attested=preview or st.checkbox('Ellenőriztem, hogy a feltöltött adatok a rögzítési időben elérhetők voltak.',value=demo)
            market=None
            if not preview and st.checkbox('Kézzel rögzített piaci O/U 2.5 oddsok'):
                over=st.number_input('Over 2.5 odds',min_value=1.01,value=1.90)
                under=st.number_input('Under 2.5 odds',min_value=1.01,value=1.90)
                book=st.text_input('Fogadóiroda',value='DEMO' if demo else '')
                observed=st.text_input('Odds megfigyelése (ISO 8601, időzónával)')
                available=st.text_input('Odds forrásideje (ISO 8601, időzónával)')
                market={'fixture_id':fx['id'],'kickoff':fx['kickoff'],'book':book,
                        'line':2.5,'period':'regulation','over_odds':over,'under_odds':under,
                        'source':'manual_operator_input','reference':book,
                        'verified':attested,'observed_at':observed,'available_at':available}
            if store and mode=='Meglévő privát tároló' and st.checkbox('Meglévő Odds Radar-archívum olvasása – új API-hívás nélkül'):
                quotes=radar_quotes(store.backend,fx,captured)
                if quotes:
                    chosen=st.selectbox('A fázis frissességi feltételének megfelelő iroda',list(range(len(quotes))),format_func=lambda i:quotes[i]['book'])
                    market=quotes[chosen]
                else:st.info('Nincs teljes, időben elérhető, egyező Over/Under pár. Nem keverünk irodákat vagy időbélyegeket.')
            ai_file=None if preview else st.file_uploader('Külső AI-előrejelzés JSON (opcionális)',type=['json'])
            evidence_file=None if preview else st.file_uploader('Ellenőrzött kiegészítő adatok JSON (opcionális)',type=['json'])
            if not preview:
                st.caption('AI-előrejelzést nem generálunk és Szikrát nem szimuláljuk. xG/xGA, forma, kezdő, motiváció és taktika csak forrásolt kontextus; hiányuk hiány marad.')
            if st.button('Pillanatkép számítása és fagyasztása',type='primary'):
                try:
                    if not attested:raise ValueError('A forrás ellenőrzése szükséges')
                    body=snapshot(fx=fx,stage=stage,captured=captured,include_t5=include_t5,
                        history=load_history(raw,fx['league']),dataset_kind=kind,
                        history_source={'source':'uploaded_csv','reference':source_ref,'verified':True,
                                        'available_at':captured.isoformat(),'observed_at':captured.isoformat()},
                        market=market,external_ai=json_file(ai_file) if ai_file else None,
                        evidence=json_file(evidence_file) if evidence_file else [])
                    if store:
                        result=store.save(body)
                        st.success('Már létező pillanatkép.' if result['status']=='duplicate' else 'Pillanatkép mentve.')
                    else:st.info('Csak offline export. Nem történt tartós felhőmentés.')
                    st.session_state['gr_last_snapshot']=body
                except (ValueError,KeyError,TypeError,OverflowError) as exc:
                    st.error(f'Nem rögzíthető: {exc}')
                except Exception:
                    st.error('Tárolási hiba: a mentés nem igazolt.')
            body=st.session_state.get('gr_last_snapshot')
            if body and body['fixture']==fx and body['stage']==stage and body['dataset_kind']==kind:
                st.caption(f"Megjelenített fagyasztott minta: {body['stage']} · {body['captured_at']} · {body['dataset_kind']}")
                m=body['statistical']
                st.metric('Várható összgól',f"{m['expected_total']:.6f}")
                st.caption(f"gh={m['gh']:.9f} · gv={m['gv']:.9f}")
                for label,key in [('Over 2.5','over25'),('Under 2.5','under25'),('Pontosan 2 gól','exactly2')]:
                    st.metric(label,f'{m[key]:.2%}')
                if min(m['counts'][1:])<10:st.warning('Kevés csapatadat; a tízmeccses jelzés nem igazolt megbízhatósági küszöb.')
                if preview:
                    st.caption('A demóban nincs piaci odds, külső AI vagy kiegészítő adat.')
                else:
                    for name,label in [('market','Piac'),('external_ai','Külső AI')]:
                        st.write(label,body[name] or 'Nincs adat')
                    st.write('Kiegészítő adatok',body['features'])
                st.download_button('Időbélyegzett pillanatkép JSON',canonical(body),file_name='goal-radar-snapshot.json', mime='application/json')
        if not preview:
            with st.expander('Meglévő előrejelzési napló ellenőrzött importja'):
                jf=st.file_uploader('forecast-journal-export-v1 JSON',type=['json'])
                eh=st.text_input('Naplóbejegyzés entry_hash')
                if st.button('Napló pillanatképének ellenőrzése') and jf and fx and raw:
                    try:
                        body=journal_snapshot(json_file(jf),eh,stage=stage,captured=captured,
                                              dataset_kind='historical_replay',include_t5=include_t5)
                        st.download_button('Ellenőrzött naplóimport exportja',canonical(body),file_name='journal-goal-radar.json')
                        st.success('A régi hash-lánc ellenőrizve. Nem módosult és nem került át a prospektív mintába.')
                    except Exception:st.error('A napló nem igazolható, a modell eltér vagy az időablak hibás.')
    with tabs[1]:
        records_file=None if preview else st.file_uploader('Walk-forward rekordok JSON (records lista)',type=['json'])
        if demo and not records_file:
            st.caption('400 szintetikus mérkőzés · 2 liga · T-60')
        if st.button('Visszateszt futtatása'):
            try:
                if records_file:records=json_file(records_file)['records']
                elif demo:records=data['records']
                else:raise ValueError('A visszateszthez rekordfájl szükséges')
                with st.spinner('Időrendi visszateszt…'):
                    report=walk_forward(records)
                report_ui(report)
                st.download_button('Visszateszt JSON',canonical(report),file_name='goal-radar-backtest.json', mime='application/json')
            except Exception:st.error('A visszateszt rekordjai hibásak vagy a futtatás nem sikerült.')
    with tabs[2]:
        if demo:
            saved=store.snapshots()
            daily_overview(store, saved, demo=True)
            st.subheader('Mentett demóminták')
            st.caption('Csak ebben a munkamenetben láthatók. A demó nem számít prospektív mintának.')
            if saved:
                compact_table(['Meccs','Fázis','Over','Under'], [
                    (f"{v['fixture']['home']} – {v['fixture']['away']}",
                     "Reggel" if v["stage"]=="morning" else v["stage"],
                     f"{v['statistical']['over25']:.1%}",f"{v['statistical']['under25']:.1%}")
                    for v in (e['payload'] for e in saved)])
            else:
                st.info('Még nincs minta. A Pillanatkép fülön menthetsz egyet.')
            st.download_button('Tesztnapló letöltése', canonical({'snapshots':saved,'results':store.results(),
                'registrations':[], 'report':prospective_report(saved, [])}), file_name='goal-radar-journal.json', mime='application/json')
            return
        st.info('Előre rögzített protokoll: T-15, egy mérkőzés egy megfigyelés. Első áttekintés 300, cél 500 valódi lezárt mérkőzés. Az offline demó nem számít bele.')
        if store:
            try:
                saved=store.snapshots()
                daily_overview(store, saved)
                st.subheader('Prospektív tesztnapló')
                registry=store.registrations()
                report=prospective_report(saved,store.results(),registry)
                report_ui(report)
                if registry:
                    compact_table(['Fázis','Mentett','Kimaradt','Arány'],[
                        (stage,r['captured'],r['missed'],f"{r['coverage']:.0%}")
                        for stage,r in report['phase_coverage'].items()])
                    with st.expander('Fázisok és kimaradási okok'):
                        compact_table(['Meccs','Fázis','Állapot','Ok'],[
                            (r['fixture']['id'],r['stage'],r['status'],r['reason'] or '–')
                            for r in report['phases']])
                    missed = [p for p in report['phases'] if p['status']=='missed' and not p['reason_at']]
                    if missed and not demo:
                        index=st.selectbox('Kimaradt fázis', range(len(missed)),
                            format_func=lambda i: f"{missed[i]['fixture']['id']} · {missed[i]['stage']}")
                        reason=st.text_input('Kimaradás vagy kizárás oka')
                        if st.button('Indok végleges mentése'):
                            phase=missed[index]
                            store.explain_miss(phase['fixture'], phase['stage'], reason)
                            st.rerun()
                st.download_button('Hash-láncos napló exportja',canonical({'registrations':registry,'report':report,'snapshots':saved,'results':store.results()}),file_name='goal-radar-journal.json', mime='application/json')
                with st.expander('Végleges eredmény kézi rögzítése'):
                    options={e['entry_hash']:e['payload']['fixture'] for e in saved}
                    if options:
                        selected=st.selectbox('Mentett pillanatkép',list(options))
                        hg=st.number_input('Hazai gól',min_value=0,value=0,step=1)
                        ag=st.number_input('Vendéggól',min_value=0,value=0,step=1)
                        final=st.text_input('Végleges eredmény elérhetősége (UTC ISO időbélyeg)')
                        ref=st.text_input('Végeredmény forráshivatkozása')
                        if st.button('Végleges eredmény rögzítése'):
                            try:
                                store.settle(options[selected],home_goals=hg,away_goals=ag,
                                             final_at=final,source='manual_verified_final_result',reference=ref)
                                st.success('Eredmény rögzítve. A panel újrafuttatáskor frissül.')
                            except Exception:st.error('Nem menthető: hibás időpont, duplikáció, kezdésváltozás vagy tárolási hiba.')
            except Exception:st.error('A tárolt hash-lánc vagy az eredmények nem ellenőrizhetők.')
        else:st.caption('A privát naplóhoz a meglévő Radar-hozzáférés és PostgreSQL-kapcsolat használható. Új API-kulcs nem szükséges.')
