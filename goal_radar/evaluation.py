"""Chronological research metrics; no fitting, staking, or claimed profitability."""
from collections import Counter
from datetime import timedelta
import math

from forecast_journal import now, utc
from .core import ai_forecast, fixture, market_forecast, match_key, windows
from .model import predict
from .storage import identity

EPSILON = 1e-15  # numerical log protection, not a model threshold


def score(rows):
    n = len(rows)
    if not n:
        return {'n': 0, 'brier': None, 'log_loss': None, 'ece': None, 'calibration': [], 'clipped': 0}
    bins = [[] for _ in range(10)]
    losses, briers, clipped = [], [], 0
    for p, y in rows:
        if type(p) not in (int,float) or not math.isfinite(p) or not 0 <= p <= 1 or y not in (0,1):
            raise ValueError('Érvénytelen mérési adat')
        q = min(1-EPSILON, max(EPSILON, p))
        clipped += int(q != p)
        losses.append(-y*math.log(q)-(1-y)*math.log1p(-q))
        briers.append((p-y)**2)
        bins[min(9,int(p*10))].append((p,y))
    calibration = []
    for i, group in enumerate(bins):
        if group:
            predicted = sum(p for p,y in group)/len(group)
            observed = sum(y for p,y in group)/len(group)
            calibration.append({'bin': i, 'lower': i/10, 'upper': (i+1)/10,
                                'n':len(group), 'predicted':predicted, 'observed':observed})
    return {'n':n, 'brier':sum(briers)/n, 'log_loss':sum(losses)/n,
            'ece':sum(abs(b['predicted']-b['observed'])*b['n'] for b in calibration)/n,
            'calibration':calibration, 'clipped':clipped}


def summarize(rows, total, skipped=None):
    sources = ('statistical','league_baseline','market','external_ai')
    def group(selected):
        out = {s: {**score([(r[s],r['y']) for r in selected if r.get(s) is not None]),
                   'coverage':sum(r.get(s) is not None for r in selected)/len(selected) if selected else 0}
               for s in sources}
        paired = [r for r in selected if r.get('market') is not None]
        out['market_paired'] = {
            'model':score([(r['statistical'],r['y']) for r in paired]),
            'market':score([(r['market'],r['y']) for r in paired])}
        return out
    return {'eligible':total, 'evaluated':len(rows),
            'model_coverage':len(rows)/total if total else 0,
            'skipped':dict(skipped or {}), 'overall':group(rows),
            'by_league':{l:group([r for r in rows if r['league']==l]) for l in sorted({r['league'] for r in rows})},
            'rows':rows, 'weights_validated':False, 'profit_tested':False}


def walk_forward(records, *, estimate=None, stage_minutes=60):
    """Records contain exact kickoff/result-availability timestamps and league IDs.

    Targets are scored only with a verified final result. Training excludes the
    whole cutoff UTC day, future result availability, other leagues and seasons.
    Market/AI selection is supplied per fixture, never chosen by outcome.
    """
    if stage_minutes not in (60,15,5):
        raise ValueError('Nem támogatott tesztfázis')
    parsed = []
    for r in records:
        fx = fixture(r['fixture'])
        available = utc(r['result_available_at'])
        if any(type(r[k]) is not int or r[k]<0 for k in ('home_goals','away_goals')):
            raise ValueError('Érvénytelen eredmény')
        if available < utc(fx['kickoff'])+timedelta(minutes=90):
            raise ValueError('A végeredmény túl korán lenne elérhető')
        parsed.append({**r, 'fixture':fx, 'available':available})
    keys = [identity(r['fixture']) for r in parsed]
    matches = {match_key(r['fixture']) for r in parsed}
    if len(set(keys)) != len(keys) or len(matches) != len(keys):
        raise ValueError('Duplikált mérkőzés a visszatesztben')
    rows, skipped = [], Counter()
    for r in sorted(parsed,key=lambda r:(utc(r['fixture']['kickoff']),identity(r['fixture']))):
        f = r['fixture']
        if r.get('result_verified') is not True:
            skipped['unverified_result'] += 1
            continue
        cutoff = utc(f['kickoff'])-timedelta(minutes=stage_minutes)
        past = [x for x in parsed if x.get('result_verified') is True
                and x['fixture']['league']==f['league'] and x['fixture']['season']==f['season']
                and x['available']<=cutoff and utc(x['fixture']['kickoff']).date()<cutoff.date()]
        history = [(x['fixture']['home'],x['fixture']['away'],x['home_goals'],x['away_goals'],
                    utc(x['fixture']['kickoff']).date()) for x in past]
        try:
            model = predict(history,f['home'],f['away'],cutoff,estimate)
        except ValueError:
            skipped['insufficient_history'] += 1
            continue
        row = {'fixture_id':f['id'],'league':f['league'],'cutoff':cutoff.isoformat(),
               'y':int(r['home_goals']+r['away_goals']>=3), 'statistical':model['over25'],
               'league_baseline':(sum(m[2]+m[3]>=3 for m in history)+1)/(len(history)+2),
               'market':None,'external_ai':None}
        for name,validator in [('market',market_forecast),('external_ai',ai_forecast)]:
            if r.get(name):
                try:
                    prediction=validator(r[name],f,cutoff)
                    row[name]=prediction['over25']
                except (ValueError,KeyError,TypeError):
                    skipped[f'{name}_unavailable_at_cutoff'] += 1
        rows.append(row)
    report = summarize(rows,len(parsed),skipped)
    report['mode']='historical_walk_forward_not_prospective'
    report['stage_minutes']=stage_minutes
    report['league_coverage'] = {league: {'eligible': sum(r['fixture']['league']==league for r in parsed),
        'evaluated': sum(r['league']==league for r in rows)} for league in sorted({r['fixture']['league'] for r in parsed})}
    return report


