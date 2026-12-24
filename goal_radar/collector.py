"""One serial, restartable collection cycle. No background work on import."""
from collections import defaultdict
from datetime import timedelta
import json

from forecast_journal import canonical, digest, utc
from odds_radar.budget import balance, lease, begin_write
from odds_radar.core import ProviderError, api_iso, day_bounds
from .adapters import radar_quotes
from .core import BUD, market_expired, match_key, snapshot, stage_open, windows
from .evaluation import prospective_report
from .model import predict
from .sources import (SPORT_TO_LEAGUE, csv_url, event_fixture, history_at,
                      journal_histories, parse_csv, prices)
from .storage import SnapshotStore, identity

ERRORS = (ValueError, KeyError, TypeError, OSError, ProviderError, OverflowError)


def movements(entries):
    previous = {}
    rows = []
    for entry in sorted(entries, key=lambda e:utc(e['payload']['captured_at'])):
        p = entry['payload']
        for q in p.get('markets', [p['market']] if p['market'] else []):
            key = identity(p['fixture']), q['book']
            old = previous.get(key)
            rows.append(dict(fixture=p['fixture'], stage=p['stage'], book=q['book'],
                             over=q['over_odds'], under=q['under_odds'], source_scope=q.get('source_scope'),
                             delta_over=q['over_odds']-old['over_odds'] if old else None,
                             delta_under=q['under_odds']-old['under_odds'] if old else None))
            previous[key] = q
    return rows


def overview(store, t):
    day = t.astimezone(BUD).date().isoformat()
    with store.connect() as db:
        month = balance(db, t)
    return dict(day=day, used=store.used(day), month=month,
                status=json.loads(store.setting('gr:heartbeat', '{}')),
                catalogue=json.loads(store.setting('gr:day:'+day, '{}')))


