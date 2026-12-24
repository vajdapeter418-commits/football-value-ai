"""One subscription per Radar store. All timestamps in the ledger are UTC."""
from contextlib import contextmanager
from datetime import timedelta, timezone
from uuid import uuid4
import json


def _set(db, key, value):
    db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, str(value)))


def _get(db, key):
    row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


@contextmanager
def lease(store, name, clock, seconds):
    """Atomic across processes, with crash recovery and owner-checked release."""
    key = "lease:" + name
    token = uuid4().hex
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current = _get(db, key)
        t = clock()
        acquired = not current or json.loads(current)["until"] <= t.timestamp()
        if acquired:
            _set(db, key, json.dumps(dict(owner=token, until=t.timestamp()+seconds)))
    try:
        yield acquired
    finally:
        if acquired:
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                current = _get(db, key)
                if current and json.loads(current)["owner"] == token:
                    db.execute("DELETE FROM meta WHERE key=?", (key,))


def _plan(db):
    try:
        plan = json.loads(_get(db, 'subscription') or '{}')
    except ValueError:
        return {}
    if (not isinstance(plan, dict) or type(plan.get('observed')) not in (int,float)
            or any(type(plan.get(k)) is not int or plan[k] < 0 for k in ('limit','local','used'))):
        return {}
    return plan


def _number(value):
    return isinstance(value, str) and value.isascii() and value.isdigit() and len(value)<=18


def observe(store, headers, t):
    """Never infer a new allowance from a lone remaining header."""
    used, left = (headers.get(k, '') for k in ('x-requests-used', 'x-requests-remaining'))
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not (_number(used) and _number(left)):
            # An incomplete pair cannot renew the plan or increase spending power.
            prior = _get(db, "remaining")
            if _number(left) and _number(prior) and int(left) < int(prior):
                _set(db, "remaining", int(left))
            return
        _set(db, "remaining", int(left))
        t = t.astimezone(timezone.utc)
        month = t.strftime('%Y-%m')
        previous = _plan(db)
        local = _charges(db, month)
        total = int(used) + int(left)
        floor = max(int(used), local)
        if previous.get('month') == month:
            # Never expand a confirmed limit on a stale or inconsistent response.
            total = min(previous['limit'], total)
            # A stale balance must not refund reservations with unknown outcomes.
            floor = max(floor, previous['used'] + local - previous['local'])
        _set(db, 'provider_used', int(used))
        _set(db, 'subscription', json.dumps(dict(month=month, limit=total,
             observed=t.timestamp(), used=floor, local=local)))


def _charges(db, month):
    row = db.execute("SELECT COALESCE(SUM(charged),0) AS n FROM usage WHERE substr(ts,1,7)=?",
                     (month,)).fetchone()
    return row['n']


def balance(db, t):
    t = t.astimezone(timezone.utc)
    month = t.strftime('%Y-%m')
    local = _charges(db, month)
    plan = _plan(db)
    remaining = _get(db, 'remaining')
    if (plan.get('month') != month or not _number(remaining)
            or not 0 <= t.timestamp()-plan['observed'] < timedelta(hours=24).total_seconds()):
        return dict(month=month, local=local, limit=None, left=None, fresh=False)
    left = min(int(remaining), plan['limit']-max(local, plan['used']+local-plan['local']))
    return dict(month=month, local=local, limit=plan['limit'], left=max(0, left), fresh=True)
