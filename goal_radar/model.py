"""No new fitted model: adapt the existing application estimator unchanged."""
import csv
import hashlib
import inspect
import io
import math
from datetime import datetime

from forecast_journal import canonical, digest, utc
from . import VERSION


def estimator():
    # Importing the application does not execute its __main__ or fetch data.
    from streamlit_app import becsles
    return becsles


def totals(gh, gv):
    if any(type(x) not in (int, float) or not math.isfinite(x) or not 0 < x <= 20 for x in (gh, gv)):
        raise ValueError('Érvénytelen Poisson-gólátlag')
    lam = gh + gv
    p2 = math.exp(-lam) * lam * lam / 2
    under = math.exp(-lam) * (1 + lam + lam * lam / 2)
    return {'expected_total': lam, 'over25': 1 - under, 'under25': under, 'exactly2': p2}


def no_vig(over, under):
    if any(type(x) not in (int, float) or not math.isfinite(x) or x <= 1 for x in (over, under)):
        raise ValueError('Két érvényes, azonos piacú decimális odds szükséges')
    a, b = 1 / over, 1 / under
    return {'over25': a / (a + b), 'under25': b / (a + b),
            'overround': a + b - 1, 'method': 'proportional_two_way_no_vig'}


def load_history(raw, league):
    """Strict offline CSV parser; never downloads or invents missing features."""
    if not isinstance(raw, bytes) or len(raw) > 12 * 1024 * 1024:
        raise ValueError('Érvénytelen CSV')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp1252')
    reader = csv.DictReader(io.StringIO(text))
    if not {'Div', 'Date', 'HomeTeam', 'AwayTeam', 'FTHG', 'FTAG'}.issubset(reader.fieldnames or []):
        raise ValueError('Hiányzó eredményoszlop')
    rows = []
    for r in reader:
        if r['Div'] != league or not r['FTHG'] or not r['FTAG']:
            continue
        h, a = r['HomeTeam'].strip(), r['AwayTeam'].strip()
        hg, ag = int(r['FTHG']), int(r['FTAG'])
        if not h or not a or h == a or min(hg, ag) < 0:
            raise ValueError('Érvénytelen mérkőzés')
        rows.append((h, a, hg, ag, datetime.strptime(r['Date'], '%d/%m/%Y').date()))
    if len({(r[0], r[1], r[4]) for r in rows}) != len(rows):
        raise ValueError('Duplikált eredmény')
    return sorted(rows, key=lambda m: (m[4], m[0], m[1]))


def predict(history, home, away, cutoff, estimate=None):
    cutoff = utc(cutoff)
    past = sorted((m for m in history if m[4] < cutoff.date()), key=lambda m: (m[4], m[0], m[1]))
    if home == away or len({(m[0], m[1], m[4]) for m in past}) != len(past):
        raise ValueError('Azonos csapat vagy duplikált mérkőzés')
    nh, na = sum(m[0] == home for m in past), sum(m[1] == away for m in past)
    if len(past) < 60 or min(nh, na) < 3:
        raise ValueError('Kevés adat: 60 ligameccs, 3 hazai és 3 vendég szükséges')
    fn = estimate or estimator()
    _, gh, gv, _, _ = fn(past, home, away)
    stored = [[*m[:4], m[4].isoformat()] for m in past]
    return {**totals(gh, gv), 'gh': gh, 'gv': gv, 'counts': [len(past), nh, na],
            'model_version': VERSION, 'model_code_hash': hashlib.sha256((inspect.getsource(fn) + inspect.getsource(totals)).encode()).hexdigest(),
            'history': stored, 'history_hash': digest(stored),
            'league_baseline_over25': (sum(m[2]+m[3]>=3 for m in past)+1)/(len(past)+2),
            'history_policy': 'strictly_before_capture_utc_day; same_day_excluded'}
