"""Offline cross-league fixtures and archival isolation."""
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import unittest
from unittest.mock import patch

from league_data import LEAGUES, SPORT_TO_LEAGUE, source_url
from streamlit_app import feldolgozas, letoltes, becsles
from goal_markets import chronological_backtest, summarize
from forecast_journal import Journal
from forecast_cloud import empty_state, evaluate_goals, validate_state


def sample(code, home="A", away="B", score="2,1", count=80):
    return ("Div,Date,HomeTeam,AwayTeam,FTHG,FTAG\n" + "".join(
        f"{code},{date(2026,8,1)+timedelta(days=i):%d/%m/%Y},{home},{away},{score}\n"
        for i in range(count))).encode()


class LeagueDataTests(unittest.TestCase):
    def test_registry_and_url(self):
        self.assertEqual(list(LEAGUES), ["E0","E1","D1","D2","I1","I2","SP1","SP2","F1","F2","N1","P1","T1"])
        self.assertEqual(len(SPORT_TO_LEAGUE), 13)
        for code, league in LEAGUES.items():
            self.assertEqual(SPORT_TO_LEAGUE[league.sport], code)
            self.assertEqual(source_url("2627", code), f"https://www.football-data.co.uk/mmz4281/2627/{code}.csv")
            self.assertEqual(source_url("2526", code), f"https://www.football-data.co.uk/mmz4281/2526/{code}.csv")
            self.assertEqual(len(feldolgozas(sample(code), code)), 80)

    def test_invalid_league_and_season_do_not_form_request(self):
        for season, league in [("2627","../E0"), ("2628","E0"), ("xx","E0"), ("../../","E0"), (2627,"E0")]:
            with self.subTest(season=season, league=league), self.assertRaises(ValueError):
                source_url(season, league)

    def test_mixed_leagues_do_not_mix_even_identical_teams(self):
        epl=sample("E0", score="4,3")
        serie=sample("I1", score="1,1")
        mixed=epl + serie.split(b"\n",1)[1]
        for code, raw in [("E0",epl),("I1",serie)]:
            selected=feldolgozas(mixed,code)
            self.assertEqual(selected,feldolgozas(raw,code))
            rows, skipped=chronological_backtest(selected,becsles)
            self.assertEqual((len(rows),skipped),(20,60))
            self.assertEqual(len(summarize(rows)),5)
        self.assertNotEqual(becsles(feldolgozas(mixed,"E0"),"A","B")[1:3],
                            becsles(feldolgozas(mixed,"I1"),"A","B")[1:3])
        with self.assertRaises(ValueError): feldolgozas(mixed,"D1")

    def test_unfinished_and_legacy_encoded_rows(self):
        raw=sample("T1",home="Fenerbahçe").decode().encode("cp1252")+b"T1,25/12/2026,A,B,,\n"
        self.assertEqual(len(feldolgozas(raw,"T1")),80)
        self.assertEqual(feldolgozas(raw,"T1")[0][0],"Fenerbahçe")

    def test_download_routes_to_requested_league_and_season(self):
        # Unwrap cache to exercise the exact source request in both environments.
        fetch=getattr(letoltes,"__wrapped__",letoltes)
        with patch("streamlit_app.urlopen",return_value=BytesIO(sample("D2"))) as urlopen:
            matches=fetch("2526","D2")
        self.assertEqual(len(matches),80)
        self.assertEqual(urlopen.call_args.args[0].full_url,source_url("2526","D2"))

    def test_journal_preserves_old_hash_and_filters_evaluation(self):
        clock=datetime(2026,10,24,12,tzinfo=timezone.utc)
        common=dict(home="A",away="B",season="2026/27",kickoff=clock+timedelta(days=1))
        j=Journal(":memory:")
        self.addCleanup(j.close)
        with patch("forecast_journal.now",return_value=clock):
            old=j.capture(sample("E0"),fixture_id="one",source_url=source_url("2627","E0"),**common)
            with self.assertRaises(ValueError):
                j.capture(sample("I1"),fixture_id="two",league="I1",source_url=source_url("2627","E0"),**common)
            with self.assertRaises(ValueError):
                j.capture(sample("E0"),fixture_id="two",league="I1",source_url=source_url("2627","I1"),**common)
            with self.assertRaises(ValueError):
                j.capture(sample("I1"),fixture_id="one",league="I1",source_url=source_url("2627","I1"),**common)
            second=j.capture(sample("I1"),fixture_id="two",league="I1",source_url=source_url("2627","I1"),**common)
            with self.assertRaises(ValueError):
                j.capture(sample("I1"),fixture_id="three",league="I1",source_url=source_url("2627","I1"),**common)
        state=empty_state()
        state["journal"]=j.export()
        self.assertEqual(state["journal"]["entries"][0]["entry_hash"],old["entry_hash"])
        self.assertEqual(state["journal"]["entries"][1]["previous_hash"],old["entry_hash"])
        self.assertEqual(second["payload"]["fixture"]["league"],"I1")
        validate_state(state)
        self.assertEqual(evaluate_goals(state,league="E0")["pending"],1)
        self.assertEqual(evaluate_goals(state,league="I1")["pending"],1)
        self.assertEqual(evaluate_goals(state,league="D1")["pending"],0)
        self.assertEqual(evaluate_goals(state)["pending"],2)


if __name__ == "__main__":
    unittest.main()
