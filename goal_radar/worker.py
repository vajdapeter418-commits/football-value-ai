"""Standalone worker. No scheduler, secret access or connection unless approved."""
import argparse
import json
import os
from pathlib import Path
from time import sleep

from odds_radar.core import API, BOOKMAKERS
from .collector import Collector
from .sources import fetch_csv

# A separate reviewed change is required before enabling production collection.
LIVE_APPROVED = False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--t5', action='store_true')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--journal', type=Path)
    args = parser.parse_args()
    if not (LIVE_APPROVED and args.live):
        print('Az éles GOAL RADAR gyűjtés ki van kapcsolva.')
        return
    from odds_radar.cloud import CloudStore
    db = CloudStore(os.environ['ODDS_RADAR_DATABASE_URL'],
                    os.environ.get('ODDS_RADAR_DB_PATH','data/odds_radar.sqlite3'))
    try:
        api = API(os.environ['ODDS_API_KEY'], db, BOOKMAKERS, 36)
        while True:
            journal = json.loads(args.journal.read_text()) if args.journal else None
            try:
                worker = Collector(api, fetch_csv, journal=journal, include_t5=args.t5)
                print(worker.cycle(), flush=True)
            except Exception:
                # URLs and connection exceptions may contain credentials.
                print('Sikertelen ciklus. A foglalások megmaradtak.', flush=True)
                if args.once:
                    raise SystemExit(1) from None
            if args.once:
                return
            sleep(60)
    finally:
        db.pool.close()


if __name__ == '__main__':
    main()
