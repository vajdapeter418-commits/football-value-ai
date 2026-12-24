"""Dependency-limited runner. Does not masquerade stubs as UI integration tests.

Uses the repository's existing load_app() helper for pure-model imports only.
Real Streamlit AppTest and PostgreSQL checks remain explicitly skipped if absent.
"""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
try:
    import streamlit
except ImportError:
    from test_backtest import load_app
    sys.modules['streamlit_app']=load_app()


def placeholder(reason):
    @unittest.skip(reason)
    def unavailable():pass
    return unittest.FunctionTestCase(unavailable,description=reason)


suite=unittest.TestSuite()
loader=unittest.TestLoader()
for file in sorted((ROOT/'tests').glob('test_*.py')):
    if '_runtime' in file.name and importlib.util.find_spec('streamlit') is None:
        suite.addTest(placeholder(f'{file.name}: actual Streamlit unavailable'))
        continue
    tests=loader.loadTestsFromName(file.stem)
    def add(test):
        if isinstance(test,unittest.TestSuite):
            for child in test:add(child)
        elif ('CloudTlsTests' in test.id() and importlib.util.find_spec('psycopg') is None
              or 'test_actual_runtime_click_and_no_secret_disclosure' in test.id()
              and importlib.util.find_spec('streamlit') is None):
            suite.addTest(placeholder(test.id()+': actual optional dependency unavailable'))
        else:suite.addTest(test)
    add(tests)
result=unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(not result.wasSuccessful())
