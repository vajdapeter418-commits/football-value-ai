"""Inert ASGI entrypoint. No secrets, connection, trigger or worker on startup."""
from fastapi import FastAPI, Response

from goal_radar.neon_offline import offline_app as synthetic_factory

LIVE_APPROVED = False
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.post('/tick')
def disabled():
    return Response(status_code=403)
