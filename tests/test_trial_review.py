"""Offline regression tests. No application credentials or remote database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import tempfile
import subprocess
import sys
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import patch

from goal_radar.storage import SnapshotStore
from goal_radar.trial import report, status, tick
from odds_radar.budget import lease, observe, LeaseLost
from odds_radar.core import Store, API, ProviderError
from odds_radar.trial import begin, stop, STOP

START = datetime(2027, 2, 26, 22, 17, tzinfo=timezone.utc)
PATH = 'sports/soccer_epl/odds'
PARAMS = dict(markets='totals', bookmakers='a')


class Review(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.folder/'db')
        self.http = self.enterContext(patch('odds_radar.core.urlopen', side_effect=AssertionError))
        self.t = START

    def clock(self):
        return self.t

    def prepare(self):
        self.state = begin(self.store, self.clock, synthetic=True)
        self.api = API('offline', self.store, ['a'], 36, clock=self.clock)
        self.api.trial_id = self.state['id']
        observe(self.store, {'x-requests-used':'0', 'x-requests-remaining':'100'}, self.t)

    def pay(self, headers, body=b'[]'):
        response = BytesIO(body)
        response.headers = headers
        self.http.side_effect = [response]
        return self.api.request(PATH, PARAMS, 1)

    def test_overrun_after_35_persists_even_with_invalid_body(self):
        self.prepare()
        with lease(self.store, 'trial-loop', self.clock, 900):
            for _ in range(35):
                self.pay({'x-requests-last':'1'})
            with self.assertRaises(ProviderError):
                self.pay({'x-requests-last':'2'}, b'{')
        db = Store(self.store.path)
        self.assertTrue(db.setting(STOP))
        self.assertEqual(tick(API('offline', db, ['a'], 36, clock=self.clock), None), 'finished')
        info = json.loads(db.setting('trial24:report'))['status']
        self.assertEqual((info['confirmed'], info['daily'], info['overrun']), (37, 37, 1))
        self.assertEqual(info['available'], 0)
        self.assertEqual(self.http.call_count, 36)

    def test_stop_blocks_even_with_room(self):
        self.prepare()
        with lease(self.store, 'trial-loop', self.clock, 900):
            self.pay({'x-requests-last':'2'})
        self.t += timedelta(hours=1)
        with lease(self.store, "trial-loop", self.clock, 900):
            self.assertIsNone(self.pay({'x-requests-last':'1'}))
        self.assertEqual(self.http.call_count, 1)

    def test_missing_invalid_and_unknown_cost(self):
        self.prepare()
        with lease(self.store, 'trial-loop', self.clock, 900):
            for params, estimate in [(PARAMS, None), (PARAMS, 0), (dict(PARAMS, markets='unknown'), 1),
                                     (dict(PARAMS, bookmakers=','.join(map(str,range(11)))), 1)]:
                self.assertIsNone(self.api.request(PATH, params, estimate))
            self.http.assert_not_called()
            for h in [{}, {'x-requests-last':'-1'}, {'x-requests-last':'1.5'}, {'x-requests-last':'²'}]:
                self.pay(h)
        info = status(self.store, self.state, self.t)
        self.assertEqual((info['confirmed'], info['uncertain']), (0, 4))

    def register(self):
        self.prepare()
        log = SnapshotStore(self.store)
        for day in (27, 28):
            fx = dict(id=str(day), league='E0', season='2026/27', home='A', away='B',
                      kickoff=START.replace(day=day, hour=22, minute=30).isoformat())
            log.register(fx, automated=True, clock=self.clock)

    def test_midnight_and_expiry_inside_window(self):
        self.register()
        self.t += timedelta(days=1)
        self.assertEqual(tick(self.api, None), 'finished')
        data = json.loads(self.store.setting('trial24:report'))
        counts = data['counts']
        self.assertEqual(counts, json.loads(self.store.setting('trial24:counts')))
        self.assertEqual((counts['missed'], counts['interrupted'], counts['outside']), (2,1,3))
        self.assertEqual(counts['registered'], 2)
        self.assertIsNone(data['evaluation']['phase_coverage']['T-15']['coverage'])

    def test_stop_time_survives_late_report(self):
        self.register()
        stop(self.store, START + timedelta(hours=12))
        data = report(self.store, self.state, START + timedelta(days=2))
        c = data['counts']
        self.assertEqual((c['missed'], c['interrupted'], c['outside']), (1,2,3))

    @skipUnless(find_spec('pgserver'), 'requires disposable PostgreSQL')
    def test_postgres_workers(self):
        import pgserver
        from psycopg import OperationalError
        from odds_radar.cloud import CloudStore
        server = pgserver.get_server(self.folder/'pg')
        self.addCleanup(server.cleanup)
        self.store, other = [CloudStore(server.get_uri(), self.folder/'absent') for _ in range(2)]
        for db in (self.store, other):
            self.addCleanup(db.pool.close)
        self.prepare()

        def contender():
            return tick(API('offline', other, ['a'], 36, clock=self.clock), None)

        # Abrupt process exit bypasses normal owner-checked release.
        subprocess.run([sys.executable, '-c', """
