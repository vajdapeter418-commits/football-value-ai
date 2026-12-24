"""One subscription per Radar store. All timestamps in the ledger are UTC."""
from contextlib import contextmanager
from datetime import timedelta, timezone
from uuid import uuid4
import json
from contextvars import ContextVar
from threading import Event, Thread

_claims = ContextVar('worker_claims', default=())


class LeaseLost(RuntimeError):
    pass


def check_owner(db):
    """Call under the same transaction lock as dispatch or mutation."""
    for key, token, clock, lost in _claims.get():
        row = json.loads(_get(db, key) or '{}')
        if lost.is_set() or row.get('owner') != token or row['until'] <= clock().timestamp():
            lost.set()
            raise LeaseLost(key)


def begin_write(db):
    db.execute("BEGIN IMMEDIATE")
    check_owner(db)


def owns_trial():
    return any(key == 'lease:trial-loop' for key, *_ in _claims.get())


def renewal_interval(seconds):
    return seconds / 3


def _renew(store, claims, seconds, done):
    key, token, clock, lost = claims[-1]
    context = _claims.set(claims)
    try:
        while not done.wait(renewal_interval(seconds)):
            with store.connect() as db:
                begin_write(db)
                if done.is_set():
                    break
                _set(db, key, json.dumps(dict(owner=token, until=clock().timestamp()+seconds)))
    except Exception:
        lost.set()
    finally:
        _claims.reset(context)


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
        check_owner(db)
        current = _get(db, key)
        t = clock()
        acquired = not current or json.loads(current)["until"] <= t.timestamp()
        if acquired:
            _set(db, key, json.dumps(dict(owner=token, until=t.timestamp()+seconds)))
    if not acquired:
        yield False
        return
    done = Event()
    claims = _claims.get() + ((key, token, clock, Event()),)
    context = _claims.set(claims)
    heartbeat = Thread(target=_renew, args=(store, claims, seconds, done), daemon=True)
    try:
        heartbeat.start()
        yield True
    finally:
        done.set()
        _claims.reset(context)
        if heartbeat.ident is not None:
            heartbeat.join()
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
        try:
            begin_write(db)
        except LeaseLost as exc:
            if exc.args != ("lease:provider",):
                raise
            return  # A late balance cannot supersede a newer provider response.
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
