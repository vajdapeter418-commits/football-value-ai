import datetime as dt
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from odds_radar import core as radar

T=dt.datetime(2026,12,18,18,0,tzinfo=radar.UTC)
BOOKS=("pinnacle","williamhill")
def event(kickoff,price=2.1,source=None):
    return {"id":"e1","sport_key":"soccer_test","sport_title":"Test",
            "home_team":"A FC","away_team":"B FC","commence_time":radar.iso(kickoff),
            "bookmakers":[{"key":"pinnacle","title":"Pinnacle","markets":[
                {"key":"h2h","last_update":radar.iso(source or T-dt.timedelta(seconds=30)),"outcomes":[
                    {"name":"A FC","price":price},{"name":"Draw","price":3.4},{"name":"B FC","price":3.6}]},
                {"key":"btts","last_update":radar.iso(source or T-dt.timedelta(seconds=30)),
                    "outcomes":[{"name":"Yes","price":price},{"name":"No","price":1.9}]},
                {"key":"totals","outcomes":[{"name":"Over","point":2.5,"price":1.9},
                    {"name":"Under","point":2.5,"price":1.9},{"name":"Over","point":3.5,"price":4.0}]},
                {"key":"alternate_totals","outcomes":[{"name":"Over","point":1.5,"price":1.4},
                    {"name":"Under","point":1.5,"price":3.1}]}]},
                {"key":"unwanted","title":"Other","markets":[{"key":"h2h","outcomes":[{"name":"Draw","price":3.3}]}]}]}

class RadarTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=radar.Store(pathlib.Path(self.temp.name)/"test.sqlite")
    def tearDown(self):
        self.temp.cleanup()
    def test_strict_window(self):
        for minutes,expected in [(61,False),(60,True),(1,True),(0,False),(-1,False)]:
            self.assertEqual(radar.within_window(T+dt.timedelta(minutes=minutes),T),expected)
    def test_requested_markets_only(self):
        rows=radar.normalized_rows(event(T+dt.timedelta(minutes=60)),T,BOOKS)
        self.assertEqual(len(rows),7)
        self.assertEqual({row[3] for row in rows},{"BTTS","Gól 2.5","Gól 3.5","Gól 1.5 (alternatív)"})
        self.assertTrue(all(row[1]=="pinnacle" for row in rows))
    def test_old_archive_retained_and_45_allowed(self):
        ev=event(T+dt.timedelta(minutes=60))
        self.store.add_event(ev,T)
        with self.store.connect() as db:
            db.execute("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?)",
                       ("e1","pinnacle","Pinnacle","1X2","1",2.0,radar.iso(T),None,ev["commence_time"]))
        ev["bookmakers"][0]["markets"][3]["outcomes"].extend([
            {"name":"Under","point":4.5,"price":1.2},{"name":"Over","point":5.5,"price":4.0}])
        self.store.capture(ev,T,BOOKS)
        archive=self.store.archive("2026-12-18")
        self.assertEqual(sum(r["market"]=="1X2" for r in archive),1)
        self.assertIn("Gól 4.5 (alternatív)",{r["market"] for r in archive})
        self.assertNotIn("Gól 5.5 (alternatív)",{r["market"] for r in archive})
    def test_no_live_or_early_odds(self):
        for minutes in (61,0,-1):
            self.assertEqual(self.store.capture(event(T+dt.timedelta(minutes=minutes)),T,BOOKS),0)
    def test_invalid_source_timestamp(self):
        rows=radar.normalized_rows(event(T+dt.timedelta(minutes=15),source=T+dt.timedelta(seconds=1)),T,BOOKS)
        self.assertFalse(any(row[3]=="BTTS" for row in rows))
    def test_dup_and_move(self):
        kickoff=T+dt.timedelta(minutes=60)
        self.assertEqual(self.store.capture(event(kickoff,2.1),T,BOOKS),7)
        self.assertEqual(self.store.capture(event(kickoff,2.1),T,BOOKS),0)
        self.store.capture(event(kickoff,1.8),T+dt.timedelta(minutes=20),BOOKS)
        self.store.capture(event(kickoff,1.95),T+dt.timedelta(minutes=40),BOOKS)
        series=self.store.dashboard("2026-12-18")["events"][0]["series"]
        home=next(s for s in series if s["market"]=="BTTS" and s["outcome"]=="Igen")
        self.assertEqual(home["samples"],3)
        self.assertAlmostEqual(home["change"],(1.95/2.1-1)*100)
        self.assertTrue(home["reversal"])
    def test_kickoff_reschedule_separates_series(self):
        self.store.capture(event(T+dt.timedelta(minutes=60)),T,BOOKS)
        self.store.add_event(event(T+dt.timedelta(minutes=90)),T+dt.timedelta(minutes=1))
        self.assertEqual(self.store.dashboard("2026-12-18")["events"][0]["series"],[])
    def test_budget_persistent(self):
        n=self.store.reserve("league",2,3,T)
        self.assertIsNotNone(n)
        self.assertIsNone(self.store.reserve("league2",2,3,T))
        self.store.finish(n,1,"ok")
        self.assertIsNotNone(self.store.reserve("league2",2,3,T))
        self.assertEqual(self.store.used("2026-12-18"),3)
        self.assertIsNotNone(self.store.reserve("next",2,3,T+dt.timedelta(days=1)))
    def test_due_and_discovery(self):
        self.store.add_event(event(T+dt.timedelta(minutes=61)),T)
        self.assertEqual(self.store.due_events(T),[])
        self.assertEqual(len(self.store.due_events(T+dt.timedelta(minutes=1))),1)
        self.store.attempt("e1",T)
        self.assertFalse(self.store.due("e1",300,T+dt.timedelta(seconds=299)))
        self.assertTrue(self.store.due("e1",300,T+dt.timedelta(seconds=300)))
    def test_local_day_dst(self):
        a,b=radar.day_bounds("2026-03-29")
        self.assertEqual((b-a).total_seconds(),23*3600)
    def test_conflicting_prices_skipped(self):
        ev=event(T+dt.timedelta(minutes=60))
        ev["bookmakers"][0]["markets"][1]["outcomes"].append({"name":"Yes","price":2.9})
        rows=radar.normalized_rows(ev,T,BOOKS)
        self.assertFalse(any(row[3]=="BTTS" and row[4]=="Igen" for row in rows))
    def test_bulk_calls_groups_and_limits(self):
        api=radar.API("dummy",self.store,BOOKS,16)
        with patch.object(api,"request",return_value=[]) as req:
            api.bulk("soccer_test",[{"id":"e1"},{"id":"e2"}])
            self.assertEqual(req.call_args.args[1]["eventIds"],"e1,e2")
            self.assertEqual(req.call_args.kwargs["estimate"],1)
            self.assertEqual(req.call_args.args[1]["markets"],"totals")
            api.alternate({"sport":"soccer_test","id":"e1"})
            self.assertEqual(req.call_args.args[1]["markets"],"alternate_totals,btts")
            self.assertEqual(req.call_args.kwargs["estimate"],2)
    def test_demo_label(self):
        radar.make_demo(self.store)
        self.assertTrue(self.store.setting("mode").startswith("DEMO"))
    def test_league_discovery_filter(self):
        api=radar.API("dummy",self.store,BOOKS,16)
        with patch.object(api,"request",return_value=[{"key":"soccer_epl","active":True},
                {"key":"soccer_spain","active":True},{"key":"basketball_nba","active":True},
                {"key":"soccer_outright","active":True,"has_outrights":True},
                {"key":"soccer_inactive","active":False}]):
            self.assertEqual(api.league_list(),["soccer_epl","soccer_spain"])


