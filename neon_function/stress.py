"""Deterministic discrete-event estimate. No IO, sleep or provider."""
from datetime import datetime, timedelta, timezone
from random import Random

from goal_radar.cadence import next_check
from goal_radar.core import BUD, windows
from goal_radar.neon_offline import idle_slot
from goal_radar.sources import SPORT_TO_LEAGUE


def simulate(percent, instances=1, faults=False, month=3, t5=True):
    start = datetime(2027, month, 28 if month == 3 else 31, tzinfo=BUD).astimezone(timezone.utc)
    end = start + timedelta(days=1)
    kickoff = start + timedelta(hours=17)
    stages = windows(kickoff, t5)
    events = []
    for minute in range(1440):
        delay = 2 if faults and 1020-60 <= minute < 965 else 0
        events.append((minute + delay, minute))
        if faults and minute % 10 == 0:
            events.append((minute + delay, minute))
    cold = set(Random(23).sample(range(len(events)), len(events)*percent//100))
    cache = [None] * instances
    discovery = start
    saved, awake, claimed = set(), set(), set()
    daily = {}
    credits = accesses = 0
    day = None
    for i, (arrival, minute) in enumerate(sorted(events)):
        worker = i % instances
        if faults and arrival == 1005:
            cache = [None] * instances
        if i in cold:
            cache[worker] = None
        slot = start + timedelta(minutes=minute)
        if idle_slot(cache[worker], slot):
            continue
        accesses += 1
        awake.update(range(arrival, arrival+5))
        if faults and 1005 <= arrival < 1008:
            continue
        if arrival != minute or minute in claimed:
            continue
        claimed.add(minute)
        if faults and minute == 1015:  # crash after claim
            cache[worker] = None
            continue
        local = slot.astimezone(BUD).date()
        if day != local or slot >= discovery:
            day = local
            discovery = slot + timedelta(hours=1)
        for stage, (begin, finish) in stages.items():
            if begin <= slot < finish:
                for league in SPORT_TO_LEAGUE.values():
                    key = league, stage
                    if key in saved:
                        continue
                    saved.add(key)  # statistical snapshot even without odds
                    if credits < 36 and daily.get(day, 0) < 36:
                        daily[day] = daily.get(day, 0) + 1
                        credits += 1
        cache[worker] = slot, next_check(slot, end, discovery, [kickoff], t5)
    return dict(calls=len(events), accesses=accesses, wakes=sum(m-1 not in awake for m in awake),
                minutes=len(awake), saved=len(saved), missed=len(stages)*len(SPORT_TO_LEAGUE)-len(saved),
                credits=credits, peak=max(daily.values(), default=0))


def allowed(used, projected, bounded=False):
    return bounded and used >= 0 and projected >= 0 and used + projected <= 80


if __name__ == '__main__':
    print('month,workers,faults,cold,calls,accesses,wakes,minutes,saved,missed,credits,peak,'
          'saving_pct,cu,daily,monthly,total_with_prior,within100,within80')
    for month in (3, 10):
        for workers, faults in ((1, False), (4, False), (4, True)):
            for rate in (0, 10, 25, 50, 100):
                row = simulate(rate, workers, faults, month)
                for cu in (.25, .5, 1, 2):
                    daily = cu * row['minutes'] / 60
                    total = 11.29 + daily*30
                    print(month, workers, faults, rate, *row.values(),
                          round(100*(1-row['minutes']/1444), 2), cu, round(daily, 4),
                          round(daily*30, 3), round(total, 3), total <= 100,
                          allowed(11.29, daily*30, True), sep=',')
