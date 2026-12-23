"""Opt-in standalone entrypoint: streamlit run goal_radar_app.py.

Does not modify the main app, start Odds Radar workers, or call any provider.
"""
from goal_radar.ui import run

if __name__ == '__main__':
    run()
