"""Immutable point-in-time research payloads; no provider client or network I/O."""
from datetime import date, datetime, time, timedelta, timezone
import math
from zoneinfo import ZoneInfo

from forecast_journal import digest, utc
from . import VERSION
from .model import no_vig, predict, totals

BUD = ZoneInfo('Europe/Budapest')
STAGES = ('morning', 'T-60', 'T-15', 'T-5')
FEATURES = ('xg_xga', 'home_away_form', 'lineup', 'motivation', 'tactics')


def text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise ValueError('Hiányzó vagy túl hosszú szöveg')
    return value.strip()


def fixture(value):
    keys = ('id', 'league', 'season', 'home', 'away', 'kickoff')
    out = {k: text(value[k]) for k in keys}
    out['kickoff'] = utc(out['kickoff']).isoformat()
    if out['home'] == out['away']:
        raise ValueError('Két különböző csapat szükséges')
    year = int(out['season'][:4])
    if out['season'] != f'{year}/{str(year+1)[-2:]}' or not (
        datetime(year, 7, 1, tzinfo=timezone.utc) <= utc(out['kickoff']) < datetime(year+1, 7, 1, tzinfo=timezone.utc)
    ):
        raise ValueError('A kezdés és az idény eltér')
    return out


def windows(kickoff, include_t5=False):
    k = utc(kickoff)
    morning = datetime.combine(k.astimezone(BUD).date(), time(8), BUD).astimezone(timezone.utc)
    result = {'morning': (morning, min(morning + timedelta(minutes=15), k - timedelta(minutes=60))),
              'T-60': (k-timedelta(minutes=60), k-timedelta(minutes=55)),
              'T-15': (k-timedelta(minutes=15), k-timedelta(minutes=10))}
    if include_t5:
        result['T-5'] = (k-timedelta(minutes=5), k)
    return result


def stage_open(kickoff, captured, stage, include_t5=False):
    bounds = windows(kickoff, include_t5).get(stage)
    return bool(bounds and bounds[0] <= utc(captured) < bounds[1])


def provenance(value, cutoff):
    # This is an operator/source assertion, not independent authentication.
    if value.get('verified') is not True:
        raise ValueError('Nem ellenőrzött adat nem használható')
    source = text(value['source'])
    reference = text(value['reference'])
    observed, available = utc(value['observed_at']), utc(value['available_at'])
    if available > observed or observed > utc(cutoff):
        raise ValueError('Jövőbeli vagy későn elérhető adat')
    return {'source': source, 'reference': reference, 'verified': True,
            'verification_scope': 'operator_attestation_not_independent_authentication',
            'observed_at': observed.isoformat(), 'available_at': available.isoformat()}


MAX_AGE_MINUTES = {'morning': 15, 'T-60': 10, 'T-15': 5, 'T-5': 2}


def match_key(fx):
    return tuple(fx[k] for k in ('league', 'season', 'home', 'away', 'kickoff'))


def market_expired(quote, stage, cutoff):
    return utc(cutoff) - utc(quote['available_at']) > timedelta(minutes=MAX_AGE_MINUTES[stage])


def market_forecast(value, fx, cutoff):
    stage = next((s for s in STAGES if stage_open(fx['kickoff'], cutoff, s, True)), None)
    if stage is None:
        raise ValueError('Piaci adat fázison kívül')
    if not value.get('observed_at') or not value.get('available_at'):
        raise ValueError('Hiányzó piaci időbélyeg')
    if value.get('fixture_id') != fx['id'] or utc(value['kickoff']) != utc(fx['kickoff']):
        raise ValueError('Más mérkőzés vagy megváltozott kezdés')
    if value.get('line') != 2.5 or value.get('period') != 'regulation':
        raise ValueError('Csak rendes játékidős Over/Under 2.5')
    p = provenance(value, cutoff)
    if 'source_scope' in value:
        if value['source_scope'] not in ('market', 'bookmaker', 'legacy_unknown'):
            raise ValueError('Ismeretlen időbélyegforrás')
        p['source_scope'] = value['source_scope']
    if market_expired(p, stage, cutoff):
        raise ValueError('Elavult piaci adat')
    return {**p, **no_vig(value['over_odds'], value['under_odds']),
            'book': text(value['book']), 'fixture_id': fx['id'], 'kickoff': fx['kickoff'],
            'line': 2.5, 'period': 'regulation',
            'over_odds': value['over_odds'], 'under_odds': value['under_odds']}


def ai_forecast(value, fx, cutoff):
    if value.get('fixture_id') != fx['id'] or utc(value['kickoff']) != utc(fx['kickoff']):
        raise ValueError('Más mérkőzéshez tartozó AI-előrejelzés')
    if value.get('line') != 2.5 or value.get('period') != 'regulation':
        raise ValueError('Az AI-piac nem rendes játékidős O/U 2.5')
    p = value['over25']
    if type(p) not in (int, float) or not math.isfinite(p) or not 0 <= p <= 1:
        raise ValueError('Az AI-valószínűség 0 és 1 közötti legyen')
    return {**provenance(value, cutoff), 'over25': p, 'under25': 1-p,
            'fixture_id': fx['id'], 'kickoff': fx['kickoff'], 'line': 2.5,
            'period': 'regulation', 'model_version': text(value['model_version']),
            'import_kind': text(value['import_kind'])}


