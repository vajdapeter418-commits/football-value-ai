"""Goal-market backtest in the real Streamlit runtime, offline CSV fixtures."""
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest


class CorrectScoreRuntimeTests(unittest.TestCase):
    def run_backtest(self, count):
        st.cache_data.clear()
        self.addCleanup(st.cache_data.clear)
        csv = 'Div,Date,HomeTeam,AwayTeam,FTHG,FTAG\n' + ''.join(
            f'E0,{date(2025,8,1)+timedelta(days=i):%d/%m/%Y},A,B,1,1\n'
            for i in range(count))
        with patch('urllib.request.urlopen', side_effect=lambda *a, **k: BytesIO(csv.encode())):
            app = AppTest.from_file(str(Path(__file__).parents[1] / 'streamlit_app.py')).run()
            self.assertFalse(app.exception)
            next(b for b in app.button if b.label == 'Visszateszt indítása').click().run()
            self.assertFalse(app.exception)
            return app

    def test_backtest_renders_goal_metrics(self):
        app = self.run_backtest(80)
        metrics = {m.label: m.value for m in app.metric}
        self.assertEqual(metrics['Tesztelt mérkőzések'], '20')
        self.assertNotIn('Első tipp találati aránya', metrics)
        self.assertTrue(any('Modell Brier' in list(df.value.columns) for df in app.dataframe))
        self.assertTrue(any('akkori szolgáltatói elérhetőségét' in c.value for c in app.caption))

    def test_select_league_changes_teams_and_backtest(self):
        from league_data import LEAGUES
        st.cache_data.clear()
        self.addCleanup(st.cache_data.clear)
        def response(request,*args,**kwargs):
            url=request.full_url
            code="I1" if url.endswith("/I1.csv") else "E0"
            teams="Inter,Lazio" if code=="I1" else "Arsenal,Chelsea"
            body="Div,Date,HomeTeam,AwayTeam,FTHG,FTAG\n"+"".join(
                f"{code},{date(2026,8,1)+timedelta(days=i):%d/%m/%Y},{teams},2,1\n"
                for i in range(80))
            return BytesIO(body.encode())
        with patch("urllib.request.urlopen",side_effect=response):
            app=AppTest.from_file(str(Path(__file__).parents[1]/"streamlit_app.py")).run()
            self.assertFalse(app.exception)
            league=next(x for x in app.selectbox if x.label=="Bajnokság")
            self.assertEqual(len(league.options),len(LEAGUES))
            league.set_value("I1").run()
            self.assertFalse(app.exception)
            self.assertEqual(next(x for x in app.selectbox if x.label=="Hazai csapat").options,["Inter","Lazio"])
            self.assertFalse(any("Fantasy Premier League" in x.value for x in app.caption))
            next(b for b in app.button if b.label=="Visszateszt indítása").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(next(m.value for m in app.metric if m.label=="Tesztelt mérkőzések"),"20")

    def test_warmup_only_does_not_render_invalid_percentages(self):
        app = self.run_backtest(20)
        metrics = {m.label: m.value for m in app.metric}
        self.assertEqual(metrics['Tesztelt mérkőzések'], '0')
        self.assertNotIn('Első tipp találati aránya', metrics)
        self.assertTrue(any('Még nincs elég adat' in x.value for x in app.info))


if __name__ == '__main__':
    unittest.main()
