"""Run from the staged directory using its isolated interpreter."""
import asyncio
import platform
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import main
import psycopg


async def check():
    messages = []

    async def send(message):
        messages.append(message)

    async def receive():
        return {'type': 'http.request', 'body': b''}

    await main.app(dict(type='http', method='POST', path='/tick', headers=[],
                        query_string=b'', scheme='https', http_version='1.1'), receive, send)
    assert messages[0]['status'] == 403 and main.LIVE_APPROVED is False
    print(platform.machine(), sys.version, psycopg.__version__, 'ASGI 403')


asyncio.run(check())
