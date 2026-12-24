"""Run via unittest discover with pgserver, FastAPI and httpx installed."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib.util import find_spec
import json
import ssl
import unittest
from unittest.mock import patch

import test_goal_collector as fixtures
from odds_radar.trial import begin, stop


@unittest.skipUnless(all(find_spec(p) for p in ('pgserver','fastapi','httpx','psycopg_pool')),
                     'install offline Neon test dependencies')
class Scheduled(unittest.TestCase):
    def setUp(self):
        import pgserver
        from odds_radar.cloud import CloudStore
        from goal_radar import neon_offline
        self.adapter = neon_offline
        self.fx = fixtures.Offline()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        server = pgserver.get_server(self.fx.folder/'pg')
        self.addCleanup(server.cleanup)
        self.uri = server.get_uri()
        self.db = CloudStore(self.uri, self.fx.folder/'absent')
        self.addCleanup(self.db.pool.close)
        begin(self.db, lambda:self.fx.t, t5=True, synthetic=True)

    def api(self):
        return fixtures.core.API('synthetic', self.db, ['a','b'], 36, clock=lambda:self.fx.t)

    def event(self, minute):
        slot = fixtures.START + timedelta(minutes=minute)
        return dict(version=1, invocation_id=str(minute), trigger=dict(id='test',type='schedule'),
                    data=dict(scheduled_at=slot.isoformat()))

    def send(self, minute):
        return self.adapter.deliver(self.api(), self.fx.csv, 'test', str(minute), self.event(minute))

    def test_day(self):
        for minute in range(1440):
            self.fx.t = fixtures.START + timedelta(minutes=minute, seconds=minute%12)
            self.assertEqual(self.send(minute), 'active')
        self.fx.t = fixtures.START + timedelta(days=1)
        self.assertEqual(self.send(1440), 'finished')
        report = json.loads(self.db.setting('trial24:report'))
        self.assertEqual(len(report['coverage']), 13)
        self.assertEqual(len(self.fx.paid), 4)
        self.assertEqual(report['status']['confirmed'], 4)

    def test_race_and_stop(self):
        self.send(0)
        self.fx.t = fixtures.K - timedelta(hours=9)
        with ThreadPoolExecutor(4) as pool:
            outcomes = list(pool.map(self.send, [120]*4))
        self.assertCountEqual(outcomes, ['active'] + ['duplicate']*3)
        self.assertEqual(len(self.fx.paid), 1)
        event = dict(self.event(120), invocation_id='another')
        self.assertEqual(self.adapter.deliver(self.api(), self.fx.csv,'test','another',event),'duplicate')
        stop(self.db, self.fx.t)
        self.fx.t = fixtures.K - timedelta(hours=1)
        self.assertEqual(self.send(600), 'finished')
        self.assertEqual(len(self.fx.paid), 1)

    def test_gap(self):
        self.send(0)
        self.fx.t = fixtures.K - timedelta(minutes=10)
        self.assertEqual(self.send(645), 'stale')
        self.send(650)
        self.assertFalse(self.fx.paid)

    def test_ingress(self):
        from fastapi.testclient import TestClient
        from psycopg import OperationalError
        client = TestClient(self.adapter.offline_app('test', self.api, self.fx.csv))
        headers = {'X-Neon-Trigger-Invocation-Id':'0'}
        self.assertEqual(client.post('/tick',json=self.event(0)).status_code,401)
        self.assertEqual(client.post('/tick',json=self.event(1),headers=headers).status_code,403)
        with patch.object(self.db,'connect',side_effect=OperationalError('private')):
            response = client.post('/tick',json=self.event(0),headers=headers)
            self.assertEqual(response.status_code,503)
            self.assertFalse(response.content)
        for _ in range(2):
            self.assertEqual(client.post('/tick',json=self.event(0),headers=headers).status_code,204)

    def test_cold_restart_after_claim(self):
        from odds_radar.cloud import CloudStore
        with patch.object(self.adapter, 'tick', side_effect=RuntimeError('crash')):
            with self.assertRaises(RuntimeError):
                self.send(0)
        self.db.pool.close()
        self.db = CloudStore(self.uri, self.fx.folder/'absent')
        self.addCleanup(self.db.pool.close)
        self.assertEqual(self.send(0), 'duplicate')
        self.fx.t += timedelta(seconds=119)
        self.assertEqual(self.send(1), 'active')

    def test_tls_stop(self):
        with patch('odds_radar.core.urlopen', side_effect=ssl.SSLError):
            self.assertEqual(self.send(0), 'finished')
        self.assertTrue(self.db.setting('trial24:stop'))
        self.assertFalse(self.fx.paid)

    def test_catalogue_cap(self):
        fx = self.fx
        fx.sports = tuple(fixtures.SPORT_TO_LEAGUE)
        fx.events = [dict(fx.events[0], id=code, sport_key=key)
                     for key, code in fixtures.SPORT_TO_LEAGUE.items()]

        def history(url):
            data = fixtures.RAW.split(b'\nD1,', 1)[0] + b'\n'
            return data.replace(b'E0,', fixtures.Path(url).stem.encode()+b',')

        fx.csv = history
        for minute in (0, 120, 600, 645, 655):
            fx.t = fixtures.START + timedelta(minutes=minute)
            self.send(minute)
        rows = fixtures.SnapshotStore(self.db).snapshots()
        self.assertEqual(len(rows), 52)
        self.assertEqual(len(fx.paid), 36)
        self.assertEqual(sum(bool(r['payload']['markets']) for r in rows), 36)
        self.assertTrue(all(r['payload']['statistical'] for r in rows))
