import math
from datetime import date, timedelta
import unittest
from goal_markets import probabilities, outcomes, display_rows, chronological_backtest, summarize


class Goals(unittest.TestCase):
    def test_known_probabilities_and_complements(self):
        p = probabilities(1,1)
        self.assertAlmostEqual(p["1.5 gól felett"],1-3*math.exp(-2))
        self.assertAlmostEqual(p["2.5 gól felett"],1-5*math.exp(-2))
        self.assertAlmostEqual(p["Mindkét csapat szerez gólt"],(1-math.exp(-1))**2)
        self.assertEqual([r["Felett (%)"]+r["Alatt (%)"] for r in display_rows(1,1)], [100]*4)
        self.assertGreater(p["1.5 gól felett"],p["4.5 gól felett"])
        for x in (0,-1,float("nan"),21):
            with self.assertRaises(ValueError):
                probabilities(x,1)
        for h,a in ((.1,.1),(20,20),(1.2,2.1)):
            self.assertTrue(all(0 <= v <= 1 for v in probabilities(h,a).values()))

    def test_labels(self):
        self.assertEqual(outcomes(1,1)["2.5 gól felett"],0)
        self.assertEqual(outcomes(2,1)["2.5 gól felett"],1)
        self.assertEqual(outcomes(4,0)["Mindkét csapat szerez gólt"],0)
        self.assertEqual(outcomes(1,1)["Mindkét csapat szerez gólt"],1)

    def test_backtest_no_same_day_or_future_leak(self):
        rows=[("A","B",1,1,date(2025,8,1)+timedelta(days=i)) for i in range(65)]
        def estimate(past, h, a):
            return None, sum(m[2] for m in past)/len(past), 1, len(past), len(past)
        result, skip = chronological_backtest(rows, estimate)
        self.assertEqual(skip,60)
        self.assertEqual(len(result),5)
        change=rows[:-1]+[("A","B",8,8,rows[-1][4])]
        modified,_=chronological_backtest(change,estimate)
        self.assertEqual(result[-1]["probs"],modified[-1]["probs"])
        self.assertEqual(result[-1]["baseline"],modified[-1]["baseline"])
        self.assertNotEqual(result[-1]["actual"],modified[-1]["actual"])
        self.assertEqual(len(summarize(result)),5)
        self.assertEqual(chronological_backtest([],estimate),([],0))
