#!/usr/bin/env python3
"""Read-only football pre-match odds collector. Standard library only."""
import argparse
import collections
import datetime as dt
import json
import logging
import math
import os
import pathlib
import re
import ssl
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from odds_radar.budget import begin_write, owns_trial

UTC = dt.timezone.utc
BUD = ZoneInfo("Europe/Budapest")
ROOT = pathlib.Path(__file__).resolve().parent
BOOKMAKERS = ("pinnacle", "onexbet", "williamhill", "unibet_fr", "betsson", "betclic_fr", "betvictor", "sport888")
API_ROOT = "https://api.the-odds-api.com/v4/"
LOG = logging.getLogger("odds-radar")

def now():
    return dt.datetime.now(UTC)

def iso(t):
    return t.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")

def api_iso(t):
    return t.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")

def parse_time(value):
    try:
        t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return t.astimezone(UTC) if t.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None

def day_bounds(day):
    d = dt.date.fromisoformat(day)
    return (dt.datetime.combine(d, dt.time.min, BUD).astimezone(UTC),
            dt.datetime.combine(d + dt.timedelta(days=1), dt.time.min, BUD).astimezone(UTC))

def within_window(kickoff, observed):
    return kickoff is not None and dt.timedelta(0) < kickoff - observed <= dt.timedelta(hours=1)

