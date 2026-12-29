from dataclasses import replace
from datetime import datetime, timedelta, timezone
import socket
import unittest
from unittest.mock import patch

from goal_radar.fake_drop import (
    Quote, Comparison, parse_alert, evaluate, move, utc,
)

T = datetime(2026, 12, 29, 19, 0, tzinfo=timezone.utc)

def message(was="2.50  2.10  1.77", now="2.50  1.80🔴  2.09🔵",
            date="29 Dec 19:30 UTC", match="Hull vs Leeds", title="Total: 2.50"):
    return f"""AsianOdds Dropping Odds FREE
🔴 {match}
🏆 England: Premier League
🕒 {date}
{title}
⏱️ last 2 min
──────────────────
Line   O    U
──────────────────
Was  {was}
Now  {now}
──────────────────
🔗 View on AsianOdds
"""

def alert(raw=None,t=T,**kw):
    return parse_alert(raw or message(), t, full_time_confirmed=kw.pop("confirmed", True),
                       source_reference=kw.pop("reference","test fixture"), **kw)

def verify(a, **kwargs):
    return evaluate(a, as_of=kwargs.pop("as_of", a.observed), **kwargs)

def comp(a, **kw):
    base = Comparison("TotalCorner", "manual ref", "Book A", a.fixture,
                      a.previous_time, a.observed, a.before, a.after, True)
    return replace(base, **kw)


