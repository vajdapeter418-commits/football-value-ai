"""Strict, read-only adapters. No I/O during import."""
import csv
import hashlib
import io
from datetime import datetime, date, timedelta
from urllib.request import build_opener
from prematch_archive import NoRedirect
from zoneinfo import ZoneInfo

from forecast_cloud import restore_journal
from forecast_journal import utc, digest
from odds_radar.core import provider_timestamp, safe_price
from .core import fixture, market_forecast
from .model import load_history

try:
    from league_data import SPORT_TO_LEAGUE  # expanded catalogue in PR 20
except ModuleNotFoundError:
    SPORT_TO_LEAGUE = {'soccer_epl':'E0', 'soccer_germany_bundesliga':'D1',
                       'soccer_spain_la_liga':'SP1', 'soccer_italy_serie_a':'I1',
                       'soccer_france_ligue_one':'F1'}


def event_fixture(event):
    k = utc(event['commence_time'])
    year = k.year - int(k.month < 7)
    return fixture(dict(id=event['id'], league=SPORT_TO_LEAGUE[event['sport_key']],
                        season=f'{year}/{(year+1)%100:02}', home=event['home_team'],
                        away=event['away_team'], kickoff=k.isoformat()))


def csv_url(fx):
    if fx['league'] not in SPORT_TO_LEAGUE.values():
        raise ValueError('Ismeretlen liga')
    code = fx['season'][2:4] + fx['season'][-2:]
    return f"https://www.football-data.co.uk/mmz4281/{code}/{fx['league']}.csv"


def fetch_csv(url):
    with build_opener(NoRedirect()).open(url, timeout=12) as response:
        if response.geturl() != url or response.status != 200:
            raise ValueError('Nem várt CSV-forrás')
        return response.read(12*1024*1024+1)


def parse_csv(raw, fx, observed):
    history = load_history(raw, fx['league'])
    start = date(int(fx['season'][:4]),7,1)
    if any(not start <= m[4] <= observed.date() or max(m[2:4]) > 100 for m in history):
        raise ValueError('Hibás idény vagy eredmény')
    if not history:
        raise ValueError('Üres liga')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp1252')
    finals = []
    for r in csv.DictReader(io.StringIO(text)):
        if r['Div'] != fx['league'] or not (r.get('Time') and r['FTHG'] and r['FTAG']):
            continue
        # Football-Data times are UK local. Never infer a kickoff from a date.
        local = datetime.strptime(r['Date']+' '+r['Time'], '%d/%m/%Y %H:%M')
        uk = local.replace(tzinfo=ZoneInfo('Europe/London'))
        if uk.utcoffset() != uk.replace(fold=1).utcoffset():
            continue
        if utc(uk)+timedelta(hours=2) <= observed:
            finals.append([r['HomeTeam'].strip(), r['AwayTeam'].strip(), utc(uk).isoformat(),
                           int(r['FTHG']), int(r['FTAG'])])
    stamp = observed.isoformat()
    return dict(history=[[*r[:4],r[4].isoformat()] for r in history], finals=finals,
                source=dict(source='Football-Data', verified=True, observed_at=stamp, available_at=stamp,
                            reference=csv_url(fx)+'#sha256='+hashlib.sha256(raw).hexdigest()))


def journal_histories(exported):
    if not exported:
        return {}
    restore_journal(exported).close()
    result = {}
    for entry in exported['entries']:
        p = entry['payload']
        f = p['fixture']
        fx = fixture(dict(f, id=f['fixture_id'], kickoff=f['kickoff_utc']))
        if p['source_url'] != csv_url(fx) or p['history_hash'] != digest(p['history']):
            raise ValueError('Eltérő naplóforrás')
        result[digest(fx)] = dict(history=p['history'], source=dict(verified=True,
            source='existing_forecast_journal', reference=entry['entry_hash'],
            available_at=p['observed_at'], observed_at=p['recorded_at']))
    return result


def history_at(data, fx, t):
    if not data or not t-timedelta(hours=24) <= utc(data['source']['observed_at']) <= t:
        raise ValueError('Hiányzó vagy elavult történet')
    start = date(int(fx['season'][:4]),7,1)
    if any(len(r)!=5 or r[0]==r[1] or not all(type(g) is int and 0<=g<=100 for g in r[2:4])
           for r in data['history']):
        raise ValueError('Hibás eredménysor')
    return [(*r[:4],date.fromisoformat(r[4])) for r in data['history']
            if start <= date.fromisoformat(r[4]) < t.date()]


def prices(event, fx, books, t):
    if event_fixture(event) != fx:
        raise ValueError('Megváltozott mérkőzés')
    pairs = {}
    for book in event.get('bookmakers', []):
        name = book.get('key')
        if name not in books:
            continue
        for m in book.get('markets', []):
            if m.get('key') != 'totals':
                continue
            sides = [o for o in m.get('outcomes', []) if o.get('point') == 2.5]
            odds = {o.get('name'):o.get('price') for o in sides}
            if len(sides)!=2 or set(odds)!={'Over','Under'} or not all(map(safe_price,odds.values())):
                continue
            stamp, scope = provider_timestamp(book, m)
            if stamp is None:
                continue
            q = dict(fixture_id=fx['id'], kickoff=fx['kickoff'], book=name, line=2.5,
                     period='regulation', over_odds=odds['Over'], under_odds=odds['Under'],
                     source='odds_radar_totals', reference=f"{fx['id']}:{name}:{t.isoformat()}",
                     observed_at=t.isoformat(), available_at=stamp.isoformat(), source_scope=scope, verified=True)
            try:
                pair = market_forecast(q, fx, t)
            except (TypeError, ValueError):
                continue
            pairs[name] = pair if name not in pairs else None
    return [q for q in pairs.values() if q]