class PilotTests(unittest.TestCase):
    setUp = RadarTests.setUp
    tearDown = RadarTests.tearDown
    def test_pilot_one_call_deduplicated_and_cost_bound(self):
        ev=event(T+dt.timedelta(minutes=59))
        self.store.add_event(ev,T)
        selected=self.store.due_events(T)[0]
        api=radar.API("dummy",self.store,BOOKS,36)
        with patch.object(api,"request",return_value=ev) as req:
            self.assertEqual(api.pilot_snapshot(selected,300,lambda:T),("ok",7))
            self.assertEqual(req.call_args.kwargs["estimate"],3)
            self.assertEqual(req.call_args.args[1]["markets"],"totals,alternate_totals,btts")
            self.assertEqual(api.pilot_snapshot(selected,300,lambda:T),("wait",0))
            self.assertEqual(req.call_count,1)
    def test_pilot_no_late_response(self):
        ev=event(T+dt.timedelta(seconds=1))
        self.store.add_event(ev,T)
        api=radar.API("dummy",self.store,BOOKS,36)
        times=iter([T,T+dt.timedelta(seconds=2)])
        with patch.object(api,"request",return_value=ev):
            self.assertEqual(api.pilot_snapshot(self.store.due_events(T)[0],300,lambda:next(times)),("outside_window",0))
    def test_pilot_mismatched_response(self):
        ev=event(T+dt.timedelta(minutes=59))
        self.store.add_event(ev,T)
        bad=dict(ev,away_team="Different")
        api=radar.API("dummy",self.store,BOOKS,36)
        with patch.object(api,"request",return_value=bad):
            self.assertEqual(api.pilot_snapshot(self.store.due_events(T)[0],300,lambda:T),("mismatch",0))

if __name__=="__main__":
    unittest.main()
