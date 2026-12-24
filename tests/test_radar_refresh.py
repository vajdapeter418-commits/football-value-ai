"""No external calls. Use the actual Radar request, archive and validation paths."""
import json
import tempfile
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit

from goal_radar.adapters import radar_quotes
from goal_radar.core import market_forecast
from goal_radar.sources import event_fixture, prices
from odds_radar import core
from odds_radar.budget import observe
from odds_radar.watch import WatchManager

T = datetime(2027, 2, 15, 15, 45, tzinfo=timezone.utc)
HEADERS = {'x-requests-used':'18', 'x-requests-remaining':'2', 'x-requests-last':'0'}
PATH = 'sports/soccer_epl/odds'


def reply(data, headers):
    result = BytesIO(json.dumps(data).encode())
    result.headers = headers
    return result


class RadarRefresh(TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = core.Store(Path(folder)/'legacy.sqlite')
        self.http = self.enterContext(patch('odds_radar.core.urlopen', side_effect=AssertionError('network')))
        self.api = core.API('mock', self.store, ['a'], 36, clock=lambda:T)
        self.market = dict(key='totals', outcomes=[
            dict(name='Over',point=2.5,price=1.8), dict(name='Under',point=2.5,price=2)])
        self.book = dict(key='a',title='A',last_update=core.iso(T-timedelta(minutes=5)),markets=[self.market])
        self.event = dict(id='x',sport_key='soccer_epl',sport_title='EPL',
                          home_team='A',away_team='B',commence_time=core.iso(T+timedelta(minutes=15)),
                          bookmakers=[self.book])
        self.fx = event_fixture(self.event)

    def test_bookmaker_fallback_survives_storage_and_normalization(self):
        direct, = prices(self.event,self.fx,['a'],T)
        self.assertEqual(direct['source_scope'],'bookmaker')
        self.assertEqual(direct['available_at'],(T-timedelta(minutes=5)).isoformat())
        self.assertEqual(self.store.capture(self.event,T,['a']),2)
        archived, = radar_quotes(self.store,self.fx,T)
        self.assertEqual(market_forecast(archived,self.fx,T),direct | {
            'source':'existing_odds_radar','reference':archived['reference']})
        self.assertEqual(self.store.archive('2027-02-15')[0]['source_scope'],'bookmaker')
        self.assertEqual(self.store.dashboard('2027-02-15')['events'][0]['series'][0]['source_scope'],'bookmaker')
        self.assertFalse(radar_quotes(self.store,self.fx,T+timedelta(seconds=1)))
        self.market['last_update'] = core.iso(T)
        self.assertEqual(prices(self.event,self.fx,['a'],T)[0]['source_scope'],'market')
        self.assertEqual(self.store.capture(self.event,T,['a']),0)
        self.assertEqual(radar_quotes(self.store,self.fx,T)[0]['source_scope'],'bookmaker')

    def test_market_time_not_overridden_and_fallback_has_same_limits(self):
        for level in ('market','bookmaker'):
            for stamp in ('bad',core.iso(T+timedelta(seconds=1)),core.iso(T-timedelta(seconds=301))):
                with self.subTest(level=level,stamp=stamp):
                    self.market.pop('last_update',None)
                    self.book['last_update'] = core.iso(T)
                    (self.market if level=='market' else self.book)['last_update'] = stamp
                    self.assertFalse(prices(self.event,self.fx,['a'],T))
                    self.store.capture(self.event,T,['a'])
                    self.assertFalse(radar_quotes(self.store,self.fx,T))

    def test_legacy_zero_refresh_and_fresh_reuse(self):
        self.store.meta('remaining',0)
        self.http.side_effect = [reply([{'key':'soccer_epl'}],HEADERS),
            reply([],{'x-requests-last':'1'}), reply([],{'x-requests-last':'1'})]
        for _ in range(2):
            self.assertEqual(self.api.request(PATH,{},1),[])
        self.assertIsNone(self.api.request(PATH,{},1))
        self.assertEqual([urlsplit(c.args[0].full_url).path for c in self.http.call_args_list],
                         ['/v4/sports/', '/v4/'+PATH, '/v4/'+PATH])
        self.assertEqual(self.store.used('2027-02-15'),2)
        self.assertEqual(self.store.monthly_budget(T)['left'],0)
        self.assertIn('elfogyott', self.store.setting('state'))

    def test_expired_budget_refreshes_before_paid_request(self):
        observe(self.store,HEADERS,T-timedelta(hours=24))
        self.http.side_effect = [reply([],HEADERS),reply([],{'x-requests-last':'1'})]
        self.assertEqual(self.api.request(PATH,{},1),[])
        self.assertEqual(self.http.call_count,2)
        self.assertEqual(self.store.monthly_budget(T)['left'],1)

    def test_failed_refresh_blocks_spending_and_does_not_stop_watch(self):
        self.store.meta('remaining',1000)
        self.store.add_event(self.event,T)
        manager = WatchManager(self.store)
        self.addCleanup(manager.close)
        manager.state.start('x',300,T)
        self.http.side_effect = TimeoutError()
        self.assertEqual(manager.tick(self.api,lambda:T),'quota_unknown')
        self.assertTrue(manager.state.get()['enabled'])
        self.assertIsNone(self.api.request(PATH,{},1))
        self.http.assert_called_once()
        self.assertEqual(urlsplit(self.http.call_args.args[0].full_url).path,'/v4/sports/')
        self.assertIn('Ismeretlen',self.store.setting('state'))
        self.assertIsNone(self.store.monthly_budget(T)['left'])
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM usage').fetchone()[0],0)

    def test_bad_refresh_responses_are_not_balances(self):
        for data, headers in [({},HEADERS),([] ,{}),([],{'x-requests-remaining':'0'}),
                              ([],dict(HEADERS, **{'x-requests-used':'invalid'}))]:
            with self.subTest(data=data,headers=headers):
                self.store.attempt('quota:sports',T-timedelta(minutes=2))
                self.http.side_effect = [reply(data,headers)]
                self.assertIsNone(self.api.request(PATH,{},1))
                self.assertFalse(self.store.monthly_budget(T)['fresh'])
                self.assertEqual(self.store.used('2027-02-15'),0)

    def test_confirmed_zero_does_not_attempt_paid_call(self):
        self.store.add_event(self.event,T)
        self.http.side_effect = [reply([],dict(HEADERS,**{'x-requests-remaining':'0'}))]
        self.assertEqual(self.api.pilot_snapshot(self.store.due_events(T)[0],clock=lambda:T),('quota',0))
        self.http.assert_called_once()
        self.assertEqual(self.store.used('2027-02-15'),0)

    def test_legacy_schema_reopens_without_claiming_market_precision(self):
        # Build a pre-upgrade SQLite fixture without the new provenance table.
        self.store.capture(self.event,T,['a'])
        with self.store.connect() as db:
            db.execute('DROP TABLE observation_times')
        reopened = core.Store(self.store.path)
        old, = radar_quotes(reopened,self.fx,T)
        self.assertEqual(old['source_scope'],'legacy_unknown')
        self.assertEqual(old['over_odds'],1.8)
        self.book['last_update'] = core.iso(T)
        later = T+timedelta(seconds=1)
        self.assertEqual(reopened.capture(self.event,later,['a']),2)
        new, = radar_quotes(reopened,self.fx,later)
        self.assertEqual(new['source_scope'],'bookmaker')
        self.assertEqual(len(reopened.archive('2027-02-15')),4)