class FakeDropTests(unittest.TestCase):
    def test_screenshot_total_jump(self):
        a = alert(message("2.25 1.83 2.07", "4.00 1.89🔵 1.93🔴",
                          title="1x2 (1): 4.69 ↓ 1.69 (-81.3%)"))
        r = verify(a)
        self.assertEqual(r["status"],"ANOMALY")
        self.assertIn("LARGE_LINE_SHIFT",r["flags"])
        self.assertIsNone(r["movement"])
        self.assertIsNone(r["direction"])

    def test_everton_reversal(self):
        raw = message("4.00 1.98 1.85", "3.00 1.95🔴 1.93🔵",
                      match="Everton vs Manchester City", date="29 Dec 20:15 UTC")
        a = alert(raw,t=T-timedelta(minutes=71))
        b = alert(message("3.00 1.94 1.94","4.00 1.96🔵 1.86🔴",
                          match="Everton vs Manchester City",date="29 Dec 20:15 UTC"))
        self.assertIn("REVERSAL",verify(b,history=[a])["flags"])

    def test_same_other_line_not_25(self):
        r=verify(alert(message("3.00 2.10 1.77","3.00 1.80 2.09")))
        self.assertEqual(r["status"],"NON_COMPARABLE")
        self.assertIsNone(r["movement"])

    def test_quarter_line_change(self):
        r=verify(alert(message("2.50 2.10 1.77","2.75 1.80 2.09")))
        self.assertEqual(r["status"],"NON_COMPARABLE")

    def test_huge_headline_ignored(self):
        r=verify(alert(message(title="1x2 (1): 5.21 ↓ 1.83 (-80.4%)")))
        self.assertEqual(r["status"],"UNCONFIRMED")
        self.assertAlmostEqual(r["movement"]["over_drop"],(2.10-1.80)/2.10)
        self.assertGreater(r["movement"]["p_over_delta"],0.04)

    def test_under_direction(self):
        a=alert(message("2.50 1.77 2.10","2.50 2.09 1.80"))
        self.assertEqual(verify(a)["direction"],"under")

    def test_two_sides_shorten(self):
        r=verify(alert(message("2.50 2.20 2.10","2.50 1.80 1.95")))
        self.assertEqual(r["status"],"ANOMALY")
        self.assertIn("BOTH_ODDS_SHORTEN",r["flags"])

    def test_tiny_move(self):
        r=verify(alert(message("2.50 1.90 1.90","2.50 1.89 1.91")))
        self.assertEqual(r["status"],"NO_SIGNAL")

    def test_unverified_period(self):
        self.assertEqual(verify(alert(confirmed=False))["status"],"INSUFFICIENT")

    def test_unverified_reference(self):
        self.assertEqual(verify(alert(reference=""))["status"],"INSUFFICIENT")

    def test_stale(self):
        a=alert()
        self.assertEqual(verify(a,as_of=T+timedelta(minutes=11))["status"],"OUT_OF_WINDOW")

    def test_last_hour(self):
        a=alert(message(date="29 Dec 20:30 UTC"))
        self.assertEqual(verify(a)["status"],"OUT_OF_WINDOW")

    def test_post_kickoff(self):
        a=alert()
        self.assertEqual(verify(a,as_of=a.kickoff)["status"],"INSUFFICIENT")

    def test_future_observation(self):
        self.assertEqual(verify(alert(),as_of=T-timedelta(seconds=1))["status"],"INSUFFICIENT")

    def test_same_event_1x2_and_total_duplicate(self):
        a=alert()
        b=alert(message(title="1x2 (1): 4.69 ↓ 1.69 (-81.3%)"))
        self.assertEqual(a.fingerprint,b.fingerprint)
        self.assertEqual(verify(b,history=[a])["status"],"DUPLICATE")

    def test_explicit_review_does_not_create_new_signal_identity(self):
        a=alert()
        r=verify(a,history=[a],comparisons=[comp(a)],review_existing=True)
        self.assertIn("REVIEW_EXISTING",r["flags"])
        self.assertEqual(r["fingerprint"],a.fingerprint)
        self.assertEqual(r["status"],"CROSS_SOURCE")

    def test_odds_reversal(self):
        a=alert()
        b=alert(message("2.50 1.80 2.09","2.50 2.10 1.77"),t=T+timedelta(minutes=3))
        self.assertIn("REVERSAL",verify(b,history=[a])["flags"])

    def test_future_history_ignored(self):
        a=alert()
        b=alert(message("2.50 1.80 2.09","2.50 2.10 1.77"),t=T+timedelta(minutes=3))
        self.assertNotIn("REVERSAL",verify(a,history=[b])["flags"])

    def test_different_fixture_not_reversal(self):
        a=alert()
        b=alert(message("2.50 1.80 2.09","2.50 2.10 1.77",match="Leeds vs Hull"),
                t=T+timedelta(minutes=3))
        self.assertNotIn("REVERSAL",verify(b,history=[a])["flags"])

    def test_verified_cross_source(self):
        a=alert()
        r=verify(a,comparisons=[comp(a),comp(a,source="OddsPortal"),comp(a)])
        self.assertEqual(r["status"],"CROSS_SOURCE")
        self.assertEqual(r["confirmed_sources"],["TotalCorner","OddsPortal"])

    def test_source_reference_required(self):
        a=alert()
        self.assertEqual(verify(a,comparisons=[comp(a,reference="")])["status"],"UNCONFIRMED")

    def test_cross_source_fixture_mismatch(self):
        a=alert()
        self.assertEqual(verify(a,comparisons=[comp(a,fixture=("incorrect",))])["status"],"UNCONFIRMED")

    def test_cross_source_mismatched_times(self):
        a=alert()
        r=verify(a,comparisons=[comp(a,before_at=T-timedelta(minutes=9))])
        self.assertEqual(r["status"],"UNCONFIRMED")

    def test_cross_source_future(self):
        a=alert()
        r=verify(a,comparisons=[comp(a,after_at=T+timedelta(minutes=1))])
        self.assertEqual(r["status"],"UNCONFIRMED")

    def test_cross_source_wrong_line(self):
        a=alert()
        r=verify(a,comparisons=[comp(a,after=Quote(3,1.8,2.09))])
        self.assertEqual(r["status"],"UNCONFIRMED")

    def test_cross_source_disagreement(self):
        a=alert()
        r=verify(a,comparisons=[comp(a,before=a.after,after=a.before)])
        self.assertEqual(r["status"],"UNCONFIRMED")

    def test_no_naive_timestamp(self):
        with self.assertRaises(ValueError):
            alert(t=datetime(2026,12,29,19,0))

    def test_year_rollover(self):
        a=alert(message(date="01 Jan 00:30 UTC"),t=datetime(2026,12,31,23,55,tzinfo=timezone.utc))
        self.assertEqual(a.kickoff.year,2027)

    def test_malformed_messages(self):
        for raw in [message().replace("Line   O    U","Line H A"),
                    message().replace("last 2 min","last 72 min"),
                    message().replace("19:30 UTC","19:30"),
                    message()+message(), message().replace("1.80🔴  2.09🔵","1.80"),
                    message().replace("2.10  1.77","1.00  1.77"),
                    message().replace("2.50  2.10  1.77","2.60  2.10  1.77"),
                    message().replace("2.50  2.10  1.77","2.502.101.77")]:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    alert(raw)

    def test_offline_socket_guard(self):
        with patch.object(socket.socket,"connect",side_effect=AssertionError("network forbidden")):
            a=alert()
            self.assertEqual(verify(a,comparisons=[comp(a)])["api_credits"],0)

    def test_margin_removed(self):
        q=Quote(2.5,2,2)
        self.assertAlmostEqual(q.p_over,0.5)
        with self.assertRaises(ValueError):
            _=Quote(2.25,2,2).p_over

if __name__=="__main__":
    unittest.main()