def snapshot(*, fx, stage, captured, history, history_source, dataset_kind='offline_fixture',
             market=None, markets=None, external_ai=None, evidence=(), include_t5=False, estimate=None):
    fx = fixture(fx)
    captured = utc(captured)
    if dataset_kind not in ('offline_fixture', 'historical_replay', 'prospective'):
        raise ValueError('Ismeretlen adatmód')
    if not stage_open(fx['kickoff'], captured, stage, include_t5):
        raise ValueError('A pillanatkép időablaka nem nyitott; kimaradt minta nem pótolható')
    source = provenance(history_source, captured)
    season_start = datetime(int(fx['season'][:4]), 7, 1).date()
    selected = [m for m in history if season_start <= m[4] < captured.date()]
    model = predict(selected, fx['home'], fx['away'], captured, estimate)
    features = {name: None for name in FEATURES}
    for e in evidence:
        name = e['feature']
        if name not in features or features[name] is not None:
            raise ValueError('Ismeretlen vagy duplikált kiegészítő adat')
        features[name] = {**provenance(e, captured), 'value': text(e['value']),
                          'usage': 'context_only_not_weighted'}
    body = {'version': VERSION, 'dataset_kind': dataset_kind, 'fixture': fx, 'stage': stage,
            'captured_at': captured.isoformat(), 'history_source': source, 'statistical': model,
            'market': market_forecast(market, fx, captured) if market is not None else None,
            'external_ai': ai_forecast(external_ai, fx, captured) if external_ai else None,
            'features': features, 'combined_forecast': None,
            'policy': 'no_fitted_weights_or_validated_thresholds; no_bets_or_transfers'}
    if markets is not None:
        body['markets'] = [market_forecast(q, fx, captured) for q in sorted(markets, key=lambda x:x['book'])]
        body['market'] = body['markets'][0] if body['markets'] else None
    validate_snapshot(body)
    return body


def validate_snapshot(body):
    fx = fixture(body['fixture'])
    t = utc(body['captured_at'])
    if body['version'] != VERSION or body['dataset_kind'] not in ('offline_fixture', 'historical_replay', 'prospective'):
        raise ValueError('Ismeretlen pillanatkép-formátum')
    if not stage_open(fx['kickoff'], t, body['stage'], include_t5=True):
        raise ValueError('Hibás időablak')
    provenance(body['history_source'], t)
    model = body['statistical']
    expected = totals(model['gh'], model['gv'])
    if any(not math.isclose(model[k], v, rel_tol=0, abs_tol=1e-12) for k, v in expected.items()):
        raise ValueError('Eltérő gólparaméterből származó valószínűség')
    history = model['history']
    if model['history_hash'] != digest(history) or any(r[4] >= t.date().isoformat() for r in history):
        raise ValueError('Történeti adatszivárgás vagy sérült hash')
    season_start = f"{fx['season'][:4]}-07-01"
    if (len(history) < 60 or len({(r[0],r[1],r[4]) for r in history}) != len(history)
            or any(r[4] < season_start or type(r[2]) is not int or type(r[3]) is not int
                   or min(r[2],r[3]) < 0 for r in history)):
        raise ValueError('Hibás történeti minta')
    counts = [len(history),sum(r[0]==fx['home'] for r in history),sum(r[1]==fx['away'] for r in history)]
    baseline=(sum(r[2]+r[3]>=3 for r in history)+1)/(len(history)+2)
    if not math.isclose(model['league_baseline_over25'],baseline,rel_tol=0,abs_tol=1e-12):
        raise ValueError('Eltérő liga-referencia')
    if model['counts'] != counts or min(counts[1:]) < 3:
        raise ValueError('Eltérő vagy elégtelen mintaméret')
    past = [(*r[:4], date.fromisoformat(r[4])) for r in history]
    replay = predict(past, fx['home'], fx['away'], t)
    for field in ('model_version', 'model_code_hash', 'history_hash', 'gh', 'gv'):
        if model.get(field) != replay[field]:
            raise ValueError(f'Nem reprodukálható modelladat: {field}')
    if 'markets' in body:
        quotes = body['markets']
        books = [q['book'] for q in quotes]
        if (books != sorted(set(books)) or body['market'] != (quotes[0] if quotes else None)
                or any(market_forecast(q, fx, t) != q for q in quotes)):
            raise ValueError('Hibás többirodás minta')
    if body['market'] is not None:
        normalized = market_forecast(body['market'], fx, t)
        if normalized != body['market']:
            raise ValueError('Módosított piaci előrejelzés')
    if body['external_ai'] and ai_forecast(body['external_ai'], fx, t) != body['external_ai']:
        raise ValueError('Módosított AI-előrejelzés')
    if set(body['features']) != set(FEATURES) or body['combined_forecast'] is not None:
        raise ValueError('Nem támogatott súlyozás')
    for e in body['features'].values():
        if e is not None:
            provenance(e, t)
            if e['usage'] != 'context_only_not_weighted':
                raise ValueError('Nem tesztelt kiegészítő súly')
