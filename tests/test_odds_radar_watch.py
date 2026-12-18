"""Offline regression tests for session-independent job state and worker."""
import datetime as dt
import pathlib
import tempfile
import threading
import unittest
from unittest.mock import Mock
from odds_radar import core
from odds_radar.watch import WatchManager, WatchStore

T=dt.datetime(2026,12,18,12,0,tzinfo=core.UTC)
def event(kickoff):
    return {"id":"e1","sport_key":"soccer_test","sport_title":"Test",
            "home_team":"A FC","away_team":"B FC","commence_time":core.iso(kickoff)}

class WatchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=pathlib.Path(self.temp.name)/"test.sqlite"
        self.store=core.Store(self.path)
        self.store.add_event(event(T+dt.timedelta(minutes=50)),T)
        self.manager=WatchManager(self.store)
        self.state=self.manager.state
        self.api=Mock()
        self.api.pilot_snapshot.return_value=("ok",24)
    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()
    def test_persistence_new_session(self):
        token=self.state.start("e1",900,T)
        other=WatchStore(core.Store(self.path))
        self.assertEqual(other.get()["token"],token)
        self.assertEqual(other.get()["event_id"],"e1")
        self.assertEqual(other.get()["interval"],900)
        self.assertEqual(other.get()["enabled"],1)
    def test_one_active_only(self):
        self.state.start("e1",900,T)
        with self.assertRaises(ValueError):
            self.state.start("e1",300,T)
    def test_never_before_window(self):
        self.store.add_event(event(T+dt.timedelta(minutes=61)),T)
        self.state.start("e1",900,T)
        self.assertEqual(self.manager.tick(self.api,lambda:T),"early")
        self.api.pilot_snapshot.assert_not_called()
    def test_no_odds_at_kickoff(self):
        self.state.start("e1",900,T)
        self.assertEqual(self.manager.tick(self.api,lambda:T+dt.timedelta(minutes=50)),"done")
        self.assertFalse(self.state.get()["enabled"])
        self.api.pilot_snapshot.assert_not_called()
    def test_collect_then_respect_interval(self):
        self.state.start("e1",900,T)
        self.assertEqual(self.manager.tick(self.api,lambda:T),"ok")
        self.assertEqual(self.state.get()["last_rows"],24)
        self.store.attempt("pilot:e1",T)
        self.assertEqual(self.manager.tick(self.api,lambda:T+dt.timedelta(minutes=14)),"wait")
        self.assertEqual(self.api.pilot_snapshot.call_count,1)
        self.assertEqual(self.manager.tick(self.api,lambda:T+dt.timedelta(minutes=15)),"ok")
    def test_quota_stops(self):
        self.state.start("e1",900,T)
        self.api.pilot_snapshot.return_value=("quota",0)
        self.assertEqual(self.manager.tick(self.api,lambda:T),"quota")
        self.assertFalse(self.state.get()["enabled"])
        self.assertEqual(self.manager.tick(self.api,lambda:T),"idle")
        self.api.pilot_snapshot.assert_called_once()
    def test_reschedule_stops(self):
        self.state.start("e1",900,T)
        self.store.add_event(event(T+dt.timedelta(minutes=55)),T)
        self.assertEqual(self.manager.tick(self.api,lambda:T),"rescheduled")
        self.assertFalse(self.state.get()["enabled"])
        self.api.pilot_snapshot.assert_not_called()
    def test_stopped_job_not_polled_and_stale_status_ignored(self):
        old=self.state.start("e1",900,T)
        self.state.stop(old,T)
        self.assertEqual(self.manager.tick(self.api,lambda:T),"idle")
        new=self.state.start("e1",300,T)
        self.assertNotEqual(old,new)
        self.assertFalse(self.state.update(old,T,"obsolete",True,42))
        self.assertEqual(self.state.get()["token"],new)
        self.assertIsNone(self.state.get()["last_rows"])
        self.api.pilot_snapshot.assert_not_called()
    def test_worker_progress_without_web_session(self):
        t=core.now()
        self.store.add_event(event(t+dt.timedelta(minutes=30)),t)
        observed=threading.Event()
        def fake_snapshot(ev,interval,clock):
            self.store.attempt("pilot:"+ev["id"],clock())
            observed.set()
            return ("ok",7)
        self.api.pilot_snapshot.side_effect=fake_snapshot
        self.manager.configure(self.api)
        self.manager.start("e1",900)
        self.assertTrue(observed.wait(timeout=3))
        # A fresh object can read configuration while the worker is independent.
        self.assertTrue(WatchStore(core.Store(self.path)).get()["enabled"])
        self.manager.stop(self.state.get()["token"])
        self.manager.close()
        self.assertFalse(self.state.get()["enabled"])
        self.api.pilot_snapshot.assert_called_once()

if __name__=="__main__":
    unittest.main()
