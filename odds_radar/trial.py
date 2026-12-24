"""One-shot control record shared by both Radar clients."""
from datetime import timedelta
import json
from uuid import uuid4

from .budget import _get, _set

KEY = 'trial24'
STOP = KEY + ':stop'
PREFIX = KEY + '/'


def begin(store, clock, t5=False, *, synthetic=False):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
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


def stop(store):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        _set(db, STOP, '1')


def allowed(db, token, t):
    raw = _get(db, KEY)
    if _get(db, STOP):
        return False
    if not raw:
        return token is None
    state = json.loads(raw)
    from datetime import datetime
    return (token == state['id'] and datetime.fromisoformat(state['start']) <= t
            < datetime.fromisoformat(state['end']))


def record_attempt(store, token, paid, clock):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if not allowed(db, token, clock()):
            return False
        key = KEY + (':paid' if paid else ':free')
        _set(db, key, int(_get(db, key) or 0) + 1)
        return True
