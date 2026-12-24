from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from goal_radar.offline_control import Controller, FakeProvider
from neon_function.stress import simulate, allowed
from odds_radar.core import Store
from odds_radar.trial import STOP, begin


class Safety(TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        self.now = datetime(2027, 3, 27, 22, tzinfo=timezone.utc)
        self.store = Store(path/'trial')
        clock = lambda: self.now
        trial = begin(self.store, clock, synthetic=True)
        self.target = ('project', 'branch', 'trigger', trial['id'])
        self.provider = FakeProvider(self.target)
        self.args = path/'journal', self.target, self.now, clock, self.store, self.provider
        self.c = Controller(*self.args)
        self.identity = ('offline.invalid', 'radar', 'owner', True, self.now+timedelta(hours=1))
        self.auth = self.c.test_login(*self.identity)

    def stop(self):
        return self.c.mobile_stop(*self.auth, 'once', self.target)

    def test_phone(self):
        from fastapi.testclient import TestClient
        from goal_radar.offline_control import mobile_app
        client = TestClient(mobile_app(self.c), base_url='https://owner.invalid')
        body = dict(zip(('project','branch','trigger','trial'), self.target), id='phone')
        headers = {'origin': 'https://owner.invalid', 'x-xsrf-token': self.auth[1]}
        self.assertEqual(client.post('/stop', json=body, headers=headers).status_code, 403)
        client.cookies.set('__Host-owner', self.auth[0])
        self.assertEqual(client.post('/stop', json=body).status_code, 403)
        self.assertEqual(client.post('/stop', json=body, headers=headers).status_code, 204)
        self.assertEqual(client.post('/stop', json=body, headers=headers).status_code, 403)
        self.assertFalse(Controller(*self.args).permits(*self.target[2:]))

    def test_deadline(self):
        self.now += timedelta(hours=24, microseconds=-1)
        self.assertTrue(self.c.permits(*self.target[2:]))
        self.assertFalse(self.c.reconcile())
        self.now += timedelta(microseconds=1)
        self.assertFalse(self.c.permits(*self.target[2:]))
        self.assertTrue(Controller(*self.args).reconcile())
        self.assertEqual(self.store.setting(STOP), self.now.isoformat())
        self.assertTrue(self.provider.disabled)

    def test_binding_and_session(self):
        for i in range(4):
            wrong = list(self.target)
            wrong[i] += 'x'
            self.assertRaises(PermissionError, self.c.mobile_stop, *self.auth, 'once', tuple(wrong))
        self.now += timedelta(minutes=5)
        self.assertRaises(PermissionError, self.stop)
        self.assertFalse(self.provider.disabled)

    def test_login_and_throttle(self):
        for i, bad in enumerate(('fake','other','guest',False,self.now)):
            claims = list(self.identity)
            claims[i] = bad
            self.assertRaises(PermissionError, self.c.test_login, *claims)
        for _ in range(5):
            self.assertRaises(PermissionError, self.c.mobile_stop, self.auth[0], 'bad', 'x', self.target)
        self.assertRaises(PermissionError, self.stop)
        self.now += timedelta(minutes=1)
        self.assertTrue(self.stop())

    def test_race(self):
        def attempt(_):
            try:
                return self.stop()
            except PermissionError:
                return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(attempt, range(4))), 1)
        self.assertRaises(PermissionError, self.stop)
        self.assertEqual(self.provider.writes, 1)

    def test_recovery(self):
        self.provider.failures = 3
        with patch.object(self.store, 'connect', side_effect=OSError):
            self.assertFalse(self.stop())
        self.assertEqual(self.c.status(), (1, 0, 'database,trigger'))
        restarted = Controller(*self.args)
        self.assertFalse(restarted.permits(*self.target[2:]))
        self.assertTrue(restarted.reconcile())
        self.assertTrue(self.store.setting(STOP))
        self.assertEqual(self.provider.writes, 4)

    def test_crash_after_disable(self):
        original = self.provider.disable
        def crash(target):
            original(target)
            raise SystemExit
        with patch.object(self.provider, 'disable', crash):
            self.assertRaises(SystemExit, self.stop)
        self.assertTrue(Controller(*self.args).reconcile())
        self.assertEqual(self.provider.writes, 1)

    def test_false_readback(self):
        with patch.object(self.provider, 'read', return_value=(self.target, False)):
            self.assertFalse(self.stop())
        self.assertEqual(self.c.status(), (1, 0, 'trigger'))


class Stress(TestCase):
    def test_matrix(self):
        for month in (3, 10):
            for rate in (0, 10, 25, 50, 100):
                for failures in (False, True):
                    row = simulate(rate, 4, failures, month)
                    self.assertEqual(row['saved'] + row['missed'], 52)
                    self.assertEqual(row['missed'], 13 if failures else 0)
                    self.assertEqual(row['credits'], 36)
                    self.assertLessEqual(row['peak'], 36)
        self.assertEqual(simulate(0, t5=False)['saved'], 39)
        self.assertEqual(simulate(100)['minutes'], 1444)

    def test_reserve(self):
        self.assertFalse(allowed(11.29, 1))
        self.assertTrue(allowed(11.29, 68.71, True))
        self.assertFalse(allowed(11.29, 68.72, True))
