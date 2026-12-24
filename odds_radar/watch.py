"""One owner-controlled, session-independent pre-match watch.

No Streamlit imports or UI calls are permitted in this module.
A daemon worker lasts only as long as its host process is alive.
"""
import logging
import threading
import uuid

from .core import ProviderError, iso, now, parse_time

LOG = logging.getLogger("odds-radar-watch")

CREATE_WATCH = """
CREATE TABLE IF NOT EXISTS radar_watch (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    token TEXT NOT NULL, enabled INTEGER NOT NULL,
    event_id TEXT NOT NULL, kickoff TEXT NOT NULL,
    interval INTEGER NOT NULL, status TEXT NOT NULL,
    started_at TEXT NOT NULL, heartbeat TEXT NOT NULL,
    last_capture TEXT, last_rows INTEGER
)
"""

class WatchStore:
    """No credentials are stored in the job record."""
    def __init__(self, store):
        self.store = store
        with self.store.connect() as db:
            db.execute(CREATE_WATCH)

    def get(self):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM radar_watch WHERE singleton=1").fetchone()
        return dict(row) if row else None

    def event(self, event_id):
        with self.store.connect() as db:
            r = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return dict(r) if r else None

    def start(self, event_id, interval, t):
        if interval not in (300,600,900):
            raise ValueError("Érvénytelen időköz")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ev = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
            if ev is None or parse_time(ev["kickoff"]) <= t:
                raise ValueError("A mérkőzés nem található vagy már elkezdődött")
            previous = db.execute("SELECT enabled FROM radar_watch WHERE singleton=1").fetchone()
            if previous and previous["enabled"]:
                raise ValueError("Már van futó figyelés. Először állítsd le.")
            token = uuid.uuid4().hex
            db.execute("""INSERT INTO radar_watch VALUES (1,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(singleton) DO UPDATE SET token=excluded.token,
                enabled=excluded.enabled,event_id=excluded.event_id,kickoff=excluded.kickoff,
                interval=excluded.interval,status=excluded.status,started_at=excluded.started_at,
                heartbeat=excluded.heartbeat,last_capture=NULL,last_rows=NULL""",
                (token,1,event_id,ev["kickoff"],interval,"Elindítva",iso(t),iso(t),None,None))
        return token

    def update(self, token, t, status=None, enabled=None, rows=None):
        """Lease protects a newly started job from stale worker writes."""
        updates = ["heartbeat=?"]
        values = [iso(t)]
        if status is not None:
            updates.append("status=?"); values.append(status)
        if enabled is not None:
            updates.append("enabled=?"); values.append(int(enabled))
        if rows is not None:
            updates.extend(["last_capture=?","last_rows=?"]); values.extend([iso(t),rows])
        with self.store.connect() as db:
            cur=db.execute(f"UPDATE radar_watch SET {','.join(updates)} WHERE token=? AND enabled=1",
                           (*values,token))
            return bool(cur.rowcount)

    def stop(self, token, t):
        return self.update(token,t,"Kézzel leállítva",False)

class WatchManager:
    """Shared by the web sessions on one host. The thread never calls Streamlit."""
    def __init__(self, store):
        self.state = WatchStore(store)
        self.store = store
        self._api = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._shutdown = threading.Event()
        self._thread = None

    def configure(self, api):
        with self._lock:
            self._api = api
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="odds-radar-watch", daemon=True)
                self._thread.start()
        self._wake.set()

    def start(self, event_id, interval):
        token=self.state.start(event_id,interval,now())
        self._wake.set()
        return token

    def stop(self, token):
        stopped=self.state.stop(token,now())
        self._wake.set()
        return stopped

    def close(self):
        """For tests/shutdown; a host restart cannot guarantee this is called."""
        self._shutdown.set()
        self._wake.set()
        thread=self._thread
        if thread:
            thread.join(timeout=20)

    def _loop(self):
        while not self._shutdown.is_set():
            with self._lock:
                api=self._api
            if api:
                try:
                    self.tick(api)
                except Exception as exc:
                    # Do not log request URLs, headers, API keys, or arbitrary exception messages.
                    LOG.warning("Radar háttérhiba: %s",type(exc).__name__)
            self._wake.wait(10)
            self._wake.clear()

    def tick(self, api, clock=now):
        """One scheduler tick, deterministic under an injected clock."""
        job=self.state.get()
        if not job or not job["enabled"]:
            return "idle"
        t=clock()
        token=job["token"]
        kickoff=parse_time(job["kickoff"])
        if not kickoff or kickoff<=t:
            self.state.update(token,t,"Befejezve: mérkőzés kezdete",False)
            return "done"
        ev=self.state.event(job["event_id"])
        if not ev or ev["kickoff"]!=job["kickoff"]:
            self.state.update(token,t,"Megváltozott a kezdés vagy az esemény; újraindítás szükséges",False)
            return "rescheduled"
        if (kickoff-t).total_seconds()>3600:
            self.state.update(token,t,"Várakozás az utolsó órára")
            return "early"
        self.state.update(token,t)
        if not self.store.due("pilot:"+job["event_id"],job["interval"],t):
            return "wait"
        # Confirm job is still enabled and has not been replaced before issuing a request.
        current=self.state.get()
        if not current or not current["enabled"] or current["token"]!=token:
            return "stopped"
        try:
            result,rows=api.pilot_snapshot(ev,job["interval"],clock=clock)
        except ProviderError as exc:
            self.state.update(token,clock(),str(exc))
            return "error"
        after=clock()
        if result=="ok":
            self.state.update(token,after,f"Utolsó lekérés: {rows} odds",True,rows)
        elif result=="quota_unknown":
            self.state.update(token,after,"Ismeretlen egyenleg, később újraellenőrizzük")
        elif result=="quota":
            self.state.update(token,after,"Kreditkorlát elérve; leállítva",False)
        elif result in ("outside_window","mismatch","invalid"):
            self.state.update(token,after,"Az esemény módosult vagy megkezdődött; leállítva",False)
        return result