class Collector:
    def __init__(self, api, read_csv, *, journal=None, include_t5=False):
        self.api = api
        self.db = api.store
        self.log = SnapshotStore(api.store)
        self.clock = api.clock
        self.read_csv = read_csv
        self.journal = journal_histories(journal)
        self.include_t5 = include_t5
        if not 1 <= len(set(api.books)) == len(api.books) <= 10:
            raise ValueError('1–10 különböző iroda szükséges')

    def due(self, key, seconds):
        t = self.clock()
        if not self.db.due('gr:'+key, seconds, t):
            return False
        self.db.attempt('gr:'+key, t)
        return True

    def feed(self, fx, refresh=False):
        url = csv_url(fx)
        key = 'gr:csv:'+url
        if refresh and self.due(url, 3600):
            try:
                with self.db.connect() as db:
                    begin_write(db)
                raw = self.read_csv(url)
                parsed = parse_csv(raw, fx, self.clock())
                self.db.meta(key, canonical(parsed))
            except ERRORS:
                self.db.meta('gr:error', 'csv_unavailable')
        return json.loads(self.db.setting(key, 'null'))

    def history(self, fx, t):
        data = self.journal.get(digest(fx))
        if data and t-timedelta(hours=24) <= utc(data['source']['observed_at']) <= t:
            return history_at(data, fx, t), data['source']
        data = self.feed(fx, refresh=True)
        return history_at(data, fx, self.clock()), data['source']

    def discover(self, day, plans):
        start, end = day_bounds(day)
        registered = {identity(p['fixture']):p['fixture'] for p in plans}
        seen = {match_key(f) for f in registered.values()}
        catalogue = {}
        for sport in dict.fromkeys(self.api.league_list()):
            if sport not in SPORT_TO_LEAGUE:
                continue
            try:
                events = self.api.request(f'sports/{sport}/events', dict(
                    commenceTimeFrom=api_iso(start), commenceTimeTo=api_iso(end)))
            except ProviderError:
                events = None
            if not isinstance(events,list):
                self.db.meta('gr:error', 'partial_discovery')
                continue
            self.db.attempt('discover:'+sport, self.clock())
            for event in events:
                try:
                    fx = event_fixture(event)
                    if event['sport_key'] != sport or not start <= utc(fx['kickoff']) < end:
                        continue
                    if not self.db.add_event(event, self.clock()):
                        continue
                    key = identity(fx)
                    if key in registered:
                        status = 'registered' if registered[key]==fx else 'changed'
                    elif match_key(fx) in seen:
                        status = 'alias'
                    elif self.clock() >= min(a for a,b in windows(fx['kickoff']).values()):
                        status = 'late'
                    else:
                        status = 'insufficient_history'
                        try:
                            history, _ = self.history(fx, self.clock())
                            predict(history, fx['home'], fx['away'], self.clock())
                            self.log.register(fx, include_t5=self.include_t5, clock=self.clock, automated=True)
                            registered[key] = fx
                            seen.add(match_key(fx))
                            status = 'registered'
                        except ERRORS:
                            pass
                    catalogue[key] = dict(fixture=fx, status=status)
                except ERRORS:
                    continue
        if getattr(self.api, 'trial_id', None):
            observed = json.loads(self.db.setting('trial24:fixtures','{}'))
            observed.update(catalogue)
            self.db.meta('trial24:fixtures', canonical(observed))
        self.db.meta('gr:day:'+day, canonical(catalogue))

    def capture(self, sport, jobs):
        pending = {}
        for fx, stage in jobs:
            key = identity(fx)+':'+stage
            try:
                history, source = self.history(fx, self.clock())
                archived = radar_quotes(self.db, fx, self.clock())
                quotes = [q for q in archived if q['book'] in self.api.books]
                pending[fx['id']] = (fx, stage, history, source, quotes)
            except ERRORS:
                self.db.meta('gr:reason:'+key, 'history_unavailable')
        wanted = []
        for i,(f,s,_,_,qs) in pending.items():
            t = self.clock()
            if qs or not stage_open(f['kickoff'],t,s,True):
                continue
            if not all(self.db.due(prefix+i,60,t) for prefix in ('bulk-event:', 'pilot:')):
                continue
            if self.due('odds:'+identity(f)+':'+s, 86400):
                wanted.append(i)
                if s != 'morning':
                    self.db.attempt('bulk-event:'+i,t)
                    self.db.attempt('pilot:'+i,t)
        received = {}
        request_error = None
        if wanted:
            try:
                events = self.api.request(f'sports/{sport}/odds', dict(markets='totals',
                    bookmakers=','.join(self.api.books), oddsFormat='decimal',
                    eventIds=','.join(sorted(wanted))), estimate=1)
                if events is None:
                    budget = self.db.monthly_budget(self.clock())
                    request_error = 'quota_or_busy' if budget['fresh'] else 'quota_unknown'
                for e in events or []:
                    if isinstance(e,dict) and e.get('id') in wanted:
                        received[e['id']] = e if e['id'] not in received else None
            except ERRORS:
                request_error = 'odds_unavailable'
            if request_error:
                self.db.meta('gr:error', request_error)
        acquired = self.clock()
        for i,(fx,stage,history,source,quotes) in pending.items():
            key = identity(fx)+':'+stage
            try:
                if not stage_open(fx['kickoff'],acquired,stage,True):
                    self.db.meta('gr:reason:'+key, 'late_response')
                    continue
                if i in received:
                    e = received[i]
                    if not e or e.get('sport_key') != sport or event_fixture(e)!=fx:
                        self.db.meta('gr:reason:'+key, 'changed_fixture')
                        continue
                    quotes = prices(e, fx, self.api.books, acquired)
                    # Preserve the Radar's one-hour archive boundary.
                    if quotes and acquired >= utc(fx['kickoff'])-timedelta(hours=1):
                        valid = {q['book'] for q in quotes}
                        books = [dict(b, markets=[dict(m,outcomes=[o for o in m['outcomes']
                            if o.get('point')==2.5]) for m in b['markets'] if m.get('key')=='totals'])
                            for b in e['bookmakers'] if b.get('key') in valid]
                        self.db.capture(dict(e,bookmakers=books), acquired, self.api.books)
                # Other fixtures and archive writes can consume the remaining quote lifetime.
                captured = self.clock()
                if not stage_open(fx['kickoff'], captured, stage, True):
                    self.db.meta('gr:reason:'+key, 'late_response')
                    continue
                absence = 'no_fresh_complete_pair'
                if quotes:
                    quotes = [q for q in quotes if not market_expired(q, stage, captured)]
                    if not quotes:
                        absence = ('provider_odds_expired_before_capture' if i in received
                                   else 'archived_odds_expired_before_capture')
                elif i in wanted and request_error:
                    absence = request_error
                body = snapshot(fx=fx, stage=stage, captured=captured, history=history,
                                history_source=source, markets=quotes, include_t5=stage=='T-5',
                                dataset_kind='prospective')
                if not quotes:
                    body['market_absence'] = absence
                if getattr(self.api, 'trial_id', None):
                    body['trial_id'] = self.api.trial_id
                    body['sample'] = ('synthetic' if json.loads(self.db.setting('trial24'))['synthetic']
                                      else 'real')
                self.log.save(body, clock=self.clock)
            except ERRORS:
                self.db.meta('gr:reason:'+key, 'invalid_or_late_capture')

    def cycle(self):
        with lease(self.db, 'goal-worker', self.clock, 900) as acquired:
            if not acquired:
                return {'status':'busy'}
            t = self.clock()
            day = t.astimezone(BUD).date().isoformat()
            self.db.meta('gr:error','')
            plans = self.log.registrations()
            if getattr(self.api, 'trial_id', None):
                start = utc(json.loads(self.db.setting('trial24'))['start'])
                plans = [p for p in plans if utc(p['registered_at']) >= start]
            snapshots = self.log.snapshots()
            saved = {(identity(e['payload']['fixture']),e['payload']['stage']) for e in snapshots}
            settled = {identity(r['fixture']) for r in self.log.results()}
            jobs = defaultdict(list)
            finals = []
            for plan in plans:
                if not plan.get('automated'):
                    continue
                fx = plan['fixture']
                key = identity(fx)
                with self.db.connect() as db:
                    event = db.execute('SELECT * FROM events WHERE id=?',(fx['id'],)).fetchone()
                same = (event and SPORT_TO_LEAGUE.get(event['sport'])==fx['league'] and event['home']==fx['home']
                        and event['away']==fx['away'] and utc(event['kickoff'])==utc(fx['kickoff']))
                for stage,(start,end) in windows(fx['kickoff'], 'T-5' in plan['stages']).items():
                    if (key,stage) in saved or stage in plan.get('misses',{}):
                        continue
                    if t >= end:
                        reason = self.db.setting('gr:reason:'+key+':'+stage, 'worker_offline_or_window_elapsed')
                        self.log.explain_miss(fx, stage, reason if same else 'changed_fixture', clock=self.clock)
                    elif (same and t >= start and self.db.setting('gr:reason:'+key+':'+stage)
                          != 'changed_fixture'):
                        jobs[event['sport']].append((fx,stage))
                if (same and key not in settled and t >= utc(fx['kickoff'])+timedelta(hours=2)
                        and any((key,s) in saved for s in plan['stages'])):
                    finals.append(fx)
            for sport, group in jobs.items():
                for offset in range(0,len(group),40):
                    self.capture(sport, group[offset:offset+40])
            if self.due('discover:'+day, 3600):
                try:
                    self.discover(day, plans)
                except ERRORS:
                    self.db.meta('gr:error','discovery_failed')
            for fx in finals:
                feed = self.feed(fx, refresh=True)
                if not feed:
                    continue
                rows = [r for r in feed['finals'] if r[:3]==[fx['home'],fx['away'],fx['kickoff']]]
                if len(rows)==1 and utc(feed['source']['observed_at']) <= self.clock():
                    self.log.settle(fx, home_goals=rows[0][3], away_goals=rows[0][4],
                                    final_at=feed['source']['observed_at'], source='Football-Data',
                                    reference=feed['source']['reference'], clock=self.clock, automated=True)
            report = prospective_report(self.log.snapshots(), self.log.results(),
                                        self.log.registrations(), clock=self.clock)
            status = dict(at=self.clock().isoformat(), error=self.db.setting('gr:error'),
                          evaluated=report['evaluated'], brier=report['overall']['statistical']['brier'])
            self.db.meta('gr:heartbeat', canonical(status))
            return status