def prospective_report(snapshots, results, registrations=(), *, clock=now, trial=None):
    """Predeclared T-15 protocol; count unique real fixtures, never replay/demo."""
    result_map={identity(r['fixture']):r for r in results}
    rows=[]
    as_of = utc(clock())
    plans = {}
    matches = set()
    for plan in registrations:
        fx = fixture(plan['fixture'])
        bounds = windows(fx['kickoff'], 'T-5' in plan['stages'])
        if (identity(fx) in plans or match_key(fx) in matches or plan['stages'] != list(bounds)
                or utc(plan['registered_at']) >= min(start for start, end in bounds.values())):
            raise ValueError('Hibás vagy duplikált előregisztráció')
        plans[identity(fx)] = (fx, bounds, plan.get('misses', {}))
        matches.add(match_key(fx))
    captures = {}
    skipped = Counter()
    phases = []
    eligible = len(plans)
    model_hashes=set()
    pending=0
    for entry in snapshots:
        p=entry['payload']
        if p['dataset_kind'] != 'prospective':
            continue
        key, stage = identity(p['fixture']), p['stage']
        if key not in plans:
            skipped['unregistered_snapshot'] += 1
            continue
        fx, bounds, _ = plans[key]
        if fx != p['fixture'] or stage not in bounds or (key, stage) in captures:
            raise ValueError('Eltérő vagy duplikált prospektív fázis')
        captures[key, stage] = p

    for key, (fx, bounds, misses) in plans.items():
        for stage, (start, end) in bounds.items():
            status = ('captured' if (key, stage) in captures else
                      'missed' if as_of >= end else 'open' if as_of >= start else 'upcoming')
            if trial:
                first, deadline, stopped = trial
                if end <= first or start >= deadline:
                    status = 'outside'
                elif (key, stage) in captures:
                    if not captures[key, stage].get('market'):
                        status = 'statistics_only'
                elif (stopped or as_of >= deadline) and end > as_of:
                    status = 'interrupted'
            if stage == 'T-15':
                target_status = status
            note = misses.get(stage, {})
            phases.append({'fixture': fx, 'stage': stage, 'status': status,
                           'reason_at': note.get('recorded_at'),
                           'reason': note.get('reason', 'no_snapshot_in_window') if status == 'missed' else None})
        p = captures.get((key, 'T-15'))
        if p is None:
            if target_status in ('outside', 'interrupted'):
                eligible -= 1
                skipped[target_status + '_T-15'] += 1
            else:
                skipped['missed_T-15' if target_status == 'missed' else 'pending_T-15'] += 1
            continue
        model_hashes.add(p['statistical']['model_code_hash'])
        result=result_map.get(key)
        if result is None:
            pending+=1
            continue
        if result['fixture']!=p['fixture'] or utc(result['final_at'])<=utc(p['captured_at']):
            raise ValueError('Eltérő mérkőzés vagy visszadátumozott eredmény')
        row={'fixture_id':p['fixture']['id'],'league':p['fixture']['league'],
             'y':int(result['home_goals']+result['away_goals']>=3),
             'statistical':p['statistical']['over25'],
             'league_baseline':p['statistical']['league_baseline_over25'],
             'market':None,'external_ai':None}
        for name in ('market','external_ai'):
            if p[name]:row[name]=p[name]['over25']
        rows.append(row)
    if len(model_hashes)>1:
        raise ValueError('Eltérő modellverziók: külön prospektív protokoll és értékelés szükséges')
    skipped['pending_result'] = pending
    report = summarize(rows, eligible, skipped)
    report['phases'] = phases
    report['phase_coverage'] = {}
    for stage in dict.fromkeys(r['stage'] for r in phases):
        counts = Counter(r['status'] for r in phases if r['stage'] == stage)
        if trial:
            report['phase_coverage'][stage] = phase_summary(counts)
            continue
        total = sum(counts.values())
        report['phase_coverage'][stage] = {'registered': total, 'captured': counts['captured'],
            'missed': counts['missed'], 'coverage': counts['captured'] / total}
    report.update(mode='prospective_frozen_T-15_v1', target=500, first_review=300,
                  target_reached=len(rows)>=500, first_review_reached=len(rows)>=300)
    return report


def phase_summary(counts):
    complete = counts['captured'] + counts['statistics_only']
    total = complete + counts['missed']
    return dict(registered=total, coverage=complete / total if total else None,
                **{k: counts[k] for k in ('captured', 'statistics_only', 'missed',
                                          'interrupted', 'outside', 'open', 'upcoming')})
