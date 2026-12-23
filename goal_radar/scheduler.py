"""Offline/archive-only scheduler hook. Caller drives ticks; no daemon is started.

This never acquires new odds: existing Radar credit/reservation/dedup guards stay
unchanged. A stopped host produces missing phases, never backfilled snapshots.
"""
from forecast_journal import now, utc
from .adapters import radar_quotes
from .core import STAGES, fixture, snapshot, stage_open
from .storage import identity


def tick(store, *, fx, history, history_source, clock=now, include_t5=False,
         dataset_kind='offline_fixture', estimate=None, book=None):
    fx=fixture(fx)
    captured=utc(clock())
    due=[stage for stage in STAGES if stage_open(fx['kickoff'],captured,stage,include_t5)]
    if not due:return {'status':'no_due_phase'}
    stage=due[0]
    existing=[e for e in store.snapshots() if identity(e['payload']['fixture'])==identity(fx)
              and e['payload']['stage']==stage]
    if existing:
        if existing[0]['payload']['fixture']!=fx:
            raise ValueError('Megváltozott mérkőzésazonosság')
        return {'status':'duplicate','entry_hash':existing[0]['entry_hash']}
    quotes=radar_quotes(store.backend,fx,captured) if book else []
    quote=next((q for q in quotes if q['book']==book),None)
    body=snapshot(fx=fx,stage=stage,captured=captured,history=history,
                  history_source=history_source,include_t5=include_t5,
                  dataset_kind=dataset_kind,estimate=estimate,market=quote)
    try:
        return store.save(body,clock=clock)
    except ValueError:
        # A concurrent tick may have won the database's shared atomic claim.
        if any(identity(e['payload']['fixture'])==identity(fx) and e['payload']['stage']==stage
               and e['payload']['fixture']==body['fixture'] for e in store.snapshots()):
            return {'status':'duplicate'}
        raise
