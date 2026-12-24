"""Append-only hash-chain on the existing Radar SQLite/PostgreSQL connection API.

No existing table, journal entry, TLS option, quota or secret is changed.
"""
import json
from datetime import timedelta

from forecast_journal import canonical, digest, now, utc
from .core import fixture, market_expired, match_key, text, validate_snapshot, windows

SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS goal_radar_misses (
        seq INTEGER UNIQUE NOT NULL, phase_key TEXT PRIMARY KEY,
        payload TEXT NOT NULL, previous_hash TEXT UNIQUE NOT NULL,
        entry_hash TEXT UNIQUE NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS goal_radar_registry (
        seq INTEGER UNIQUE NOT NULL, fixture_key TEXT PRIMARY KEY,
        payload TEXT NOT NULL, previous_hash TEXT UNIQUE NOT NULL,
        entry_hash TEXT UNIQUE NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS goal_radar_snapshots (
        seq INTEGER UNIQUE NOT NULL, snapshot_key TEXT PRIMARY KEY,
        payload TEXT NOT NULL, recorded_at TEXT NOT NULL,
        previous_hash TEXT UNIQUE NOT NULL, entry_hash TEXT UNIQUE NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS goal_radar_results (
        seq INTEGER UNIQUE NOT NULL, fixture_key TEXT PRIMARY KEY,
        payload TEXT NOT NULL, previous_hash TEXT UNIQUE NOT NULL,
        entry_hash TEXT UNIQUE NOT NULL)''',
)
ZERO = '0' * 64


def identity(fx):
    return digest({k: fx[k] for k in ('league', 'season', 'id')})


class SnapshotStore:
    def __init__(self, backend):
        self.backend = backend
        with backend.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for sql in SCHEMA:
                db.execute(sql)

    def _verify(self, db, table):
        previous = ZERO
        # table is selected internally, never from user input.
        rows = db.execute(f'SELECT * FROM {table} ORDER BY seq').fetchall()
        for seq, row in enumerate(rows, 1):
            p = json.loads(row['payload'])
            material = {'previous_hash': previous, 'payload': p}
            if table == 'goal_radar_snapshots':
                material['recorded_at'] = row['recorded_at']
                validate_snapshot(p)
                key = digest({'fixture': identity(p['fixture']), 'stage': p['stage']})
                if key != row['snapshot_key']:
                    raise ValueError('Hibás pillanatkép-azonosító')
            elif table == 'goal_radar_misses':
                if digest({'fixture': identity(p['fixture']), 'stage': p['stage']}) != row['phase_key']:
                    raise ValueError('Hibás fázisazonosító')
            elif identity(p['fixture']) != row['fixture_key']:
                raise ValueError('Hibás eredményazonosító')
            if row['seq'] != seq or row['previous_hash'] != previous or row['entry_hash'] != digest(material):
                raise ValueError('Sérült GOAL RADAR hash-lánc')
            previous = row['entry_hash']
        return previous, rows

    def register(self, fx, *, include_t5=False, clock=now, automated=False):
        fx = fixture(fx)
        with self.backend.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous, rows = self._verify(db, 'goal_radar_registry')
            registered = utc(clock())
            stages = windows(fx['kickoff'], include_t5)
            if registered >= min(start for start, end in stages.values()):
                raise ValueError('A regisztráció az első fázis előtt lezárul')
            for row in rows:
                other = json.loads(row['payload'])['fixture']
                if identity(other) == identity(fx) or match_key(other) == match_key(fx):
                    raise ValueError('Már regisztrált mérkőzés')
            payload = {'fixture': fx, 'registered_at': registered.isoformat(), 'stages': list(stages),
                       'automated': automated is True}
            hashed = digest({'previous_hash': previous, 'payload': payload})
            db.execute('INSERT INTO goal_radar_registry VALUES (?,?,?,?,?)',
                       (len(rows)+1, identity(fx), canonical(payload), previous, hashed))

    def registrations(self):
        with self.backend.connect() as db:
            _, rows = self._verify(db, 'goal_radar_registry')
            plans = [json.loads(row['payload']) for row in rows]
            by_id = {identity(p['fixture']): p for p in plans}
            _, misses = self._verify(db, 'goal_radar_misses')
            for row in misses:
                note = json.loads(row['payload'])
                plan = by_id[identity(note['fixture'])]
                plan.setdefault('misses', {})[note['stage']] = note
            return plans

    def explain_miss(self, fx, stage, reason, *, clock=now):
        fx = fixture(fx)
        with self.backend.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            _, rows = self._verify(db, 'goal_radar_registry')
            plan = next((json.loads(r['payload']) for r in rows if r['fixture_key'] == identity(fx)), None)
            recorded = utc(clock())
            if (not plan or plan['fixture'] != fx or stage not in plan['stages']
                    or recorded < windows(fx['kickoff'], True)[stage][1]):
                raise ValueError('Csak lezárt, regisztrált fázis indokolható')
            _, saved = self._verify(db, 'goal_radar_snapshots')
            key = digest({'fixture': identity(fx), 'stage': stage})
            previous, notes = self._verify(db, 'goal_radar_misses')
            if any(r['snapshot_key'] == key for r in saved) or any(r['phase_key'] == key for r in notes):
                raise ValueError('Már rögzített fázis vagy indok')
            payload = {'fixture': fx, 'stage': stage, 'reason': text(reason),
                       'recorded_at': recorded.isoformat()}
            hashed = digest({'previous_hash': previous, 'payload': payload})
            db.execute('INSERT INTO goal_radar_misses VALUES (?,?,?,?,?)',
                       (len(notes)+1, key, canonical(payload), previous, hashed))

    def save(self, body, clock=now):
        validate_snapshot(body)
        captured = utc(body['captured_at'])
        with self.backend.connect() as db:
            # PostgreSQL uses the existing shared advisory transaction lock.
            db.execute('BEGIN IMMEDIATE')
            previous, rows = self._verify(db, 'goal_radar_snapshots')
            recorded = utc(clock())
            if body['dataset_kind'] == 'prospective':
                _, registry = self._verify(db, 'goal_radar_registry')
                plan = next((json.loads(r['payload']) for r in registry
                             if r['fixture_key'] == identity(body['fixture'])), None)
                if (not plan or plan['fixture'] != body['fixture'] or body['stage'] not in plan['stages']
                        or utc(plan['registered_at']) >= captured):
                    raise ValueError('Nincs egyező előzetes regisztráció')
                if not captured <= recorded <= captured + timedelta(seconds=30) or recorded >= utc(body['fixture']['kickoff']):
                    raise ValueError('Visszadátumozott vagy későn mentett prospektív minta')
                from .core import stage_open
                if not stage_open(body['fixture']['kickoff'], recorded, body['stage'], True):
                    raise ValueError('Lejárt pillanatkép-ablak')
            key = digest({'fixture': identity(body['fixture']), 'stage': body['stage']})
            for row in rows:
                old = json.loads(row['payload'])
                a, b = old['fixture'], body['fixture']
                if match_key(a) == match_key(b) and a['id'] != b['id']:
                    raise ValueError('Ugyanaz a mérkőzés más azonosítóval már szerepel')
                if identity(old['fixture']) == identity(body['fixture']):
                    if old['fixture'] != body['fixture']:
                        raise ValueError('Megváltozott kezdés/csapat; külön vizsgálat szükséges')
                    if row['snapshot_key'] == key:
                        if canonical(old) == canonical(body):
                            return {'status': 'duplicate', 'entry_hash': row['entry_hash']}
                        raise ValueError('Ez a fázis már rögzítve van; felülírás tiltott')
                if body['dataset_kind'] == 'prospective' and utc(row['recorded_at']) > recorded:
                    raise ValueError('Visszalépő óra')
            # The transaction lock and chain verification may also take time.
            if body['dataset_kind'] == 'prospective' and body['market']:
                quotes = body.get('markets', [body['market']])
                fresh = [q for q in quotes if not market_expired(q, body['stage'], recorded)]
                if len(fresh) != len(quotes):
                    body = dict(body, markets=fresh, market=fresh[0] if fresh else None)
                    if not fresh:
                        body['market_absence'] = 'odds_expired_before_save'
                    validate_snapshot(body)
            hashed = digest({'previous_hash': previous, 'payload': body, 'recorded_at': recorded.isoformat()})
            db.execute('INSERT INTO goal_radar_snapshots VALUES (?,?,?,?,?,?)',
                       (len(rows)+1, key, canonical(body), recorded.isoformat(), previous, hashed))
        return {'status': 'saved', 'entry_hash': hashed}

    def snapshots(self):
        with self.backend.connect() as db:
            _, rows = self._verify(db, 'goal_radar_snapshots')
        return [{'entry_hash': r['entry_hash'], 'recorded_at': r['recorded_at'],
                 'payload': json.loads(r['payload'])} for r in rows]

    def settle(self, fx, *, home_goals, away_goals, final_at, source, reference, clock=now, automated=False):
        from .core import fixture, text
        fx = fixture(fx)
        if any(type(x) is not int or x < 0 for x in (home_goals, away_goals)):
            raise ValueError('Érvénytelen végeredmény')
        recorded = utc(clock())
        final = utc(final_at)
        if not utc(fx['kickoff']) + timedelta(minutes=90) <= final <= recorded:
            raise ValueError('Még nem végleges vagy jövőbeli eredmény')
        with self.backend.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous, rows = self._verify(db, 'goal_radar_results')
            _, predictions = self._verify(db, 'goal_radar_snapshots')
            related = [json.loads(r['payload']) for r in predictions
                       if identity(json.loads(r['payload'])['fixture']) == identity(fx)]
            if not related or any(p['fixture'] != fx for p in related):
                raise ValueError('Nincs egyező fagyasztott mérkőzés')
            if any(utc(p['captured_at']) >= final for p in related):
                raise ValueError('Az eredmény megelőzné a fagyasztást')
            body = {'fixture': fx, 'home_goals': home_goals, 'away_goals': away_goals,
                    'final_at': final.isoformat(), 'recorded_at': recorded.isoformat(),
                    'source': text(source), 'reference': text(reference),
                    'verification_scope': 'csv_exact_kickoff_and_teams' if automated else 'operator_attestation'}
            key = identity(fx)
            if any(r['fixture_key'] == key for r in rows):
                raise ValueError('Az eredmény már rögzített; automatikus javítás tiltott')
            if rows and utc(json.loads(rows[-1]['payload'])['recorded_at']) > recorded:
                raise ValueError('Visszadátumozott eredmény')
            hashed = digest({'previous_hash': previous, 'payload': body})
            db.execute('INSERT INTO goal_radar_results VALUES (?,?,?,?,?)',
                       (len(rows)+1, key, canonical(body), previous, hashed))
        return hashed

    def results(self):
        with self.backend.connect() as db:
            _, rows = self._verify(db, 'goal_radar_results')
        return [json.loads(r['payload']) for r in rows]