import os, sys
from datetime import datetime
from odds_radar.budget import lease
from odds_radar.cloud import CloudStore
db = CloudStore(sys.argv[1], sys.argv[2])
with lease(db, 'trial-loop', lambda:datetime.fromisoformat(sys.argv[3]), 900) as ok:
    os._exit(0 if ok else 1)
""", server.get_uri(), str(self.folder/'absent'), self.t.isoformat()], check=True, timeout=30)
        self.assertEqual(contender(), 'busy')
        self.t += timedelta(seconds=901)
        key = 'lease:trial-loop'
        with ThreadPoolExecutor(1) as pool, patch('odds_radar.budget.renewal_interval', return_value=.02):
            with lease(self.store, 'trial-loop', self.clock, 900) as claimed, \
                    lease(self.store, 'goal-worker', self.clock, 900):
                self.assertTrue(claimed)
                original = json.loads(other.setting(key))
                for _ in range(4):
                    self.t += timedelta(seconds=300)
                    timeout = monotonic() + 4
                    while any(json.loads(other.setting(k))['until'] < self.t.timestamp()+900
                              for k in (key, 'lease:goal-worker')):
                        self.assertLess(monotonic(), timeout)
                        sleep(.01)
                    self.assertEqual(pool.submit(contender).result(), 'busy')
                self.assertGreater(self.t.timestamp(), original['until'])
                self.assertEqual(original['owner'], json.loads(other.setting(key))['owner'])
                replacement = json.dumps(dict(owner='replacement', until=self.t.timestamp()+900))
                pool.submit(other.meta, key, replacement).result()
                sleep(.06)
                with self.assertRaises(LeaseLost):
                    self.api.request(PATH, PARAMS, 1)
                with self.assertRaises(LeaseLost):
                    self.store.meta('stale', 1)
            self.assertEqual(other.setting(key), replacement)
            self.assertFalse(other.setting('stale'))
            # A crashed worker leaves its claim behind until expiry.
            self.t += timedelta(seconds=901)
            with lease(other, 'trial-loop', self.clock, 900) as acquired:
                self.assertTrue(acquired)
                self.assertNotEqual(json.loads(other.setting(key))['owner'], 'replacement')
                original_connect = self.store.connect
                # Drop the real connection after reservation, just before dispatch.
                from odds_radar.trial import record_attempt
                disconnect = False

                def recorded(*args):
                    nonlocal disconnect
                    result = record_attempt(*args)
                    disconnect = True
                    return result

                @contextmanager
                def disconnected():
                    with original_connect() as db:
                        if disconnect:
                            db.conn.close()
                        yield db

                with patch('odds_radar.trial.record_attempt', recorded), \
                        patch.object(self.store, 'connect', disconnected), self.assertRaises(OperationalError):
                    self.api.request(PATH, PARAMS, 1)
        self.http.assert_not_called()
        self.assertEqual(status(other, self.state, self.t)['uncertain'], 1)

    def test_mobile_panel_renders_final_counts(self):
        from streamlit.testing.v1 import AppTest
        self.register()
        self.t += timedelta(days=1)
        tick(self.api, None)
        app = AppTest.from_string(
            "from goal_radar.ui import trial_panel\nfrom odds_radar.core import Store\n"
            f"trial_panel(Store({str(self.store.path)!r}))").run(timeout=20)
        self.assertFalse(app.exception)
        output = ' '.join(x.value for x in app.markdown)
        for label in ('kimaradt 2', 'megszakadt 1', 'Időszakon kívül 3', '0.0%'):
            self.assertIn(label, output)

    def test_http_error_charge(self):
        from urllib.error import HTTPError
        self.prepare()
        self.http.side_effect = HTTPError(PATH, 429, 'limit', {'x-requests-last':'3'}, BytesIO())
        with lease(self.store, 'trial-loop', self.clock, 900), self.assertRaises(ProviderError):
            self.api.request(PATH, PARAMS, 1)
        self.assertTrue(self.store.setting(STOP))
        self.assertEqual(status(self.store, self.state, self.t)['confirmed'], 3)

    def test_unexpected_charge_on_free_route(self):
        self.prepare()
        response = BytesIO(b'[]')
        response.headers = {'x-requests-last': '1'}
        self.http.side_effect = [response]
        with lease(self.store, 'trial-loop', self.clock, 900):
            self.api.request('sports/', {})
            self.assertIsNone(self.api.request(PATH, PARAMS, 1))
        self.assertTrue(self.store.setting(STOP))
        self.assertEqual(status(self.store, self.state, self.t)['confirmed'], 1)
        self.http.assert_called_once()
