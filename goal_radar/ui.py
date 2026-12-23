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


def report_ui(report):
    st.metric('Kiértékelt mérkőzések', report['evaluated'])
    st.caption(f"Modell-lefedettség: {report['model_coverage']:.1%} · Kimaradások: {report['skipped']}")
    if report.get('league_coverage'):st.write('Ligánkénti lefedettség',report['league_coverage'])
    labels={'statistical':'Statisztikai modell','league_baseline':'Liga-referencia',
            'market':'Árrésmentes piac','external_ai':'Importált külső AI'}
    for scope,group in [('Összes liga',report['overall']), *report['by_league'].items()]:
        st.subheader(scope)
        st.dataframe([{'Forrás':labels[k], 'N':v['n'], 'Brier':v['brier'],
                       'Log loss':v['log_loss'], 'ECE':v['ece'], 'Lefedettség':v['coverage']}
                      for k,v in group.items() if k in labels],hide_index=True,use_container_width=True)
        pair=group['market_paired']
        st.caption(f"Azonos piaci mintán: N={pair['market']['n']}; modell Brier={pair['model']['brier']}; piac Brier={pair['market']['brier']}")
    with st.expander('Kalibráció: 10 előre rögzített valószínűségi sáv'):
        for k in labels:
            st.write(labels[k])
            st.dataframe(report['overall'][k]['calibration'],hide_index=True,use_container_width=True)
    st.warning('Nincs igazolt modell-súly, küszöb vagy profit. A kis elemszámú kalibráció bizonytalan. Az offline minták nem számítanak prospektív teljesítésnek.')


def run():
    st.set_page_config(page_title='GOAL RADAR 3.0',page_icon='⚽',layout='centered')
    st.title('⚽ GOAL RADAR 3.0')
    st.caption('Kizárólag tét nélküli Over/Under 2.5 kutatás · 0 éles API-hívás')
    mode=st.radio('Adatmód',['Offline demó','Offline fájlimport','Meglévő privát tároló'])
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
    tabs=st.tabs(['Pillanatkép','Walk-forward teszt','Prospektív napló'])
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
            stage=st.selectbox('Pillanatkép fázisa',list(STAGES if include_t5 else STAGES[:-1]))
            if mode=='Meglévő privát tároló':
                captured=datetime.now(timezone.utc)
                kind='prospective'
            else:
                captured=windows(fx['kickoff'],include_t5)[stage][0]+timedelta(seconds=30)
                kind='offline_fixture' if demo else 'historical_replay'
            st.write(f"{fx['home']} – {fx['away']} · {fx['league']} · {fx['season']}")
            st.caption(f"Rögzítési idő: {captured.isoformat()} · Kezdés: {fx['kickoff']}")
            st.caption('Reggel: Budapest 08:00–08:15; T-60 és T-15: az adott perc után 5 perc; T-5: kezdésig. Kimaradt fázist nem pótolunk visszamenőleg. Nincs automatikus háttérütemező.')
            source_ref=st.text_input('Eredményadatok forrása / hivatkozása',value='synthetic_offline_fixture' if demo else '')
            attested=st.checkbox('Ellenőriztem, hogy a feltöltött adatok a rögzítési időben elérhetők voltak.',value=demo)
            market=None
            if st.checkbox('Kézzel rögzített piaci O/U 2.5 oddsok'):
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
            ai_file=st.file_uploader('Külső AI-előrejelzés JSON (opcionális)',type=['json'])
            evidence_file=st.file_uploader('Ellenőrzött kiegészítő adatok JSON (opcionális)',type=['json'])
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
                for name in ['market','external_ai']:
                    st.write(name,body[name] if body[name] else 'Nincs adat – nem helyettesítjük becsléssel.')
                st.write('Kiegészítő adatok',body['features'])
                st.download_button('Időbélyegzett pillanatkép JSON',canonical(body),file_name='goal-radar-snapshot.json')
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
        records_file=st.file_uploader('Walk-forward rekordok JSON (records lista)',type=['json'])
        if st.button('Offline walk-forward futtatása'):
            try:
                if records_file:records=json_file(records_file)['records']
                elif demo:records=data['records']
                else:raise ValueError('A visszateszthez rekordfájl szükséges')
                report=walk_forward(records)
                report_ui(report)
                st.download_button('Visszateszt JSON',canonical(report),file_name='goal-radar-backtest.json')
            except Exception:st.error('A visszateszt rekordjai hibásak vagy a futtatás nem sikerült.')
    with tabs[2]:
        st.info('Előre rögzített protokoll: T-15, egy mérkőzés egy megfigyelés. Első áttekintés 300, cél 500 valódi lezárt mérkőzés. Az offline demó nem számít bele.')
        if store:
            try:
                saved=store.snapshots()
                registry=store.registrations()
                report=prospective_report(saved,store.results(),registry)
                report_ui(report)
                if registry:
                    st.json(report['phase_coverage'])
                    st.dataframe(report['phases'])
                    missed = [p for p in report['phases'] if p['status']=='missed' and not p['reason_at']]
                    if missed and not demo:
                        index=st.selectbox('Kimaradt fázis', range(len(missed)),
                            format_func=lambda i: f"{missed[i]['fixture']['id']} · {missed[i]['stage']}")
                        reason=st.text_input('Kimaradás vagy kizárás oka')
                        if st.button('Indok végleges mentése'):
                            phase=missed[index]
                            store.explain_miss(phase['fixture'], phase['stage'], reason)
                            st.rerun()
                st.download_button('Hash-láncos napló exportja',canonical({'registrations':registry,'report':report,'snapshots':saved,'results':store.results()}),file_name='goal-radar-journal.json')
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
