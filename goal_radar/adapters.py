"""Read existing Radar observations/journal exports; never instantiate an API."""
from datetime import timedelta
import math

from forecast_journal import utc
from odds_radar.core import TIMED_ROWS
from .core import market_forecast, snapshot


def radar_quotes(backend, fx, cutoff, max_age=timedelta(minutes=15)):
    """Only complete, same-book, same-capture, same-market two-way prices.

    Rows without a provider timestamp or with future timestamps are excluded.
    No best-price mixing; no attempt, usage or reservation tables are touched.
    """
    cutoff = utc(cutoff)
    with backend.connect() as db:
        event = db.execute('SELECT * FROM events WHERE id=?', (fx['id'],)).fetchone()
        rows = db.execute(f'SELECT o.*, ot.source_scope FROM {TIMED_ROWS} WHERE o.event_id=?', (fx['id'],)).fetchall()
    if event is None or any(event[k] != fx[v] for k, v in [('home','home'), ('away','away')]):
        return []
    groups = {}
    for r in rows:
        if r['market'] not in ('Gól 2.5', 'Gól 2.5 (alternatív)') or not r['source_time']:
            continue
        try:
            captured, source = utc(r['captured']), utc(r['source_time'])
        except (ValueError, TypeError, OverflowError):
            continue
        if not source <= captured <= cutoff or cutoff-source > max_age or utc(r['kickoff']) != utc(fx['kickoff']):
            continue
        if captured >= utc(fx['kickoff']):
            continue
        key = (r['book'], r['market'], r['captured'], r['source_time'], r['source_scope'])
        side = r['outcome']
        if side in ('Felett', 'Alatt'):
            groups.setdefault(key, {}).setdefault(side, []).append(r['price'])
    by_book = {}
    for (book, market, captured, source, scope), sides in groups.items():
        if set(sides) != {'Felett', 'Alatt'} or any(len(v) != 1 for v in sides.values()):
            continue
        quote = {'fixture_id': fx['id'], 'kickoff': fx['kickoff'], 'book': book,
                 'line': 2.5, 'period': 'regulation', 'over_odds': sides['Felett'][0],
                 'under_odds': sides['Alatt'][0], 'source': 'existing_odds_radar',
                 'reference': f"radar:{fx['id']}:{book}:{market}:{captured}",
                 'observed_at': captured, 'available_at': source, 'verified': True,
                 'source_scope': scope or 'legacy_unknown'}
        try:
            market_forecast(quote, fx, cutoff)
        except ValueError:
            continue
        if book not in by_book or (captured, quote['reference']) > (by_book[book]['observed_at'], by_book[book]['reference']):
            by_book[book] = quote
    return [by_book[k] for k in sorted(by_book)]


def journal_snapshot(exported, entry_hash, *, stage, captured, dataset_kind='offline_fixture', include_t5=False):
    """Verify the existing chain and reuse its frozen history, without changing it."""
    from datetime import date
    from forecast_cloud import restore_journal
    journal = restore_journal(exported)
    journal.close()
    entries = [e for e in exported['entries'] if e['entry_hash'] == entry_hash]
    if len(entries) != 1:
        raise ValueError('A naplóbejegyzés nem található')
    p = entries[0]['payload']
    if utc(p['recorded_at']) > utc(captured):
        raise ValueError('A naplóbejegyzés ekkor még nem létezett')
    f = p['fixture']
    fx = {'id': f['fixture_id'], 'league': f['league'], 'season': f['season'],
          'home': f['home'], 'away': f['away'], 'kickoff': f['kickoff_utc']}
    body = snapshot(fx=fx, stage=stage, captured=captured, dataset_kind=dataset_kind,
                    include_t5=include_t5,
                    history=[(*r[:4], date.fromisoformat(r[4])) for r in p['history']],
                    history_source={'verified': True, 'source': 'existing_forecast_journal',
                                    'reference': entry_hash, 'available_at': p['observed_at'],
                                    'observed_at': p['recorded_at']})
    model = body['statistical']
    if any(not math.isclose(a,b,abs_tol=1e-12,rel_tol=0) for a,b in zip(p['lambdas'], [model['gh'],model['gv']])):
        raise ValueError('A jelenlegi modell eltér a fagyasztott naplómodellétől')
    return body
