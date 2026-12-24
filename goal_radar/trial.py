"""One bounded research run. No network or scheduler on import."""
import json
from collections import Counter
from datetime import timedelta

from forecast_journal import canonical, utc
from odds_radar.budget import lease
from odds_radar.trial import KEY, STOP, PREFIX, stop
from .collector import Collector
from .core import BUD
from .evaluation import prospective_report, phase_summary
from .sources import SPORT_TO_LEAGUE
from .storage import SnapshotStore, identity


def read(store):
    return json.loads(store.setting(KEY, 'null'))


def status(store, state, t):
    with store.connect() as db:
        rows = db.execute('SELECT status,charged FROM usage WHERE scope LIKE ?', (PREFIX+'%',)).fetchall()
    reserved = sum(r['charged'] for r in rows)
    confirmed = sum(r['charged'] for r in rows if r['status'] in ('ok', 'overrun'))
    stop_time = store.setting(STOP)
    stopped = bool(stop_time)
    remaining = max(0, (utc(state['end'])-t).total_seconds())
    beat = store.setting(KEY+':beat')
    phase = ('stopped' if stopped else 'expired' if not remaining else
             'starting' if not beat else 'stale' if t-utc(beat)>timedelta(minutes=3) else 'running')
    daily = store.used(t.astimezone(BUD).date().isoformat())
    month = store.monthly_budget(t)
    return dict(phase=phase, stopped=stopped, stopped_at=stop_time if stop_time and stop_time != '1' else None,
                seconds=remaining if not stopped else 0,
                heartbeat=beat, confirmed=confirmed, uncertain=reserved-confirmed,
                left=max(0,36-reserved), daily=daily, monthly=month['left'],
                overrun=sum(r["status"] == "overrun" for r in rows),
                available=0 if stopped or not remaining else max(0,min(36-reserved,36-daily,month['left'] or 0)),
                free_attempts=int(store.setting(KEY+':free','0')),
                paid_attempts=int(store.setting(KEY+':paid','0')),
                errors=json.loads(store.setting(KEY+':errors','[]')),
                restarts=max(0,int(store.setting(KEY+':starts','0'))-1))


def report(store, state, t):
    log = SnapshotStore(store)
    start, end = utc(state['start']), utc(state['end'])
    stopped = store.setting(STOP)
    cutoff = min(t, end, utc(stopped) if stopped and stopped != '1' else t)
    plans = [p for p in log.registrations() if p.get('automated') and start <= utc(p['registered_at']) < end]
    keys = {identity(p['fixture']) for p in plans}
    entries = []
    ages = []
    for entry in log.snapshots():
        body = entry['payload']
        at = utc(body['captured_at'])
        if (body.get('trial_id') != state['id']
                or body.get('sample') != ('synthetic' if state['synthetic'] else 'real')
                or body['dataset_kind'] != 'prospective' or identity(body['fixture']) not in keys
                or not start <= at < end or at > cutoff):
            continue
        entries.append(entry)
        for quote in body.get('markets', []):
            ages.append(dict(id=body['fixture']['id'], stage=body['stage'], book=quote['book'],
                             seconds=(at-utc(quote['available_at'])).total_seconds()))
    sampled = {identity(e['payload']['fixture']) for e in entries}
    results = [r for r in log.results() if identity(r['fixture']) in sampled
               and start <= utc(r['recorded_at']) < end and utc(r['recorded_at']) <= cutoff and r['verification_scope']=='csv_exact_kickoff_and_teams']
    metrics = prospective_report(entries, results, plans, clock=lambda:cutoff,
                                 trial=(start, end, bool(stopped)))
    if state['synthetic']:
        metrics['mode'] = 'synthetic_T-15'
    coverage = {code:Counter(detected=0, registered=0)
                for code in SPORT_TO_LEAGUE.values()}
    observed = json.loads(store.setting(KEY+':fixtures','{}'))
    for item in observed.values():
        coverage[item['fixture']['league']]['detected'] += 1
    for plan in plans:
        coverage[plan['fixture']['league']]['registered'] += 1
    for phase in metrics['phases']:
        coverage[phase['fixture']['league']][phase['status']] += 1
    counts = phase_summary(Counter(p['status'] for p in metrics['phases']))
    counts['detected'] = len(observed)
    settled = {identity(r['fixture']) for r in results}
    pending = sampled - settled
    counts['pending_result'] = len(pending)
    for code, row in coverage.items():
        coverage[code] = dict(phase_summary(row), detected=row['detected'], fixtures=row['registered'])
    return dict(sample='synthetic' if state['synthetic'] else 'real', technical_only=True,
                start=state['start'], end=state['end'], status=status(store,state,t),
                fixtures=observed, counts=counts, coverage=coverage, quote_age=ages, results=results,
                evaluation=metrics)


def error(store, t, code):
    errors = json.loads(store.setting(KEY+':errors','[]'))
    errors.append(dict(at=t.isoformat(), code=code))
    store.meta(KEY+':errors',canonical(errors))


class DeadlineReached(Exception):
    pass


def collect(api, csv, journal, state):
    import ssl
    clock = api.clock

    def bounded_clock():
        t = clock()
        if not utc(state['start']) <= t < utc(state['end']):
            raise DeadlineReached
        return t

    def guarded_csv(url):
        bounded_clock()
        if api.store.setting(STOP):
            raise DeadlineReached
        try:
            return csv(url)
        except OSError as exc:
            if isinstance(getattr(exc,'reason',exc),ssl.SSLError):
                stop(api.store, clock())
            raise

    api.trial_id = state['id']
    api.accounting_clock = clock
    api.clock = bounded_clock
    try:
        worker = Collector(api,guarded_csv,journal=journal,include_t5=state['t5'])
        return worker.cycle()
    except DeadlineReached:
        return {}
    finally:
        api.clock = clock
        del api.accounting_clock


def tick(api, csv, *, startup=False, journal=None):
    store, clock = api.store, api.clock
    state = read(store)
    if not state or clock() < utc(state['start']):
        raise ValueError('Missing or invalid trial')
    with lease(store,'trial-loop',clock,900) as acquired:
        if not acquired:
            return 'busy'
        if store.setting(KEY+':report'):
            return 'finished'
        if startup:
            store.meta(KEY+':starts',int(store.setting(KEY+':starts','0'))+1)
        if clock() < utc(state['end']) and not store.setting(STOP):
            result = collect(api,csv,journal,state)
            if result.get('error'):
                error(store,clock(),result['error'])
            store.meta(KEY+':beat',clock().isoformat())
        final = clock() >= utc(state['end']) or store.setting(STOP)
        data = report(store,state,clock())
        store.meta(KEY+':counts',canonical(data['counts']))
        if final:
            store.meta(KEY+':report',canonical(data))
            return 'finished'
        return 'active'
