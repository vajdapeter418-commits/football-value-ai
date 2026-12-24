"""Offline-only server boundary. No login endpoint or provider transport."""
from contextlib import contextmanager, closing
from datetime import timedelta, timezone
import hmac
import json
import secrets
import sqlite3

from odds_radar.budget import begin_write, _get
from odds_radar.trial import KEY, STOP, halt


class FakeProvider:
    def __init__(self, target):
        self.target = target
        self.disabled = False
        self.failures = self.writes = 0

    def disable(self, target):
        if target != self.target:
            raise ValueError
        self.writes += 1
        if self.failures:
            self.failures -= 1
            raise OSError
        self.disabled = True

    def read(self):
        return self.target, self.disabled


class Controller:
    """One local journal per immutable trial, independent of the trial DB."""

    def __init__(self, path, target, start, clock, store, provider):
        if (len(target) != 4 or any(not isinstance(x, str) or not x.strip() for x in target)
                or start.tzinfo is None or target != provider.target):
            raise ValueError
        self.target, self.clock = target, clock
        self.start = start.astimezone(timezone.utc)
        self.end = self.start + timedelta(hours=24)
        self.path, self.store, self.provider = path, store, provider
        self.sessions = {}
        with self.transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS state(binding TEXT PRIMARY KEY, stopped INT, '
                       'confirmed INT, alert TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS attempts(session TEXT, stamp REAL)')
            db.execute('CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY)')
            binding = json.dumps([target, self.start.isoformat()])
            row = db.execute('SELECT binding FROM state').fetchone()
            if row and row[0] != binding:
                raise ValueError
            db.execute("INSERT OR IGNORE INTO state VALUES (?,0,0,'')", (binding,))

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    def test_login(self, issuer, audience, subject, mfa, expires):
        # Trusted synthetic verifier output only. Never accept browser claims.
        now = self.clock()
        if ((issuer, audience, subject) != ('offline.invalid', 'radar', 'owner')
                or mfa is not True or expires <= now):
            raise PermissionError
        session, csrf = secrets.token_hex(32), secrets.token_hex(32)
        self.sessions[session] = csrf, min(expires, now + timedelta(minutes=5))
        return session, csrf

    def mobile_stop(self, session, csrf, request_id, target):
        with self.transaction() as db:
            now = self.clock()
            valid = self.sessions.get(session)
            bucket = session if valid else 'unknown'
            db.execute('DELETE FROM attempts WHERE stamp<=?', (now.timestamp()-60,))
            if db.execute('SELECT count(*) FROM attempts WHERE session=?', (bucket,)).fetchone()[0] >= 5:
                raise PermissionError
            db.execute('INSERT INTO attempts VALUES (?,?)', (bucket, now.timestamp()))
            accepted = (valid and now < valid[1] and isinstance(csrf, str)
                        and hmac.compare_digest(valid[0].encode(), csrf.encode())
                        and target == self.target and isinstance(request_id, str)
                        and 0 < len(request_id) <= 128 and db.execute(
                            'INSERT OR IGNORE INTO requests VALUES (?)', (request_id,)).rowcount)
            if accepted:
                db.execute("UPDATE state SET stopped=1, alert='pending' WHERE confirmed=0")
        if not accepted:
            raise PermissionError
        return self.reconcile()

    def status(self):
        with self.transaction() as db:
            return db.execute('SELECT stopped,confirmed,alert FROM state').fetchone()

    def permits(self, trigger, trial):
        return (self.target[2:] == (trigger, trial) and self.start <= self.clock() < self.end
                and not self.status()[0])

    def persist(self):
        with self.store.connect() as db:
            begin_write(db)
            state = json.loads(_get(db, KEY) or '{}')
            if state.get('id') != self.target[3] or state.get('synthetic') is not True:
                raise ValueError
            halt(db, self.clock())
        return bool(self.store.setting(STOP))

    def reconcile(self):
        """Invoke from a synthetic watchdog, including after process restart."""
        with self.transaction() as db:
            if self.clock() >= self.end:
                db.execute("UPDATE state SET stopped=1, alert='pending' WHERE confirmed=0")
        with self.transaction() as db:
            stopped, confirmed = db.execute('SELECT stopped,confirmed FROM state').fetchone()
            if not stopped or confirmed:
                return bool(confirmed)
            errors = []
            try:
                if not self.persist():
                    errors.append('STOP')
            except Exception:
                errors.append('database')
            verified = False
            for _ in range(3):
                try:
                    binding, disabled = self.provider.read()
                    if binding != self.target:
                        break
                    if disabled is True:
                        verified = True
                        break
                    self.provider.disable(self.target)
                    if self.provider.read() == (self.target, True):
                        verified = True
                        break
                except OSError:
                    continue
            if not verified:
                errors.append('trigger')
            db.execute('UPDATE state SET confirmed=?, alert=?', (not errors, ','.join(errors)))
            return not errors


def mobile_app(controller):
    """In-process TestClient only. No listener or browser login."""
    from fastapi import FastAPI, Request, Response

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post('/stop')
    def stop(request: Request, body: dict):
        if request.headers.get('origin') != 'https://owner.invalid':
            return Response(status_code=403)
        try:
            done = controller.mobile_stop(
                request.cookies.get('__Host-owner'), request.headers.get('x-xsrf-token'),
                body.get('id'), tuple(body.get(k) for k in ('project','branch','trigger','trial')))
        except PermissionError:
            return Response(status_code=403)
        return Response(status_code=204 if done else 202)

    return app
