"""One-shot control record shared by both Radar clients."""
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

from .budget import _get, _set, begin_write

KEY = 'trial24'
STOP = KEY + ':stop'
PREFIX = KEY + '/'


def begin(store, clock, t5=False, *, synthetic=False):
    with store.connect() as db:
        begin_write(db)
        if _get(db, KEY) or _get(db, STOP):
            raise ValueError('Trial already initialized or stopped')
        for name in ('provider', 'goal-worker'):
            lock = _get(db, 'lease:' + name)
            if lock and json.loads(lock)['until'] > clock().timestamp():
                raise ValueError('Radar busy')
        start = clock()
        state = dict(id=uuid4().hex, start=start.isoformat(),
                     end=(start + timedelta(hours=24)).isoformat(),
                     t5=t5, synthetic=synthetic)
        _set(db, KEY, json.dumps(state))
        return state


def halt(db, at):
    if not _get(db, STOP):
        _set(db, STOP, at.isoformat())


def stop(store, at=None):
    with store.connect() as db:
        begin_write(db)
        halt(db, at or datetime.now(timezone.utc))


def allowed(db, token, t):
    raw = _get(db, KEY)
    if _get(db, STOP):
        return False
    if not raw:
        return token is None
    state = json.loads(raw)
    return (token == state['id'] and datetime.fromisoformat(state['start']) <= t
            < datetime.fromisoformat(state['end']))


def record_attempt(store, token, paid, clock):
    with store.connect() as db:
        begin_write(db)
        if not allowed(db, token, clock()):
            return False
        key = KEY + (':paid' if paid else ':free')
        _set(db, key, int(_get(db, key) or 0) + 1)
        return True
