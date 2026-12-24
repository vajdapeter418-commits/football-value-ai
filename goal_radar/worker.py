"""Standalone worker. No scheduler, secret access or connection unless approved."""
import argparse
import json
import os
from pathlib import Path
from time import sleep

from odds_radar.core import API, BOOKMAKERS
from .trial import tick, read, error
from forecast_journal import now, utc
from odds_radar.trial import begin, stop
from .sources import fetch_csv

# A separate reviewed change is required before enabling production collection.
LIVE_APPROVED = False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--t5', action='store_true')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--journal', type=Path)
    parser.add_argument('action', choices=['begin','resume','stop'], nargs='?')
    args = parser.parse_args()
    if not (LIVE_APPROVED and args.live and args.action):
        print('Az éles GOAL RADAR gyűjtés ki van kapcsolva.')
        return
    try:
        run(args)
    except Exception:
        raise SystemExit('Gyűjtőhiba. Ellenőrizd a privát kapcsolatot és a próba állapotát.') from None


def run(args):
    from odds_radar.cloud import CloudStore
    db = CloudStore(os.environ['ODDS_RADAR_DATABASE_URL'],
                    os.environ.get('ODDS_RADAR_DB_PATH','data/odds_radar.sqlite3'))
    try:
        if args.action == 'stop':
            stop(db)
            return
        if args.action == 'begin':
            begin(db,now,args.t5)
            return
        state = read(db)
        if not state or state['synthetic']:
            raise ValueError('No real trial')
        api = API(os.environ['ODDS_API_KEY'], db, BOOKMAKERS, 36)
        startup = True
        while True:
            try:
                journal = json.loads(args.journal.read_text()) if args.journal else None
                result = tick(api,fetch_csv,startup=startup,journal=journal)
            except Exception:
                error(db,now(),'cycle_failed')
                raise
            if result == 'finished' or args.once:
                return
            startup = False
            sleep(5 if result == 'busy' else max(0,min(60,(utc(state['end'])-now()).total_seconds())))
    finally:
        db.pool.close()


if __name__ == '__main__':
    main()
