"""One warm schedule per synthetic trial. No database or timers on import."""
from datetime import timedelta

from forecast_journal import utc
from odds_radar.core import day_bounds
from .core import BUD, windows
from .storage import SnapshotStore
from .trial import KEY, read


def next_check(now, end, discovery, fixtures, t5):
    day = now.astimezone(BUD).date().isoformat()
    due = min(end, day_bounds(day)[1], now + timedelta(minutes=30), discovery)
    for kickoff in fixtures:
        for start, finish in windows(kickoff, t5).values():
            if finish > now and finish > start:
                due = min(due, max(start, now + timedelta(minutes=1)))
    return due


def refresh(store, slot):
    state = read(store)
    day = slot.astimezone(BUD).date().isoformat()
    with store.connect() as db:
        row = db.execute('SELECT ts FROM attempts WHERE scope=?',
                         ('gr:discover:' + day,)).fetchone()
    discovery = utc(row['ts']) + timedelta(hours=1) if row else slot
    fixtures = (p['fixture']['kickoff'] for p in SnapshotStore(store).registrations()
                if p.get('automated') and utc(p['registered_at']) >= utc(state['start']))
    due = next_check(slot, utc(state['end']), discovery, fixtures, state['t5'])
    # Round down so sub-minute boundaries never defer a valid sample.
    due = due.replace(second=0, microsecond=0)
    store.meta(KEY + ':next', due.isoformat())
    return due
