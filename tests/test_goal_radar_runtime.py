"""Real Streamlit smoke checks, only when Streamlit is installed."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest=None


@unittest.skipUnless(AppTest,'Streamlit unavailable: UI not verified by stubs')
class GoalRadarRuntimeTests(unittest.TestCase):
    def test_demo_renders_without_requests_and_default_does_not_save_snapshot(self):
        root=Path(__file__).parents[1]
        with patch('urllib.request.urlopen',side_effect=AssertionError('network forbidden')) as network:
            app=AppTest.from_file(str(root/'goal_radar_app.py')).run(timeout=20)
            self.assertFalse(app.exception)
            self.assertTrue(any('GOAL RADAR' in t.value for t in app.title))
            self.assertEqual(app.radio[0].value,'Offline demó')
            network.assert_not_called()
            app.button[0].click().run(timeout=20)
            self.assertFalse(app.exception)
            self.assertTrue(any(m.label=='Várható összgól' for m in app.metric))
            network.assert_not_called()

    def test_private_mode_is_auth_gated_without_provider_calls(self):
        with patch.dict(os.environ,{},clear=True),patch('urllib.request.urlopen',side_effect=AssertionError('network forbidden')):
            app=AppTest.from_file(str(Path(__file__).parents[1]/'goal_radar_app.py')).run(timeout=20)
            app.radio[0].set_value('Meglévő privát tároló').run(timeout=20)
            self.assertFalse(app.exception)
            self.assertFalse(any('snapshot' in b.label for b in app.button))

    def test_manual_quote_does_not_inherit_capture_time(self):
        app = AppTest.from_file(str(Path(__file__).parents[1]/'goal_radar_app.py')).run(timeout=20)
        next(c for c in app.checkbox if c.label.startswith('Kézzel')).check().run(timeout=20)
        fields = [t for t in app.text_input if t.label.startswith('Odds ')]
        self.assertEqual([t.value for t in fields], ['', ''])
        app.button[0].click().run(timeout=20)
        self.assertFalse(app.exception)
        self.assertTrue(any('Hiányzó piaci időbélyeg' in e.value for e in app.error))