def safe_price(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, sport TEXT NOT NULL, league TEXT NOT NULL,
  home TEXT NOT NULL, away TEXT NOT NULL, kickoff TEXT NOT NULL, seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (
  event_id TEXT NOT NULL REFERENCES events(id), book TEXT NOT NULL, book_title TEXT NOT NULL,
  market TEXT NOT NULL, outcome TEXT NOT NULL, price REAL NOT NULL,
  captured TEXT NOT NULL, source_time TEXT, kickoff TEXT NOT NULL,
  PRIMARY KEY(event_id, book, market, outcome, captured)
);
CREATE TABLE IF NOT EXISTS observation_times (
  event_id TEXT NOT NULL, book TEXT NOT NULL, market TEXT NOT NULL, outcome TEXT NOT NULL,
  captured TEXT NOT NULL, source_scope TEXT NOT NULL,
  PRIMARY KEY(event_id, book, market, outcome, captured),
  FOREIGN KEY(event_id, book, market, outcome, captured)
    REFERENCES observations(event_id, book, market, outcome, captured) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS observations_event ON observations(event_id, captured);
CREATE INDEX IF NOT EXISTS observations_date ON observations(kickoff, captured);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY, day TEXT NOT NULL, scope TEXT NOT NULL,
  ts TEXT NOT NULL, charged INTEGER NOT NULL, status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attempts (scope TEXT PRIMARY KEY, ts TEXT NOT NULL);
"""

# Side table keeps the original nine-column observations schema readable.
TIMED_ROWS = """observations o LEFT JOIN observation_times ot
    USING (event_id, book, market, outcome, captured)"""


class Store:
    def __init__(self, path):
        self.path = str(path)
        pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript(SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return db

    def meta(self, key, value):
        with self.connect() as db:
            begin_write(db)
            db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, str(value)))

    def setting(self, key, fallback=""):
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else fallback

    def monthly_budget(self, t):
        from odds_radar.budget import balance
        with self.connect() as db:
            return balance(db, t)

    def used(self, day):
        with self.connect() as db:
            return db.execute("SELECT COALESCE(SUM(charged),0) AS total FROM usage WHERE day=?", (day,)).fetchone()["total"]

    def reserve(self, scope, estimate, daily_limit, t, *, verified=False, trial_id=None):
        from odds_radar.budget import balance as monthly_balance
        if type(estimate) is not int or estimate <= 0:
            raise ValueError("Invalid credit estimate")
        day = t.astimezone(BUD).date().isoformat()
        with self.connect() as db:
            begin_write(db)
            from .trial import PREFIX, allowed
            if not allowed(db, trial_id, t):
                return None
            if trial_id:
                if not owns_trial():
                    return None
                total = db.execute("SELECT COALESCE(SUM(charged),0) AS n FROM usage WHERE scope LIKE ?",
                                   (PREFIX+'%',)).fetchone()['n']
                if total + estimate > 36:
                    return None
                scope = PREFIX + scope
            used = db.execute("SELECT COALESCE(SUM(charged),0) AS total FROM usage WHERE day=?", (day,)).fetchone()["total"]
            month = monthly_balance(db, t)
            if (verified or db.execute("SELECT 1 FROM meta WHERE key='subscription'").fetchone()) and not month['fresh']:
                return None
            remaining = db.execute("SELECT value FROM meta WHERE key='remaining'").fetchone()
            if remaining:
                balance = int(remaining["value"]) - estimate
                if balance < 0:
                    return None
            if month['left'] is not None and estimate > month['left']:
                return None
            if used + estimate > min(36, daily_limit):
                return None
            if remaining:
                db.execute("UPDATE meta SET value=? WHERE key='remaining'", (str(balance),))
            cur = db.execute("INSERT INTO usage(day,scope,ts,charged,status) VALUES (?,?,?,?,?) RETURNING id",
                             (day, scope, iso(t), estimate, "reserved"))
            return cur.fetchone()["id"]

    def finish(self, reservation, actual, status):
        with self.connect() as db:
            begin_write(db)
            settle_charge(db, reservation, actual, status, now())

    def attempt(self, scope, t):
        with self.connect() as db:
            begin_write(db)
            db.execute("INSERT INTO attempts VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET ts=excluded.ts",
                       (scope, iso(t)))

    def due(self, scope, interval, t):
        with self.connect() as db:
            row = db.execute("SELECT ts FROM attempts WHERE scope=?", (scope,)).fetchone()
        return not row or (t - parse_time(row["ts"])).total_seconds() >= interval

    def add_event(self, item, seen):
        kickoff = parse_time(item.get("commence_time"))
        fields = [item.get(k) for k in ("id", "sport_key", "sport_title", "home_team", "away_team")]
        if not kickoff or not all(isinstance(v, str) and v for v in fields) or not fields[1].startswith("soccer_"):
            return False
        with self.connect() as db:
            begin_write(db)
            db.execute("""INSERT INTO events VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                 sport=excluded.sport, league=excluded.league, home=excluded.home,
                 away=excluded.away, kickoff=excluded.kickoff, seen=excluded.seen""",
                 (*fields, iso(kickoff), iso(seen)))
        return True

    def due_events(self, t):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM events WHERE kickoff>? AND kickoff<=? ORDER BY kickoff,id",
                              (iso(t), iso(t + dt.timedelta(hours=1)))).fetchall()
        return [dict(r) for r in rows]

    def capture(self, event, captured, books):
        kickoff = parse_time(event.get("commence_time"))
        if not within_window(kickoff, captured):
            return 0
        if not self.add_event(event, captured):
            return 0
        rows = normalized_rows(event, captured, books, with_scope=True)
        count = 0
        with self.connect() as db:
            begin_write(db)
            for *row, scope in rows:
                inserted = db.execute("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?) "
                                      "ON CONFLICT DO NOTHING RETURNING event_id", tuple(row)).fetchone()
                if inserted:
                    count += 1
                    if scope:
                        db.execute("INSERT INTO observation_times VALUES (?,?,?,?,?,?)",
                                   (row[0], row[1], row[3], row[4], row[6], scope))
        return count

    def archive(self, day):
        """All kickoff versions, grouped by the original Budapest match date."""
        start, end = day_bounds(day)
        with self.connect() as db:
            return [dict(row) for row in db.execute(f"""
                SELECT e.league, e.home, e.away, o.*, ot.source_scope FROM {TIMED_ROWS}
                JOIN events e ON e.id=o.event_id
                WHERE o.kickoff>=? AND o.kickoff<?
                ORDER BY o.kickoff,o.event_id,o.captured,o.book,o.market,o.outcome
            """, (iso(start), iso(end)))]

    def dashboard(self, day):
        start, end = day_bounds(day)
        with self.connect() as db:
            events = [dict(r) for r in db.execute(
                "SELECT * FROM events WHERE kickoff>=? AND kickoff<? ORDER BY kickoff,id", (iso(start), iso(end)))]
            rows = [dict(r) for r in db.execute(f"""SELECT o.*, ot.source_scope FROM {TIMED_ROWS}
                JOIN events e ON e.id=o.event_id WHERE e.kickoff>=? AND e.kickoff<?
                ORDER BY o.captured""", (iso(start), iso(end)))]
            meta = {r["key"]:r["value"] for r in db.execute("SELECT * FROM meta")}
        # Never combine series from different books, market keys, or kickoff versions.
        current_kickoffs = {e["id"]: e["kickoff"] for e in events}
        groups = collections.defaultdict(list)
        for r in rows:
            if current_kickoffs.get(r["event_id"]) == r["kickoff"]:
                k = (r["event_id"], r["book"], r["book_title"], r["market"], r["outcome"])
                groups[k].append(r)
        by_event = collections.defaultdict(list)
        for k, series in groups.items():
            first, last = series[0], series[-1]
            prices = [s["price"] for s in series]
            change = 100 * (last["price"] / first["price"] - 1)
            prev = 100 * (last["price"] / series[-2]["price"] - 1) if len(series) > 1 else None
            reversal = len(prices) >= 3 and (
                (min(prices) < prices[0] and prices[-1] > min(prices) * 1.03)
                or (max(prices) > prices[0] and prices[-1] < max(prices) * .97))
            by_event[k[0]].append({"book":k[1], "book_title":k[2], "market":k[3], "outcome":k[4],
                "first":first["price"], "last":last["price"], "change":change if len(series)>1 else None,
                "previous":prev, "reversal":reversal, "samples":len(series), "captured":last["captured"],
                "source_time":last["source_time"], "source_scope":last["source_scope"], "history":[[r["captured"],r["price"]] for r in series]})
        for e in events:
            e["series"] = by_event[e["id"]]
        budget = self.monthly_budget(now())
        meta['remaining'] = str(budget['left']) if budget['fresh'] else 'ismeretlen'
        local_today = now().astimezone(BUD).date().isoformat()
        return {"date":day,"events":events,"meta":meta,"daily_used":self.used(local_today),"now":iso(now())}

def provider_timestamp(book, market):
    """Only absence permits fallback. Invalid market timestamps never get upgraded."""
    value = market.get("last_update")
    if value is None or value == "":
        return parse_time(book.get("last_update")), "bookmaker"
    return parse_time(value), "market"


def normalized_rows(event, captured, books, *, with_scope=False):
    kickoff = parse_time(event.get("commence_time"))
    if not within_window(kickoff, captured):
        return []
    rows = {}
    conflicted = set()
    for b in event.get("bookmakers", []):
        book, title = b.get("key"), b.get("title")
        if book not in books or not isinstance(title, str):
            continue
        for m in b.get("markets", []):
            mk = m.get("key")
            if mk not in ("btts","totals","alternate_totals"):
                continue
            source_time, scope = provider_timestamp(b, m)
            if source_time and (source_time > captured or source_time >= kickoff):
                continue
            for o in m.get("outcomes", []):
                if not safe_price(o.get("price")):
                    continue
                if mk == "btts":
                    selection = {"Yes":"Igen","No":"Nem"}.get(o.get("name"))
                    market = "BTTS"
                else:
                    point = o.get("point")
                    selection = {"Over":"Felett","Under":"Alatt"}.get(o.get("name"))
                    if point not in (1.5, 2.5, 3.5, 4.5):
                        continue
                    market = f"Gól {point:g}" + (" (alternatív)" if mk=="alternate_totals" else "")
                if not selection:
                    continue
                key = (book, market, selection)
                row = (event["id"], book, title, market, selection, float(o["price"]), iso(captured),
                       iso(source_time) if source_time else None, iso(kickoff))
                if with_scope:
                    row += (scope if source_time else None,)
                if key in rows and rows[key][5:] != row[5:]:
                    conflicted.add(key)
                rows[key] = row
    return [v for k,v in rows.items() if k not in conflicted]

class ProviderError(Exception):
    pass


def settle_charge(db, reservation, actual, status, at):
    """Commit overrun and STOP together. Never undo charges on later errors."""
    from .trial import halt
    row = db.execute("SELECT charged FROM usage WHERE id=? AND status='reserved'",
                     (reservation,)).fetchone()
    if not row:
        return
    if actual is None:
        db.execute("UPDATE usage SET status=? WHERE id=?", (status, reservation))
        return
    if actual > row['charged']:
        halt(db, at)
        status = 'overrun'
    db.execute("UPDATE usage SET charged=?,status=? WHERE id=?", (actual, status, reservation))


def credit_bound(path, params):
    """Known v4 routes only. Each market costs one unit per ten bookmakers."""
    if path == 'sports/' or re.fullmatch(r'sports/\w+/events', path):
        return 0
    if not re.fullmatch(r'sports/\w+/(?:events/[a-zA-Z0-9_-]+/)?odds', path):
        return None
    if params.keys() - {'markets', 'bookmakers', 'eventIds', 'oddsFormat'}:
        return None
    markets, books = params.get('markets'), params.get('bookmakers')
    if not isinstance(markets, str) or not isinstance(books, str):
        return None
    if set(markets.split(',')) - {'totals', 'alternate_totals', 'btts'}:
        return None
    if not all(re.fullmatch(r'[a-zA-Z0-9_-]+', book) for book in books.split(',')):
        return None
    return len(markets.split(',')) * math.ceil(len(books.split(',')) / 10)


def response_cost(headers):
    from .budget import _number
    value = headers.get('x-requests-last')
    if hasattr(headers, 'get_all') and len(headers.get_all('x-requests-last', [])) != 1:
        return None
    return int(value) if _number(value) else None


class API:
    trial_id = None

    def __init__(self, key, store, books, daily_limit, *, clock=now):
        self.clock = clock
        self.key, self.store, self.books, self.daily_limit = key, store, books, daily_limit

    def request(self, path, params, estimate=0):
        params = dict(params)
        if not params and path.endswith('/odds'):
            params = dict(markets='totals', bookmakers=','.join(self.books))
        from odds_radar.budget import lease
        with lease(self.store, 'provider', self.clock, 90) as acquired:
            if not acquired:
                return None
            from .trial import allowed
            with self.store.connect() as db:
                if not allowed(db, self.trial_id, self.clock()):
                    return None
            bound = credit_bound(path, params)
            if bound is None or type(estimate) is not int or estimate != bound:
                return None
            if bound and not self._ensure_budget(bound):
                return None
            return self._request(path, params, bound)

    def _ensure_budget(self, estimate):
        # Called under the shared provider lease. Do not recursively acquire it.
        t = self.clock()
        budget = self.store.monthly_budget(t)
        if not budget['fresh'] and self.store.due('quota:sports', 60, t):
            self.store.attempt('quota:sports', t)
            try:
                self._request('sports/', {}, 0)
            except ProviderError:
                pass
            budget = self.store.monthly_budget(self.clock())
        if not budget['fresh']:
            self.store.meta("state", "Ismeretlen API-egyenleg, a díjmentes ellenőrzés sikertelen")
            return False
        if budget['left'] < estimate:
            self.store.meta("state", "API-keret elfogyott vagy túl alacsony")
            return False
        return True

    def _request(self, path, params, estimate):
        from odds_radar.budget import observe
        if type(estimate) is not int or estimate != credit_bound(path, params):
            return None
        accounting_clock = getattr(self, "accounting_clock", self.clock)
        reservation = None
        if estimate:
            reserved_at = self.clock()
            reservation = self.store.reserve(path, estimate, self.daily_limit, reserved_at,
                                             verified=True, trial_id=self.trial_id)
            if reservation is None:
                self.store.meta("state", "Napi vagy havi kreditkorlát, illetve hiányzó friss keretadat")
                return None
        url = API_ROOT + path + "?" + urlencode({**params,"apiKey":self.key})
        request = Request(url, headers={"Accept":"application/json","User-Agent":"FootballOddsRadar/1.0"})
        from .trial import allowed, record_attempt, halt, PREFIX
        if self.trial_id and not record_attempt(self.store, self.trial_id, estimate, self.clock):
            return None
        try:
            with self.store.connect() as db:
                begin_write(db)
                dispatch = self.clock()
                if reservation and dispatch.astimezone(BUD).date() != reserved_at.astimezone(BUD).date():
                    return None
                if not allowed(db, self.trial_id, dispatch):
                    return None
                try:
                    response = urlopen(request, timeout=15)
                except HTTPError as exc:
                    response = exc
                headers = response.headers or {}
                actual = response_cost(headers)
                if reservation:
                    settle_charge(db, reservation, actual,
                                  'ok' if actual is not None else 'unconfirmed', accounting_clock())
                elif actual:
                    # Even a formerly free endpoint can change price.
                    at = accounting_clock()
                    scope = (PREFIX if self.trial_id else '') + path
                    db.execute("INSERT INTO usage(day,scope,ts,charged,status) VALUES (?,?,?,?,?)",
                               (at.astimezone(BUD).date().isoformat(), scope, iso(at), actual, 'overrun'))
                    halt(db, at)
            with response as resp:
                if isinstance(resp, HTTPError):
                    raise resp
                data = json.load(resp)
                if path == "sports/" and not isinstance(data, list):
                    raise ValueError("Invalid sports list")
                observe(self.store, headers, self.clock())
                return data
        except HTTPError as exc:
            if reservation:
                observe(self.store, headers, self.clock())
            # Never include URL, key, or response body in diagnostics.
            if exc.code in (401,403,429):
                raise ProviderError(f"API HTTP {exc.code}: hozzáférés/kvóta vagy sebességkorlát") from None
            raise ProviderError(f"API HTTP {exc.code}") from None
        except (URLError,TimeoutError,ValueError,OSError) as exc:
            if self.trial_id and isinstance(getattr(exc, 'reason', exc), ssl.SSLError):
                from .trial import stop
                stop(self.store, accounting_clock())
            if reservation:
                self.store.finish(reservation,None,"error")
            raise ProviderError("API hálózati vagy adatformátum-hiba") from None

    def league_list(self):
        data = self.request("sports/",{})
        if not isinstance(data,list):
            raise ProviderError("A ligalista nem olvasható")
        return [x["key"] for x in data if isinstance(x,dict) and isinstance(x.get("key"),str)
                and re.fullmatch(r"soccer_[a-z0-9_]+",x["key"]) and x.get("active",True) and not x.get("has_outrights",False)]

    def discover(self, league, t):
        tomorrow = t.astimezone(BUD).date() + dt.timedelta(days=1)
        end = day_bounds(tomorrow.isoformat())[0] + dt.timedelta(hours=1)
        data = self.request(f"sports/{quote(league,safe='')}/events",
                            {"commenceTimeFrom":api_iso(t),"commenceTimeTo":api_iso(end)})
        if isinstance(data,list):
            for event in data:
                if isinstance(event,dict):
                    self.store.add_event(event,now())
            self.store.attempt("discover:"+league,now())
        return len(data) if isinstance(data,list) else 0

    def bulk(self, sport, events):
        return self.request(f"sports/{quote(sport,safe='')}/odds",
            {"bookmakers":",".join(self.books),"markets":"totals","oddsFormat":"decimal",
             "eventIds":",".join(e["id"] for e in events)},estimate=math.ceil(len(self.books)/10))

    def pilot_snapshot(self, event, interval=300, clock=now):
        """One selected match; a strictly pre-kickoff snapshot, capped by API reservation."""
        t = clock()
        if not within_window(parse_time(event["kickoff"]), t):
            return "outside_window", 0
        scope = "pilot:" + event["id"]
        # Reserve a shared attempt before network I/O; no duplicate query from a page rerun.
        with self.store.connect() as db:
            begin_write(db)
            row = db.execute("SELECT ts FROM attempts WHERE scope=?", (scope,)).fetchone()
            if row and (t-parse_time(row["ts"])).total_seconds() < interval:
                return "wait", 0
            db.execute("INSERT INTO attempts VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET ts=excluded.ts",
                       (scope, iso(t)))
        if not re.fullmatch(r"soccer_[a-z0-9_]+", event["sport"]) or not event["id"]:
            return "invalid", 0
        response = self.request(
            f"sports/{quote(event['sport'],safe='')}/events/{quote(event['id'],safe='')}/odds",
            {"bookmakers":",".join(self.books),"markets":"totals,alternate_totals,btts",
             "oddsFormat":"decimal"}, estimate=3*math.ceil(len(self.books)/10))
        if response is None:
            return ("quota" if self.store.monthly_budget(self.clock())["fresh"] else "quota_unknown"), 0
        # A delayed response at or after start is never archived as pre-match.
        acquired = clock()
        if not isinstance(response,dict) or any(
            response.get(api_key) != event[local_key] for api_key, local_key in (
                ("id","id"),("sport_key","sport"),("home_team","home"),("away_team","away"))):
            return "mismatch", 0
        updated_start = parse_time(response.get("commence_time"))
        if not within_window(updated_start,acquired):
            return "outside_window", 0
        return "ok", self.store.capture(response, acquired, self.books)

    def alternate(self, event):
        return self.request(f"sports/{quote(event['sport'],safe='')}/events/{quote(event['id'],safe='')}/odds",
            {"bookmakers":",".join(self.books),"markets":"alternate_totals,btts","oddsFormat":"decimal"},
            estimate=2*math.ceil(len(self.books)/10))

def collector(api, interval, alternate, stop, leagues_filter=()):
    store = api.store
    leagues = []
    refresh_at = dt.datetime.min.replace(tzinfo=UTC)
    store.meta("mode","ÉLES API")
    store.meta("state","Adatforrás indítása")
    store.meta("daily_limit",api.daily_limit)
    store.meta("interval_seconds",interval)
    store.meta("books",",".join(api.books))
    while not stop.is_set():
        t = now()
        try:
            if t >= refresh_at:
                leagues = api.league_list()
                if leagues_filter:
                    leagues = [l for l in leagues if l in leagues_filter]
                refresh_at = t+dt.timedelta(minutes=30)
                store.meta("league_count",len(leagues))
            store.meta("state","Gyűjtő fut")
            # Schedule discovery incrementally, avoiding long blocking bursts in the odds loop.
            # Discover at most four leagues per pass; revisit every 30 minutes.
            pending = [l for l in leagues if store.due("discover:"+l,1800,t)]
            for league in pending[:4]:
                try:
                    api.discover(league,now())
                except ProviderError as exc:
                    store.attempt("discover:"+league,now())
                    if any(f"HTTP {code}" in str(exc) for code in (401,403,429)):
                        raise
                    store.meta("discovery_error",f"{league}: {exc}")
                    LOG.warning("Ligalista: %s",str(exc))
            if pending:
                store.meta("discovery_pending",max(0,len(pending)-4))
            else:
                store.meta("discovery_pending",0)
            events = store.due_events(now())
            grouped = collections.defaultdict(list)
            for e in events:
                if store.due("bulk-event:"+e["id"],interval,now()):
                    grouped[e["sport"]].append(e)
            # Oldest kickoffs first, but process only still-pre-match observations.
            for sport, group in grouped.items():
                group = [e for e in group if within_window(parse_time(e["kickoff"]),now())]
                if not group:
                    continue
                for e in group:
                    store.attempt("bulk-event:"+e["id"],now())
                response = api.bulk(sport,group)
                acquired = now()
                if response is None:
                    break
                expected = {e["id"] for e in group}
                for ev in response if isinstance(response,list) else []:
                    if isinstance(ev,dict) and ev.get("id") in expected:
                        store.capture(ev,acquired,api.books)
            if alternate:
                for e in events:
                    if not within_window(parse_time(e["kickoff"]),now()) or not store.due("alternate:"+e["id"],interval,now()):
                        continue
                    store.attempt("alternate:"+e["id"],now())
                    response = api.alternate(e)
                    if response is None:
                        break
                    if isinstance(response,dict) and response.get("id") == e["id"]:
                        store.capture(response,now(),api.books)
            store.meta("heartbeat",iso(now()))
            budget = store.monthly_budget(now())
            if store.used(t.astimezone(BUD).date().isoformat()) >= api.daily_limit:
                store.meta("state","Napi saját kreditkorlát elérve")
            elif not budget["fresh"]:
                store.meta("state","Ismeretlen API-egyenleg")
            elif budget["left"] <= 0:
                store.meta("state","Szolgáltatói kredit elfogyott")
            elif not events and not store.setting("state").startswith(("Napi saját","API-keret")):
                store.meta("state","Gyűjtő fut, várakozik a következő mérkőzésekre")
        except ProviderError as exc:
            store.meta("state",str(exc))
            LOG.warning("%s",exc)
            stop.wait(60)
        except (TypeError,KeyError,ValueError,AttributeError) as exc:
            store.meta("state","Hibás vagy hiányos szolgáltatói válasz")
            LOG.warning("Adatformátum-hiba: %s",type(exc).__name__)
        stop.wait(10)

def make_demo(store):
    """Simulated data, always in a separate database. No network used."""
    t=now().replace(second=0,microsecond=0)
    # This database is dedicated exclusively to generated sample data.
    if store.setting("mode").startswith("DEMO"):
        with store.connect() as db:
            db.execute("DELETE FROM observations")
            db.execute("DELETE FROM events")
    store.meta("mode","DEMO — MESTERSÉGES MINTAADAT")
    store.meta("state","Offline bemutató, nem élő odds")
    store.meta("books","pinnacle,onexbet,williamhill")
    for idx, (league, home, away, mins) in enumerate([
        ("Bemutató · Anglia","Northbridge FC","Westfield United",8),
        ("Bemutató · Németország","Rheintal 04","Bergstadt SV",23),
        ("Bemutató · Olaszország","Montelago","Valleverde",46),
        ("Bemutató · Franciaország","Rivière FC","Olympique Forêt",105),
    ]):
        kickoff=t+dt.timedelta(minutes=mins)
        ev={"id":f"demo-{iso(kickoff)}-{idx}","sport_key":f"soccer_demo_{idx}","sport_title":league,
            "home_team":home,"away_team":away,"commence_time":iso(kickoff)}
        store.add_event(ev,t)
        for offset in (60,50,40,30,20,10,5):
            captured=kickoff-dt.timedelta(minutes=offset)
            if captured>t:
                continue
            ev["bookmakers"]=[]
            for j,(book,title) in enumerate((("pinnacle","Pinnacle"),("onexbet","1xBet"),("williamhill","William Hill"))):
                n=(60-offset)/55
                x=round(2.15+.04*j-(.35 if idx==0 else .13)*n+(.14 if idx==0 and offset<=20 else 0),2)
                mk=[{"key":"btts","last_update":iso(captured-dt.timedelta(seconds=30)),
                     "outcomes":[{"name":"Yes","price":x},{"name":"No","price":round(1.75+.15*n+j*.03,2)}]}]
                for point in (1.5,2.5):
                    mk.append({"key":"totals" if point==2.5 else "alternate_totals","last_update":iso(captured-dt.timedelta(seconds=30)),
                     "outcomes":[{"name":"Over","point":point,"price":round((1.45 if point==1.5 else 2.05)-.15*n+j*.02,2)},
                                 {"name":"Under","point":point,"price":round((2.95 if point==1.5 else 1.78)+.17*n+j*.02,2)}]})
                ev["bookmakers"].append({"key":book,"title":title,"markets":mk})
            store.capture(ev,captured,BOOKMAKERS)
    store.meta("heartbeat",iso(now()))

def handler_for(store):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            target=urlsplit(self.path)
            if target.path=="/":
                content=(ROOT/"dashboard.html").read_bytes()
                self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8"); self.end_headers(); self.wfile.write(content)
            elif target.path=="/data":
                day=parse_qs(target.query).get("day",[now().astimezone(BUD).date().isoformat()])[0]
                try:
                    data=store.dashboard(day)
                except ValueError:
                    self.send_error(400,"Invalid date"); return
                content=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
                self.send_response(200); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Cache-Control","no-store"); self.end_headers(); self.wfile.write(content)
            else:
                self.send_error(404)
        def log_message(self,*args):
            pass
    return Handler

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true",help="Éles olvasási API, ODDS_API_KEY szükséges")
    p.add_argument("--interval",type=int,default=300,help="Oddslekérés időköze másodpercben (legalább 60)")
    p.add_argument("--daily-budget",type=int,default=16,help="Napi legfeljebb ennyi API-kredit")
    p.add_argument("--bookmakers",default=",".join(BOOKMAKERS))
    p.add_argument("--leagues",default="",help="Opcionális, vesszővel elválasztott soccer_ ligakulcsok")
    p.add_argument("--no-alternates",action="store_true",help="Kihagyja a külön alternatív gólszám- és BTTS-lekérést")
    p.add_argument("--db",help="Adatbázis elérési út")
    p.add_argument("--host",default="127.0.0.1")
    p.add_argument("--port",type=int,default=8787)
    a=p.parse_args()
    books=tuple(dict.fromkeys(x.strip() for x in a.bookmakers.split(",") if x.strip()))
    if a.interval<60 or a.daily_budget<1 or not books or len(books)>10 or not all(re.fullmatch(r"[a-z0-9_]+",b) for b in books):
        p.error("Minimum 60 másodperc, pozitív keret, 1–10 szabályos bookmaker-kulcs kell.")
    if a.live and not os.getenv("ODDS_API_KEY"):
        p.error("Hiányzik az ODDS_API_KEY környezeti változó. Kulcs nélkül futtatható a demo.")
    db=pathlib.Path(a.db) if a.db else ROOT/("data/live.sqlite3" if a.live else "data/demo.sqlite3")
    store=Store(db)
    prior_mode=store.setting("mode")
    if prior_mode and (prior_mode.startswith("DEMO") == a.live):
        p.error("Éles és demo adatbázist tilos keverni.")
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    stop=threading.Event()
    if a.live:
        api=API(os.environ["ODDS_API_KEY"],store,books,a.daily_budget)
        thread=threading.Thread(target=collector,args=(api,a.interval,not a.no_alternates,stop,tuple(a.leagues.split(",")) if a.leagues else ()),daemon=True)
        thread.start()
    else:
        make_demo(store)
    server=ThreadingHTTPServer((a.host,a.port),handler_for(store))
    print(f"Odds Radar: http://{a.host}:{a.port} — {'ÉLES' if a.live else 'DEMO'}",flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        if a.live:
            thread.join(timeout=20)

if __name__=="__main__":
    main()
