"""Synthetic ASGI factory only. No configured app, credentials or scheduler."""
from datetime import datetime, timezone

from fastapi import FastAPI, Header, HTTPException, Response
from psycopg import Error
from psycopg_pool import PoolTimeout

from odds_radar.budget import begin_write, _get, _set
from .trial import read, tick
from .cadence import refresh

LIVE_APPROVED = False


def validate(trigger_id, header, event):
    """Called only behind Neon ingress in the proposed deployment."""
    if not isinstance(header, str) or not header.strip():
        raise HTTPException(401)
    try:
        trigger = event['trigger']
        if (not isinstance(trigger_id, str) or not trigger_id.strip()
                or trigger['id'] != trigger_id or trigger['type'] != 'schedule'
                or event['invocation_id'] != header or type(event['version']) is not int or event['version'] != 1):
            raise HTTPException(403)
        slot = datetime.fromisoformat(event['data']['scheduled_at'])
        if slot.tzinfo is None or slot.second or slot.microsecond:
            raise ValueError
        slot = slot.astimezone(timezone.utc)
        if slot.second:
            raise ValueError
        return slot
    except (TypeError, KeyError, ValueError, OverflowError):
        raise HTTPException(400) from None


def deliver(api, csv, trigger_id, header, event, *, controller=None):
    slot = validate(trigger_id, header, event)
    store = api.store
    state = read(store)
    if not state or state.get('synthetic') is not True:
        raise HTTPException(403)
    if controller is not None and not controller.permits(trigger_id, state['id']):
        return 'blocked'
    if slot < datetime.fromisoformat(state['start']):
        return 'early'
    prefix = 'neon:' + state['id']
    keys = [prefix + ':event:' + header, prefix + ':slot:' + slot.isoformat()]
    # Commit BEFORE tick. A crash may lose this minute, never replay a charge.
    with store.connect() as db:
        begin_write(db)
        if not 0 <= (api.clock() - slot).total_seconds() < 60:
            return 'stale'
        if _get(db, 'trial24:report'):
            return 'finished'
        if any(_get(db, key) for key in keys):
            return 'duplicate'
        for key in keys:
            _set(db, key, '1')
    return tick(api, csv)


def idle_slot(cached, slot):
    return cached is not None and cached[0] < slot < cached[1]


class AdaptiveDelivery:
    """Bind to one immutable trial/store. A cold instance always reconciles."""

    def __init__(self, trigger_id, make_api, csv, *, controller=None):
        self.trigger_id = trigger_id
        self.make_api = make_api
        self.csv = csv
        self.controller = controller
        self.interval = None
        self.finished = False

    def __call__(self, header, event):
        slot = validate(self.trigger_id, header, event)
        if self.finished:
            return "finished"
        cached = self.interval
        if idle_slot(cached, slot):
            return 'idle'
        api = self.make_api()
        outcome = deliver(api, self.csv, self.trigger_id, header, event, controller=self.controller)
        if outcome == 'active':
            self.interval = (slot, refresh(api.store, slot))
        elif outcome == "finished":
            self.finished = True
        return outcome


def offline_app(trigger_id, make_api, csv, *, controller=None):
    dispatch = AdaptiveDelivery(trigger_id, make_api, csv, controller=controller)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post('/tick')
    def handle(event: dict, x_neon_trigger_invocation_id: str | None = Header(None)):
        try:
            dispatch(x_neon_trigger_invocation_id, event)
        except (Error, PoolTimeout):
            return Response(status_code=503)
        return Response(status_code=204)

    return app
