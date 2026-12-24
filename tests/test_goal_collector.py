"""Entirely synthetic transport, clock and stores, including worker restarts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
import json
import tempfile

from league_data import SPORT_TO_LEAGUE
from forecast_journal import Journal
from odds_radar import core
from odds_radar.budget import observe, lease
from goal_radar.collector import Collector, movements, overview
from goal_radar.sources import prices, event_fixture, parse_csv
from goal_radar.storage import SnapshotStore
from goal_radar import worker

RAW = (Path(__file__).parent/'fixtures/goal_radar/synthetic_history.csv').read_bytes()
K = datetime(2027,2,27,16,tzinfo=timezone.utc)
START = K.replace(hour=5)


class Offline(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = core.Store(self.folder/'radar.sqlite')
        self.t = START
        self.cost = 0
        self.paid = []
        self.events = [dict(id='abc',sport_key='soccer_epl', sport_title='Premier League',
                            commence_time=core.iso(K), home_team='Demo A',away_team='Demo B')]
        self.enterContext(patch('urllib.request.urlopen',side_effect=AssertionError('network')))
        self.enterContext(patch('odds_radar.core.urlopen',side_effect=self.respond))

    sports = ('soccer_epl',)

    def respond(self, request, timeout):
        path = urlsplit(request.full_url)
        if path.path.endswith('/sports/'):
            value = [{'key': key} for key in self.sports] + [{'key':'basketball_test'}]
        elif path.path.endswith('/events'):
            value = [e for e in self.events if e['sport_key'] == path.path.split('/')[-2]]
        else:
            sport = path.path.split('/')[-2]
            self.assertIn(sport, self.sports)
            self.assertTrue(path.path.endswith('/odds'))
            params = parse_qs(path.query)
            self.assertEqual(params['markets'], ['totals'])
            self.paid.append(params['eventIds'][0])
            self.cost += 1
            value = [dict(e,bookmakers=[
                dict(key=name,title=name,markets=[dict(key='totals',last_update=core.iso(self.t),
                     outcomes=[dict(name='Over',point=2.5,price=1.8+self.cost/100),
                               dict(name='Under',point=2.5,price=2.1),
                               dict(name='Over',point=3.5,price=3)])])
                for name in ['a','b']]) for e in self.events if e['sport_key'] == sport]
        response = BytesIO(json.dumps(value).encode())
        response.headers = {'x-requests-used':str(self.cost),'x-requests-remaining':str(75-self.cost),
                            'x-requests-last':str(int(path.path.endswith('/odds')))}
        return response

    def csv(self, url):
        self.assertEqual(url,'https://www.football-data.co.uk/mmz4281/2627/E0.csv')
        if self.t < K+timedelta(hours=2):
            return RAW
        return RAW.replace(b'FTAG',b'FTAG,Time')+b'E0,27/02/2027,Demo A,Demo B,2,1,16:00\n'

    def cycle(self, **kw):
        api = core.API('synthetic',self.store,['a','b'],36,clock=lambda:self.t)
        return Collector(api,self.csv,include_t5=True,**kw).cycle()

    def full_day(self):
        self.cycle()
        log = SnapshotStore(self.store)
        self.assertEqual(len(log.registrations()),1)
        for minutes in (540,60,15,5):
            self.t = K-timedelta(minutes=minutes)
            self.cycle()
            self.cycle()
        self.assertEqual(len(self.paid),4)
        self.assertEqual(len(log.snapshots()),4)
        rows = movements(log.snapshots())
        self.assertEqual(len(rows),8)
        self.assertAlmostEqual(rows[-1]['delta_over'],.01)
        self.assertTrue(all(v is None for v in log.snapshots()[0]['payload']['features'].values()))
        self.assertEqual(overview(self.store,self.t)['used'],4)
        self.t = K+timedelta(hours=2)
        self.assertEqual(self.cycle()['evaluated'],1)
        self.assertIsNotNone(self.cycle()['brier'])
        self.assertEqual(len(log.results()),1)
        self.assertEqual(self.store.used('2027-02-27'),4)

    def test_full_catalogue_day_with_shared_cap(self):
        self.catalogue_day()

    def catalogue_day(self):
        self.sports = tuple(SPORT_TO_LEAGUE)
        self.assertEqual(len(self.sports), 13)
        self.events = [dict(self.events[0], id=code, sport_key=key)
                       for key, code in SPORT_TO_LEAGUE.items()]

        def history(url):
            code = Path(url).stem
            self.assertIn(code, SPORT_TO_LEAGUE.values())
            data = RAW.split(b"\nD1,", 1)[0] + b"\n"
            if self.t >= K + timedelta(hours=2):
                data = data.replace(b"FTAG", b"FTAG,Time") + b"E0,27/02/2027,Demo A,Demo B,2,1,16:00\n"
            return data.replace(b"E0,", code.encode()+b",")

        self.csv = history
        self.cycle()
        for minutes in (540, 60, 15, 5):
            self.t = K - timedelta(minutes=minutes)
            self.store = core.Store(self.store.path)
            self.cycle()
            self.cycle()
        log = SnapshotStore(self.store)
        bodies = [row['payload'] for row in log.snapshots()]
        self.assertEqual(len(bodies), 52)
        self.assertEqual({(b['fixture']['league'], b['stage']) for b in bodies},
                         {(code, stage) for code in SPORT_TO_LEAGUE.values()
                          for stage in ('morning', 'T-60', 'T-15', 'T-5')})
        self.assertTrue(all(b['statistical'] for b in bodies))
        self.assertEqual(len(self.paid), 36)
        self.assertEqual(sum(bool(b['markets']) for b in bodies), 36)
        if self.store.setting("trial24"):
            from goal_radar.trial import read, report
            state = read(self.store)
            self.assertEqual(report(self.store, state, self.t)["counts"]["pending_result"], 13)
            other = report(self.store, dict(state, synthetic=False), self.t)
            self.assertFalse(other["quote_age"])
            self.assertEqual(other["counts"]["statistics_only"] + other["counts"]["captured"], 0)
        self.t = K + timedelta(hours=2)
        self.assertEqual(self.cycle()['evaluated'], 13)
        self.assertEqual(len(log.results()), 13)

    def trial_api(self):
        return core.API('synthetic',self.store,['a','b'],36,clock=lambda:self.t)

    def test_trial_day(self):
        from goal_radar.trial import tick, read, status
        from odds_radar.trial import begin
        state = begin(self.store,lambda:self.t,True,synthetic=True)

        def cycle():
            self.assertEqual(tick(self.trial_api(),self.csv,startup=True),'active')
            return json.loads(self.store.setting('gr:heartbeat'))

        self.cycle = cycle
        self.catalogue_day()
        self.t = START + timedelta(hours=24,seconds=-1)
        self.assertEqual(read(self.store),state)
        self.assertEqual(status(self.store,state,self.t)['seconds'],1)
        self.assertEqual(self.store.used('2027-02-28'),0)
        api = self.trial_api()
        api.trial_id = state['id']
        self.assertIsNone(api.request('sports/soccer_epl/odds',{},1))
        self.assertEqual(len(self.paid),36)
        self.t += timedelta(seconds=1)
        with patch('odds_radar.core.urlopen',side_effect=AssertionError):
            self.assertEqual(tick(api,self.csv),'finished')
            self.assertIsNone(api.request('sports/',{}))
            self.assertEqual(tick(api,self.csv),'finished')
        report = json.loads(self.store.setting('trial24:report'))
        self.assertEqual(report['sample'],'synthetic')
        self.assertEqual(report['counts']['captured'], 36)
        self.assertEqual(report['counts']['statistics_only'], 16)
        self.assertEqual(report['counts']['coverage'], 1)
        self.assertEqual(report['counts']['pending_result'], 0)
        self.assertEqual(len(report['results']),13)
        self.assertEqual(len(report['quote_age']),72)
        self.assertEqual(report['status']['confirmed'],36)
        self.assertEqual(report['status']['phase'],'expired')
        self.assertGreater(report['status']['restarts'],0)
        with self.assertRaises(ValueError):
            begin(self.store,lambda:self.t)

    def test_trial_tls_and_concurrent_start(self):
        import ssl
        from odds_radar.trial import begin, STOP

        def claim(_):
            try:
                return begin(self.store,lambda:self.t,synthetic=True)
            except ValueError:
                return None

        with ThreadPoolExecutor(2) as pool:
            states = list(filter(None,pool.map(claim,range(2))))
        self.assertEqual(len(states),1)
        api = self.trial_api()
        api.trial_id = states[0]['id']
        with patch('odds_radar.core.urlopen',side_effect=ssl.SSLError):
            with self.assertRaises(core.ProviderError):
                api.request('sports/',{})
        self.assertTrue(self.store.setting(STOP))

    def test_trial_stop_and_fences(self):
        from goal_radar.trial import tick
        from odds_radar.trial import begin, stop
        from psycopg import OperationalError
        api = self.trial_api()
        state = begin(self.store,api.clock,synthetic=True)
        with lease(self.store,'trial-loop',api.clock,900):
            self.assertEqual(tick(api,self.csv),'busy')
        with patch('odds_radar.core.urlopen',side_effect=AssertionError):
            self.assertIsNone(api.request('sports/',{}))
            api.trial_id = state['id']
            with patch.object(self.store,'connect',side_effect=OperationalError('verify-full')):
                with self.assertRaises(OperationalError):
                    api.request('sports/test/odds',{},1)
        with patch('odds_radar.core.urlopen',side_effect=TimeoutError) as transport:
            self.assertIsNone(api.request('sports/test/odds',{},1))
            self.assertEqual(transport.call_count,1)
            self.assertIn('/sports/?',transport.call_args.args[0].full_url)
        stop(self.store)
        self.store = core.Store(self.store.path)
        with patch('odds_radar.core.urlopen',side_effect=AssertionError):
            self.assertIsNone(api.request('sports/test/odds',{},1))
            self.assertEqual(tick(self.trial_api(),self.csv),'finished')
        self.assertTrue(json.loads(self.store.setting('trial24:report'))['status']['stopped'])

    def test_sqlite_restart_and_settle(self):
        self.full_day()

    @skipUnless(find_spec('pgserver') and find_spec('psycopg'),'local PostgreSQL unavailable')
    def test_postgres_restart_and_settle(self):
        import pgserver
        from odds_radar.cloud import CloudStore
        server = pgserver.get_server(self.folder/'pg')
        self.addCleanup(server.cleanup)
        self.store = CloudStore(server.get_uri(),self.folder/'absent')
        self.addCleanup(self.store.pool.close)
        self.full_day()
        other = CloudStore(server.get_uri(),self.folder/'absent')
        self.addCleanup(other.pool.close)
        observe(self.store,{'x-requests-used':'74','x-requests-remaining':'1'},self.t)
        with ThreadPoolExecutor(2) as pool:
            claims = list(pool.map(lambda db:db.reserve('concurrent',1,36,self.t),[self.store,other]))
        self.assertEqual(sum(r is not None for r in claims),1)

    def test_save_delay_preserves_pair_at_exact_limit(self):
        self.cycle()
        self.t = K - timedelta(minutes=15)
        original = SnapshotStore.save

        def delayed(log, body, clock):
            self.t += timedelta(seconds=2)
            return original(log, body, clock=clock)

        books = []
        for book, age in [('a', 299), ('b', 298)]:
            market = dict(key='totals', last_update=core.iso(self.t - timedelta(seconds=age)),
                          outcomes=[dict(name='Over', point=2.5, price=1.9),
                                    dict(name='Under', point=2.5, price=2.0)])
            books.append(dict(key=book, title=book, markets=[market]))
        self.store.capture(dict(self.events[0], bookmakers=books), self.t, ['a', 'b'])
        with patch.object(SnapshotStore, 'save', delayed):
            self.cycle()
        body = SnapshotStore(self.store).snapshots()[0]['payload']
        self.assertEqual([q['book'] for q in body['markets']], ['b'])
        self.assertEqual(body['market'], body['markets'][0])
        self.assertNotIn('market_absence', body)
        self.assertFalse(self.paid)

    def test_archive_expires_during_other_event_request(self):
        from goal_radar.core import MAX_AGE_MINUTES, windows

        self.events.append(dict(self.events[0], id='other', home_team='Demo B', away_team='Demo A'))
        self.cycle()

        def delayed(request, timeout):
            if urlsplit(request.full_url).path.endswith('/odds'):
                self.t += timedelta(seconds=2)
            return self.respond(request, timeout)

        for stage, (start, _) in windows(K, True).items():
            with self.subTest(stage=stage):
                self.t = start
                stamp = start - timedelta(minutes=MAX_AGE_MINUTES[stage]) + timedelta(seconds=1)
                market = dict(key='totals', last_update=core.iso(stamp), outcomes=[
                    dict(name='Over', point=2.5, price=1.9),
                    dict(name='Under', point=2.5, price=2.0)])
                event = dict(self.events[0], bookmakers=[dict(key='a', title='a', markets=[market])])
                # Seed morning data too, outside Radar's normal one-hour write window.
                with patch('odds_radar.core.within_window', return_value=True):
                    self.store.capture(event, start, ['a', 'b'])
                with patch('odds_radar.core.urlopen', side_effect=delayed):
                    self.cycle()
                self.assertEqual(self.paid[-1], 'other')
                bodies = [e['payload'] for e in SnapshotStore(self.store).snapshots()]
                matches = [p for p in bodies if p['fixture']['id']=='abc' and p['stage']==stage]
                self.assertEqual(len(matches), 1)
                body = matches[0]
                self.assertTrue(body['statistical'])
                self.assertEqual(body['markets'], [])
                self.assertIsNone(body['market'])
                self.assertEqual(body['market_absence'], 'archived_odds_expired_before_capture')

    def test_missing_and_alias(self):
        self.events += [dict(self.events[0],id='alias'),dict(self.events[0],id='bad',home_team='Unknown')]
        self.cycle()
        self.assertCountEqual([v['status'] for v in overview(self.store,self.t)['catalogue'].values()],
                              ['registered','alias','insufficient_history'])
        self.t = K
        self.cycle()
        self.cycle()
        self.assertEqual(len(SnapshotStore(self.store).registrations()[0]['misses']),4)
        self.assertFalse(self.paid)

    def test_shared_daily_monthly_and_lock(self):
        with lease(self.store,'goal-worker',lambda:self.t,60):
            self.assertEqual(self.cycle(),{'status':'busy'})
        self.assertIsNone(self.store.reserve('a',1,36,self.t,verified=True))
        observe(self.store,{'x-requests-used':'73','x-requests-remaining':'2'},self.t)
        with ThreadPoolExecutor(5) as pool:
            claims = list(pool.map(lambda i:core.Store(self.store.path).reserve(str(i),1,36,self.t),range(5)))
        self.assertEqual(sum(r is not None for r in claims),2)
        self.assertIsNone(self.store.reserve('next',1,36,self.t+timedelta(days=1)))
        self.t = self.t.replace(month=3)
        self.assertIsNone(self.store.reserve('next',1,36,self.t,verified=True))
        observe(self.store,{'x-requests-used':'0','x-requests-remaining':'75'},self.t)
        self.assertIsNotNone(self.store.reserve('next',36,100,self.t))
        self.assertIsNone(self.store.reserve('overflow',1,100,self.t))

    def test_disabled_even_with_flag(self):
        with patch('sys.argv',['worker','--live']),patch.dict('os.environ',{},clear=True):
            worker.main()

    def test_journal_reuse_and_tamper(self):
        j=Journal(':memory:')
        self.addCleanup(j.close)
        with patch('forecast_journal.now',return_value=self.t):
            e=j.capture(RAW,fixture_id='abc',home='Demo A',away='Demo B',season='2026/27',
                        kickoff=K,source_url='https://www.football-data.co.uk/mmz4281/2627/E0.csv')
        archive=j.export()
        self.cycle(journal=archive)
        self.t=K-timedelta(minutes=15)
        self.cycle(journal=archive)
        body=SnapshotStore(self.store).snapshots()[0]['payload']
        self.assertEqual(body['history_source']['reference'],e['entry_hash'])
        archive['entries'][0]['entry_hash']='bad'
        with self.assertRaises(ValueError):
            self.cycle(journal=archive)

    def test_stale_headers_cannot_refund_uncertain_spend(self):
        headers={'x-requests-used':'73','x-requests-remaining':'2'}
        observe(self.store,headers,self.t)
        self.store.reserve('pilot',2,36,self.t)
        observe(self.store,headers,self.t)
        self.assertIsNone(self.store.reserve('goal',1,36,self.t))
        self.assertEqual(overview(self.store,self.t)['month']['left'],0)

    def test_quota_block_does_not_invent_market(self):
        self.cost=75
        self.cycle()
        self.t=K-timedelta(minutes=15)
        self.cycle()
        self.assertFalse(self.paid)
        body=SnapshotStore(self.store).snapshots()[0]['payload']
        self.assertEqual(body['markets'],[])
        self.assertIsNone(body['market'])
        self.assertEqual(body['market_absence'],'quota_or_busy')

    def test_timing_and_identity_for_result(self):
        self.cycle()
        self.t=K-timedelta(minutes=15)
        self.cycle()
        self.t=K+timedelta(hours=2)
        raw=self.csv('https://www.football-data.co.uk/mmz4281/2627/E0.csv')
        with patch.object(self,'csv',return_value=raw.replace(b'16:00',b'16:30')):
            self.cycle()
        self.assertEqual(SnapshotStore(self.store).results(),[])
        with self.assertRaises(ValueError):
            parse_csv(RAW.replace(b'01/08/2026',b'01/08/2025'),event_fixture(self.events[0]),self.t)

    def test_no_late_backfill_or_reschedule(self):
        self.cycle()
        self.t=K-timedelta(minutes=60)
        def delayed(request,timeout):
            if '/odds?' in request.full_url:
                self.t+=timedelta(minutes=6)
            return self.respond(request,timeout)
        with patch('odds_radar.core.urlopen',side_effect=delayed):
            self.cycle()
        self.cycle()
        log=SnapshotStore(self.store)
        self.assertEqual(log.registrations()[0]['misses']['T-60']['reason'],'late_response')
        self.t=K-timedelta(minutes=15)
        self.events[0]['commence_time']=core.iso(K+timedelta(hours=1))
        self.cycle()
        self.cycle()
        self.assertEqual(log.snapshots(),[])

    def test_two_fixtures_share_request_and_duplicate_pairs_are_excluded(self):
        self.events.append(dict(self.events[0],id='def',home_team='Demo B',away_team='Demo A'))
        self.cycle()
        self.t=K-timedelta(minutes=15)
        self.cycle()
        self.assertEqual(self.paid,['abc,def'])
        self.assertEqual(len(SnapshotStore(self.store).snapshots()),2)
        with self.store.connect() as db:
            rows=db.execute('SELECT DISTINCT market FROM observations').fetchall()
            self.assertEqual([r['market'] for r in rows],['Gól 2.5'])
        market=dict(key='totals',last_update=core.iso(self.t),
                    outcomes=[dict(name='Over',point=2.5,price=1.8),dict(name='Under',point=2.5,price=2)])
        fx=event_fixture(self.events[0])
        for bad in ([market,market],[dict(market,last_update=None)],
                    [dict(market,last_update=core.iso(self.t-timedelta(minutes=6)))]):
            event=dict(self.events[0],bookmakers=[dict(key='a',markets=bad)])
            self.assertEqual(prices(event,fx,['a'],self.t),[])
