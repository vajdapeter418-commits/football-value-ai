"""Owner-only Cloud preview. No upload, database configuration or live mode."""
from goal_radar.ui import run

if __name__ == '__main__':
    run(preview=True)
