"""Offline GOAL RADAR checks. No external API or production DB connections."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from forecast_journal import canonical, digest, Journal
from odds_radar.core import Store, iso
from goal_radar.core import snapshot, fixture, windows, stage_open, market_forecast, ai_forecast
from goal_radar.model import totals, no_vig, load_history
from goal_radar.storage import SnapshotStore
from goal_radar.adapters import radar_quotes, journal_snapshot
from goal_radar.evaluation import score, walk_forward, prospective_report
from test_backtest import load_app

FIXTURES=Path(__file__).parent/'fixtures'/'goal_radar'


class GoalRadarTests(unittest.TestCase):
    def test_replay_rejects_consistent_forgery_and_unknown_model(self):
        from goal_radar.core import validate_snapshot
        body = self.body()
        model = body['statistical']
        gh = model['gh'] + 0.1
        model.update(gh=gh, **totals(gh, model['gv']))
        with self.assertRaisesRegex(ValueError, 'gh'):
            validate_snapshot(body)
        for key in ('model_version', 'model_code_hash', 'gv'):
            body = self.body()
            model = body['statistical']
            if key == 'gv':
                model['gv'] += 0.1
                model.update(totals(model['gh'], model['gv']))
            else:
                model[key] = 'unknown'
            with self.assertRaisesRegex(ValueError, key):
                validate_snapshot(body)

    def test_walk_forward_rejects_alias_before_training_or_scoring(self):
        records = self.data['records'][:65]
        for index in (0, -1):
            alias = deepcopy(records[index])
            alias['fixture']['id'] = 'another-id'
            with self.assertRaisesRegex(ValueError, 'Duplikált'):
                walk_forward(records + [alias])

    def test_market_age_limits_apply_to_source_even_after_recent_observation(self):
        for stage, minutes in [('morning', 15), ('T-60', 10), ('T-15', 5), ('T-5', 2)]:
            cutoff = windows(self.k, True)[stage][0]
            for source in ('manual_operator_input', 'existing_odds_radar', 'import'):
                q = self.quote(source=source, observed_at=cutoff.isoformat(),
                               available_at=(cutoff-timedelta(minutes=minutes)).isoformat())
                market_forecast(q, self.fx, cutoff)
                q['available_at'] = (cutoff-timedelta(minutes=minutes, seconds=1)).isoformat()
                with self.assertRaisesRegex(ValueError, 'Elavult'):
                    market_forecast(q, self.fx, cutoff)
        for stamp in ('', None, '2026-01-01T10:00:00'):
            with self.assertRaises(ValueError):
                self.body(market=self.quote(source='manual_operator_input', observed_at=stamp))

    def test_registry_counts_missing_matches_and_freezes_phases(self):
        early = self.k - timedelta(days=1)
        with self.assertRaises(ValueError):
            self.store.register(self.fx, clock=lambda:self.t)
        self.store.register(self.fx, clock=lambda:early)
        with self.assertRaises(ValueError):
            self.store.register(dict(self.fx, id='alias'), clock=lambda:early)
        other = dict(self.fx, id='second', home='Other')
        self.store.register(other, include_t5=True, clock=lambda:early)
        self.store.save(self.body(dataset_kind='prospective'), clock=lambda:self.t)
        report = prospective_report(self.store.snapshots(), [], self.store.registrations(),
                                    clock=lambda:self.k)
        self.assertEqual(report['eligible'], 2)
        self.assertEqual(report['phase_coverage']['T-15']['coverage'], .5)
        self.assertEqual(report['phase_coverage']['T-5']['missed'], 1)
        self.assertEqual(report['skipped'], {'missed_T-15': 1, 'pending_result': 1})
        self.assertEqual(sum(p['reason']=='no_snapshot_in_window' for p in report['phases']), 6)
        with self.assertRaises(ValueError):
            self.store.explain_miss(self.fx, 'T-15', 'invalid', clock=lambda:self.k)
        self.store.explain_miss(other, 'T-15', 'postponed', clock=lambda:self.k)
        with self.assertRaises(ValueError):
            self.store.explain_miss(other, 'T-15', 'changed', clock=lambda:self.k)
        updated = prospective_report(self.store.snapshots(), [], self.store.registrations(),
                                     clock=lambda:self.k)
        self.assertIn('postponed', [p['reason'] for p in updated['phases']])
        self.assertEqual(updated['phase_coverage'], report['phase_coverage'])

    @classmethod
    def setUpClass(cls):
        cls.app=load_app()
        cls.data=json.loads((FIXTURES/'synthetic.json').read_text())
        cls.raw=(FIXTURES/'synthetic_history.csv').read_bytes()
        cls.history=load_history(cls.raw,'E0')

    def setUp(self):
        self.fx=deepcopy(self.data['fixture'])
        self.k=datetime.fromisoformat(self.fx['kickoff'])
        self.t=self.k-timedelta(minutes=14)
        self.src={'verified':True,'source':'synthetic_test','reference':'offline-only',
                  'available_at':self.t.isoformat(),'observed_at':self.t.isoformat()}
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.backend=Store(Path(self.tmp)/'radar.sqlite')
        self.store=SnapshotStore(self.backend)
        self.net=self.enterContext(patch('urllib.request.urlopen',side_effect=AssertionError('network forbidden')))
        self.enterContext(patch('odds_radar.core.urlopen',side_effect=AssertionError('provider forbidden')))

    def body(self,**kwargs):
        args=dict(fx=self.fx,stage='T-15',captured=self.t,history=self.history,
                  history_source=self.src,estimate=self.app.becsles)
        args.update(kwargs)
        return snapshot(**args)

    def quote(self,**kwargs):
        q={**self.src,'fixture_id':self.fx['id'],'kickoff':self.fx['kickoff'],
           'book':'offline_book','over_odds':1.9,'under_odds':1.9,
           'line':2.5,'period':'regulation'}
        q.update(kwargs)
        return q

    def test_exact_total_probability_and_existing_model_consistency(self):
        p=totals(1,1)
        self.assertAlmostEqual(p['under25'],5*math.exp(-2))
        self.assertAlmostEqual(p['exactly2'],2*math.exp(-2))
        self.assertEqual(p['over25']+p['under25'],1)
        for gh,gv in [(1.53,1.71),(.001,.001),(20,20),(1.2,2.1)]:
            table=self.app.goltabla(gh,gv)
            self.assertAlmostEqual(totals(gh,gv)['under25'],sum(p for h,a,p in table if h+a<=2))
            self.assertAlmostEqual(totals(gh,gv)['exactly2'],sum(p for h,a,p in table if h+a==2))
        for x in [0,-1,float('nan'),float('inf'),21,True,'1']:
            with self.subTest(x=x),self.assertRaises(ValueError):totals(x,1)

    def test_margin_removed_same_book_and_symmetric(self):
        p=no_vig(1.9,1.9)
        self.assertEqual(p['over25'],.5)
        self.assertGreater(p['overround'],0)
        self.assertAlmostEqual(no_vig(2,3)['over25'],.6)
        for value in [True,1,0,float('nan'),float('inf')]:
            with self.assertRaises(ValueError):no_vig(value,2)

    def test_stage_boundaries_missed_and_optional_t5(self):
        for stage,(start,end) in windows(self.k,True).items():
            self.assertTrue(stage_open(self.k,start,stage,True))
            self.assertFalse(stage_open(self.k,end,stage,True))
            self.assertFalse(stage_open(self.k,start-timedelta(microseconds=1),stage,True))
        self.assertFalse(stage_open(self.k,self.k-timedelta(minutes=4),'T-5'))
        self.assertFalse(stage_open(self.k,self.k,'T-5',True))
        # Budapest summer / winter morning follows wall time, not fixed UTC.
        for month,hour in [(8,6),(12,7)]:
            k=datetime(2026,month,1,18,tzinfo=timezone.utc)
            self.assertEqual(windows(k)['morning'][0].hour,hour)
        early=datetime(2026,8,1,6,tzinfo=timezone.utc)
        self.assertFalse(stage_open(early,windows(early)['morning'][0],'morning'))

    def test_sources_separate_missing_features_and_future_rejected(self):
        b=self.body(market=self.quote(),external_ai={**self.quote(),'over25':.7,
                       'model_version':'real-manual-import','import_kind':'manual'})
        self.assertEqual(b['market']['over25'],.5)
        self.assertEqual(b['external_ai']['over25'],.7)
        self.assertIsNone(b['combined_forecast'])
        self.assertTrue(all(v is None for v in b['features'].values()))
        for field in ['observed_at','available_at']:
            with self.assertRaises(ValueError):
                self.body(market=self.quote(**{field:(self.t+timedelta(seconds=1)).isoformat()}))
        with self.assertRaises(ValueError):self.body(market=self.quote(verified=False))
        with self.assertRaises(ValueError):self.body(market=self.quote(line=3.5))
        with self.assertRaises(ValueError):self.body(market=self.quote(fixture_id='other'))
        e={**self.src,'feature':'lineup','value':'Confirmed team sheet reference; context only'}
        b=self.body(evidence=[e])
        self.assertEqual(b['features']['lineup']['usage'],'context_only_not_weighted')
        with self.assertRaises(ValueError):self.body(evidence=[e,e])

    def test_duplicate_capture_concurrent_chain_and_existing_data_preserved(self):
        before=self.backend.used(self.t.date().isoformat())
        body=self.body()
        with ThreadPoolExecutor(2) as pool:
            statuses=list(pool.map(lambda _:self.store.save(body)['status'],range(2)))
        self.assertCountEqual(statuses,['saved','duplicate'])
        self.assertEqual(len(self.store.snapshots()),1)
        self.assertEqual(before,self.backend.used(self.t.date().isoformat()))
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM attempts').fetchone()['n'],0)
            self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM observations').fetchone()['n'],0)
        alias=deepcopy(self.fx);alias['id']='other-provider-id'
        with self.assertRaises(ValueError):self.store.save(self.body(fx=alias))
        changed=deepcopy(body);changed['statistical']['over25']+=.01
        with self.assertRaises(ValueError):self.store.save(changed)
        changed=deepcopy(self.fx);changed['kickoff']=(self.k+timedelta(minutes=1)).isoformat()
        with self.assertRaises(ValueError):self.store.save(self.body(fx=changed))

    def test_prospective_clock_and_demo_not_counted(self):
        b=self.body(dataset_kind='prospective')
        with self.assertRaises(ValueError):self.store.save(b,clock=lambda:self.t)
        self.store.register(self.fx,clock=lambda:self.k-timedelta(days=1))
        with self.assertRaises(ValueError):self.store.save(b,clock=lambda:self.t+timedelta(minutes=2))
        self.store.save(b,clock=lambda:self.t)
        self.assertEqual(prospective_report(self.store.snapshots(),[],self.store.registrations())['eligible'],1)
        self.assertEqual(prospective_report(self.store.snapshots(),[],self.store.registrations())['evaluated'],0)
        final=self.k+timedelta(hours=2)
        self.store.settle(self.fx,home_goals=2,away_goals=1,final_at=final,
                          source='manual_test',reference='synthetic final',clock=lambda:final)
        r=prospective_report(self.store.snapshots(),self.store.results(),self.store.registrations())
        self.assertEqual(r['evaluated'],1)
        self.assertFalse(r['first_review_reached'])
        with self.assertRaises(ValueError):
            self.store.settle(self.fx,home_goals=2,away_goals=1,final_at=final,
                              source='test',reference='test',clock=lambda:final)
        self.assertEqual(prospective_report([{'payload':self.body()}],[])['eligible'],0)

    def test_hash_tamper_detected(self):
        b=self.body();self.store.save(b)
        with self.backend.connect() as db:
            db.execute("UPDATE goal_radar_snapshots SET recorded_at=?",((self.t-timedelta(days=1)).isoformat(),))
        with self.assertRaises(ValueError):self.store.snapshots()

    def test_no_same_day_or_future_history_in_snapshot(self):
        before=self.body()
        extra=[('Demo A','Demo B',40,40,self.t.date()),
               ('Demo B','Demo A',30,30,self.t.date()+timedelta(days=1))]
        after=self.body(history=self.history+extra)
        self.assertEqual(before['statistical'],after['statistical'])
        self.assertTrue(all(r[4]<self.t.date().isoformat() for r in after['statistical']['history']))

    def test_radar_read_only_complete_pairs_not_cross_book_or_future(self):
        ev={'id':self.fx['id'],'sport_key':'soccer_epl','sport_title':'EPL',
            'home_team':self.fx['home'],'away_team':self.fx['away'],'commence_time':self.fx['kickoff']}
        self.backend.add_event(ev,self.t)
        def add(book,side,price,source):
            with self.backend.connect() as db:
                db.execute('INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?)',
                    (self.fx['id'],book,book,'Gól 2.5',side,price,iso(self.t),source,iso(self.k)))
        add('one','Felett',1.9,iso(self.t-timedelta(seconds=30)))
        add('two','Alatt',1.9,iso(self.t-timedelta(seconds=30)))
        self.assertEqual(radar_quotes(self.backend,self.fx,self.t),[])
        add('one','Alatt',2.0,iso(self.t-timedelta(seconds=30)))
        quotes=radar_quotes(self.backend,self.fx,self.t)
        self.assertEqual(len(quotes),1)
        self.assertEqual(quotes[0]['book'],'one')
        self.assertEqual(radar_quotes(self.backend,self.fx,self.t+timedelta(minutes=16)),[])
        self.assertEqual(self.backend.used(self.t.date().isoformat()),0)
        self.net.assert_not_called()

    def test_backtest_league_isolation_future_invariance_and_coverage(self):
        records=deepcopy(self.data['records'])
        report=walk_forward(records,estimate=self.app.becsles)
        self.assertEqual(report['eligible'],400)
        self.assertEqual(report['evaluated'],280)
        self.assertEqual(report['overall']['market']['n'],0)
        self.assertEqual(report['overall']['market_paired']['model']['n'],0)
        cutoff=records[150]['fixture']['kickoff']
        changed=deepcopy(records)
        for r in changed:
            if r['fixture']['kickoff']>=cutoff:r['home_goals']=25;r['away_goals']=24
        after=walk_forward(changed,estimate=self.app.becsles)
        early=lambda report:[(r['fixture_id'],r['statistical']) for r in report['rows'] if r['cutoff']<cutoff]
        self.assertEqual(early(report),early(after))
        epl=walk_forward(records[:200],estimate=self.app.becsles)
        self.assertEqual(report['by_league']['E0'],epl['by_league']['E0'])
        with self.assertRaises(ValueError):walk_forward(records+[records[0]],estimate=self.app.becsles)
        changed=deepcopy(records[:65]);changed[0]['result_available_at']='2030-01-01T00:00:00Z'
        self.assertLess(walk_forward(changed,estimate=self.app.becsles)['evaluated'],5)

    def test_brier_logloss_calibration_endpoints_and_empty(self):
        r=score([(.8,1),(.2,0)])
        self.assertAlmostEqual(r['brier'],.04)
        self.assertAlmostEqual(r['log_loss'],-math.log(.8))
        self.assertEqual(score([])['n'],0)
        self.assertEqual(score([(0,1),(1,0)])['clipped'],2)
        self.assertEqual(sum(b['n'] for b in score([(0,0),(.1,1),(1,1)])['calibration']),3)

    def test_scheduler_no_backfill_no_network_optional_t5(self):
        from goal_radar.scheduler import tick
        args=dict(fx=self.fx,history=self.history,history_source=self.src,estimate=self.app.becsles)
        first=tick(self.store,clock=lambda:self.t,**args)
        self.assertEqual(first['status'],'saved')
        self.assertEqual(tick(self.store,clock=lambda:self.t,**args)['status'],'duplicate')
        late=self.k-timedelta(minutes=8)
        self.assertEqual(tick(self.store,clock=lambda:late,**args)['status'],'no_due_phase')
        t5=self.k-timedelta(minutes=4)
        self.assertEqual(tick(self.store,clock=lambda:t5,**args)['status'],'no_due_phase')
        self.assertEqual(tick(self.store,clock=lambda:t5,include_t5=True,**args)['status'],'saved')
        self.assertEqual(len(self.store.snapshots()),2)
        self.assertEqual(self.backend.used(self.t.date().isoformat()),0)
        self.net.assert_not_called()

    def test_walkforward_market_benchmark_uses_only_available_forecasts(self):
        records=deepcopy(self.data['records'][:65])
        r=records[-1];fx=r['fixture']
        cutoff=datetime.fromisoformat(fx['kickoff'])-timedelta(minutes=60)
        q={**self.quote(), 'fixture_id':fx['id'],'kickoff':fx['kickoff'],
           'observed_at':cutoff.isoformat(),'available_at':cutoff.isoformat()}
        r['market']=q
        report=walk_forward(records,estimate=self.app.becsles)
        self.assertEqual(report['overall']['market']['n'],1)
        self.assertEqual(report['overall']['market_paired']['model']['n'],1)
        r['market']['observed_at']=(cutoff+timedelta(seconds=1)).isoformat()
        report=walk_forward(records,estimate=self.app.becsles)
        self.assertEqual(report['overall']['market']['n'],0)
        self.assertEqual(report['skipped']['market_unavailable_at_cutoff'],1)

    def test_journal_integrity_reuse_and_no_existing_chain_write(self):
        journal=Journal(':memory:');self.addCleanup(journal.close)
        # Use the actual unchanged main module under the established offline stub.
        with patch.dict('sys.modules',{'streamlit_app':self.app}),patch('forecast_journal.now',return_value=self.t):
            e=journal.capture(self.raw,fixture_id=self.fx['id'],home=self.fx['home'],away=self.fx['away'],
                season='2026/27',kickoff=self.k,source_url='https://www.football-data.co.uk/mmz4281/2627/E0.csv')
            exported=journal.export();before=canonical(exported)
            b=journal_snapshot(exported,e['entry_hash'],stage='T-15',captured=self.t)
            self.assertEqual(b['statistical']['gh'],e['payload']['lambdas'][0])
            self.assertEqual(before,canonical(journal.export()))
            exported['entries'][0]['payload']['lambdas'][0]+=.1
            with self.assertRaises(ValueError):journal_snapshot(exported,e['entry_hash'],stage='T-15',captured=self.t)


@unittest.skipUnless(importlib.util.find_spec('pgserver') and importlib.util.find_spec('psycopg'),
                     'local pgserver/psycopg unavailable; no production DB used')
class GoalRadarPostgresTests(unittest.TestCase):
    def test_new_tables_on_existing_cloud_store_and_no_api(self):
        import pgserver
        from odds_radar.cloud import CloudStore
        with tempfile.TemporaryDirectory() as folder:
            server=pgserver.get_server(Path(folder)/'pg');self.addCleanup(server.cleanup)
            backend=CloudStore(server.get_uri(),Path(folder)/'missing.sqlite')
            self.addCleanup(backend.pool.close)
            store=SnapshotStore(backend)
            self.assertEqual(store.snapshots(),[])
            data=json.loads((FIXTURES/'synthetic.json').read_text())
            fx=data['fixture'];k=datetime.fromisoformat(fx['kickoff'])
            store.register(fx, clock=lambda:k-timedelta(days=1))
            self.assertEqual(len(store.registrations()), 1)
            t=k-timedelta(minutes=14)
            source={'source':'synthetic_test','reference':'offline_only', 'verified':True,
                    'observed_at':t.isoformat(),'available_at':t.isoformat()}
            history=load_history((FIXTURES/'synthetic_history.csv').read_bytes(),'E0')
            body=snapshot(fx=fx,stage='T-15',captured=t,history=history,
                          history_source=source,estimate=load_app().becsles)
            # Both appends use distinct pooled PostgreSQL transactions.
            with ThreadPoolExecutor(2) as pool:
                status=list(pool.map(lambda _:store.save(body)['status'],range(2)))
            self.assertCountEqual(status,['saved','duplicate'])
            restored=SnapshotStore(backend)
            self.assertEqual(restored.snapshots()[0]['payload'],body)
            final=k+timedelta(hours=2)
            restored.settle(fx,home_goals=2,away_goals=1,final_at=final,
                            source='synthetic_test',reference='offline_only',clock=lambda:final)
            self.assertEqual(len(store.results()),1)
            self.assertEqual(prospective_report(store.snapshots(),store.results())['eligible'],0)
            with self.assertRaises(ValueError):
                restored.settle(fx,home_goals=2,away_goals=1,final_at=final,
                                source='synthetic_test',reference='offline_only',clock=lambda:final)
            with backend.connect() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) AS n FROM usage').fetchone()['n'],0)
