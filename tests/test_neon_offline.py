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
        self.server = server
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

    def test_adaptive_day(self):
        dispatch = self.adapter.AdaptiveDelivery('test', self.api, self.fx.csv)
        accesses = []
        awake_until = awake = wakes = 0
        for minute in range(1441):
            if minute == 97:  # Evict the function instance during database sleep.
                dispatch = self.adapter.AdaptiveDelivery('test', self.api, self.fx.csv)
            self.fx.t = fixtures.START + timedelta(minutes=minute, seconds=12)
            if minute == 600:
                self.fx.t += timedelta(seconds=60)
                self.assertEqual(dispatch('600', self.event(600)), 'stale')
                continue
            outcome = dispatch(str(minute), self.event(minute))
            if outcome == 'idle':
                continue
            accesses.append(minute)
            wakes += minute >= awake_until
            awake += min(5, minute + 5 - awake_until)
            awake_until = minute + 5
            if minute == 601:
                self.assertEqual(dispatch('601', self.event(601)), 'duplicate')
        self.assertEqual(outcome, 'finished')
        self.assertEqual(len(self.fx.paid), 4)
        self.assertLess(len(accesses), 120)
        self.assertLess(awake, 480)
        self.assertGreater(wakes, 24)
        self.assertIn(97, accesses)
        self.assertEqual(json.loads(self.db.setting('trial24:report'))['counts']['missed'], 0)

    def test_dst_and_optional_window(self):
        from datetime import datetime, timezone
        from goal_radar.cadence import next_check
        from goal_radar.core import windows
        for month, day, hour in ((3, 28, 6), (10, 31, 7)):
            kickoff = datetime(2027, month, day, 16, tzinfo=timezone.utc)
            from odds_radar.core import day_bounds
            midnight, tomorrow = day_bounds(kickoff.date().isoformat())
            self.assertEqual((tomorrow - midnight).total_seconds() / 3600,
                             23 if month == 3 else 25)
            morning = windows(kickoff)['morning'][0]
            self.assertEqual(morning.hour, hour)
            for start, finish in windows(kickoff, True).values():
                now = start - timedelta(minutes=2)
                self.assertEqual(next_check(now, kickoff, kickoff, [kickoff], True), start)
                self.assertEqual(next_check(start, kickoff, kickoff, [kickoff], True),
                                 start + timedelta(minutes=1))
            self.assertEqual(next_check(kickoff-timedelta(minutes=7), kickoff,
                                        kickoff, [kickoff], False), kickoff)

    def test_inactive_package(self):
        from fastapi.testclient import TestClient
        import subprocess
        import sys
        from neon_function.stage import stage
        from neon_function.main import app, LIVE_APPROVED
        target = self.fx.folder / 'package'
        stage(target)
        subprocess.run([sys.executable, '-c',
                        'import main, sys, odds_radar.cloud; from goal_radar.model import estimator; '
                        'estimator(); assert "streamlit" not in sys.modules'],
                       cwd=target, check=True)
        self.assertIs(LIVE_APPROVED, False)
        client = TestClient(app)
        self.assertEqual(client.post('/tick', json=self.event(0)).status_code, 403)
        self.assertEqual(client.post('/stop').status_code, 404)
        with patch.object(self.db, 'connect', side_effect=AssertionError):
            client = TestClient(self.adapter.offline_app('other', self.api, self.fx.csv))
            self.assertEqual(client.post('/tick', json=self.event(0),
                             headers={'X-Neon-Trigger-Invocation-Id':'0'}).status_code, 403)

    def test_owner_stop_and_pg_restart(self):
        import pgserver
        from streamlit.testing.v1 import AppTest
        from odds_radar.cloud import CloudStore
        from odds_radar.trial import STOP
        from goal_radar import emergency
        from goal_radar.trial import read
        self.send(0)
        code = 'synthetic-owner-only'
        self.enterContext(patch('odds_radar_ui.secret',
                                side_effect=lambda key: code if key == 'RADAR_OFFLINE_OWNER' else ''))
        app = AppTest.from_string(
            "import streamlit as st\nfrom goal_radar.ui import trial_panel\n"
            "trial_panel(st.session_state.db)")
        app.session_state.db = self.db
        app.run(timeout=20)

        def submit(password, confirm):
            app.text_input[0].set_value(password)
            app.checkbox[0].set_value(confirm)
            app.button[0].click().run(timeout=20)
            self.assertFalse(app.exception)

        submit(code, False)
        self.assertTrue(app.warning)
        submit('wrong', True)
        self.assertTrue(app.error)
        with patch.object(emergency, 'persist', side_effect=RuntimeError('secret')):
            submit(code, True)
            self.assertIn('nem igazolható', app.error[0].value)
        self.assertFalse(self.db.setting(STOP))
        submit(code, True)
        stamp = self.db.setting(STOP)
        self.assertTrue(stamp)
        self.assertEqual(app.metric[0].value, 'Leállítva')
        self.db.pool.close()
        old = self.server.get_pid()
        pgserver.pg_ctl(['-w', 'stop'], pgdata=self.server.pgdata)
        self.server.ensure_postgres_running()
        self.assertNotEqual(old, self.server.get_pid())
        self.db = CloudStore(self.uri, self.fx.folder/'absent')
        self.addCleanup(self.db.pool.close)
        emergency.persist(self.db, read(self.db)['id'], code)
        self.assertEqual(self.db.setting(STOP), stamp)
        self.fx.t += timedelta(minutes=120)
        self.assertEqual(self.send(120), 'finished')
        self.assertFalse(self.fx.paid)
